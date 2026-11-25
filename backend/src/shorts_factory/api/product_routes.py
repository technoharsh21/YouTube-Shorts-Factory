"""Product-facing aggregation routes (Phase 14).

Dashboard aggregation, render-profile introspection and short previews.
Everything is derived from existing repositories/queue — no new tables,
no writes, no secrets. The dashboard NEVER invents numbers: absent data
renders as zero/empty, never fabricated.
"""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any

from fastapi import APIRouter, File, Form, HTTPException, UploadFile, status
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field, ValidationError

from ..audio.bgm_library import BGMMood
from ..db.database import Database
from ..db.repos import (
    ProjectRepository,
    ShortRepository,
    SourceVideoRepository,
    YouTubeUploadRepository,
)
from ..jobs.queue import JobQueue
from ..logging_setup import get_logger
from ..render.profile import (
    PRESETS,
    RenderProfileError,
    get_preset,
    profile_from_settings,
)
from ..storage.layout import StorageLayout

if TYPE_CHECKING:
    from ..config import Settings

log = get_logger("api.product")

router = APIRouter(tags=["product"])

_db: Database | None = None
_queue: JobQueue | None = None
_storage: StorageLayout | None = None
_settings: Settings | None = None


def init_product_routes(
    db: Database,
    queue: JobQueue,
    storage: StorageLayout,
    settings: Settings | None = None,
) -> None:
    global _db, _queue, _storage, _settings
    _db = db
    _queue = queue
    _storage = storage
    _settings = settings


def _require_db() -> Database:
    if _db is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "database not ready")
    return _db


# ─── Dashboard ───────────────────────────────────────────────────────────────

_ACTIVE_JOB_STATES = {"PENDING", "RUNNING", "RETRYING"}
_TERMINAL_JOB_STATES = {"COMPLETED", "FAILED", "CANCELLED"}
#: Review states that mean "a human owes this short attention".
_NEEDS_REVIEW_STATES = {"ready_for_review", "reviewing", "needs_changes"}


class DashboardResponse(BaseModel):
    counts: dict[str, int]
    active_jobs: list[dict[str, Any]]
    recent_shorts: list[dict[str, Any]]
    recent_activity: list[dict[str, Any]]
    ai_health: list[dict[str, Any]]


def _review_status(short: dict[str, Any]) -> str | None:
    review = (short.get("meta") or {}).get("review") or {}
    status_value = review.get("status")
    return str(status_value) if status_value else None


def _youtube_state(short_id: str, uploads: YouTubeUploadRepository) -> str | None:
    """Coarse per-short YouTube state: published > scheduled > uploaded >
    failed > pending. Derived, never stored — honest about what exists."""
    from ..youtube.schedule import ScheduleRepository

    schedules = ScheduleRepository(_db).list_for_short(short_id) if _db else []
    states = {str(s.get("state")) for s in schedules}
    if "published" in states:
        return "published"
    if states & {"scheduled", "processing", "retry_wait", "awaiting_publish"}:
        return "scheduled"
    uploads_rows = uploads.list_for_short(short_id)
    if any(u.get("status") == "uploaded" for u in uploads_rows):
        return "uploaded"
    if any(u.get("status") == "failed" for u in uploads_rows):
        return "failed"
    if uploads_rows:
        return "pending"
    return None


