"""Batch Core compilation factory: quota-paced discovery + continuous pool rendering."""

from __future__ import annotations

import contextlib
import json
import random
import threading
from collections import defaultdict
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from ..candidates.requirements import ShortRequirements
from ..config import Settings
from ..db.database import Database
from ..db.repos import (
    ArtifactRepository,
    CandidateRepository,
    CandidateRunRepository,
    ShortRepository,
    SourceVideoRepository,
)
from ..jobs.queue import JobQueue
from ..logging_setup import get_logger
from ..media.hashing import stable_fingerprint
from ..pipeline.stages import STAGE_ORDER
from .service import CoreRepository
from .style import CoreStyle

log = get_logger("core.batch")
_SYNC_LOCK = threading.Lock()


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _analysis_complete(artifacts: ArtifactRepository, source_id: str) -> bool:
    """True when all analysis stages have completed or been explicitly skipped."""
    done = {a.kind for a in artifacts.list_for_source(source_id)}
    required = {"media-metadata", "audio-extract", "transcript", "scene-list"}
    return required.issubset(done)


def _core_requirements(
    language: str, timeline_cuts: list[dict[str, Any]] | None = None,
) -> ShortRequirements:
    return ShortRequirements(
        count=20,
        discovery_mode="gemini_audio",
        content_type="funny",
        moment_types=["funny", "inspiring", "surprise"],
        production_style="core_compilation",
        narration_preference="original_audio",
        min_duration_s=3.0,
        max_duration_s=10.0,
        language=language,
        timeline_cuts=timeline_cuts or [],  # type: ignore[arg-type]
        custom_instruction=(
            "Find the strongest short anime Core / meme moments from the audio and transcript. "
            "Look for genuinely funny punchlines, savage or memorable mentality/swag/attitude dialogue, "
            "relatable statements, unexpected replies, and expressive audible reactions. "
            "Understand the full context before selecting and preserve the complete setup and payoff. "
            "Aim for tight 4–8s beats (max 10s only when needed to finish the spoken beat). "
            "Quality over quantity: skip ordinary, repetitive, generic, or weak moments. "
            "Do not invent dialogue or events. Return accurate chunk-relative timestamps and exact transcript evidence."
        ),
    )


