"""Phase 11: batch pipeline stages.

The batch is a COORDINATOR, not a separate queue. It:
1. Performs diversity-aware candidate selection (reusing existing candidates)
2. Creates short rows for selected candidates
3. Enqueues individual short stages on the existing queue
4. Tracks progress via batch_items

Job types:
  batch.select     — diversity-aware selection (one-shot, no chaining)
  batch.short    — enqueue a short pipeline for one batch item

The batch job types live on the existing queue so cancellation/progress
are handled uniformly. Short stages are normal SHORT_JOB_TYPES.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from ..candidates.dedup import get_existing_scene_ranges, suppress_previously_created_candidates
from ..config import Settings
from ..db.repos import (
    CandidateRepository,
    CandidateRunRepository,
    ShortRepository,
)
from ..jobs.queue import JobQueue
from ..jobs.runner import JobCancelledError, PipelineRunner
from ..logging_setup import get_logger
from ..media.hashing import stable_fingerprint
from ..models import Job
from ..pipeline.shorts import enqueue_short
from .model import (
    BATCH_STATUS_TRANSITIONS,
    BatchItemSelection,
    BatchProgress,
    BatchSelectionConfig,
)
from .repo import BatchItemRepository, BatchRepository
from .select import select_diverse_candidates

log = get_logger("batch.pipeline")

#: Job types produced by the batch pipeline.
BATCH_JOB_TYPES = frozenset({"batch.select", "batch.short"})

PIPELINE_MAX_ATTEMPTS = 2


def _cancelled(queue: JobQueue, job_id: str) -> None:
    if queue.is_cancelled(job_id):
        raise JobCancelledError(f"job {job_id} cancelled")


def _selection_config_from_settings(s: Settings) -> dict[str, Any]:
    return {
        "iou_threshold": s.candidate_dedup_iou_threshold,
        "containment_threshold": s.candidate_dedup_containment_threshold,
        "scene_reuse_penalty": 0.15,
        "max_per_scene": 3,
        "prefer_content_diversity": True,
        "prefer_duration_diversity": False,
    }


def _requirements_fingerprint(reqs: dict[str, Any]) -> str:
    return stable_fingerprint(reqs)


# ---------------------------------------------------------------------------
# Handlers
# ---------------------------------------------------------------------------


def handle_batch_select(
    job: Job,
    queue: JobQueue,
    deps: BatchDeps,
) -> None:
    """Diversity-aware candidate selection for a batch.

    Reads existing candidates from the run, applies diversity-aware greedy
    selection, creates short rows for selected candidates, and enqueues
    individual short pipelines.
    """
    batch_id = job.input.get("batch_id", "")
    if not batch_id:
        queue.fail(job.id, "batch.select: batch_id missing")
        return

    batch_repo = BatchRepository(deps.db)
    batch = batch_repo.get(batch_id)
    if batch is None:
        queue.fail(job.id, f"batch.select: unknown batch {batch_id}")
        return

    # Advance batch status
    batch_repo.set_status(batch_id, "selecting")

    _cancelled(queue, job.id)

    # Load candidates from the run
    cand_repo = CandidateRepository(deps.db)
    run_repo = CandidateRunRepository(deps.db)

    run = run_repo.get(batch["run_id"])
    if run is None:
        batch_repo.set_status(batch_id, "failed", f"run {batch['run_id']} not found")
        queue.fail(job.id, f"batch.select: run {batch['run_id']} not found")
        return

    # Load all candidates from the run (including scored/selected ones)
    cands = cand_repo.list_for_run(batch["run_id"])

    if not cands:
        batch_repo.set_status(batch_id, "failed", "no candidates in run")
        queue.fail(job.id, "batch.select: no candidates in run")
        return

    # Creation-time deduplication against previously created/uploaded scenes
    existing_scenes = get_existing_scene_ranges(
        deps.db,
        source_id=batch["source_id"],
    )
    if existing_scenes:
        suppress_previously_created_candidates(cands, existing_scenes, threshold=0.40)
        usable_cands = [c for c in cands if c.status != "duplicate"]
        if usable_cands:
            cands = usable_cands

    # Build selection config from batch
    # _row_to_batch already decodes the *_json columns.
    sel_cfg_dict = batch.get("selection_config_json") or {}
    cfg = BatchSelectionConfig(
        iou_threshold=sel_cfg_dict.get("iou_threshold", 0.6),
        containment_threshold=sel_cfg_dict.get("containment_threshold", 0.85),
        scene_reuse_penalty=sel_cfg_dict.get("scene_reuse_penalty", 0.15),
        max_per_scene=sel_cfg_dict.get("max_per_scene", 3),
        prefer_content_diversity=sel_cfg_dict.get("prefer_content_diversity", True),
        prefer_duration_diversity=sel_cfg_dict.get("prefer_duration_diversity", False),
    )

    requested = batch["requested_count"]

    # Run diversity-aware selection
    result = select_diverse_candidates(cands, requested, cfg)

    # Build provenance
    provenance: dict[str, Any] = batch.get("provenance_json") or {}
    provenance.update({
        "selection_algorithm": "diversity_greedy_v1",
        "selection_config": cfg.fingerprint(),
        "candidates_evaluated": len(cands),
        "candidates_rejected": len(result.rejected),
        "selection_reasons": {
            sel.candidate_id: sel.selection_reason
            for sel in result.rejected
        },
        "selected_at": datetime.now(UTC).isoformat(),
        "shortage": result.shortage,
        "shortage_reason": result.shortage_reason,
    })
    batch_repo.set_provenance(batch_id, provenance)

    if not result.selected:
        batch_repo.set_status(batch_id, "failed",
            result.shortage_reason or "no candidates selected")
        queue.fail(job.id, result.shortage_reason or "no candidates selected")
        return

    # Persist selection results
    item_repo = BatchItemRepository(deps.db)

    # Convert to BatchItemSelection
    selections: list[BatchItemSelection] = []
    for cand in result.selected:
        sel = BatchItemSelection(
            candidate_id=cand.candidate_id,
            base_score=cand.final_score or 0.0,
            selection_reason=(
                result.selection_details.get(cand.candidate_id, {})
                .get("reason", "diversity-aware selection")
            ),
            start_s=cand.start_s,
            end_s=cand.end_s,
            duration_s=cand.duration_s,
            scene_ids=cand.scene_ids,
            diversity_bonus=(
                result.selection_details.get(cand.candidate_id, {})
                .get("diversity_bonus", 0.0)
            ),
            overlap_penalty=(
                result.selection_details.get(cand.candidate_id, {})
                .get("overlap_penalty", 0.0)
            ),
            scene_penalty=(
                result.selection_details.get(cand.candidate_id, {})
                .get("scene_penalty", 0.0)
            ),
            selection_score=(
                result.selection_details.get(cand.candidate_id, {})
                .get("selection_score", cand.final_score or 0.0)
            ),
        )
        selections.append(sel)

    item_repo.create_many(batch_id, selections)

    # Create short rows and enqueue short pipelines
    short_repo = ShortRepository(deps.db)
    enqueued = 0
    short_ids_map: dict[str, str] = {}

    for sel in selections:
        # Create a short row for this batch item
        short = short_repo.create(
            project_id=batch["project_id"],
            source_id=batch["source_id"],
            candidate_id=sel.candidate_id,
            run_id=batch["run_id"],
            requirements=batch["requirements_json"],
        )
        short_ids_map[sel.candidate_id] = short["id"]
        # Bind short to batch item
        item_repo.bind_short(batch_id, sel.candidate_id, short["id"])

        # Enqueue the short pipeline
        try:
            enqueue_short(queue, short)
            enqueued += 1
        except ValueError:
            log.debug("short already queued for batch item", extra={
                "batch": batch_id, "candidate": sel.candidate_id})

    # Advance batch status
    batch_repo.set_status(batch_id, "generating")

    _cancelled(queue, job.id)

    queue.complete(job.id, {
        "batch_id": batch_id,
        "requested": requested,
        "selected": len(result.selected),
        "enqueued": enqueued,
        "shortage": result.shortage,
        "shortage_reason": result.shortage_reason,
        "short_ids": short_ids_map,
    })


def handle_batch_short(
    job: Job,
    queue: JobQueue,
    deps: BatchDeps,
) -> None:
    """Track short status changes from the batch pipeline.

    This job is enqueued when a short row is created by the batch.
    It syncs the batch_item status to match the short status.
    """
    short_id = job.input.get("short_id", "")
    batch_id = job.input.get("batch_id", "")
    if not short_id or not batch_id:
        queue.fail(job.id, "batch.short: short_id or batch_id missing")
        return

    _cancelled(queue, job.id)

    short_repo = ShortRepository(deps.db)
    item_repo = BatchItemRepository(deps.db)

    short = short_repo.get(short_id)
    if short is None:
        queue.fail(job.id, f"batch.short: short {short_id} not found")
        return

    # Sync status
    short_status = short["status"]

    # Map short status to batch item status
    status_map: dict[str, str] = {
        "pending": "pending",
        # The item badge stays ``pending`` while the AI Director plans the edit:
        # batch item statuses are a coarse progress view and their CHECK
        # constraint is deliberately untouched by this phase.
        "directing": "pending",
        "narrating": "narrating",
        "timing": "timing",
        "tts": "tts",
        "composing": "composing",
        "rendering": "rendering",
        "validating": "validating",
        "completed": "completed",
        "failed": "failed",
        "cancelled": "cancelled",
    }

    new_status = status_map.get(short_status, "pending")

    # Find the batch item
    cand_id = short["candidate_id"]
    item = item_repo.get_by_candidate(batch_id, cand_id)
    if item is None:
        queue.fail(job.id, f"batch.short: batch item not found for short {short_id}")
        return

    if item["status"] != new_status:
        item_repo.set_status(item["id"], new_status, error=short.get("error"))

    # Update batch progress
    _update_batch_status(deps.db, batch_id)

    queue.complete(job.id, {
        "batch_id": batch_id,
        "short_id": short_id,
        "short_status": short_status,
        "item_status": new_status,
    })


def _update_batch_status(db: Any, batch_id: str) -> None:
    """Recompute batch status from item states."""
    batch_repo = BatchRepository(db)
    item_repo = BatchItemRepository(db)
    batch = batch_repo.get(batch_id)
    if batch is None:
        return

    items = item_repo.list_for_batch(batch_id)
    progress = BatchProgress(requested=len(items))
    for item in items:
        status = item.get("status", "pending")
        if status == "completed":
            progress.completed += 1
        elif status == "failed":
            progress.failed += 1
        elif status == "cancelled":
            progress.cancelled += 1
        elif status in ("narrating", "timing"):
            progress.narrating += 1
        elif status == "tts":
            progress.tts += 1
        elif status in ("composing", "rendering", "validating"):
            progress.rendering += 1
        elif status == "pending":
            progress.pending += 1
        elif status == "selecting":
            progress.selected += 1

    # Determine new batch status
    current = batch["status"]
    new_status = current

    # Only update if all items are in terminal states
    all_terminal = (
        progress.completed + progress.failed + progress.cancelled
        == progress.total
    )

    if all_terminal:
        if progress.failed == 0 and progress.cancelled == 0:
            new_status = "completed"
        elif progress.completed > 0 and (progress.failed > 0 or progress.cancelled > 0):
            new_status = "partial"
        elif progress.failed > 0 and progress.completed == 0:
            new_status = "failed"
        elif progress.cancelled > 0 and progress.completed == 0:
            new_status = "cancelled"

        if new_status != current:
            allowed = BATCH_STATUS_TRANSITIONS.get(current, set())
            if new_status in allowed or current == "reviewing":
                import contextlib
                with contextlib.suppress(ValueError):
                    batch_repo.set_status(batch_id, new_status)


# ---------------------------------------------------------------------------
# BatchRunner
# ---------------------------------------------------------------------------


@dataclass
class BatchDeps:
    db: Any  # Database
    settings: Settings


_HANDLERS = {
    "batch.select": handle_batch_select,
    "batch.short": handle_batch_short,
}


class BatchRunner(PipelineRunner):
    """Handles batch.* job types on the existing queue."""

    def __init__(self, deps: BatchDeps) -> None:
        self._deps = deps

    async def run(self, job: Job, queue: JobQueue) -> None:
        handler = _HANDLERS.get(job.type)
        if handler is None:
            queue.fail(job.id, f"no handler for job type: {job.type}")
            return
        try:
            _cancelled(queue, job.id)
            await asyncio.to_thread(handler, job, queue, self._deps)
        except JobCancelledError:
            queue.finalize_cancelled(job.id)
        except Exception as exc:  # noqa: BLE001
            log.exception("batch handler failed", extra={
                "context": {"job_id": job.id, "type": job.type}})
            queue.fail(job.id, f"{type(exc).__name__}: {exc}")


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def enqueue_batch_select(
    queue: JobQueue,
    batch_id: str,
    project_id: str,
    source_id: str,
) -> Job:
    """Enqueue the batch selection job."""
    return queue.enqueue(
        job_type="batch.select",
        input_data={"batch_id": batch_id},
        project_id=project_id,
        idempotency_key=f"batch:{batch_id}:select",
        max_attempts=PIPELINE_MAX_ATTEMPTS,
        source_id=source_id,
    )


def enqueue_batch_short_sync(
    queue: JobQueue,
    batch_id: str,
    short_id: str,
    project_id: str,
    source_id: str,
) -> Job:
    """Enqueue a sync job to track short status in the batch."""
    return queue.enqueue(
        job_type="batch.short",
        input_data={"batch_id": batch_id, "short_id": short_id},
        project_id=project_id,
        idempotency_key=f"batch:{batch_id}:short:{short_id}",
        max_attempts=1,
        source_id=source_id,
    )