@router.get("/dashboard", response_model=DashboardResponse)
def dashboard() -> DashboardResponse:
    """Aggregate product overview (counts, active work, recents, AI health)."""
    db = _require_db()
    projs = ProjectRepository(db)
    sources = SourceVideoRepository(db)
    shorts_repo = ShortRepository(db)
    uploads = YouTubeUploadRepository(db)

    all_projects = projs.list()
    project_names = {p.id: p.name for p in all_projects}
    video_count = sum(len(sources.list_for_project(p.id)) for p in all_projects)
    all_shorts: list[dict[str, Any]] = []
    for p in all_projects:
        all_shorts.extend(shorts_repo.list_for_project(p.id))

    review_statuses = [(_s, _review_status(_s)) for _s in all_shorts]
    yt_states = {s["id"]: _youtube_state(s["id"], uploads) for s in all_shorts}
    counts = {
        "projects": len(all_projects),
        "videos": video_count,
        "shorts": len(all_shorts),
        "needs_review": sum(1 for _, st in review_statuses if st in _NEEDS_REVIEW_STATES),
        "approved": sum(1 for _, st in review_statuses if st == "approved"),
        "scheduled": sum(1 for st in yt_states.values() if st in ("scheduled",)),
        "published": sum(1 for st in yt_states.values() if st == "published"),
        "failed": sum(1 for s in all_shorts if s.get("status") == "failed"),
    }

    # ── active jobs ──────────────────────────────────────────────────────
    active_jobs: list[dict[str, Any]] = []
    if _queue is not None:
        now = datetime.now(UTC)
        for j in _queue.list_jobs(limit=100):
            s = j.status.value
            if s not in _ACTIVE_JOB_STATES:
                continue
            elapsed = max(0.0, (now - j.started_at).total_seconds()) if j.started_at else None
            active_jobs.append(
                {
                    "id": j.id,
                    "type": j.type,
                    "project_name": project_names.get(j.project_id or ""),
                    "status": s,
                    "progress": j.progress,
                    "stage": j.type,
                    "started_at": (j.started_at.isoformat() if j.started_at else None),
                    "elapsed_s": elapsed,
                }
            )
        active_jobs.sort(
            key=lambda x: (0 if x["status"] == "RUNNING" else 1, x["started_at"] or ""),
            reverse=False,
        )
        active_jobs = active_jobs[:10]

    # ── recent shorts ────────────────────────────────────────────────────
    recent_shorts: list[dict[str, Any]] = []
    for short in sorted(all_shorts, key=lambda x: x.get("updated_at") or "", reverse=True)[:10]:
        meta = short.get("meta") or {}
        thumb = meta.get("thumbnail") or {}
        recent_shorts.append(
            {
                "id": short["id"],
                "title": (short.get("requirements") or {}).get("title")
                or f"Short {short['id'][:8]}",
                "status": short.get("status", "unknown"),
                "review_status": _review_status(short),
                "thumbnail_available": bool(thumb.get("path")),
                "project_name": project_names.get(short.get("project_id") or ""),
                "created_at": short.get("created_at"),
                "youtube_state": yt_states.get(short["id"]),
            }
        )

    # ── recent activity (derived: completed/failed jobs + review stamps) ──
    activity: list[dict[str, Any]] = []
    if _queue is not None:
        for j in _queue.list_jobs(limit=30):
            if j.status.value not in _TERMINAL_JOB_STATES:
                continue
            label = j.type.replace("_", " ").capitalize()
            proj_name = project_names.get(j.project_id or "")
            if proj_name:
                label = f"{label} · {proj_name}"
            detail = j.status.value.lower()
            if j.status.value == "FAILED" and j.error:
                detail = j.error[:120]
            activity.append(
                {
                    "kind": "job",
                    "label": label,
                    "detail": detail,
                    "at": (j.finished_at or j.updated_at).isoformat()
                    if (j.finished_at or j.updated_at)
                    else None,
                }
            )
    activity.sort(key=lambda x: x.get("at") or "", reverse=True)
    activity = activity[:15]

    # ── AI provider health (sanitized names only, no credentials) ────────
    # Connectivity is read from the SHARED last-check store
    # (``ai_health_check``): this API process never runs AI jobs, so neither
    # its in-memory tracker nor "a key is configured" proves the gateway is
    # reachable — only an explicit health check does. Configured provider
    # with no check on record = "unknown", never absent, never green.
    ai_health: list[dict[str, Any]] = []
    try:
        from ..ai.healthcheck import health_rows

        if _settings is not None:
            ai_health = [dict(r) for r in health_rows(db, _settings)]
    except Exception as exc:  # pragma: no cover — health is best-effort
        log.debug("ai health unavailable", extra={"context": {"error": str(exc)[:120]}})

    return DashboardResponse(
        counts=counts,
        active_jobs=active_jobs,
        recent_shorts=recent_shorts,
        recent_activity=activity,
        ai_health=ai_health,
    )


# ─── Render profiles ─────────────────────────────────────────────────────────