class CoreBatchRepository:
    """Persistence and pool management for Batch Core runs."""

    def __init__(self, db: Database) -> None:
        self.db = db

    def create(
        self,
        project_id: str,
        source_ids: list[str],
        label: str,
        language: str,
        moments_per_short: int,
        style: CoreStyle,
        timeline_cuts: dict[str, list[dict[str, Any]]] | None = None,
    ) -> dict[str, Any]:
        if not source_ids or len(source_ids) != len(set(source_ids)):
            raise ValueError("select at least one distinct source video")
        sources = SourceVideoRepository(self.db)
        for sid in source_ids:
            src = sources.get(sid)
            if not src or src.project_id != project_id:
                raise ValueError(f"source {sid} does not belong to this project")
        batch_id = uuid4().hex
        now = _now()
        with self.db.connect() as conn:
            conn.execute(
                "INSERT INTO core_batches (id, project_id, source_ids_json, run_ids_json, "
                "label, language, moments_per_short, style_json, timeline_cuts_json, "
                "status, created_at, updated_at) VALUES (?, ?, ?, '[]', ?, ?, ?, ?, ?, 'running', ?, ?)",
                (
                    batch_id,
                    project_id,
                    json.dumps(source_ids),
                    label.strip(),
                    language.strip(),
                    moments_per_short,
                    style.model_dump_json(),
                    json.dumps(timeline_cuts or {}),
                    now,
                    now,
                ),
            )
        result = self.get(batch_id)
        assert result is not None
        return result

    def get(self, batch_id: str) -> dict[str, Any] | None:
        with self.db.connect() as conn:
            row = conn.execute("SELECT * FROM core_batches WHERE id = ?", (batch_id,)).fetchone()
            if row is None:
                return None
            pool_rows = conn.execute(
                "SELECT compilation_id FROM core_batch_pool WHERE batch_id = ?",
                (batch_id,),
            ).fetchall()
            comp_rows = conn.execute(
                "SELECT id FROM core_compilations WHERE batch_id = ? ORDER BY created_at ASC",
                (batch_id,),
            ).fetchall()
        source_ids: list[str] = json.loads(row["source_ids_json"])
        run_ids: list[str] = json.loads(row["run_ids_json"])
        artifacts = ArtifactRepository(self.db)
        runs_repo = CandidateRunRepository(self.db)
        core_repo = CoreRepository(self.db)

        sources_analyzed = sum(1 for sid in source_ids if _analysis_complete(artifacts, sid))
        run_objs = [r for rid in run_ids if (r := runs_repo.get(rid)) is not None]
        runs_completed = sum(1 for r in run_objs if r["status"] == "completed")
        runs_failed = sum(1 for r in run_objs if r["status"] in ("failed", "cancelled"))
        pool_unused = sum(1 for p in pool_rows if p["compilation_id"] is None)
        pool_used = len(pool_rows) - pool_unused
        compilations = [c for cr in comp_rows if (c := core_repo.get(cr["id"])) is not None]

        return {
            **dict(row),
            "source_ids": source_ids,
            "run_ids": run_ids,
            "style": CoreStyle.model_validate(json.loads(row["style_json"])).model_dump(),
            "timeline_cuts": json.loads(row["timeline_cuts_json"]),
            "sources_total": len(source_ids),
            "sources_analyzed": sources_analyzed,
            "runs_total": len(run_ids),
            "runs_completed": runs_completed,
            "runs_failed": runs_failed,
            "pool_unused_count": pool_unused,
            "pool_used_count": pool_used,
            "compilations": compilations,
        }

    def list_for_project(self, project_id: str) -> list[dict[str, Any]]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT id FROM core_batches WHERE project_id = ? ORDER BY created_at DESC",
                (project_id,),
            ).fetchall()
        return [b for r in rows if (b := self.get(r["id"])) is not None]

    def list_running(self) -> list[dict[str, Any]]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT id FROM core_batches WHERE status = 'running' ORDER BY created_at ASC"
            ).fetchall()
        return [b for r in rows if (b := self.get(r["id"])) is not None]

    def set_run_ids(self, batch_id: str, run_ids: list[str]) -> None:
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE core_batches SET run_ids_json = ?, updated_at = ? WHERE id = ?",
                (json.dumps(run_ids), _now(), batch_id),
            )

    def set_status(self, batch_id: str, status: str, error: str | None = None) -> None:
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE core_batches SET status = ?, error = ?, updated_at = ? WHERE id = ?",
                (status, error, _now(), batch_id),
            )

    def ingest_run_moments(self, batch_id: str, run_id: str) -> int:
        """Idempotently add qualifying Core moments from a completed run into the batch pool."""
        core_repo = CoreRepository(self.db)
        suggestions = core_repo.suggestions({"run_ids": [run_id]})
        if not suggestions:
            return 0
        now = _now()
        inserted = 0
        with self.db.connect() as conn:
            for item in suggestions:
                cur = conn.execute(
                    "INSERT OR IGNORE INTO core_batch_pool "
                    "(id, batch_id, candidate_id, source_id, run_id, start_s, end_s, score, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        uuid4().hex,
                        batch_id,
                        item["candidate_id"],
                        item["source_id"],
                        run_id,
                        item["start_s"],
                        item["end_s"],
                        item["score"],
                        now,
                    ),
                )
                inserted += cur.rowcount
        return inserted

    def claim_random_moments(self, batch_id: str, count: int) -> list[dict[str, Any]]:
        """Pick up to `count` unused moments randomly, preferring spread across sources."""
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM core_batch_pool WHERE batch_id = ? AND compilation_id IS NULL",
                (batch_id,),
            ).fetchall()
        if not rows:
            return []
        by_source: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for row in rows:
            by_source[row["source_id"]].append(dict(row))
        source_keys = list(by_source.keys())
        random.shuffle(source_keys)
        for key in source_keys:
            random.shuffle(by_source[key])

        picked: list[dict[str, Any]] = []
        while len(picked) < count:
            added_this_round = False
            for key in source_keys:
                if by_source[key]:
                    picked.append(by_source[key].pop())
                    added_this_round = True
                    if len(picked) >= count:
                        break
            if not added_this_round:
                break
        return picked

    def mark_claimed(self, pool_ids: list[str], compilation_id: str) -> None:
        if not pool_ids:
            return
        placeholders = ",".join("?" for _ in pool_ids)
        with self.db.connect() as conn:
            conn.execute(
                f"UPDATE core_batch_pool SET compilation_id = ? "
                f"WHERE id IN ({placeholders}) AND compilation_id IS NULL",
                (compilation_id, *pool_ids),
            )


