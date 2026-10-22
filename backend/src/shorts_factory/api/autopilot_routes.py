"""Autopilot API routes: Global Review & Publishing Release Pipeline (Phase 3 & Refactor).

Provides:
- GET /autopilot/overview: Aggregated metrics across review, schedule, and uploaded queues.
- GET /autopilot/review-queue: Unreviewed completed shorts across all projects.
- POST /autopilot/review-queue/{short_id}/approve: approve and allocate a publishing slot.
- POST /autopilot/review-queue/{short_id}/reject: Reject a short.
- GET /autopilot/schedule-queue: Upcoming scheduled release queue (3/day).
- POST /autopilot/schedule-queue/{short_id}/publish-now: Immediately upload a scheduled short.
- GET /autopilot/uploaded: Shorts successfully uploaded to YouTube across all projects.
- DELETE /autopilot/shorts/{short_id}: Delete local short file and database record.
- GET /autopilot/config & PUT /autopilot/config: configure daily target, slots and timezone.
- Legacy compatibility: /calendar, /status, /reset, /catchup, /scan, /start.
"""

from __future__ import annotations

import contextlib
import datetime
import json
import shutil
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field

from ..autopilot.model import (
    AutopilotConfig,
    AutopilotScanResponse,
    AutopilotState,
    ShortTypeSelection,
)
from ..autopilot.orchestrator import AutopilotOrchestrator
from ..autopilot.scanner import scan_episodes_directory
from ..config import Settings
from ..db.database import Database
from ..db.repos import (
    ProjectRepository,
    ShortRepository,
    SourceVideoRepository,
    YouTubeConnectionRepository,
)
from ..jobs.queue import JobQueue
from ..logging_setup import get_logger
from ..storage.layout import StorageLayout
from ..youtube.auto_scheduler import (
    DailyCatchupReport,
    PublishingSlotConfig,
    ScheduledPublishSlot,
    YouTubeAutoScheduler,
    auto_approve_short_if_needed,
)
from ..youtube.metadata_builder import (
    build_youtube_upload_metadata,
    clean_series_title,
    enrich_short_metadata,
    generate_clean_entertainment_title,
    generate_pinned_comment,
    is_placeholder_title,
)
from ..youtube.schedule import ScheduleRepository, normalize_timezone, parse_utc, to_utc_iso

log = get_logger("api.autopilot_routes")

_router = APIRouter(prefix="/autopilot", tags=["autopilot"])

_db: Database | None = None
_queue: JobQueue | None = None
_settings: Settings | None = None
_storage: StorageLayout | None = None
_orchestrator: AutopilotOrchestrator | None = None
_scheduler: YouTubeAutoScheduler | None = None
_active_states: dict[str, AutopilotState] = {}


def init_autopilot_service(
    db: Database,
    queue: JobQueue,
    settings: Settings,
    storage: StorageLayout,
) -> None:
    """Initialize autopilot router services during API lifespan."""
    global _db, _queue, _settings, _storage, _orchestrator, _scheduler
    _db = db
    _queue = queue
    _settings = settings
    _storage = storage
    _orchestrator = AutopilotOrchestrator(db=db, queue=queue, settings=settings)
    _scheduler = YouTubeAutoScheduler(db=db, settings=settings)


def _get_db() -> Database:
    if _db is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Autopilot database service not initialised",
        )
    return _db


def _get_orchestrator() -> AutopilotOrchestrator:
    if _orchestrator is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Autopilot orchestrator service not initialised",
        )
    return _orchestrator


def _get_scheduler() -> YouTubeAutoScheduler:
    if _scheduler is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="YouTube auto scheduler not initialised",
        )
    return _scheduler


def _load_publishing_config() -> PublishingSlotConfig:
    if _storage is not None:
        cfg_path = _storage.media_root / "autopilot_publishing_config.json"
        if cfg_path.is_file():
            try:
                data = json.loads(cfg_path.read_text(encoding="utf-8"))
                return PublishingSlotConfig.model_validate(data)
            except Exception:
                pass
    return PublishingSlotConfig(
        daily_target=3,
        time_slots=["09:30", "14:30", "19:30"],
        timezone="Asia/Kolkata",
    )


def _save_publishing_config(cfg: PublishingSlotConfig) -> None:
    if _storage is not None:
        cfg_path = _storage.media_root / "autopilot_publishing_config.json"
        cfg_path.write_text(cfg.model_dump_json(indent=2), encoding="utf-8")


