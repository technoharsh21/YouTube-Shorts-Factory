"""Worker process entrypoint (``ssf-worker``).

Claims jobs from the persistent queue and executes them via the
TestRunner. Recovers stale jobs on startup (jobs left RUNNING by an
unclean shutdown are requeued or failed).
"""

from __future__ import annotations

import asyncio
import contextlib
import signal

from ..batch import BatchDeps, BatchRunner
from ..config import Settings, get_settings
from ..db.database import Database
from ..db.repos import (
    AiJobRepository,
    ArtifactRepository,
    CandidateRepository,
    CandidateRunRepository,
    ShortRepository,
    SourceVideoRepository,
    YouTubeConnectionRepository,
    YouTubeUploadRepository,
)
from ..external import (
    EXTERNAL_JOB_TYPES,
    ExternalDeps,
    ExternalJobRepository,
    ExternalRunner,
    OpenShortsService,
    make_openshorts_client,
)
from ..jobs.queue import JobQueue
from ..jobs.runner import PipelineRunner, TestRunner
from ..logging_setup import configure_logging, get_logger
from ..media.ffmpeg import FFmpegService
from ..media.ingest import SourceIngestor
from ..models import Job
from ..offline import OfflineRunner
from ..pipeline import (
    CANDIDATE_JOB_TYPES,
    SHORT_JOB_TYPES,
    STAGE_ORDER,
    CandidateDeps,
    CandidateRunner,
    ShortDeps,
    ShortRunner,
    StageDeps,
    StageRunner,
)
from ..storage.layout import StorageLayout
from ..youtube import (
    YOUTUBE_JOB_TYPES,
    UploadDeps,
    UploadRunner,
    YouTubeUploadService,
)
from ..youtube.fake import make_youtube_client
from ..youtube.keystore import TokenKeyStore
from ..youtube.schedule import now_utc, parse_utc

log = get_logger("worker.main")


def poll_schedules_once(service: YouTubeUploadService, settings: Settings) -> int:
    """One scheduler tick: enqueue jobs for schedules and direct uploads that are due or pending.

    The persistent job queue has NO notion of delayed jobs — enqueueing
    here is what keeps it the ONLY queue/scheduler (ADR-021: worker-side
    polling, no external cron). Idempotency keys make repeated ticks
    no-ops while a job for the same schedule is still active (the
    ``ValueError`` from a duplicate key IS the "already queued" signal —
    suppressing it is correct, not sloppy).

    Returns the number of jobs enqueued (for logs/tests)."""
    enqueued = 0
    now = now_utc()
    repo = service.schedule_repo

    def _enqueue(job_type: str, schedule_id: str, key: str, max_attempts: int) -> None:
        nonlocal enqueued
        try:
            service.queue.enqueue(
                job_type,
                {"schedule_id": schedule_id},
                idempotency_key=key,
                max_attempts=max_attempts,
            )
            enqueued += 1
        except ValueError:
            pass  # an active job already exists for this key

    # 1. Check YouTube channel connection status
    conn = service.conn_repo.get()
    is_connected = bool(conn and conn.get("status") == "connected")

    # 2. Recover any schedules orphaned in 'processing' by an unclean shutdown
    recovered = repo.recover_stale_processing(
        now, stale_after_s=settings.yt_schedule_poll_interval_s
    )
    if recovered:
        log.info("recovered %d stale processing schedule(s) to retry_wait", recovered)

    # 3. Recover any schedules that failed due to transient offline / network / connection errors
    recovered_transient = repo.recover_transient_failures(now, connection_active=is_connected)
    if recovered_transient:
        log.info(
            "recovered %d transient offline / pending schedule(s) to retry_wait/awaiting_publish",
            recovered_transient,
        )

    # 4. If connected, reset any overdue awaiting_publish schedules that
    # exhausted verify attempts while offline
    if is_connected and hasattr(repo, "reset_exhausted_overdue_verifications"):
        reset_verifies = repo.reset_exhausted_overdue_verifications(
            now, settings.yt_schedule_verify_max_attempts
        )
        if reset_verifies:
            log.info(
                "reset verify attempts for %d overdue awaiting_publish schedule(s)",
                reset_verifies,
            )

    # 5. Check for any direct uploads stalled in pending/uploading without an active queue job
    if is_connected and hasattr(service.upload_repo, "list_pending_stale"):
        for stale_upload in service.upload_repo.list_pending_stale():
            if stale_upload.get("status") == "uploading":
                with contextlib.suppress(Exception):
                    service.upload_repo.set_status(stale_upload["id"], "pending")
            try:
                service.queue.enqueue(
                    "youtube.upload",
                    {"upload_id": stale_upload["id"]},
                    idempotency_key=f"youtube:upload:{stale_upload['id']}",
                    max_attempts=getattr(settings, "yt_upload_max_attempts", 3),
                )
                enqueued += 1
                log.info(
                    "re-enqueued pending direct upload %s for short %s",
                    stale_upload["id"],
                    stale_upload.get("short_id"),
                )
            except ValueError:
                pass

    # 6. Upload window open (scheduled_at - lead reached): upload private +
    # publishAt. Retry_wait rows re-enter after the poll-interval throttle.
    for schedule in repo.due_for_upload(
        now,
        settings.yt_schedule_lead_s,
        retry_throttle_s=settings.yt_schedule_poll_interval_s,
    ):
        # Deduplication guard: do not upload if short is already uploaded to YouTube
        short_uploads = service.upload_repo.list_for_short(schedule["short_id"])
        already_uploaded = next(
            (
                u
                for u in short_uploads
                if u.get("status") == "uploaded" and u.get("youtube_video_id")
            ),
            None,
        )
        if already_uploaded:
            log.info(
                "cancelling due schedule %s for short %s: already uploaded to YouTube as %s",
                schedule["id"],
                schedule["short_id"],
                already_uploaded["youtube_video_id"],
            )
            with contextlib.suppress(Exception):
                repo.set_state(schedule["id"], "cancelled")
            continue

        scheduled_dt = parse_utc(schedule["scheduled_at_utc"])
        if now >= scheduled_dt:
            log.info(
                "enqueuing overdue pending upload for schedule %s (was scheduled at %s)",
                schedule["id"],
                schedule["scheduled_at_utc"],
            )
        _enqueue(
            "youtube.schedule_upload", str(schedule["id"]), f"schedule:{schedule['id']}:upload", 3
        )

    # 7. Verification due (scheduled instant passed, interval throttled,
    # attempt budget not exhausted): one 1-unit videos.list per tick.
    for schedule in repo.due_for_verify(
        now,
        settings.yt_schedule_verify_interval_s,
        settings.yt_schedule_verify_max_attempts,
    ):
        _enqueue(
            "youtube.schedule_verify", str(schedule["id"]), f"schedule:{schedule['id']}:verify", 1
        )

    return enqueued


