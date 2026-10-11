"""Autopilot API routes for folder-to-channel automation (Phase 3).

Endpoints:
- POST /autopilot/scan: Scans an episode folder and returns detected episodes & estimated output.
- POST /autopilot/start: Initializes autopilot project, registers sources, and begins sequential processing.
- GET /autopilot/status: Returns live progress of current or requested autopilot run.
- POST /autopilot/catchup: Triggers offline daily target recovery check and missing uploads.
- GET /autopilot/calendar: Returns multi-day scheduled publication calendar.
"""

from __future__ import annotations

import json
import shutil
from typing import Any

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
from ..db.repos import ProjectRepository, ShortRepository, SourceVideoRepository
from ..jobs.queue import JobQueue
from ..logging_setup import get_logger
from ..storage.layout import StorageLayout
from ..youtube.auto_scheduler import (
    DailyCatchupReport,
    PublishingSlotConfig,
    YouTubeAutoScheduler,
)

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

    # Automatic offline server catchup check upon API startup
    try:
        with db.connect() as conn:
            row = conn.execute(
                "SELECT id, settings_json FROM projects WHERE settings_json LIKE '%folder_path%' ORDER BY updated_at DESC LIMIT 1"
            ).fetchone()
            if row:
                target_pid = row["id"]
                p_settings = json.loads(row["settings_json"]) if row["settings_json"] else {}
                if p_settings.get("auto_publish", True):
                    cfg = PublishingSlotConfig(
                        daily_target=int(p_settings.get("daily_target", 3)),
                        time_slots=p_settings.get("publish_time_slots", ["09:30", "14:30", "19:30"]),
                        timezone=p_settings.get("timezone", "Asia/Kolkata"),
                    )
                    log.info("triggering automatic server startup catchup check", extra={"project_id": target_pid})
                    _scheduler.check_and_execute_daily_catchup(
                        project_id=target_pid,
                        config=cfg,
                        playlist_id=p_settings.get("playlist_id"),
                    )
    except Exception as exc:
        log.warning("startup daily catchup check skipped: %s", exc)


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


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------


class AutopilotScanRequest(BaseModel):
    """Request to scan an episode folder path."""

    model_config = ConfigDict(extra="ignore")

    folder_path: str = Field(min_length=1, description="Absolute local directory path")
    intro_skip_s: float = Field(default=90.0, ge=0.0, description="Intro theme to skip (seconds)")
    outro_skip_s: float = Field(default=30.0, ge=0.0, description="Credits to skip (seconds)")
    short_types: ShortTypeSelection = Field(
        default_factory=ShortTypeSelection,
        description="Selection of Short types to generate per episode",
    )
    subtitle_preference: str = Field(
        default="english",
        description="Preferred subtitle source: 'english', 'hindi', 'first_available', 'whisper_asr', or track ID",
    )
    daily_target: int = Field(
        default=3, ge=1, le=10, description="Target Shorts to publish per day"
    )
    timezone: str = Field(default="Asia/Kolkata", description="Target channel timezone")


class AutopilotStartRequest(BaseModel):
    """Request to initialize and launch autonomous folder processing."""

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
    playlist_id: str | None = None
    auto_publish: bool = Field(default=True)
    privacy: str = Field(default="public")


class AutopilotStartResponse(BaseModel):
    """Response returned upon starting an autopilot pipeline."""

    model_config = ConfigDict(extra="ignore")

    run_id: str
    project_id: str
    status: str
    total_episodes: int
    estimated_shorts_total: int
    estimated_publishing_days: float
    message: str


class AutopilotCatchupRequest(BaseModel):
    """Request to check today's daily quota and trigger catch-up uploads."""

    model_config = ConfigDict(extra="ignore")

    project_id: str | None = None
    daily_target: int = Field(default=3, ge=1, le=10)
    time_slots: list[str] = Field(default_factory=lambda: ["09:30", "14:30", "19:30"])
    timezone: str = Field(default="Asia/Kolkata")
    playlist_id: str | None = None


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


@_router.post("/scan", response_model=AutopilotScanResponse)
def scan_directory(req: AutopilotScanRequest) -> AutopilotScanResponse:
    """Scan a local directory for video episodes and compute total output estimates."""
    orchestrator = _get_orchestrator()

    config = AutopilotConfig(
        folder_path=req.folder_path,
        intro_skip_s=req.intro_skip_s,
        outro_skip_s=req.outro_skip_s,
        short_types=req.short_types,
        subtitle_preference=req.subtitle_preference,
        daily_target=req.daily_target,
        timezone=req.timezone,
    )

    try:
        scan_res = scan_episodes_directory(
            folder_path=req.folder_path,
            config=config,
            ffmpeg=orchestrator.ffmpeg,
            db=_get_db(),
        )
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Failed to scan directory: {exc}",
        )

    return scan_res