def find_next_available_publishing_slot(
    db: Database,
    config: PublishingSlotConfig,
    short_id: str,
    title: str,
    short_type: str = "highlight",
    language: str = "en",
) -> ScheduledPublishSlot:
    """Find the earliest future publishing slot in the daily target cadence."""
    tz_name = normalize_timezone(config.timezone)
    tz = ZoneInfo(tz_name)
    now_utc_dt = datetime.datetime.now(datetime.UTC)
    now_local = now_utc_dt.astimezone(tz)

    with db.connect() as conn:
        active_rows = conn.execute(
            "SELECT scheduled_at_utc FROM youtube_schedule "
            "WHERE state IN ('scheduled', 'awaiting_publish') AND scheduled_at_utc >= ?",
            (now_utc_dt.isoformat(),),
        ).fetchall()

    occupied_instants: set[str] = set()
    for row in active_rows:
        try:
            dt = parse_utc(row["scheduled_at_utc"]).astimezone(tz)
            occupied_instants.add(dt.strftime("%Y-%m-%d %H:%M"))
        except Exception:
            pass

    time_slots = config.time_slots or ["09:30", "14:30", "19:30"]
    base_date = now_local.date()

    for day_offset in range(45):
        target_date = base_date + datetime.timedelta(days=day_offset)
        date_str = target_date.strftime("%Y-%m-%d")

        for time_str in time_slots:
            slot_utc_str = to_utc_iso(date_str=date_str, time_str=time_str, timezone=tz_name)
            slot_utc_dt = parse_utc(slot_utc_str)

            if slot_utc_dt <= now_utc_dt + datetime.timedelta(minutes=5):
                continue

            slot_local = slot_utc_dt.astimezone(tz)
            is_occupied = False
            for occ in occupied_instants:
                try:
                    occ_dt = datetime.datetime.strptime(occ, "%Y-%m-%d %H:%M").replace(tzinfo=tz)
                    if abs((slot_local - occ_dt).total_seconds()) < 1800:
                        is_occupied = True
                        break
                except Exception:
                    pass

            if not is_occupied:
                return ScheduledPublishSlot(
                    slot_index=day_offset * len(time_slots),
                    day_offset=day_offset,
                    date_str=date_str,
                    time_str=time_str,
                    timezone=tz_name,
                    scheduled_at_utc=slot_utc_str,
                    short_id=short_id,
                    short_type=short_type,
                    language=language,
                    title=title,
                    status="assigned",
                )

    fallback_date = (base_date + datetime.timedelta(days=1)).strftime("%Y-%m-%d")
    fallback_utc = to_utc_iso(date_str=fallback_date, time_str=time_slots[0], timezone=tz_name)
    return ScheduledPublishSlot(
        slot_index=0,
        day_offset=1,
        date_str=fallback_date,
        time_str=time_slots[0],
        timezone=tz_name,
        scheduled_at_utc=fallback_utc,
        short_id=short_id,
        short_type=short_type,
        language=language,
        title=title,
        status="assigned",
    )


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------


class ReviewApprovePayload(BaseModel):
    model_config = ConfigDict(extra="ignore")
    title: str | None = None
    description: str | None = None
    tags: list[str] | None = None
    pinned_comment: str | None = None
    privacy_status: str = "public"


class ReviewRejectPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")
    reason: str = "Rejected by creator"


class AutopilotConfigUpdate(BaseModel):
    model_config = ConfigDict(extra="ignore")
    daily_target: int = Field(default=3, ge=1, le=10)
    time_slots: list[str] = Field(default_factory=lambda: ["09:30", "14:30", "19:30"])
    timezone: str = Field(default="Asia/Kolkata")


class AutopilotScanRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    folder_path: str = Field(min_length=1)
    intro_skip_s: float = Field(default=90.0, ge=0.0)
    outro_skip_s: float = Field(default=30.0, ge=0.0)
    short_types: ShortTypeSelection = Field(default_factory=ShortTypeSelection)
    subtitle_preference: str = Field(default="english")
    daily_target: int = Field(default=3, ge=1, le=10)
    timezone: str = Field(default="Asia/Kolkata")


class AutopilotStartRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    folder_path: str = Field(min_length=1)
    project_name: str = Field(default="Autopilot Channel")
    intro_skip_s: float = Field(default=90.0, ge=0.0)
    outro_skip_s: float = Field(default=30.0, ge=0.0)
    short_types: ShortTypeSelection = Field(default_factory=ShortTypeSelection)
    subtitle_preference: str = Field(default="english")
    daily_target: int = Field(default=3, ge=1, le=10)
    publish_time_slots: list[str] = Field(default_factory=lambda: ["09:30", "14:30", "19:30"])
    timezone: str = Field(default="Asia/Kolkata")
    auto_publish: bool = Field(default=True)
    playlist_id: str | None = None


class AutopilotStartResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")
    run_id: str
    project_id: str
    status: str
    total_episodes: int
    estimated_shorts_total: int
    estimated_publishing_days: float
    message: str


class CatchupRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    project_id: str | None = None
    daily_target: int = Field(default=3, ge=1, le=10)
    time_slots: list[str] = Field(default_factory=lambda: ["09:30", "14:30", "19:30"])
    timezone: str = Field(default="Asia/Kolkata")
    playlist_id: str | None = None


# ---------------------------------------------------------------------------
# Global Review & Autopilot Routes
# ---------------------------------------------------------------------------


@_router.get("/overview")
def get_autopilot_overview() -> dict[str, Any]:
    """Retrieve aggregate counts across review queue, scheduled queue, and uploaded shorts."""
    db = _get_db()
    cfg = _load_publishing_config()
    review_queue = get_review_queue()
    schedule_queue = get_schedule_queue()
    uploaded_queue = get_uploaded_shorts()

    conn_repo = YouTubeConnectionRepository(db)
    conn = conn_repo.get()
    yt_connected = bool(conn and conn.get("status") == "connected")
    channel_title = conn.get("channel_title") if conn else None

    paused_count = sum(1 for item in schedule_queue if item.get("schedule_state") == "paused")

    return {
        "pending_review_count": len(review_queue),
        "scheduled_count": len(schedule_queue),
        "paused_count": paused_count,
        "is_all_paused": len(schedule_queue) > 0 and paused_count == len(schedule_queue),
        "uploaded_count": len(uploaded_queue),
        "daily_target": cfg.daily_target,
        "time_slots": cfg.time_slots,
        "timezone": cfg.timezone,
        "youtube_connected": yt_connected,
        "channel_title": channel_title,
    }


@_router.get("/review-queue")
def get_review_queue() -> list[dict[str, Any]]:
    """Retrieve all rendered shorts across all projects pending creator review."""
    db = _get_db()
    with db.connect() as conn:
        rows = conn.execute(
            """
            SELECT s.id, s.project_id, s.source_id, s.candidate_id, s.status,
                   s.requirements_json, s.meta_json, s.output_path, s.created_at, s.updated_at,
                   p.name AS project_name,
                   sv.filename AS source_filename
            FROM shorts s
            LEFT JOIN projects p ON p.id = s.project_id
            LEFT JOIN source_videos sv ON sv.id = s.source_id
            WHERE s.status = 'completed'
              AND s.output_path IS NOT NULL
              AND s.id NOT IN (
                  SELECT short_id FROM youtube_upload WHERE status IN ('uploaded', 'published')
              )
              AND s.id NOT IN (
                  SELECT short_id FROM youtube_schedule WHERE state IN
                    ('scheduled', 'paused', 'processing', 'retry_wait',
                     'awaiting_publish', 'published')
              )
            ORDER BY s.created_at DESC
            """
        ).fetchall()

    items: list[dict[str, Any]] = []
    for r in rows:
        meta = json.loads(r["meta_json"] or "{}")
        review = meta.get("review") or {}
        rev_status = review.get("status")

        # Exclude explicitly rejected shorts
        if rev_status == "rejected":
            continue

        # Exclude if rendered output file is missing on disk
        out_path = Path(r["output_path"]) if r["output_path"] else None
        if not out_path or not out_path.is_file():
            continue

        req = json.loads(r["requirements_json"] or "{}")
        series_title = clean_series_title(r["source_filename"] or "")
        stype = req.get("short_type") or "highlight"
        lang = req.get("language") or "en"
        hook = str((meta.get("director_plan") or {}).get("hook") or meta.get("hook") or "")
        payoff = str((meta.get("director_plan") or {}).get("payoff") or meta.get("payoff") or "")

        short_dict = {
            "id": r["id"],
            "source_id": r["source_id"],
            "source_filename": r["source_filename"],
            "meta": meta,
            "requirements": req,
        }
        meta = enrich_short_metadata(db, short_dict, settings=_settings)

        title = meta.get("title") or generate_clean_entertainment_title(
            series_title=series_title,
            short_type=stype,
            language=lang,
            hook=hook,
            payoff=payoff,
        )
        desc = meta.get("description") or ""
        tags = meta.get("tags") or []
        pinned_comment = meta.get("pinned_comment") or generate_pinned_comment(
            series_title, hook=hook, payoff=payoff
        )

        items.append(
            {
                "id": r["id"],
                "project_id": r["project_id"],
                "project_name": r["project_name"] or "Untitled Project",
                "source_id": r["source_id"],
                "source_filename": r["source_filename"] or "",
                "title": title,
                "description": desc,
                "tags": tags,
                "pinned_comment": pinned_comment,
                "category_id": meta.get("category_id", "24"),
                "category_name": meta.get("category", "Entertainment"),
                "hook": hook,
                "payoff": payoff,
                "short_type": stype,
                "language": lang,
                "output_path": r["output_path"],
                "video_url": f"/shorts/{r['id']}/media/video",
                "thumbnail_url": f"/shorts/{r['id']}/media/thumbnail",
                "review_status": rev_status or "ready_for_review",
                "created_at": r["created_at"],
            }
        )
    return items