class RenderProfileSchema(BaseModel):
    name: str
    version: int
    layout: str
    caption_enabled: bool
    bottom_margin_px: int
    top_margin_px: int
    canvas_width: int
    canvas_height: int
    fps: int
    crf: int
    preset: str
    encoder_policy: str
    effective: bool


def _to_schema(p: Any, settings: Settings | None) -> RenderProfileSchema:
    effective_name = settings.render_profile if settings else ""
    return RenderProfileSchema(
        name=p.name,
        version=p.version,
        layout=p.layout.value,
        caption_enabled=p.caption_profile.enabled,
        bottom_margin_px=p.caption_profile.bottom_margin_px,
        top_margin_px=p.caption_profile.top_margin_px,
        canvas_width=p.width,
        canvas_height=p.height,
        fps=p.fps,
        crf=p.crf,
        preset=p.preset,
        encoder_policy=p.encoder_policy.value,
        effective=(effective_name == p.name),
    )


@router.get("/render/profiles", response_model=list[RenderProfileSchema])
def render_profiles() -> list[RenderProfileSchema]:
    """Named render presets (versioned) + which one is effective."""
    return [_to_schema(p, _settings) for p in PRESETS.values()]


@router.get("/render/profiles/{name}", response_model=RenderProfileSchema)
def render_profile(name: str) -> RenderProfileSchema:
    try:
        p = get_preset(name)
    except RenderProfileError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc
    return _to_schema(p, _settings)


# ─── Generate Short configuration (single + batch share this) ───────────────


class VoiceSchema(BaseModel):
    id: str
    label: str
    is_default: bool
    language: str = ""
    supported_languages: list[str] = Field(default_factory=list)
    quality: str = ""
    provider: str = "piper"


@router.get("/render/voices", response_model=list[VoiceSchema])
def render_voices() -> list[VoiceSchema]:
    """Selectable narration voices (never exposes server paths)."""
    if _settings is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "settings not ready")
    from ..generation import available_voices

    return [
        VoiceSchema(
            id=v.id, label=v.label, is_default=v.is_default, language=v.language,
            supported_languages=v.supported_languages, quality=v.quality, provider=v.provider,
        )
        for v in available_voices(_settings)
    ]


class VoicePreviewRequest(BaseModel):
    text: str = Field(min_length=1, max_length=300)
    voice_id: str | None = Field(default=None, max_length=200)
    language: str = Field(default="en", pattern=r"^[a-z]{2,3}(-[A-Za-z]{2,4})?$")
    speech_rate: float = Field(default=1.0, ge=0.5, le=2.0)
    pronunciation_rules: dict[str, str] = Field(default_factory=dict, max_length=20)


@router.post("/render/voices/preview")
def preview_render_voice(body: VoicePreviewRequest) -> Response:
    """Synthesize a short preview locally using an installed voice."""
    if _settings is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "settings not ready")
    from ..generation import GenerationConfig, GenerationConfigError
    from ..tts.engine import TTSConfig, TTSError, inspect_wav, make_tts
    from ..tts.pronunciation import apply_pronunciations

    try:
        config = GenerationConfig(
            narration_voice=body.voice_id or None, output_language=body.language,
            speech_rate=body.speech_rate, pronunciation_rules=body.pronunciation_rules,
        )
        settings = config.apply_to(_settings)
        spoken = apply_pronunciations(body.text.strip(), config.pronunciation_rules or {})
        if not spoken or len(spoken) > 1000:
            raise ValueError("preview speech must be 1–1000 characters")
        with tempfile.TemporaryDirectory(prefix="ssf-voice-preview-") as directory:
            output = Path(directory) / "preview.wav"
            make_tts(settings.tts_provider).synthesize(spoken, output, TTSConfig(
                provider=settings.tts_provider, executable=settings.piper_executable,
                model=(settings.chatterbox_reference_audio
                       if settings.tts_provider == "chatterbox" else settings.piper_model),
                config=settings.piper_config,
                length_scale=settings.piper_length_scale,
                sentence_silence=settings.piper_sentence_silence, language=body.language,
                timeout_s=600,
            ))
            inspect_wav(output)
            if output.stat().st_size > 20 * 1024 * 1024:
                raise ValueError("voice preview exceeds size limit")
            data = output.read_bytes()
    except (GenerationConfigError, ValidationError, TTSError, ValueError, OSError) as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc
    return Response(content=data, media_type="audio/wav", headers={"Cache-Control": "no-store"})


