"""Phase 11: batch API routes."""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, HTTPException, status
from pydantic import ValidationError

from ..batch import (
    BatchItemRepository,
    BatchRepository,
    BatchRequirements,
    compute_batch_progress,
    enqueue_batch_select,
)
from ..candidates.requirements import ShortRequirements
from ..config import Settings
from ..db.database import Database
from ..db.repos import (
    CandidateRunRepository,
    ShortRepository,
    SourceVideoRepository,
)
from ..jobs.queue import JobQueue
from ..media.hashing import stable_fingerprint
from .schemas import (
    BatchCreate,
    BatchItemSchema,
    BatchListResponse,
    BatchProgressSchema,
    BatchResponse,
    BatchSelectionConfigSchema,
    BatchStartResponse,
)

_batch = APIRouter(prefix="/batches", tags=["batches"])

_db: Database | None = None
_queue: JobQueue | None = None
_settings: Settings | None = None


def init_batch_service(
    db: Database,
    queue: JobQueue,
    settings: Settings | None = None,
) -> None:
    global _db, _queue, _settings
    _db = db
    _queue = queue
    _settings = settings


def _get_repos() -> tuple[BatchRepository, BatchItemRepository]:
    assert _db is not None
    return BatchRepository(_db), BatchItemRepository(_db)


def _batch_response(batch: dict[str, Any]) -> BatchResponse:
    items = []
    try:
        _, item_repo = _get_repos()
        item_rows = item_repo.list_for_batch(batch["id"])
        items = item_rows
    except Exception:
        pass

    progress = compute_batch_progress(items)
    prog = BatchProgressSchema(
        requested=progress.requested,
        selected=progress.selected,
        narrating=progress.narrating,
        tts=progress.tts,
        rendering=progress.rendering,
        completed=progress.completed,
        failed=progress.failed,
        cancelled=progress.cancelled,
        pending=progress.pending,
    )
    return BatchResponse(
        id=batch["id"],
        project_id=batch["project_id"],
        source_id=batch["source_id"],
        run_id=batch["run_id"],
        requested_count=batch["requested_count"],
        requirements=batch["requirements_json"],
        requirements_fingerprint=batch["requirements_fingerprint"],
        selection_config=batch.get("selection_config_json") or {},
        status=batch["status"],
        error=batch["error"],
        progress=prog,
        provenance=batch.get("provenance_json", {}),
        created_at=batch["created_at"],
        updated_at=batch["updated_at"],
        completed_at=batch.get("completed_at"),
    )


def _item_response(item: dict[str, Any]) -> BatchItemSchema:
    return BatchItemSchema(
        id=item["id"],
        candidate_id=item["candidate_id"],
        short_id=item["short_id"],
        status=item["status"],
        error=item.get("error"),
        base_score=item.get("base_score"),
        diversity_bonus=item.get("diversity_bonus", 0.0),
        overlap_penalty=item.get("overlap_penalty", 0.0),
        scene_penalty=item.get("scene_penalty", 0.0),
        selection_score=item.get("selection_score", 0.0),
        selection_reason=item.get("selection_reason", ""),
        rejection_reason=item.get("rejection_reason", ""),
        start_s=item.get("start_s", 0.0),
        end_s=item.get("end_s", 0.0),
        duration_s=item.get("duration_s", 0.0),
        scene_ids=item.get("scene_ids", []),
    )