@_router.post("/review-queue/{short_id}/approve")
def approve_and_schedule_short(
    short_id: str,
    payload: ReviewApprovePayload | None = None,
) -> dict[str, Any]:
    """Approve a short and allocate the next available publishing slot."""
    db = _get_db()
    short_repo = ShortRepository(db)
    short = short_repo.get(short_id)
    if not short:
        raise HTTPException(status_code=404, detail="Short not found")
    if short["status"] != "completed":
        raise HTTPException(status_code=400, detail="Short is not completed/rendered")

    # Ensure rich entertainment metadata exists
    meta = enrich_short_metadata(db, short, settings=_settings)
    if payload:
        if payload.title and not is_placeholder_title(payload.title):
            meta["title"] = payload.title.strip()
        if payload.description is not None and payload.description.strip():
            meta["description"] = payload.description.strip()
        if payload.tags is not None and len(payload.tags) > 0:
            meta["tags"] = payload.tags
        if payload.pinned_comment is not None and payload.pinned_comment.strip():
            meta["pinned_comment"] = payload.pinned_comment.strip()
        meta["privacy_status"] = payload.privacy_status

    meta["category_id"] = "24"
    meta["category"] = "Entertainment"

    short_repo.set_stage_output(short_id, meta=meta)
    short = short_repo.get(short_id) or short

    short = auto_approve_short_if_needed(db, short)

    cfg = _load_publishing_config()
    scheduler = _get_scheduler()

    req = short.get("requirements") or {}
    series_title = clean_series_title(short.get("source_filename") or "")
    stype = req.get("short_type") or "highlight"
    lang = req.get("language") or "en"
    title = meta.get("title")
    if not title or is_placeholder_title(title):
        title = generate_clean_entertainment_title(
            series_title=series_title,
            short_type=stype,
            language=lang,
        )

    slot = find_next_available_publishing_slot(
        db=db,
        config=cfg,
        short_id=short_id,
        title=title,
        short_type=stype,
        language=lang,
    )

    slot_info: dict[str, Any] = slot.model_dump(mode="json")
    try:
        updated_slots = scheduler.schedule_slots([slot])
        if updated_slots:
            slot_info = updated_slots[0].model_dump(mode="json")
    except Exception as exc:
        log.warning(
            "failed to register youtube schedule slot",
            extra={"short_id": short_id, "error": str(exc)},
        )
        slot_info["scheduled_error"] = str(exc)

    return {
        "ok": True,
        "short_id": short_id,
        "review_status": "approved",
        "scheduled_slot": slot_info,
    }


@_router.post("/review-queue/{short_id}/reject")
def reject_short(
    short_id: str,
    payload: ReviewRejectPayload | None = None,
) -> dict[str, Any]:
    """Reject a short."""
    db = _get_db()
    short_repo = ShortRepository(db)
    short = short_repo.get(short_id)
    if not short:
        raise HTTPException(status_code=404, detail="Short not found")

    reason = payload.reason if payload and payload.reason else "Rejected by creator"
    meta = dict(short.get("meta") or {})
    review = dict(meta.get("review") or {})
    review["status"] = "rejected"
    review["reason"] = reason
    review["updated_at"] = datetime.datetime.now(datetime.UTC).isoformat()
    meta["review"] = review

    short_repo.set_stage_output(short_id, meta=meta)
    return {"ok": True, "short_id": short_id, "review_status": "rejected", "reason": reason}