# ─── User-installable narration voices ───────────────────────────────────────

#: Upper bound for an uploaded Piper model file (voices are 8–200 MB in
#: practice; anything bigger is a mistake, not a voice).
_MAX_VOICE_MODEL_BYTES = 1 << 30


def _safe_voice_name(raw: str | None, *, expected: str | None = None) -> str:
    """Sanitise an uploaded voice filename to a safe basename."""
    name = Path(raw or "").name.strip()
    name = "".join(c for c in name if c.isprintable())[:200]
    if not name or name.startswith("."):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "invalid voice file name")
    if expected is not None and name != expected:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            f"config file must be named {expected!r} to match the model",
        )
    return name


async def _write_upload_limited(upload: UploadFile, dest: Path, limit: int) -> int:
    """Stream an upload to ``dest.part`` (atomic rename after), capped."""
    tmp = dest.with_suffix(dest.suffix + ".part")
    written = 0
    try:
        with tmp.open("wb") as fh:
            while chunk := await upload.read(1 << 20):
                written += len(chunk)
                if written > limit:
                    raise HTTPException(
                        status.HTTP_422_UNPROCESSABLE_ENTITY,
                        f"voice file exceeds {_MAX_VOICE_MODEL_BYTES} bytes",
                    )
                fh.write(chunk)
        os.replace(tmp, dest)
    finally:
        tmp.unlink(missing_ok=True)
    return written


#: FastAPI metadata lives at module scope so the defaults are singletons
#: (ruff B008: no function calls in argument defaults).
_VOICE_MODEL_FILE = File(..., description="Piper voice model (*.onnx)")
_VOICE_CONFIG_FILE = File(
    default=None,
    description="matching *.onnx.json sidecar (required for correct phonemization; recommended)",
)


@router.post("/render/voices", response_model=VoiceSchema, status_code=status.HTTP_201_CREATED)
async def add_render_voice(
    model_file: UploadFile = _VOICE_MODEL_FILE,
    config_file: UploadFile | None = _VOICE_CONFIG_FILE,
    replace: bool = False,
) -> VoiceSchema:
    """Install a user-provided Piper voice.

    The pair lands in ``piper_voices_dir`` and immediately appears in
    ``GET /render/voices`` / the generation form. Names are sanitised to
    basenames, extensions are allow-listed, the sidecar must parse and match
    the model name, and an existing voice is only overwritten with
    ``replace=true``. Server paths are never echoed back.
    """
    if _settings is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "settings not ready")
    from ..generation import available_voices

    model_name = _safe_voice_name(model_file.filename)
    if not model_name.endswith(".onnx"):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY, "voice model must be a *.onnx file"
        )
    voice_id = model_name[: -len(".onnx")]
    root = _settings.piper_voices_dir
    if not root.is_absolute():
        root = Path.cwd() / root
    root.mkdir(parents=True, exist_ok=True)
    model_path = root / model_name
    sidecar_path = root / f"{voice_id}.onnx.json"
    if (model_path.exists() or sidecar_path.exists()) and not replace:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            f"voice {voice_id!r} is already installed; re-upload with replace=true to overwrite",
        )

    written_paths: list[Path] = []
    try:
        size = await _write_upload_limited(model_file, model_path, _MAX_VOICE_MODEL_BYTES)
        written_paths.append(model_path)
        if size < 1024:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY, "voice model is empty or truncated"
            )
        if config_file is not None and config_file.filename:
            _safe_voice_name(config_file.filename, expected=f"{voice_id}.onnx.json")
            raw = await config_file.read(4 << 20)
            try:
                json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, ValueError) as exc:
                raise HTTPException(
                    status.HTTP_422_UNPROCESSABLE_ENTITY, "voice config sidecar is not valid JSON"
                ) from exc
            sidecar_path.write_bytes(raw)
            written_paths.append(sidecar_path)
    except HTTPException:
        for path in written_paths:
            path.unlink(missing_ok=True)
        raise

    for voice in available_voices(_settings):
        if voice.id == voice_id:
            return VoiceSchema(
                id=voice.id,
                label=voice.label,
                is_default=voice.is_default,
                language=voice.language,
                quality=voice.quality,
            )
    raise HTTPException(
        status.HTTP_500_INTERNAL_SERVER_ERROR, "voice was stored but is not loadable"
    )