@_batch.post("/", response_model=BatchStartResponse, status_code=status.HTTP_201_CREATED)
def create_batch(body: BatchCreate) -> BatchStartResponse:
    """Create a batch and enqueue the selection job.

    The batch draws candidates from an existing candidate run and creates
    shorts for the selected candidates. Source analysis must be complete.
    """
    assert _db is not None and _queue is not None
    batch_repo, _ = _get_repos()

    # Validate source exists
    src_repo = SourceVideoRepository(_db)
    src = src_repo.get(body.source_id)
    if src is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                          detail="source not found")

    # Validate run exists
    run_repo = CandidateRunRepository(_db)
    run = run_repo.get(body.run_id)
    if run is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                          detail="candidate run not found")

    if run["source_id"] != body.source_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="run does not belong to the specified source")

    if run["status"] != "completed":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"candidate run is {run['status']!r}; must be completed")

    # Build requirements
    req_dict = body.requirements.model_dump()
    req_dict["count"] = body.count  # batch-level count

    # Shared Generate Short configuration form (style, narration, audio,
    # options) — identical merge/validation as single-Short generation, and
    # it persists on the batch requirements that every batch short inherits.
    from .routes import _merge_generation, _with_subtitle_provenance

    req_dict = _with_subtitle_provenance(
        _merge_generation(req_dict, body.config), src)

    try:
        req = BatchRequirements.model_validate(req_dict)
    except ValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=json.loads(exc.json())) from exc

    # Build selection config
    sel_cfg = body.selection_config
    if sel_cfg is None:
        sel_cfg = BatchSelectionConfigSchema()
    sel_cfg_dict = sel_cfg.model_dump()

    # Build ShortRequirements for fingerprint (reuse existing fingerprinter)
    short_req = ShortRequirements(
        count=body.count,
        min_duration_s=req.min_duration_s,
        max_duration_s=req.max_duration_s,
        content_type=req.content_type,
        language=req.language,
        custom_instruction=req.custom_instruction,
        narration_preference=req.narration_preference,
        tone=req.tone,
        exclude=req.exclude,
        scoring_weights=req.scoring_weights,
    )
    req_fingerprint = short_req.config_fingerprint()

    # Idempotency: check for existing batch with same inputs. The
    # generation config is part of identity — same content requirements with
    # a different style/voice/audio must NOT be folded onto the old batch.
    fingerprint = stable_fingerprint({
        "source_id": body.source_id,
        "run_id": body.run_id,
        "requirements_fingerprint": req_fingerprint,
        "requested_count": body.count,
        "generation_config": (
            body.config.model_dump(mode="json", exclude_none=True)
            if body.config else None),
    })
    existing = batch_repo.get_by_fingerprint(fingerprint)
    if existing and existing["status"] not in {"failed", "cancelled"}:
        # Return existing batch
        return BatchStartResponse(
            batch=_batch_response(existing),
            job_id="",  # already running
        )

    # Create batch
    batch = batch_repo.create(
        project_id=src.project_id,
        source_id=body.source_id,
        run_id=body.run_id,
        requested_count=body.count,
        requirements=req_dict,
        requirements_fingerprint=req_fingerprint,
        selection_config=sel_cfg_dict,
        fingerprint=fingerprint,
    )

    # Override provenance with fingerprint
    provenance = {
        "selection_algorithm": "diversity_greedy_v1",
        "selection_config": sel_cfg_dict,
        "fingerprint": fingerprint,
    }
    batch_repo.set_provenance(batch["id"], provenance)

    # Also store fingerprint on the row (for idempotency)
    with _db.connect() as conn:
        conn.execute(
            "UPDATE short_batch SET provenance_json = ?"
            " WHERE id = ?",
            (json.dumps(provenance), batch["id"]),
        )

    # Enqueue selection job
    job = enqueue_batch_select(_queue, batch["id"], src.project_id, body.source_id)

    return BatchStartResponse(
        batch=_batch_response(batch),
        job_id=job.id,
    )


@_batch.get("/project/{project_id}", response_model=BatchListResponse)
def list_project_batches(project_id: str) -> BatchListResponse:
    """List all batches for a project, newest first."""
    assert _db is not None
    batch_repo, _ = _get_repos()
    batches = batch_repo.list_for_project(project_id)
    return BatchListResponse(
        batches=[_batch_response(b) for b in batches]
    )


@_batch.get("/{batch_id}", response_model=BatchResponse)
def get_batch(batch_id: str) -> BatchResponse:
    """Get a single batch with progress."""
    batch_repo, _ = _get_repos()
    batch = batch_repo.get(batch_id)
    if batch is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                          detail="batch not found")
    return _batch_response(batch)


@_batch.get("/{batch_id}/items", response_model=list[BatchItemSchema])
def get_batch_items(batch_id: str) -> list[BatchItemSchema]:
    """Get all items (selected + rejected) in a batch."""
    _, item_repo = _get_repos()
    items = item_repo.list_for_batch(batch_id)
    return [_item_response(i) for i in items]


@_batch.get("/{batch_id}/shorts")
def get_batch_shorts(batch_id: str) -> list[dict[str, Any]]:
    """Get short records for selected items in a batch."""
    assert _db is not None
    batch_repo, item_repo = _get_repos()
    batch = batch_repo.get(batch_id)
    if batch is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                          detail="batch not found")

    items = item_repo.list_for_batch(batch_id)
    short_repo = ShortRepository(_db)
    result: list[dict[str, Any]] = []
    for item in items:
        if item.get("short_id"):
            short = short_repo.get(item["short_id"])
            if short:
                result.append({
                    "batch_item_id": item["id"],
                    "candidate_id": item["candidate_id"],
                    "short": {
                        "id": short["id"],
                        "status": short["status"],
                        "output_path": short.get("output_path"),
                        "created_at": short["created_at"],
                    },
                })
    return result


@_batch.post("/{batch_id}/cancel")
def cancel_batch(batch_id: str) -> dict[str, Any]:
    """Cancel a batch. Stops new short creation; running shorts continue."""
    assert _db is not None and _queue is not None
    batch_repo, item_repo = _get_repos()
    batch = batch_repo.get(batch_id)
    if batch is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                          detail="batch not found")

    current = batch["status"]
    if current in {"completed", "failed", "cancelled", "partial"}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"batch is {current!r}; cannot cancel")

    # Mark all pending items as cancelled
    items = item_repo.list_for_batch(
        batch_id, statuses=("pending", "selecting", "narrating", "timing",
                            "tts", "composing", "rendering", "validating"))
    for item in items:
        if item.get("short_id"):
            # Cancel the short pipeline
            _queue.cancel(
                f"short:{item['short_id']}:narrate")
        item_repo.set_status(item["id"], "cancelled")

    # Mark batch cancelled
    batch_repo.set_status(batch_id, "cancelled")
    return {"batch_id": batch_id, "cancelled": True, "items_cancelled": len(items)}


