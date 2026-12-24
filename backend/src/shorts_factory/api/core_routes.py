"""Create and review multi-source Core compilations before rendering."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from ..config import Settings
from ..core.batch import CoreBatchRepository, sync_batch
from ..core.service import CoreRepository
from ..core.style import CoreStyle
from ..db.database import Database
from ..db.repos import (
    CandidateRepository,
    CandidateRunRepository,
    ShortRepository,
    SourceVideoRepository,
)
from ..jobs.queue import JobQueue
from .auth_deps import (
    CurrentUser,
    require_batch_access,
    require_compilation_access,
    require_project_access,
)

router = APIRouter(prefix="/core", tags=["core"])
_db: Database | None = None
_queue: JobQueue | None = None
_settings: Settings | None = None


def init_core(db: Database, queue: JobQueue, settings: Settings | None = None) -> None:
    global _db, _queue, _settings
    _db, _queue, _settings = db, queue, settings


class CoreCreate(BaseModel):
    project_id: str
    run_ids: list[str] = Field(min_length=1, max_length=20)


class MomentEdit(BaseModel):
    candidate_id: str
    start_s: float = Field(ge=0)
    end_s: float = Field(gt=0)


class CoreEdit(BaseModel):
    label: str = Field(min_length=1, max_length=100)
    moments: list[MomentEdit] = Field(min_length=1, max_length=20)
    style: CoreStyle = Field(default_factory=CoreStyle)


class CoreBatchCreate(BaseModel):
    project_id: str
    source_ids: list[str] = Field(min_length=1, max_length=500)
    label: str = Field(default="CORE :", min_length=1, max_length=100)
    language: str = Field(default="hi", min_length=2, max_length=10)
    moments_per_short: int = Field(default=5, ge=1, le=20)
    style: CoreStyle = Field(default_factory=CoreStyle)
    timeline_cuts: dict[str, list[dict[str, Any]]] = Field(default_factory=dict)


def _check_logo(style: CoreStyle) -> None:
    if style.logo_enabled and (
        _settings is None or not (Path(_settings.branding_dir) / "logo.png").is_file()
    ):
        raise HTTPException(422, "upload a channel logo in Branding before enabling it")


def _get(compilation_id: str) -> dict[str, Any]:
    assert _db is not None
    result = CoreRepository(_db).get(compilation_id)
    if result is None:
        raise HTTPException(404, "compilation not found")
    return result


@router.get("/project/{project_id}")
def list_core(
    project_id: str, user: CurrentUser
) -> list[dict[str, Any]]:
    assert _db is not None
    require_project_access(_db, project_id, user)
    return CoreRepository(_db).list_for_project(project_id)


@router.get("/batches/project/{project_id}")
def list_core_batches(
    project_id: str, user: CurrentUser
) -> list[dict[str, Any]]:
    assert _db is not None
    require_project_access(_db, project_id, user)
    return CoreBatchRepository(_db).list_for_project(project_id)


@router.post("/batches", status_code=201)
def create_core_batch(
    body: CoreBatchCreate, user: CurrentUser
) -> dict[str, Any]:
    assert _db is not None and _queue is not None
    require_project_access(_db, body.project_id, user)
    if not body.label.strip() or "\n" in body.label or "\r" in body.label:
        raise HTTPException(422, "label must be one nonempty line")
    _check_logo(body.style)
    try:
        batch = CoreBatchRepository(_db).create(
            body.project_id,
            body.source_ids,
            body.label,
            body.language,
            body.moments_per_short,
            body.style,
            body.timeline_cuts,
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return sync_batch(_db, _queue, batch["id"]) or batch


@router.get("/batches/{batch_id}")
def get_core_batch(
    batch_id: str, user: CurrentUser
) -> dict[str, Any]:
    assert _db is not None
    require_batch_access(_db, batch_id, user)
    batch = CoreBatchRepository(_db).get(batch_id)
    if batch is None:
        raise HTTPException(404, "batch not found")
    return batch


@router.post("/", status_code=201)
def create_core(
    body: CoreCreate, user: CurrentUser
) -> dict[str, Any]:
    assert _db is not None
    require_project_access(_db, body.project_id, user)
    try:
        with _db.transaction():
            result = CoreRepository(_db).create(body.project_id, body.run_ids)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return result


@router.get("/{compilation_id}")
def get_core(
    compilation_id: str, user: CurrentUser
) -> dict[str, Any]:
    assert _db is not None
    require_compilation_access(_db, compilation_id, user)
    return _get(compilation_id)


@router.get("/{compilation_id}/suggestions")
def suggestions(
    compilation_id: str, user: CurrentUser
) -> list[dict[str, Any]]:
    assert _db is not None
    require_compilation_access(_db, compilation_id, user)
    return CoreRepository(_db).suggestions(_get(compilation_id))


@router.put("/{compilation_id}")
def edit_core(
    compilation_id: str, body: CoreEdit, user: CurrentUser
) -> dict[str, Any]:
    assert _db is not None
    require_compilation_access(_db, compilation_id, user)
    with _db.transaction():
        compilation = _get(compilation_id)
        if compilation["status"] not in ("draft", "completed"):
            raise HTTPException(409, "compilation is already rendering")
        if not body.label.strip() or "\n" in body.label or "\r" in body.label:
            raise HTTPException(422, "label must be one nonempty line")
        _check_logo(body.style)
        candidates = CandidateRepository(_db)
        sources = SourceVideoRepository(_db)
        seen: set[str] = set()
        allowed = {s["candidate_id"] for s in CoreRepository(_db).suggestions(compilation)}
        total_duration = len(body.moments) * 0.6
        for moment in body.moments:
            cand = candidates.get(moment.candidate_id)
            if cand is None or cand.run_id not in compilation["run_ids"]:
                raise HTTPException(422, "moment is not from this compilation")
            if cand.candidate_id in seen:
                raise HTTPException(422, "moments must be distinct")
            seen.add(cand.candidate_id)
            src = sources.get(cand.source_id)
            if (not src or not src.duration_s or not math.isfinite(moment.end_s)
                    or not math.isfinite(moment.start_s) or moment.end_s <= moment.start_s
                    or moment.end_s > src.duration_s + 0.01):
                raise HTTPException(422, "moment boundaries must fit within the source")
            if moment.end_s - moment.start_s > 10:
                raise HTTPException(422, "each moment must be 10 seconds or less")
            if (moment.start_s < max(0, cand.start_s - 5)
                    or moment.end_s > cand.end_s + 5
                    or moment.start_s >= cand.end_s or moment.end_s <= cand.start_s):
                raise HTTPException(422, "trim must stay near the AI-suggested moment")
            if cand.candidate_id not in allowed:
                raise HTTPException(422, "moment has not been evaluated as a funny suggestion")
            total_duration += moment.end_s - moment.start_s
        if total_duration > 180:
            raise HTTPException(422, "compilation exceeds the 180-second Short limit")
        CoreRepository(_db).save(
            compilation_id, [m.model_dump() for m in body.moments], body.label, body.style
        )
    return _get(compilation_id)


@router.put("/{compilation_id}/style")
def update_core_style(
    compilation_id: str, style: CoreStyle, user: CurrentUser
) -> dict[str, Any]:
    assert _db is not None
    require_compilation_access(_db, compilation_id, user)
    with _db.transaction():
        compilation = _get(compilation_id)
        if compilation["status"] not in ("draft", "completed"):
            raise HTTPException(409, "wait for the render before changing its style")
        _check_logo(style)
        CoreRepository(_db).save_style(compilation_id, style)
    return _get(compilation_id)


@router.post("/{compilation_id}/render")
def start_render(
    compilation_id: str, user: CurrentUser
) -> dict[str, Any]:
    assert _db is not None and _queue is not None
    require_compilation_access(_db, compilation_id, user)
    with _db.transaction():
        compilation = _get(compilation_id)
        if compilation["status"] != "draft" or not compilation["moments"]:
            raise HTTPException(409, "save approved moments before rendering")
        first = CandidateRepository(_db).get(compilation["moments"][0]["candidate_id"])
        assert first is not None
        run = CandidateRunRepository(_db).get(first.run_id)
        assert run is not None
        short = ShortRepository(_db).create(
            project_id=compilation["project_id"], source_id=first.source_id,
            candidate_id=first.candidate_id, run_id=first.run_id,
            requirements={"content_type": "funny", "narration_preference": "original_audio",
                          "core_compilation_id": compilation_id,
                          "language": run["requirements"].get("language", "en")},
        )
        # Core has its own assembly pipeline; the ordinary per-candidate pipeline is bypassed.
        with _db.connect() as conn:
            conn.execute("UPDATE shorts SET status='rendering' WHERE id=?", (short["id"],))
        CoreRepository(_db).set_state(compilation_id, "rendering", short_id=short["id"])
        style = CoreStyle.model_validate(compilation["style"])
        needs_ai_step = (
            ((style.bgm_track or "").strip().lower() == "auto" and style.bgm_volume > 0.0)
            or style.ai_label
        )
        job_type = "core.bgm" if needs_ai_step else "core.render"
        job_key = f"core:{compilation_id}:{'bgm' if needs_ai_step else 'render'}"
        _queue.enqueue(
            job_type, {"compilation_id": compilation_id, "short_id": short["id"]},
            project_id=compilation["project_id"], source_id=first.source_id,
            idempotency_key=job_key, max_attempts=2,
        )
    return _get(compilation_id)


@router.post("/{compilation_id}/retry")
def retry_render(
    compilation_id: str, user: CurrentUser
) -> dict[str, Any]:
    assert _db is not None and _queue is not None
    require_compilation_access(_db, compilation_id, user)
    with _db.transaction():
        compilation = _get(compilation_id)
        if compilation["status"] not in ("failed", "cancelled") or not compilation["short_id"]:
            raise HTTPException(409, "only a failed or cancelled render can be retried")
        short = ShortRepository(_db).get(compilation["short_id"])
        if not short or short["status"] not in ("failed", "cancelled"):
            raise HTTPException(409, "Short cannot be retried")
        ShortRepository(_db).set_status(short["id"], "pending")
        with _db.connect() as conn:
            conn.execute("UPDATE shorts SET status='rendering' WHERE id=?", (short["id"],))
        steps = CoreRepository(_db).steps(short["id"])
        retry_bgm = steps.get("core.bgm", {}).get("status") in ("failed", "cancelled")
        job_type = "core.bgm" if retry_bgm else "core.render"
        job_key = f"core:{compilation_id}:{'bgm' if retry_bgm else 'render'}"
        _queue.enqueue(
            job_type, {"compilation_id": compilation_id, "short_id": short["id"]},
            project_id=compilation["project_id"], source_id=short["source_id"],
            idempotency_key=job_key, max_attempts=2,
        )
        CoreRepository(_db).set_state(compilation_id, "rendering")
    return _get(compilation_id)


@router.post("/{compilation_id}/rerender")
def rerender_core(
    compilation_id: str, user: CurrentUser
) -> dict[str, Any]:
    """Create a new Short version, keeping the original render available."""
    assert _db is not None and _queue is not None
    require_compilation_access(_db, compilation_id, user)
    with _db.transaction():
        compilation = _get(compilation_id)
        if compilation["status"] != "completed" or not compilation["short_id"]:
            raise HTTPException(409, "only a completed compilation can be re-rendered")
        shorts = ShortRepository(_db)
        old = shorts.get(compilation["short_id"])
        if not old or old["status"] != "completed":
            raise HTTPException(409, "original Short is not complete")
        short = shorts.create_version(old)
        with _db.connect() as conn:
            conn.execute("UPDATE shorts SET status='rendering' WHERE id=?", (short["id"],))
        steps = CoreRepository(_db).steps(short["id"])
        retry_bgm = steps.get("core.bgm", {}).get("status") in ("failed", "cancelled")
        job_type = "core.bgm" if retry_bgm else "core.render"
        job_key = f"core:{compilation_id}:{'bgm' if retry_bgm else 'render'}"
        _queue.enqueue(
            job_type, {"compilation_id": compilation_id, "short_id": short["id"]},
            project_id=compilation["project_id"], source_id=short["source_id"],
            idempotency_key=job_key, max_attempts=2,
        )
        CoreRepository(_db).set_state(compilation_id, "rendering", short_id=short["id"])
    return _get(compilation_id)