@router.get("/generation/config-options")
def generation_config_options() -> dict[str, Any]:
    """Everything the Generate Short / New batch form needs in one call:
    the style presets, the narration voices, and the EFFECTIVE server
    defaults the form pre-fills with (so the form always mirrors reality)."""
    if _settings is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "settings not ready")
    from ..generation import GenerationConfig, available_voices, language_label

    s = _settings
    voices = available_voices(s)
    default_voice_info = next((v for v in voices if v.is_default), None)
    default_voice = default_voice_info.id if default_voice_info else ""
    default_speech_rate = (
        1.0 if default_voice_info and default_voice_info.provider == "chatterbox"
        else round(1.0 / s.piper_length_scale, 3) if s.piper_length_scale else 1.0
    )
    presets = []
    for p in PRESETS.values():
        presets.append(
            {
                "name": p.name,
                "version": p.version,
                "layout": p.layout.value,
                "caption_enabled": p.caption_profile.enabled,
                "source_volume": p.audio_mix.source_volume,
                "narration_volume": p.audio_mix.narration_volume,
                "ducking": p.audio_mix.ducking,
            }
        )
    langs = sorted({
        language
        for voice in voices
        for language in (voice.supported_languages or [voice.language])
        if language
    } | {"en"})
    languages = [{"code": c, "label": language_label(c)} for c in langs]

    logo_file = Path(getattr(s, "branding_dir", Path("storage/branding"))) / "logo.png"
    channel_title = "Harsh Gaming"
    if _db is not None:
        try:
            from ..db.repos import YouTubeConnectionRepository

            conn = YouTubeConnectionRepository(_db).get()
            if conn and conn.get("channel_title"):
                channel_title = str(conn["channel_title"])
        except Exception:
            pass

    cfg_file = Path(getattr(s, "branding_dir", Path("storage/branding"))) / "branding.json"
    b_cfg = {}
    if cfg_file.is_file():
        with contextlib.suppress(Exception):
            b_cfg = json.loads(cfg_file.read_text(encoding="utf-8"))

    default_wm_op = float(b_cfg.get("opacity", s.watermark_opacity))
    default_wm_x = int(b_cfg.get("x", getattr(s, "watermark_x", 12)))
    default_wm_y = int(b_cfg.get("y", getattr(s, "watermark_y", 663)))
    default_wm_w = int(b_cfg.get("w", getattr(s, "watermark_width", 140)))

    return {
        "profiles": presets,
        "voices": [v.model_dump() for v in voices],
        "languages": languages,
        "branding": {
            "logo_exists": logo_file.is_file(),
            "logo_url": "/branding/logo/file" if logo_file.is_file() else "",
            "channel_title": channel_title,
            "default_opacity": default_wm_op,
            "default_x": default_wm_x,
            "default_y": default_wm_y,
            "default_w": default_wm_w,
        },
        "defaults": {
            "min_duration_s": s.candidate_min_duration_s,
            "max_duration_s": s.candidate_max_duration_s,
            "render_profile": s.render_profile or "",
            "render_framing": s.render_framing,
            "render_encoder": s.render_encoder,
            "captions_enabled": (profile_from_settings(s).caption_profile.enabled),
            "narration_voice": default_voice,
            "speech_rate": default_speech_rate,
            "tone": "",
            "custom_instruction": "",
            "source_audio_volume": s.source_audio_volume,
            "narration_audio_volume": s.narration_audio_volume,
            "ai_director_enabled": s.ai_director_enabled,
            "output_language": "en",
            "bg_template_id": s.bg_template_id or "",
            "bg_window_x": s.bg_window_x if s.bg_window_x is not None else 0,
            "bg_window_y": s.bg_window_y if s.bg_window_y is not None else 656,
            "bg_window_w": s.bg_window_w if s.bg_window_w is not None else 1080,
            "bg_window_h": s.bg_window_h if s.bg_window_h is not None else 608,
            "watermark_enabled": s.watermark_enabled or logo_file.is_file(),
            "watermark_opacity": default_wm_op,
            "watermark_x": default_wm_x,
            "watermark_y": default_wm_y,
            "watermark_w": default_wm_w,
            "hook_headline": "",
            "hook_headline_duration_s": None,
            "hook_x": 540,
            "hook_y": 154,
            "generate_hindi_companion": True,
            "bilingual_metadata": False,
            "caption_y": 1420,
            "series_badge": "",
            "series_badge_x": 65,
            "series_badge_y": 154,
            "production_style": "",
            "narration_preference": "narrated",
            "bgm_track": "",
            "bgm_volume": 0.12,
            "anti_copyright_shield": True,
            "zoom_scale": 1.0,
            "zoom_effect": False,
            "color_grade_enabled": False,
        },
        "limits": GenerationConfig().model_dump(),  # field inventory
    }