@_router.post("/start", response_model=AutopilotStartResponse)
def start_autopilot(req: AutopilotStartRequest) -> AutopilotStartResponse:
    """Initialize autopilot project, register episode sources, and begin pipeline."""
    orchestrator = _get_orchestrator()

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
        playlist_id=req.playlist_id,
        auto_publish=req.auto_publish,
    )

    try:
        state = orchestrator.initialize_run(config)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Failed to start autopilot run: {exc}",
        )

    # Register each discovered episode as a source in the project and enqueue analysis pipeline
    queue = _queue
    for ep in state.episodes:
        try:
            src_id = orchestrator.register_episode_source(
                state.project_id,
                ep,
                subtitle_preference=config.subtitle_preference,
            )
            ep.source_id = src_id
            if ep.already_processed and ep.status == "completed":
                log.info(
                    "episode already analyzed and shorts created in DB history, skipping re-analysis",
                    extra={"file": ep.filename},
                )
                continue

            ep.status = "registered"
            if queue is not None:
                from ..pipeline import enqueue_analysis

                enqueue_analysis(queue, src_id, state.project_id)
                ep.status = "analyzing"
        except Exception as exc:
            log.warning(
                "failed to register episode", extra={"file": ep.filename, "error": str(exc)}
            )

    # Calculate overall output estimations
    types_per_ep = config.short_types.total_shorts_per_episode()
    total_shorts = len(state.episodes) * types_per_ep
    days_est = round(total_shorts / max(1, config.daily_target), 1)

    _active_states[state.run_id] = state
    _active_states[state.project_id] = state

    return AutopilotStartResponse(
        run_id=state.run_id,
        project_id=state.project_id,
        status="running",
        total_episodes=len(state.episodes),
        estimated_shorts_total=total_shorts,
        estimated_publishing_days=days_est,
        message=f"Autopilot started for {len(state.episodes)} episodes ({total_shorts} Shorts estimated over {days_est} days).",
    )


@_router.get("/status")
def get_autopilot_status(
    run_id: str | None = Query(default=None),
    project_id: str | None = Query(default=None),
) -> dict[str, Any]:
    """Get real-time execution status of an active autopilot run with persistent DB recovery."""
    db = _get_db()

    # 1. Resolve project_id (from query, memory, or latest DB autopilot project)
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
        return {
            "status": "idle",
            "message": "No active autopilot run. Select a folder to start.",
        }

    # 2. Gather live data from DB for target_project_id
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
                "SELECT COUNT(*) AS c FROM jobs WHERE project_id = ? AND status IN ('PENDING', 'RUNNING')",
                (target_project_id,),
            ).fetchone()
            active_jobs_count = int(j_row["c"]) if j_row else 0

    # Determine live pipeline step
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

    # Overall pipeline execution state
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

    # Format list of shorts for monitor table
    formatted_shorts: list[dict[str, Any]] = []
    src_map = {src.id: src.filename for src in sources}
    for s in reversed(shorts_list[-50:]):
        req = s.get("requirements") or {}
        meta = s.get("meta") or {}
        title = str(req.get("title") or meta.get("title") or f"Short #{s['id'][:8]}")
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

    # Format episodes breakdown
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

    # Find current episode index
    curr_ep_idx = 0
    for idx, src in enumerate(sources):
        if src.status in ("registered", "analyzing"):
            curr_ep_idx = idx
            break

    run_id_val = state.run_id if state else f"auto_{target_project_id[:10]}"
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
def trigger_catchup(req: AutopilotCatchupRequest) -> DailyCatchupReport:
    """Execute offline catch-up evaluation and sequential recovery uploads."""
    scheduler = _get_scheduler()

    config = PublishingSlotConfig(
        daily_target=req.daily_target,
        time_slots=req.time_slots,
        timezone=req.timezone,
    )

    try:
        report = scheduler.check_and_execute_daily_catchup(
            project_id=req.project_id,
            config=config,
            playlist_id=req.playlist_id,
        )
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Catch-up execution error: {exc}",
        )

    return report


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
    """Reset active autopilot states and clear project/short/job tables to start fresh."""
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
                try:
                    conn.execute(f"DELETE FROM {table}")
                except Exception:
                    pass

    if clear_db and _storage is not None:
        try:
            projects_dir = _storage.media_root / "projects"
            if projects_dir.is_dir():
                for p_entry in projects_dir.iterdir():
                    if p_entry.is_dir():
                        shutil.rmtree(p_entry, ignore_errors=True)
        except Exception as exc:
            log.warning("failed cleaning projects media directory: %s", exc)

    log.info("autopilot data, projects, and active states reset successfully")
    return {
        "ok": True,
        "message": "All projects and autopilot data reset successfully. Ready for a new run.",
    }