async def schedule_poller_loop(
    service: YouTubeUploadService, settings: Settings, stop_event: asyncio.Event
) -> None:
    """Documented cadence: every ``SSF_YT_SCHEDULE_POLL_INTERVAL_S``
    (default 60 s). Off-loop DB work via ``to_thread``; a failing tick is
    logged and retried next cycle — the schedules themselves are the
    durable state, so a missed tick loses nothing."""
    while not stop_event.is_set():
        try:
            await asyncio.to_thread(poll_schedules_once, service, settings)
        except Exception:  # noqa: BLE001 — never let the poller die
            log.exception("schedule poller tick failed; retrying next cycle")
        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(stop_event.wait(), timeout=settings.yt_schedule_poll_interval_s)


class CompositeRunner(PipelineRunner):
    """Dispatches by job type: ``test.*`` to the Phase 1 TestRunner,
    analysis stages to the Phase 2 StageRunner, candidate stages
    (``generate/deduplicate/evaluate/score/rank``) to the Phase 3
    CandidateRunner, short stages
    (``narrate/time/tts/compose/render/validate``) to the Phase 4
    ShortRunner, batch stages (``batch.select``) to the Phase 11
    BatchRunner."""

    def __init__(
        self,
        test_runner: TestRunner,
        stage_runner: StageRunner,
        candidate_runner: CandidateRunner | None = None,
        short_runner: ShortRunner | None = None,
        upload_runner: UploadRunner | None = None,
        external_runner: ExternalRunner | None = None,
        offline_runner: OfflineRunner | None = None,
        batch_runner: BatchRunner | None = None,
    ) -> None:
        self._test = test_runner
        self._stages = stage_runner
        self._candidates = candidate_runner
        self._shorts = short_runner
        self._uploads = upload_runner
        self._external = external_runner
        self._offline = offline_runner
        self._batch = batch_runner

    async def run(self, job: Job, queue: JobQueue) -> None:
        if job.type in STAGE_ORDER:
            await self._stages.run(job, queue)
        elif job.type in CANDIDATE_JOB_TYPES and self._candidates is not None:
            await self._candidates.run(job, queue)
        elif job.type in SHORT_JOB_TYPES and self._shorts is not None:
            await self._shorts.run(job, queue)
        elif job.type in YOUTUBE_JOB_TYPES and self._uploads is not None:
            await self._uploads.run(job, queue)
        elif job.type in EXTERNAL_JOB_TYPES and self._external is not None:
            await self._external.run(job, queue)
        elif job.type in ("ai.export", "ai.import") and self._offline is not None:
            await self._offline.run(job, queue)
        elif job.type in {"batch.select", "batch.short"} and self._batch is not None:
            await self._batch.run(job, queue)
        elif job.type.startswith("test."):
            await self._test.run(job, queue)
        else:
            queue.fail(job.id, f"no runner registered for job type: {job.type}")