@router.get("/settings/render")
def effective_render_settings() -> dict[str, Any]:
    """The EFFECTIVE render configuration (no secrets, ever)."""
    if _settings is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "settings not ready")
    profile = profile_from_settings(_settings)
    from ..render.safe_zones import safe_zones_for

    return {
        "profile_name": profile.name,
        "profile_version": profile.version,
        "named_preset_selected": bool(_settings.render_profile),
        "layout": profile.layout.value,
        "canvas": f"{profile.width}x{profile.height}",
        "fps": profile.fps,
        "video_codec": profile.video_codec,
        "audio_codec": profile.audio_codec,
        "crf": profile.crf,
        "preset": profile.preset,
        "encoder_policy": profile.encoder_policy.value,
        "captions": profile.caption_profile.enabled,
        "audio_mix": {
            "source_volume": profile.audio_mix.source_volume,
            "narration_volume": profile.audio_mix.narration_volume,
        },
        "safe_zones": safe_zones_for(profile).as_dict(),
    }


# ─── Preview (NON-authoritative) ─────────────────────────────────────────────


@router.get("/shorts/{short_id}/preview")
def short_preview(short_id: str) -> FileResponse:
    """Fast low-resolution preview of a short. NOT a pipeline artifact:
    never validated, never reusable as the real render, purely a look-check.
    Cached on disk per (source, range, profile) fingerprint.
    """
    from pathlib import Path

    from ..db.repos import ArtifactRepository, CandidateRepository
    from ..media.ffmpeg import FFmpegService
    from ..media.hashing import stable_fingerprint
    from ..render.preview import render_preview
    from ..render.vertical import RenderError

    db = _require_db()
    if _settings is None or _storage is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "not ready")
    short = ShortRepository(db).get(short_id)
    if short is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "short not found")
    candidate = CandidateRepository(db).get(short["candidate_id"])
    source = SourceVideoRepository(db).get(short["source_id"])
    if candidate is None or source is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "candidate/source missing")
    from ..pipeline.shorts import _apply_boundary_refinement

    candidate = _apply_boundary_refinement(candidate, short)
    source_path = Path(source.storage_path or "")
    if not source_path.is_file():
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "source video is not imported yet — import it before previewing",
        )

    profile = profile_from_settings(_settings)
    # Captions only if they already exist (preview never triggers generation)
    cap_raw = (short.get("meta") or {}).get("captions")
    # Legacy rows may hold a bare "burned" string here (pre-Phase-14 render
    # overwrite); only a mapping carries the ASS sidecar path.
    cap_meta: dict[str, object] = cap_raw if isinstance(cap_raw, dict) else {}
    ass_path: Path | None = None
    ass_val = cap_meta.get("ass_path")
    if profile.caption_profile.enabled and isinstance(ass_val, str) and ass_val:
        p = Path(ass_val)
        ass_path = p if p.is_file() else None
    # Audio mix only if already composed (preview never runs pipeline stages)
    mix_path: Path | None = None
    if short.get("audio_fingerprint"):
        art = ArtifactRepository(db).latest_for_source(short["source_id"], "audio-mix")
        if (
            art
            and art.meta.get("fingerprint") == short["audio_fingerprint"]
            and art.storage_path
            and Path(art.storage_path).is_file()
        ):
            mix_path = Path(art.storage_path)

    preview_fp = stable_fingerprint(
        {
            "source_sha256": source.sha256,
            "range": [candidate.start_s, candidate.end_s],
            "profile": profile.identity_payload(),
            "captions": cap_meta.get("fingerprint") if ass_path else None,
            "audio": "mix" if mix_path else "none",
        }
    )
    paths = _storage.project_paths(short["project_id"])
    out = paths.renders / f"short_{short_id}_preview.mp4"
    fp_sidecar = out.with_name(out.name + ".fp")
    if out.is_file() and fp_sidecar.is_file() and fp_sidecar.read_text().strip() == preview_fp:
        return FileResponse(out, media_type="video/mp4")

    try:
        render_preview(
            FFmpegService.from_settings(_settings),
            profile=profile,
            source_path=source_path,
            start_s=candidate.start_s,
            end_s=candidate.end_s,
            audio_wav=mix_path,
            out_path=out,
            subtitle_ass_path=ass_path,
            subtitle_font_dir=_settings.caption_font_dir or None,
        )
    except RenderError as exc:
        raise HTTPException(
            status.HTTP_500_INTERNAL_SERVER_ERROR, f"preview failed: {exc}"
        ) from exc
    fp_sidecar.write_text(preview_fp)
    return FileResponse(out, media_type="video/mp4")