@_batch.post("/{batch_id}/retry-failed")
def retry_failed(batch_id: str) -> dict[str, Any]:
    """Retry failed shorts in a batch. Does NOT re-run successful shorts."""
    assert _db is not None and _queue is not None
    batch_repo, item_repo = _get_repos()
    batch = batch_repo.get(batch_id)
    if batch is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                          detail="batch not found")

    # Find failed items with short_id
    assert _db is not None
    failed_items = item_repo.list_for_batch(
        batch_id, statuses=("failed",))
    short_repo = ShortRepository(_db)
    retried = 0

    for item in failed_items:
        short_id: str | None = item.get("short_id")
        if not short_id:
            # No short created yet — create one and enqueue
            short = short_repo.create(
                project_id=batch["project_id"],
                source_id=batch["source_id"],
                candidate_id=item["candidate_id"],
                run_id=batch["run_id"],
                requirements=batch["requirements_json"],
            )
            item_repo.bind_short(batch_id, item["candidate_id"], short["id"])
            from ..pipeline.shorts import enqueue_short
            enqueue_short(_queue, short)
            retried += 1
        else:
            # Reset failed short and re-enqueue
            assert short_id is not None
            short = short_repo.get(short_id)  # type: ignore[assignment]
            if short is None:
                continue
            if short["status"] == "failed":
                # Reset to pending and re-enqueue
                short_repo.set_status(short["id"], "pending")
                from ..pipeline.shorts import enqueue_short
                enqueue_short(_queue, short)
                retried += 1

        item_repo.set_status(item["id"], "pending")

    # Recompute batch status
    batch_repo.set_status(batch_id, "generating")
    return {"batch_id": batch_id, "retried": retried}


@_batch.post("/{batch_id}/items/{item_id}/retry")
def retry_batch_item(batch_id: str, item_id: str) -> dict[str, Any]:
    """Retry ONE failed batch item. Reuses the batch-level retry mechanism
    (reset short to ``pending`` → re-enqueue the short chain) for exactly one
    item; successful shorts, their artifacts, and attempt history are
    untouched. Only ``failed`` items are retryable — running, pending,
    completed and cancelled items are rejected (cancelled items belong to a
    cancelled batch and must not silently resume)."""
    assert _db is not None and _queue is not None
    batch_repo, item_repo = _get_repos()
    batch = batch_repo.get(batch_id)
    if batch is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                          detail="batch not found")

    item = item_repo.get(item_id)
    if item is None or item["batch_id"] != batch_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                          detail="batch item not found")

    if item["status"] != "failed":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"batch item is {item['status']!r}; only failed items "
                   "can be retried")

    short_repo = ShortRepository(_db)
    from ..pipeline.shorts import enqueue_short

    short_id: str | None = item.get("short_id")
    job_id: str | None = None
    if not short_id:
        # Failed before a short row was created — create + enqueue fresh.
        short = short_repo.create(
            project_id=batch["project_id"],
            source_id=batch["source_id"],
            candidate_id=item["candidate_id"],
            run_id=batch["run_id"],
            requirements=batch["requirements_json"],
        )
        item_repo.bind_short(batch_id, item["candidate_id"], short["id"])
        job = enqueue_short(_queue, short)
        job_id = job.id
        short_id = short["id"]
    else:
        existing_short = short_repo.get(short_id)
        if existing_short is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="bound short record is missing")
        if existing_short["status"] != "failed":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"short is {existing_short['status']!r}; only failed "
                       "shorts can be retried")
        # Explicit retry re-enters the pipeline (SHORT_TRANSITIONS:
        # failed → pending). Stage artifacts are reused by fingerprint, so
        # nothing already produced is duplicated.
        short = short_repo.set_status(existing_short["id"], "pending")
        try:
            job = enqueue_short(_queue, short)
        except ValueError as exc:
            # Active stage job holds the idempotency key — not retryable.
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="short already has an active pipeline job") from exc
        job_id = job.id

    item_repo.set_status(item_id, "pending")
    # Re-open the batch so progress reflects the new attempt. Terminal →
    # generating is an allowed retry re-entry edge.
    if batch["status"] in {"failed", "partial", "cancelled"}:
        batch_repo.set_status(batch_id, "generating")

    return {"batch_id": batch_id, "item_id": item_id,
            "short_id": short_id, "job_id": job_id, "retried": True}


@_batch.get("/{batch_id}/provenance")
def get_batch_provenance(batch_id: str) -> dict[str, Any]:
    """Get selection provenance for a batch."""
    batch_repo, _ = _get_repos()
    batch = batch_repo.get(batch_id)
    if batch is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                          detail="batch not found")
    return dict(batch.get("provenance_json", {}))


router = _batch