def _ensure_source_analysis(
    db: Database, queue: JobQueue, project_id: str, source_id: str,
) -> bool:
    """Return True if analysis is already complete, else enqueue ingest and return False."""
    artifacts = ArtifactRepository(db)
    if _analysis_complete(artifacts, source_id):
        return True
    src = SourceVideoRepository(db).get(source_id)
    if src is None:
        return False
    first_stage = STAGE_ORDER[0]
    with contextlib.suppress(ValueError):
        queue.enqueue(
            job_type=first_stage,
            input_data={
                "source_id": source_id,
                "project_id": project_id,
                "pipeline": True,
            },
            project_id=project_id,
            source_id=source_id,
            idempotency_key=f"analyze:{source_id}:{first_stage}",
            max_attempts=2,
        )
    return False


def _ensure_source_run(
    db: Database,
    queue: JobQueue,
    batch: dict[str, Any],
    source_id: str,
) -> str | None:
    """Find or create + enqueue a Core discovery candidate run for an analyzed source."""
    src = SourceVideoRepository(db).get(source_id)
    if src is None or not src.sha256:
        return None
    runs_repo = CandidateRunRepository(db)
    cuts = (batch.get("timeline_cuts") or {}).get(source_id) or []
    req = _core_requirements(batch["language"], cuts)
    req_dict = req.model_dump(mode="json")
    fp = stable_fingerprint(req_dict)

    existing = next(
        (
            r
            for r in runs_repo.list_for_source(source_id)
            if r["source_sha256"] == src.sha256 and r["requirements_fingerprint"] == fp
        ),
        None,
    )
    if existing is not None:
        if existing["status"] in ("failed", "cancelled"):
            return existing["id"]
        if existing["status"] == "pending":
            with contextlib.suppress(ValueError):
                queue.enqueue(
                    job_type="generate",
                    input_data={
                        "run_id": existing["id"],
                        "project_id": batch["project_id"],
                        "source_id": source_id,
                        "pipeline": True,
                    },
                    project_id=batch["project_id"],
                    source_id=source_id,
                    idempotency_key=f"candidate:{existing['id']}:generate",
                    max_attempts=2,
                )
        return existing["id"]

    run = runs_repo.create(
        project_id=batch["project_id"],
        source_id=source_id,
        source_sha256=src.sha256,
        requirements=req_dict,
        requirements_fingerprint=fp,
    )
    with contextlib.suppress(ValueError):
        queue.enqueue(
            job_type="generate",
            input_data={
                "run_id": run["id"],
                "project_id": batch["project_id"],
                "source_id": source_id,
                "pipeline": True,
            },
            project_id=batch["project_id"],
            source_id=source_id,
            idempotency_key=f"candidate:{run['id']}:generate",
            max_attempts=2,
        )
    return run["id"]


