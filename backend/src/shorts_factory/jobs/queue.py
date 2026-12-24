"""Persistent job queue.

Architecture: SQLite-backed, asyncio worker, single-job concurrency (Phase 1).
Based on AutoClip's queue design (MIT) — implemented independently per our spec.

State machine:

  PENDING  → CANCELLED   (immediate on cancel)
  PENDING  → RUNNING     (claim)
  RUNNING  → COMPLETED | FAILED | CANCELLED | RETRYING
  RETRYING → RUNNING     (claim)
  FAILED   → RETRYING    (manual/auto, within attempt budget)

Startup recovery: stale RUNNING jobs are marked STALE and requeued
(if attempts remain) or FAILED (max attempts exhausted).

Cancellation: flag in DB is checked by is_cancelled; cancel() sets
CANCELLED immediately for PENDING jobs.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from ..config import Settings, get_settings
from ..db.database import Database
from ..logging_setup import get_logger
from ..models import (
    Job,
    JobStatus,
    validate_job_transition,
)

if TYPE_CHECKING:
    from ..jobs.runner import PipelineRunner

log = get_logger("queue")


def _utcnow_iso() -> str:
    return datetime.now(UTC).isoformat()


def _new_id() -> str:
    return uuid.uuid4().hex


@dataclass
class QueueStatus:
    running_job_id: str | None
    queued_count: int


class QueueInconsistentError(Exception):
    """Raised when a job state transition is requested but cannot be validated."""


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _row_to_job(row: Any) -> Job:
    return Job(
        id=row["id"],
        project_id=row["project_id"],
        source_id=(row["source_id"] if "source_id" in tuple(row.keys())
                   else None),
        type=row["type"],
        status=JobStatus(row["status"]),
        idempotency_key=row["idempotency_key"],
        input=json.loads(row["input_json"]),
        output=json.loads(row["output_json"]),
        progress=row["progress"],
        attempt=row["attempt"],
        max_attempts=row["max_attempts"],
        worker_id=row["worker_id"],
        cancel_requested=bool(row["cancel_requested"]),
        error=row["error"],
        created_at=datetime.fromisoformat(row["created_at"]),
        updated_at=datetime.fromisoformat(row["updated_at"]),
        started_at=datetime.fromisoformat(row["started_at"]) if row["started_at"] else None,
        finished_at=datetime.fromisoformat(row["finished_at"]) if row["finished_at"] else None,
    )


# ---------------------------------------------------------------------------
# JobQueue
# ---------------------------------------------------------------------------


class JobQueue:
    """Persistent, durable, single-job queue backed by SQLite.

    The worker is an ``asyncio.Task`` created in :meth:`start`.
    A :class:`PipelineRunner` is injected so the queue does not import
    the pipeline directly (avoids circular deps).
    """

    def __init__(
        self,
        db: Database,
        settings: Settings | None = None,
        make_runner: Callable[[], PipelineRunner] | None = None,
    ) -> None:
        self._db = db
        self._settings = settings or get_settings()
        self._make_runner = make_runner
        self._task: asyncio.Task[None] | None = None
        self._wakeup: asyncio.Event | None = None
        self._running_job_id: str | None = None
        # in-memory cancel set: cleared on fresh claim or restart
        self._cancel_requested: set[str] = set()
        self._stopping = False
        self._subscribers: dict[str, Callable[[str], None]] = {}

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def subscribe(self, qid: str, callback: Callable[[str], None]) -> None:
        self._subscribers[qid] = callback

    def unsubscribe(self, qid: str) -> None:
        self._subscribers.pop(qid, None)

    async def start(self) -> None:
        """Start the worker. Call requeue before going live."""
        log.info("queue starting")
        self._requeue_interrupted()
        self._stopping = False
        self._wakeup = asyncio.Event()
        self._task = asyncio.create_task(self._worker(), name="ssf-job-queue")
        self._notify()

    async def stop(self) -> None:
        """Graceful shutdown."""
        log.info("queue stopping")
        self._stopping = True
        self._notify()
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None
        self._wakeup = None
        log.info("queue stopped")

    def _notify(self) -> None:
        """Wake the worker. No-op before :meth:`start`."""
        if self._wakeup is not None:
            self._wakeup.set()

    def _requeue_interrupted(self) -> None:
        """Requeue jobs left RUNNING by an unclean shutdown."""
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT id, attempt, max_attempts, cancel_requested FROM jobs"
                " WHERE status = 'RUNNING'"
            ).fetchall()
        for row in rows:
            job_id = row["id"]
            attempt = row["attempt"]
            max_att = row["max_attempts"]
            cancel_req = bool(row["cancel_requested"])
            if cancel_req:
                with self._db.connect() as conn:
                    conn.execute(
                        "UPDATE jobs SET status='CANCELLED', updated_at=?"
                        " WHERE id=?",
                        (_utcnow_iso(), job_id),
                    )
                    conn.execute(
                        "UPDATE job_attempts SET status='CANCELLED', finished_at=?"
                        " WHERE job_id=? AND attempt=?",
                        (_utcnow_iso(), job_id, attempt),
                    )
                log.info("job %s cancelled (cancel_requested=1 at shutdown)", job_id)
                continue
            # Mark the stale attempt and requeue or fail
            if attempt < max_att:
                with self._db.connect() as conn:
                    conn.execute(
                        "UPDATE job_attempts SET status='STALE', finished_at=?"
                        " WHERE job_id=? AND attempt=?",
                        (_utcnow_iso(), job_id, attempt),
                    )
                    conn.execute(
                        "UPDATE jobs SET status='RETRYING', updated_at=?"
                        " WHERE id=?",
                        (_utcnow_iso(), job_id),
                    )
                log.warning(
                    "job %s requeued (attempt %d/%d, was RUNNING at shutdown)",
                    job_id, attempt, max_att,
                )
            else:
                with self._db.connect() as conn:
                    conn.execute(
                        "UPDATE job_attempts SET status='STALE', finished_at=?"
                        " WHERE job_id=? AND attempt=?",
                        (_utcnow_iso(), job_id, attempt),
                    )
                    conn.execute(
                        "UPDATE jobs SET status='FAILED', updated_at=?"
                        " WHERE id=?",
                        (_utcnow_iso(), job_id),
                    )
                log.warning(
                    "job %s marked FAILED (max attempts %d reached at shutdown)",
                    job_id, max_att,
                )

    # ------------------------------------------------------------------
    # Control
    # ------------------------------------------------------------------

    def cancel(self, job_id: str) -> bool:
        """Set CANCELLED immediately for PENDING; flag for RUNNING/RETRYING."""
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT id, status, cancel_requested FROM jobs WHERE id = ?",
                (job_id,),
            ).fetchone()
        if row is None:
            return False
        status = JobStatus(row["status"])
        if status in (JobStatus.COMPLETED, JobStatus.FAILED, JobStatus.CANCELLED):
            return False
        if status == JobStatus.PENDING:
            with self._db.connect() as conn:
                conn.execute(
                    "UPDATE jobs SET status='CANCELLED', updated_at=?"
                    " WHERE id=?",
                    (_utcnow_iso(), job_id),
                )
            log.info("job %s cancelled (was PENDING)", job_id)
            self._publish_event(job_id)
            return True
        # RUNNING or RETRYING: set flag; worker checks it and transitions
        with self._db.connect() as conn:
            conn.execute(
                "UPDATE jobs SET cancel_requested=1, updated_at=?"
                " WHERE id=?",
                (_utcnow_iso(), job_id),
            )
        self._cancel_requested.add(job_id)
        self._notify()
        log.info("cancel flag set for job %s", job_id)
        return True

    def is_cancelled(self, job_id: str) -> bool:
        """Check DB flag (safe for the worker process)."""
        if job_id in self._cancel_requested:
            return True
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT cancel_requested FROM jobs WHERE id = ?", (job_id,)
            ).fetchone()
        return bool(row and row["cancel_requested"])

    def status(self) -> QueueStatus:
        with self._db.connect() as conn:
            running = conn.execute(
                "SELECT id FROM jobs WHERE status='RUNNING'"
            ).fetchone()
            queued = conn.execute(
                "SELECT COUNT(*) AS n FROM jobs"
                " WHERE status IN ('PENDING','RETRYING')"
            ).fetchone()
        return QueueStatus(
            running_job_id=running["id"] if running else None,
            queued_count=queued["n"] if queued else 0,
        )

    # ------------------------------------------------------------------
    # CRUD
    # ------------------------------------------------------------------

    def enqueue(
        self,
        job_type: str,
        input_data: dict[str, Any],
        project_id: str | None = None,
        idempotency_key: str | None = None,
        max_attempts: int | None = None,
        source_id: str | None = None,
    ) -> Job:
        """Persist a new PENDING job."""
        if idempotency_key:
            with self._db.connect() as conn:
                existing = conn.execute(
                    "SELECT id, status FROM jobs"
                    " WHERE idempotency_key=? AND status NOT IN"
                    " ('COMPLETED','FAILED','CANCELLED')",
                    (idempotency_key,),
                ).fetchone()
            if existing:
                raise ValueError(
                    f"active job already exists for idempotency key: {idempotency_key!r}"
                    f" (job_id={existing['id']}, status={existing['status']})"
                )
        job_id = _new_id()
        max_att = max_attempts or self._settings.job_default_max_attempts
        now = _utcnow_iso()
        with self._db.connect() as conn:
            conn.execute(
                "INSERT INTO jobs (id, project_id, source_id, type, status,"
                " idempotency_key, input_json, output_json, progress, attempt,"
                " max_attempts, cancel_requested, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, 'PENDING', ?, ?, '{}', 0, 0, ?, 0, ?, ?)",
                (job_id, project_id, source_id, job_type, idempotency_key,
                 json.dumps(input_data), max_att, now, now),
            )
        job = Job(
            id=job_id, project_id=project_id, source_id=source_id,
            type=job_type,
            status=JobStatus.PENDING, idempotency_key=idempotency_key,
            input=input_data, output={}, progress=0.0,
            attempt=0, max_attempts=max_att, cancel_requested=False,
            error=None, created_at=datetime.fromisoformat(now),
            updated_at=datetime.fromisoformat(now),
            started_at=None, finished_at=None,
        )
        self._notify()
        log.info(
            "job enqueued",
            extra={"context": {"job_id": job_id, "type": job_type,
                               "project_id": project_id}},
        )
        return job

    def latest_jobs_for_source(
        self, source_id: str, types: list[str]
    ) -> dict[str, Job]:
        """Newest job per type for one source (analysis-status queries)."""
        if not types:
            return {}
        placeholders = ",".join("?" for _ in types)
        with self._db.connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM jobs WHERE source_id = ? AND type IN ({placeholders})"
                " ORDER BY created_at ASC",
                (source_id, *types),
            ).fetchall()
        latest: dict[str, Job] = {}
        for r in rows:
            job = _row_to_job(r)
            latest[job.type] = job  # ASC order -> last write wins per type
        return latest

    def active_job_for_short(self, short_id: str, types: list[str]) -> Job | None:
        """Return the newest active pipeline job for one short."""
        if not types:
            return None
        placeholders = ",".join("?" for _ in types)
        with self._db.connect() as conn:
            row = conn.execute(
                f"SELECT * FROM jobs WHERE type IN ({placeholders})"
                " AND status IN ('PENDING','RUNNING','RETRYING')"
                " AND json_extract(input_json, '$.short_id') = ?"
                " ORDER BY created_at DESC LIMIT 1",
                (*types, short_id),
            ).fetchone()
        return _row_to_job(row) if row else None

    def get_job(self, job_id: str) -> Job | None:
        with self._db.connect() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        return _row_to_job(row) if row else None

    def list_jobs(
        self,
        project_id: str | None = None,
        limit: int = 50,
        *,
        user_id: str | None = None,
    ) -> list[Job]:
        with self._db.connect() as conn:
            if project_id:
                rows = conn.execute(
                    "SELECT * FROM jobs WHERE project_id = ?"
                    " ORDER BY created_at DESC LIMIT ?",
                    (project_id, limit),
                ).fetchall()
            elif user_id is not None:
                rows = conn.execute(
                    "SELECT j.* FROM jobs j"
                    " JOIN projects p ON p.id = j.project_id"
                    " WHERE p.user_id = ?"
                    " ORDER BY j.created_at DESC LIMIT ?",
                    (user_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM jobs ORDER BY created_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return [_row_to_job(r) for r in rows]

    def has_active_jobs(self, project_id: str) -> bool:
        """True if the project has any non-terminal jobs (active/pending/retrying)."""
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM jobs WHERE project_id = ?"
                " AND status IN ('PENDING','RUNNING','RETRYING') LIMIT 1",
                (project_id,),
            ).fetchone()
        return row is not None

    # ------------------------------------------------------------------
    # State transitions
    # ------------------------------------------------------------------

    def claim(self, worker_id: str) -> Job | None:
        """Atomically find and claim one PENDING or RETRYING job.

        The UPDATE is conditional (``WHERE status IN ('PENDING','RETRYING')``)
        and the affected row count is checked, so exactly one worker can win
        any given job. A worker that loses the race silently moves on to the
        next queued job; it never returns a job another worker already owns.
        """
        skipped: list[str] = []
        while True:
            with self._db.connect() as conn:
                sql = ("SELECT * FROM jobs"
                       " WHERE status IN ('PENDING','RETRYING')")
                args: list[Any] = []
                if skipped:
                    sql += (
                        f" AND id NOT IN ({','.join('?' * len(skipped))})")
                    args = list(skipped)
                sql += " ORDER BY created_at ASC LIMIT 1"
                row = conn.execute(sql, args).fetchone()
            if row is None:
                return None
            job_id = row["id"]
            job = _row_to_job(row)
            new_attempt = job.attempt + 1
            now = _utcnow_iso()
            validate_job_transition(job.status, JobStatus.RUNNING)
            # Conditional update in its own transaction: the status guard
            # makes the claim atomic — rowcount 0 means another worker (or a
            # cancel) already moved this job out of PENDING/RETRYING.
            with self._db.connect() as conn:
                cur = conn.execute(
                    "UPDATE jobs SET status='RUNNING', worker_id=?, attempt=?"
                    ", started_at=?, cancel_requested=0, error=NULL,"
                    " updated_at=?"
                    " WHERE id=? AND status IN ('PENDING','RETRYING')",
                    (worker_id, new_attempt, now, now, job_id),
                )
                if cur.rowcount == 0:
                    skipped.append(job_id)
                    continue
                conn.execute(
                    "INSERT INTO job_attempts (job_id, attempt, worker_id,"
                    " status, started_at, finished_at)"
                    " VALUES (?, ?, ?, 'RUNNING', ?, NULL)",
                    (job_id, new_attempt, worker_id, now),
                )
            self._running_job_id = job_id
            self._cancel_requested.discard(job_id)
            log.info(
                "job claimed",
                extra={"context": {"job_id": job_id, "worker_id": worker_id,
                                   "attempt": new_attempt,
                                   "type": row["type"]}},
            )
            return self.get_job(job_id)

    def complete(self, job_id: str, output: dict[str, Any]) -> None:
        job = self.get_job(job_id)
        if job is None:
            raise QueueInconsistentError(f"job {job_id!r} not found")
        validate_job_transition(job.status, JobStatus.COMPLETED)
        now = _utcnow_iso()
        with self._db.connect() as conn:
            conn.execute(
                "UPDATE jobs SET status='COMPLETED', output_json=?, progress=1.0,"
                " finished_at=?, updated_at=? WHERE id=?",
                (json.dumps(output), now, now, job_id),
            )
            conn.execute(
                "UPDATE job_attempts SET status='COMPLETED', finished_at=?"
                " WHERE job_id=? AND attempt=?",
                (now, job_id, job.attempt),
            )
        self._running_job_id = None
        self._publish_event(job_id)
        log.info("job completed", extra={"context": {"job_id": job_id}})

    def fail(self, job_id: str, error: str) -> None:
        job = self.get_job(job_id)
        if job is None:
            raise QueueInconsistentError(f"job {job_id!r} not found")
        validate_job_transition(job.status, JobStatus.FAILED)
        now = _utcnow_iso()
        if job.attempt >= job.max_attempts:
            target_status = JobStatus.FAILED.value
            log.error(
                "job failed (no attempts left)",
                extra={"context": {"job_id": job_id, "attempt": job.attempt,
                                   "max_attempts": job.max_attempts, "error": error}},
            )
        else:
            target_status = JobStatus.RETRYING.value
            log.warning(
                "job failed (will retry)",
                extra={"context": {"job_id": job_id, "attempt": job.attempt,
                                   "max_attempts": job.max_attempts, "error": error}},
            )
        with self._db.connect() as conn:
            conn.execute(
                "UPDATE jobs SET status=?, error=?, updated_at=? WHERE id=?",
                (target_status, error, now, job_id),
            )
            conn.execute(
                "UPDATE job_attempts SET status='FAILED', finished_at=?, error=?"
                " WHERE job_id=? AND attempt=?",
                (now, error, job_id, job.attempt),
            )
        self._running_job_id = None
        self._publish_event(job_id)
        self._notify()

    def finalize_cancelled(self, job_id: str) -> None:
        """Transition a RUNNING job (cancel already requested) to CANCELLED."""
        job = self.get_job(job_id)
        if job is None:
            raise QueueInconsistentError(f"job {job_id!r} not found")
        validate_job_transition(job.status, JobStatus.CANCELLED)
        now = _utcnow_iso()
        with self._db.connect() as conn:
            conn.execute(
                "UPDATE jobs SET status='CANCELLED', updated_at=?, finished_at=?"
                " WHERE id=?",
                (now, now, job_id),
            )
            conn.execute(
                "UPDATE job_attempts SET status='CANCELLED', finished_at=?"
                " WHERE job_id=? AND attempt=?",
                (now, job_id, job.attempt),
            )
        self._cancel_requested.discard(job_id)
        self._running_job_id = None
        self._publish_event(job_id)
        log.info("job cancelled (finalized)", extra={"context": {"job_id": job_id}})

    def update_progress(self, job_id: str, progress: float) -> None:
        progress = max(0.0, min(1.0, float(progress)))
        with self._db.connect() as conn:
            conn.execute(
                "UPDATE jobs SET progress=?, updated_at=? WHERE id=?",
                (progress, _utcnow_iso(), job_id),
            )

    def _publish_event(self, job_id: str) -> None:
        for qid, cb in list(self._subscribers.items()):
            try:
                cb(job_id)
            except Exception:
                log.exception("subscriber %s threw", qid)

    # ------------------------------------------------------------------
    # Worker loop
    # ------------------------------------------------------------------

    async def _worker(self) -> None:
        wakeup = self._wakeup
        assert wakeup is not None
        runner = self._make_runner() if self._make_runner else None
        active: set[asyncio.Task[None]] = set()

        def _on_task_done(task: asyncio.Task[None]) -> None:
            active.discard(task)
            wakeup.set()

        try:
            while not self._stopping:
                max_conc = max(1, int(getattr(self._settings, "worker_max_concurrency", 1)))
                claimed_any = False
                while len(active) < max_conc and not self._stopping:
                    job = await asyncio.to_thread(self.claim, self._settings.worker_id)
                    if job is None:
                        break
                    claimed_any = True
                    self._publish_event(job.id)
                    task = asyncio.create_task(
                        self._run_job(job, runner),
                        name=f"ssf-job-{job.id}",
                    )
                    active.add(task)
                    task.add_done_callback(_on_task_done)

                if self._stopping:
                    break
                if len(active) >= max_conc or not claimed_any:
                    wakeup.clear()
                    # Re-check after clearing in case a task finished right before clear().
                    if len(active) < max_conc and claimed_any:
                        continue
                    with contextlib.suppress(TimeoutError):
                        await asyncio.wait_for(
                            wakeup.wait(),
                            timeout=self._settings.worker_poll_interval_s,
                        )
        finally:
            if active:
                for task in list(active):
                    task.cancel()
                await asyncio.gather(*active, return_exceptions=True)

    async def _run_job(self, job: Job, runner: PipelineRunner | None) -> None:
        """Execute one job. Checks cancel before and during execution."""
        if self.is_cancelled(job.id):
            now = _utcnow_iso()
            with self._db.connect() as conn:
                conn.execute(
                    "UPDATE jobs SET status='CANCELLED', updated_at=? WHERE id=?",
                    (now, job.id),
                )
                conn.execute(
                    "UPDATE job_attempts SET status='CANCELLED', finished_at=?"
                    " WHERE job_id=? AND attempt=?",
                    (now, job.id, job.attempt),
                )
            log.info("job cancelled before start",
                     extra={"context": {"job_id": job.id}})
            self._publish_event(job.id)
            return

        try:
            if runner is not None:
                await runner.run(job, self)
            else:
                # Phase 1: no-op so the queue can be exercised via API
                await asyncio.sleep(0)
                self.complete(job.id, {"result": "ok"})
        except asyncio.CancelledError:
            self._set_cancelled(job)
            raise
        except Exception as exc:  # noqa: BLE001
            self.fail(job.id, str(exc))

    def _set_cancelled(self, job: Job) -> None:
        now = _utcnow_iso()
        with self._db.connect() as conn:
            conn.execute(
                "UPDATE jobs SET status='CANCELLED', updated_at=? WHERE id=?",
                (now, job.id),
            )
            conn.execute(
                "UPDATE job_attempts SET status='CANCELLED', finished_at=?"
                " WHERE job_id=? AND attempt=?",
                (now, job.id, job.attempt),
            )
        log.info("job cancelled mid-run", extra={"context": {"job_id": job.id}})
        self._publish_event(job.id)