@_router.get("/schedule-queue")
def get_schedule_queue() -> list[dict[str, Any]]:
    """Retrieve all approved shorts scheduled for upcoming channel publishing."""
    db = _get_db()
    with db.connect() as conn:
        rows = conn.execute(
            """
            SELECT ys.id AS schedule_id, ys.short_id, ys.state AS schedule_state,
                   ys.scheduled_at_utc, ys.fingerprint,
                   ys.upload_id, ys.youtube_video_id,
                   s.project_id, s.requirements_json, s.meta_json, s.output_path, s.created_at,
                   p.name AS project_name,
                   sv.filename AS source_filename,
                   yu.status AS upload_status
            FROM youtube_schedule ys
            JOIN shorts s ON s.id = ys.short_id
            LEFT JOIN projects p ON p.id = s.project_id
            LEFT JOIN source_videos sv ON sv.id = s.source_id
            LEFT JOIN youtube_upload yu ON yu.id = ys.upload_id
            WHERE ys.state IN ('scheduled', 'paused', 'retry_wait', 'awaiting_publish')
            ORDER BY ys.scheduled_at_utc ASC
            """
        ).fetchall()

    items: list[dict[str, Any]] = []
    for r in rows:
        meta = json.loads(r["meta_json"] or "{}")
        req = json.loads(r["requirements_json"] or "{}")
        title = meta.get("title")
        if not title or is_placeholder_title(title):
            title = generate_clean_entertainment_title(
                series_title=clean_series_title(r["source_filename"] or ""),
                short_type=req.get("short_type") or "highlight",
                language=req.get("language") or "en",
            )
        items.append(
            {
                "schedule_id": r["schedule_id"],
                "short_id": r["short_id"],
                "project_id": r["project_id"],
                "project_name": r["project_name"] or "Untitled Project",
                "source_filename": r["source_filename"] or "",
                "title": title,
                "short_type": req.get("short_type") or "highlight",
                "language": req.get("language") or "en",
                "scheduled_at_utc": r["scheduled_at_utc"],
                "schedule_state": r["schedule_state"] or "scheduled",
                "upload_status": r["upload_status"] or "scheduled",
                "video_url": f"/shorts/{r['short_id']}/media/video",
                "thumbnail_url": f"/shorts/{r['short_id']}/media/thumbnail",
                "created_at": r["created_at"],
            }
        )
    return items


@_router.post("/schedule-queue/pause-all")
def pause_all_schedules() -> dict[str, Any]:
    """Pause all scheduled uploads across all projects so no shorts are uploaded until resumed."""
    db = _get_db()
    repo = ScheduleRepository(db)
    count = repo.pause_all()
    log.info("paused all %d active youtube upload schedules", count)
    return {"ok": True, "paused_count": count}


@_router.post("/schedule-queue/resume-all")
def resume_all_schedules() -> dict[str, Any]:
    """Resume all paused uploads across all projects so they upload when due."""
    db = _get_db()
    repo = ScheduleRepository(db)
    count = repo.resume_all()
    log.info("resumed all %d paused youtube upload schedules", count)
    return {"ok": True, "resumed_count": count}


@_router.post("/schedule-queue/{short_id}/publish-now")
def publish_now(short_id: str) -> dict[str, Any]:
    """Publish a scheduled short to YouTube immediately."""
    db = _get_db()
    short_repo = ShortRepository(db)
    short = short_repo.get(short_id)
    if not short:
        raise HTTPException(status_code=404, detail="Short not found")

    short = auto_approve_short_if_needed(db, short)
    meta = build_youtube_upload_metadata(db, short, category_id="24", privacy_status="public")
    scheduler = _get_scheduler()
    res = scheduler.upload_service.request_upload(short_id=short_id, metadata=meta)
    return {"ok": True, "short_id": short_id, "upload": res}


@_router.get("/uploaded")
def get_uploaded_shorts() -> list[dict[str, Any]]:
    """Retrieve all shorts uploaded to YouTube across all projects."""
    db = _get_db()
    with db.connect() as conn:
        rows = conn.execute(
            """
            SELECT yu.id AS upload_id, yu.short_id, yu.youtube_video_id, yu.title,
                   yu.category_id, yu.privacy_status, yu.status, yu.created_at, yu.updated_at,
                   s.project_id, s.output_path, s.requirements_json, s.meta_json,
                   p.name AS project_name,
                   sv.filename AS source_filename
            FROM youtube_upload yu
            JOIN shorts s ON s.id = yu.short_id
            LEFT JOIN projects p ON p.id = s.project_id
            LEFT JOIN source_videos sv ON sv.id = s.source_id
            WHERE yu.status = 'uploaded' AND yu.youtube_video_id IS NOT NULL
                  AND yu.youtube_video_id != ''
            ORDER BY yu.updated_at DESC
            """
        ).fetchall()

    items: list[dict[str, Any]] = []
    for r in rows:
        json.loads(r["meta_json"] or "{}")
        req = json.loads(r["requirements_json"] or "{}")
        yid = r["youtube_video_id"]
        items.append(
            {
                "upload_id": r["upload_id"],
                "short_id": r["short_id"],
                "youtube_video_id": yid,
                "youtube_url": f"https://youtube.com/shorts/{yid}",
                "title": r["title"],
                "project_id": r["project_id"],
                "project_name": r["project_name"] or "Untitled Project",
                "source_filename": r["source_filename"] or "",
                "short_type": req.get("short_type") or "highlight",
                "language": req.get("language") or "en",
                "uploaded_at": r["updated_at"] or r["created_at"],
                "video_url": f"/shorts/{r['short_id']}/media/video",
                "thumbnail_url": f"/shorts/{r['short_id']}/media/thumbnail",
                "can_delete": True,
            }
        )
    return items