def _spawn_compilation(
    db: Database,
    queue: JobQueue,
    batch: dict[str, Any],
    picked: list[dict[str, Any]],
) -> str:
    """Create a Core compilation + Short from claimed moments and enqueue core.render."""
    first_cand = CandidateRepository(db).get(picked[0]["candidate_id"])
    assert first_cand is not None
    run = CandidateRunRepository(db).get(first_cand.run_id)
    assert run is not None

    compilation_id = uuid4().hex
    now = _now()
    moments_payload = [
        {"candidate_id": m["candidate_id"], "start_s": m["start_s"], "end_s": m["end_s"]}
        for m in picked
    ]
    source_ids = list(dict.fromkeys(m["source_id"] for m in picked))
    run_ids = list(dict.fromkeys(m["run_id"] for m in picked))
    style = CoreStyle.model_validate(batch["style"])

    short = ShortRepository(db).create(
        project_id=batch["project_id"],
        source_id=first_cand.source_id,
        candidate_id=first_cand.candidate_id,
        run_id=first_cand.run_id,
        requirements={
            "content_type": "funny",
            "narration_preference": "original_audio",
            "core_compilation_id": compilation_id,
            "core_batch_id": batch["id"],
            "language": batch["language"],
        },
    )
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO core_compilations "
            "(id, project_id, batch_id, source_ids_json, run_ids_json, moments_json, "
            "label, style_json, status, short_id, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'rendering', ?, ?, ?)",
            (
                compilation_id,
                batch["project_id"],
                batch["id"],
                json.dumps(source_ids),
                json.dumps(run_ids),
                json.dumps(moments_payload),
                batch["label"],
                style.model_dump_json(),
                short["id"],
                now,
                now,
            ),
        )
        conn.execute("UPDATE shorts SET status='rendering' WHERE id=?", (short["id"],))

    CoreBatchRepository(db).mark_claimed([m["id"] for m in picked], compilation_id)
    needs_ai_step = (
        ((style.bgm_track or "").strip().lower() == "auto" and style.bgm_volume > 0.0)
        or style.ai_label
    )
    first_job_type = "core.bgm" if needs_ai_step else "core.render"
    first_job_key = f"core:{compilation_id}:{'bgm' if needs_ai_step else 'render'}"
    with contextlib.suppress(ValueError):
        queue.enqueue(
            first_job_type,
            {"compilation_id": compilation_id, "short_id": short["id"]},
            project_id=batch["project_id"],
            source_id=first_cand.source_id,
            idempotency_key=first_job_key,
            max_attempts=2,
        )
    return compilation_id


def sync_batch(db: Database, queue: JobQueue, batch_id: str) -> dict[str, Any] | None:
    """Advance one batch: enqueue runs for analyzed sources, pool moments, spawn renders."""
    with _SYNC_LOCK:
        return _sync_batch_locked(db, queue, batch_id)


def _sync_batch_locked(db: Database, queue: JobQueue, batch_id: str) -> dict[str, Any] | None:
    repo = CoreBatchRepository(db)
    batch = repo.get(batch_id)
    if batch is None or batch["status"] != "running":
        return batch

    run_ids = list(batch["run_ids"])
    runs_repo = CandidateRunRepository(db)
    existing_by_source = {
        r["source_id"]: r["id"]
        for rid in run_ids
        if (r := runs_repo.get(rid)) is not None
    }

    changed_runs = False
    for sid in batch["source_ids"]:
        if sid in existing_by_source:
            continue
        if _ensure_source_analysis(db, queue, batch["project_id"], sid):
            rid = _ensure_source_run(db, queue, batch, sid)
            if rid and rid not in run_ids:
                run_ids.append(rid)
                changed_runs = True

    if changed_runs:
        repo.set_run_ids(batch_id, run_ids)

    all_sources_have_runs = len(run_ids) == len(batch["source_ids"])
    all_runs_terminal = True
    for rid in run_ids:
        r = runs_repo.get(rid)
        if r is None:
            continue
        if r["status"] == "completed":
            repo.ingest_run_moments(batch_id, rid)
        elif r["status"] not in ("failed", "cancelled"):
            all_runs_terminal = False

    target = max(1, int(batch["moments_per_short"]))
    while True:
        batch = repo.get(batch_id)
        if batch is None or batch["pool_unused_count"] < target:
            break
        picked = repo.claim_random_moments(batch_id, target)
        if len(picked) < target:
            break
        _spawn_compilation(db, queue, batch, picked)

    if all_sources_have_runs and all_runs_terminal:
        batch = repo.get(batch_id)
        if batch is not None and batch["pool_unused_count"] > 0:
            leftover = repo.claim_random_moments(batch_id, batch["pool_unused_count"])
            if leftover:
                _spawn_compilation(db, queue, batch, leftover)
        repo.set_status(batch_id, "completed")

    return repo.get(batch_id)


def sync_active_core_batches(db: Database, queue: JobQueue, settings: Settings | None = None) -> None:
    """Advance all running Core batches after an analysis or candidate job completes."""
    del settings
    repo = CoreBatchRepository(db)
    for batch in repo.list_running():
        try:
            sync_batch(db, queue, batch["id"])
        except Exception:  # noqa: BLE001
            log.exception("failed syncing core batch %s", batch["id"])