async def amain(settings: Settings) -> None:
    configure_logging(settings.log_level)
    db = Database(settings.resolved_db_path())
    db.migrate()
    storage = StorageLayout(settings.resolved_media_root(), settings.resolved_temp_dir())
    storage.ensure_root()

    media = FFmpegService.from_settings(settings)
    if not media.is_available():
        log.warning("ffmpeg/ffprobe not available — media stages will fail")

    deps = StageDeps(
        sources=SourceVideoRepository(db),
        artifacts=ArtifactRepository(db),
        storage=storage,
        settings=settings,
        media=media,
    )
    candidate_deps = CandidateDeps(
        sources=SourceVideoRepository(db),
        artifacts=ArtifactRepository(db),
        runs=CandidateRunRepository(db),
        candidates=CandidateRepository(db),
        ai_jobs=AiJobRepository(db),
        settings=settings,
        storage=storage,
        media=media,
    )
    short_deps = ShortDeps(
        sources=SourceVideoRepository(db),
        artifacts=ArtifactRepository(db),
        runs=CandidateRunRepository(db),
        candidates=CandidateRepository(db),
        shorts=ShortRepository(db),
        ai_jobs=AiJobRepository(db),
        storage=storage,
        settings=settings,
        media=media,
        db=db,
    )

    conns = YouTubeConnectionRepository(db)
    conns.ensure_singleton()

    def make_runner() -> PipelineRunner:
        # ``upload_runner`` is bound below, before the queue starts
        # consuming — the closure resolves it lazily by design.
        return CompositeRunner(
            TestRunner(),
            StageRunner(deps),
            CandidateRunner(candidate_deps),
            ShortRunner(short_deps),
            upload_runner,
            external_runner,
            offline_runner,
            batch_runner,
        )

    queue = JobQueue(db, settings, make_runner=make_runner)
    upload_service = YouTubeUploadService(
        db=db,
        queue=queue,
        settings=settings,
        client=make_youtube_client(settings),
        upload_repo=YouTubeUploadRepository(db),
        conn_repo=conns,
        keystore=TokenKeyStore(settings, settings.resolved_db_path().parent / "secrets"),
    )
    upload_runner = UploadRunner(UploadDeps(settings=settings, service=upload_service))
    external_service = OpenShortsService(
        settings=settings,
        queue=queue,
        client=make_openshorts_client(settings),
        jobs=ExternalJobRepository(db),
        sources=SourceVideoRepository(db),
        ingestor=SourceIngestor(
            SourceVideoRepository(db), ArtifactRepository(db), storage, settings
        ),
        media=media,
        storage=storage,
    )
    external_runner = ExternalRunner(ExternalDeps(service=external_service))

    offline_runner = OfflineRunner(db=db, storage=storage)

    batch_deps = BatchDeps(db=db, settings=settings)
    batch_runner = BatchRunner(batch_deps)

    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(NotImplementedError):
            loop.add_signal_handler(sig, stop_event.set)

    await queue.start()
    # Phase 9: schedules are due-driven, not event-driven — this in-process
    # poller is the ONLY scheduler (worker polling, no external cron).
    poller = asyncio.create_task(
        schedule_poller_loop(upload_service, settings, stop_event), name="schedule-poller"
    )
    log.info("worker ready", extra={"context": {"worker_id": settings.worker_id}})
    await stop_event.wait()
    log.info("shutdown requested")
    poller.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await poller
    await queue.stop()


def run() -> None:
    """Console-script entrypoint (``ssf-worker``)."""
    settings = get_settings()
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(amain(settings))