@_router.delete("/shorts/{short_id}")
def delete_short_from_autopilot(short_id: str) -> dict[str, Any]:
    """Delete a short from disk and database."""
    db = _get_db()
    short_repo = ShortRepository(db)
    short = short_repo.get(short_id)
    if not short:
        raise HTTPException(status_code=404, detail="Short not found")

    out_path = short.get("output_path")
    if out_path:
        p = Path(out_path)
        if p.is_file():
            with contextlib.suppress(OSError):
                p.unlink()

    short_repo.delete(short_id)
    return {"ok": True, "deleted_short_id": short_id}


@_router.get("/config")
def get_autopilot_config() -> dict[str, Any]:
    """Get global autonomous publishing configuration."""
    cfg = _load_publishing_config()
    return cfg.model_dump(mode="json")


@_router.put("/config")
def update_autopilot_config(update: AutopilotConfigUpdate) -> dict[str, Any]:
    """Update global autonomous publishing cadence."""
    cfg = PublishingSlotConfig(
        daily_target=update.daily_target,
        time_slots=update.time_slots,
        timezone=update.timezone,
    )
    _save_publishing_config(cfg)
    return cfg.model_dump(mode="json")


# ---------------------------------------------------------------------------
# Legacy Compatibility Routes
# ---------------------------------------------------------------------------


@_router.post("/scan", response_model=AutopilotScanResponse)
def scan_directory(req: AutopilotScanRequest) -> AutopilotScanResponse:
    """Legacy directory scan endpoint."""
    config = AutopilotConfig(
        folder_path=req.folder_path,
        intro_skip_s=req.intro_skip_s,
        outro_skip_s=req.outro_skip_s,
        short_types=req.short_types,
        subtitle_preference=req.subtitle_preference,
        daily_target=req.daily_target,
        timezone=req.timezone,
    )
    db = _get_db()
    return scan_episodes_directory(
        directory_path=req.folder_path,
        config=config,
        db=db,
    )


@_router.post("/start", response_model=AutopilotStartResponse)
def start_autopilot(req: AutopilotStartRequest) -> AutopilotStartResponse:
    """Legacy start endpoint."""
    config = AutopilotConfig(
        folder_path=req.folder_path,
        project_name=req.project_name,
        intro_skip_s=req.intro_skip_s,
        outro_skip_s=req.outro_skip_s,
        short_types=req.short_types,
        subtitle_preference=req.subtitle_preference,
        daily_target=req.daily_target,
        publish_time_slots=req.publish_time_slots,
        timezone=req.timezone,
        auto_publish=req.auto_publish,
        playlist_id=req.playlist_id,
    )
    orch = _get_orchestrator()
    state = orch.initialize_run(config)

    queue = _queue
    for ep in state.episodes:
        try:
            src_id = orch.register_episode_source(
                state.project_id or "",
                ep,
                subtitle_preference=config.subtitle_preference,
            )
            ep.source_id = src_id
            if ep.already_processed and ep.status == "completed":
                continue
            ep.status = "registered"
            if queue is not None:
                from ..pipeline import enqueue_analysis

                enqueue_analysis(queue, src_id, state.project_id or "")
                ep.status = "analyzing"
        except Exception as exc:
            log.warning(
                "failed to register episode", extra={"file": ep.filename, "error": str(exc)}
            )

    types_per_ep = config.short_types.total_shorts_per_episode()
    total_shorts = len(state.episodes) * types_per_ep
    days_est = round(total_shorts / max(1, config.daily_target), 1)

    _active_states[state.run_id] = state
    if state.project_id:
        _active_states[state.project_id] = state

    return AutopilotStartResponse(
        run_id=state.run_id,
        project_id=state.project_id or "",
        status="running",
        total_episodes=len(state.episodes),
        estimated_shorts_total=total_shorts,
        estimated_publishing_days=days_est,
        message=(f"Autopilot started for {len(state.episodes)} episodes "
                 f"({total_shorts} Shorts estimated over {days_est} days)."),
    )