# ---------------------------------------------------------------------------
# Background Music (BGM) Library & Anti-Copyright Audio Endpoints
# ---------------------------------------------------------------------------


@router.get("/music/catalog")
def list_music_catalog() -> dict[str, Any]:
    """List curated online and locally cached royalty-free BGM tracks."""
    from ..audio.bgm_library import BGMLibrary

    lib = BGMLibrary()
    tracks = lib.list_tracks()
    return {
        "tracks": tracks,
        "curated": [t for t in tracks if not t.get("is_custom")],
        "custom": [t for t in tracks if t.get("is_custom")],
        "count": len(tracks),
    }


@router.post("/music/upload")
async def upload_music_track(
    file: Annotated[UploadFile, File()],
    attribution: Annotated[str, Form(max_length=2000)] = "",
    mood: Annotated[BGMMood, Form()] = "suspense",
) -> dict[str, Any]:
    """Upload custom royalty-free music track into the local library."""
    if not file.filename:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Filename required")
    ext = Path(file.filename).suffix.lower()
    if ext not in (".mp3", ".wav", ".ogg", ".aac", ".m4a", ".flac"):
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"Unsupported audio format {ext}. Allowed: .mp3, .wav, .ogg, .aac, .m4a, .flac",
        )
    content = await file.read()
    if len(content) > 50 * 1024 * 1024:
        raise HTTPException(
            status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "Audio file exceeds 50MB limit"
        )
    if len(content) < 1024:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Audio file is too small or empty")

    from ..audio.bgm_library import BGMLibrary

    lib = BGMLibrary()
    track_info = lib.add_custom_track(content, file.filename, mood=mood, attribution=attribution)
    return {"track": track_info.__dict__}


@router.post("/music/download/{track_id}")
def download_music_track(track_id: str) -> dict[str, Any]:
    """Download and cache an online royalty-free track locally."""
    from ..audio.bgm_library import BGMLibrary

    lib = BGMLibrary()
    local_path = lib.ensure_track_available(track_id)
    track = lib.get_track(track_id)
    return {
        "track_id": track_id,
        "downloaded": True,
        "local_path": str(local_path.resolve()),
        "file_size_bytes": local_path.stat().st_size if local_path.is_file() else 0,
        "title": track.title if track else track_id,
    }


@router.get("/music/stream/{track_id}")
def stream_music_track(track_id: str) -> FileResponse:
    """Stream audio track for in-browser preview player."""
    from ..audio.bgm_library import BGMLibrary

    lib = BGMLibrary()
    track = lib.get_track(track_id)
    if not track:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Track {track_id} not found")
    local_path = lib.ensure_track_available(track_id)
    if not local_path.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Track audio file not available")

    ext = local_path.suffix.lower()
    media_type = "audio/mpeg" if ext == ".mp3" else "audio/wav" if ext == ".wav" else "audio/ogg"
    return FileResponse(local_path, media_type=media_type)