@_router.get("/status")
def get_autopilot_status(
    run_id: str | None = Query(default=None),
    project_id: str | None = Query(default=None),
) -> dict[str, Any]:
    """Get real-time execution status of an active autopilot run with persistent DB recovery."""
    db = _get_db()

    target_project_id = project_id
    state = _active_states.get(run_id or "") or _active_states.get(project_id or "")
    if state and state.project_id:
        target_project_id = state.project_id

    if not target_project_id:
        with db.connect() as conn:
            row = conn.execute(
                "SELECT id FROM projects WHERE status = 'active'"
                " AND json_extract(settings_json, '$.autopilot') = 1"
                " ORDER BY created_at DESC LIMIT 1"
            ).fetchone()
            if row:
                target_project_id = str(row["id"])

    if not target_project_id and not state:
        overview = get_autopilot_overview()
        return {
            "status": "idle",
            "message": "No active autopilot run. Select a folder to start.",
            "overview": overview,
        }

    proj_repo = ProjectRepository(db)
    proj = proj_repo.get(target_project_id) if target_project_id else None
    src_repo = SourceVideoRepository(db)
    short_repo = ShortRepository(db)

    sources = src_repo.list_for_project(target_project_id) if target_project_id else []
    shorts_list = short_repo.list_for_project(target_project_id) if target_project_id else []
    counts = proj_repo.short_counts(target_project_id) if target_project_id else {}

    rendering_stages = frozenset(
        {"narrating", "timing", "tts", "composing", "rendering", "validating"}
    )
    shorts_rendering = sum(1 for s in shorts_list if str(s.get("status")) in rendering_stages)
    shorts_queued = sum(1 for s in shorts_list if str(s.get("status")) == "pending")
    shorts_completed = sum(1 for s in shorts_list if str(s.get("status")) == "completed")
    shorts_failed = sum(1 for s in shorts_list if str(s.get("status")) == "failed")
    shorts_scheduled = proj_repo.yt_scheduled_count(target_project_id) if target_project_id else 0
    shorts_published = proj_repo.yt_published_count(target_project_id) if target_project_id else 0

    episodes_analyzed = sum(1 for src in sources if src.status in ("validated", "analyzed"))
    episodes_in_progress = sum(1 for src in sources if src.status in ("registered", "analyzing"))

    active_jobs_count = 0
    if target_project_id:
        with db.connect() as conn:
            j_row = conn.execute(
                "SELECT COUNT(*) AS c FROM jobs WHERE project_id = ? "
                "AND status IN ('PENDING', 'RUNNING')",
                (target_project_id,),
            ).fetchone()
            active_jobs_count = int(j_row["c"]) if j_row else 0

    if shorts_rendering > 0:
        active_s = next((s for s in shorts_list if str(s.get("status")) in rendering_stages), None)
        active_title = (
            (active_s.get("requirements", {}).get("title") or active_s["id"][:8])
            if active_s
            else "Short"
        )
        active_stage = active_s.get("status") if active_s else "rendering"
        current_step = f"🔄 Rendering: {active_title} (Stage: {active_stage})"
    elif episodes_in_progress > 0:
        active_ep = next((s for s in sources if s.status in ("registered", "analyzing")), None)
        ep_name = active_ep.filename if active_ep else "Episode"
        current_step = f"🔄 Analyzing: {ep_name} (faster-whisper transcript & scenes)"
    elif active_jobs_count > 0:
        current_step = f"🔄 Processing: {active_jobs_count} pipeline jobs in progress"
    elif shorts_queued > 0:
        current_step = f"⏳ In Queue: {shorts_queued} Shorts queued for processing"
    elif shorts_completed > 0:
        current_step = f"✓ All {shorts_completed} Shorts generated and verified"
    else:
        current_step = "Autopilot idle"

    has_active_work = (
        active_jobs_count > 0
        or shorts_rendering > 0
        or shorts_queued > 0
        or episodes_in_progress > 0
    )
    if state is not None and not has_active_work and shorts_completed > 0:
        state.status = "completed"

    pipeline_status = (
        "running" if has_active_work else ("completed" if shorts_completed > 0 else "idle")
    )

    formatted_shorts: list[dict[str, Any]] = []
    src_map = {src.id: src.filename for src in sources}
    for s in reversed(shorts_list[-50:]):
        req = s.get("requirements") or {}
        meta = s.get("meta") or {}
        raw_t = meta.get("title") or req.get("title")
        if not raw_t or is_placeholder_title(str(raw_t)):
            title = generate_clean_entertainment_title(
                series_title=clean_series_title(src_map.get(str(s.get("source_id")), "")),
                short_type=req.get("short_type") or "highlight",
                language=req.get("language") or "en",
            )
        else:
            title = str(raw_t)
        formatted_shorts.append(
            {
                "id": s["id"],
                "title": title,
                "short_type": req.get("short_type") or "recap",
                "language": req.get("language") or "en",
                "status": s.get("status"),
                "error": s.get("error"),
                "source_id": s.get("source_id"),
                "source_filename": src_map.get(str(s.get("source_id")), "Episode"),
                "output_path": s.get("output_path"),
                "has_video": bool(s.get("output_path")),
                "created_at": s.get("created_at"),
            }
        )

    formatted_episodes: list[dict[str, Any]] = []
    for src in sources:
        ep_shorts = [s for s in shorts_list if s.get("source_id") == src.id]
        formatted_episodes.append(
            {
                "source_id": src.id,
                "filename": src.filename,
                "status": src.status,
                "duration_s": src.duration_s,
                "shorts_count": len(ep_shorts),
                "completed_count": sum(1 for s in ep_shorts if s.get("status") == "completed"),
            }
        )

    curr_ep_idx = 0
    for idx, src in enumerate(sources):
        if src.status in ("registered", "analyzing"):
            curr_ep_idx = idx
            break

    run_id_val = state.run_id if state else f"auto_{(target_project_id or '')[:10]}"
    folder_path = proj.settings.get("folder_path") if proj and proj.settings else ""

    return {
        "run_id": run_id_val,
        "project_id": target_project_id,
        "folder_path": folder_path,
        "status": pipeline_status,
        "current_step": current_step,
        "total_episodes": len(sources),
        "episodes_analyzed_count": episodes_analyzed,
        "current_episode_index": curr_ep_idx,
        "current_episode_name": sources[curr_ep_idx].filename if sources else "",
        "shorts_generated_count": len(shorts_list),
        "shorts_rendering_count": shorts_rendering,
        "shorts_queued_count": shorts_queued,
        "shorts_completed_count": shorts_completed,
        "shorts_failed_count": shorts_failed,
        "shorts_scheduled_count": shorts_scheduled,
        "shorts_published_count": shorts_published,
        "counts": counts,
        "episodes": formatted_episodes,
        "shorts": formatted_shorts,
        "is_resumed_from_db": state is None,
        "message": (
            f"Autopilot is {pipeline_status}. {shorts_rendering} rendering, "
            f"{shorts_queued} queued, {shorts_completed} completed."
        ),
    }


@_router.post("/catchup", response_model=DailyCatchupReport)
def trigger_daily_catchup(req: CatchupRequest) -> DailyCatchupReport:
    """Catch-up trigger endpoint."""
    scheduler = _get_scheduler()
    config = PublishingSlotConfig(
        daily_target=req.daily_target,
        time_slots=req.time_slots,
        timezone=req.timezone,
    )
    return scheduler.check_and_execute_daily_catchup(
        project_id=req.project_id,
        config=config,
        playlist_id=req.playlist_id,
    )


@_router.get("/calendar")
def get_calendar(
    start_date: str | None = Query(default=None),
    days: int = Query(default=14, ge=1, le=60),
    timezone: str = Query(default="Asia/Kolkata"),
) -> list[dict[str, Any]]:
    """Retrieve multi-day publishing calendar timeline."""
    scheduler = _get_scheduler()
    return scheduler.get_publishing_calendar(
        start_date=start_date,
        days=days,
        timezone=timezone,
    )


@_router.post("/reset")
def reset_autopilot_data(clear_db: bool = Query(default=True)) -> dict[str, Any]:
    """Reset active autopilot states and clear project/short/job tables."""
    global _active_states
    _active_states.clear()

    if clear_db and _db is not None:
        with _db.connect() as conn:
            for table in [
                "jobs",
                "job_attempts",
                "artifacts",
                "candidates",
                "candidate_runs",
                "shorts",
                "youtube_upload",
                "youtube_schedule",
                "source_videos",
                "short_batch_item",
                "short_batch",
                "projects",
                "vision_analysis",
            ]:
                with contextlib.suppress(Exception):
                    conn.execute(f"DELETE FROM {table}")

    if clear_db and _storage is not None:
        try:
            projects_dir = _storage.media_root / "projects"
            if projects_dir.is_dir():
                for p_entry in projects_dir.iterdir():
                    if p_entry.is_dir():
                        shutil.rmtree(p_entry, ignore_errors=True)
        except Exception as exc:
            log.warning("failed cleaning projects media directory: %s", exc)

    return {
        "ok": True,
        "message": "All projects and autopilot data reset successfully. Ready for a new run.",
    }
