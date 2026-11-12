"""Global, validated transition overlay library."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import APIRouter, File, Form, HTTPException, UploadFile, status
from fastapi.responses import FileResponse

from ..config import Settings
from ..db.database import Database
from ..db.repos import TransitionAsset, TransitionAssetRepository
from ..media.ffmpeg import FFmpegError, FFmpegService
from ..media.hashing import sha256_file
from ..storage.layout import StorageLayout
from ..transitions.planner import BUILTIN_TRANSITIONS

router = APIRouter(prefix="/transitions", tags=["transitions"])

_repo: TransitionAssetRepository | None = None
_storage: StorageLayout | None = None
_settings: Settings | None = None
_ffmpeg: FFmpegService | None = None
_db: Database | None = None

ALLOWED_EXTENSIONS = {".webm", ".mov"}
ALPHA_PIX_FMT_MARKERS = ("rgba", "bgra", "argb", "abgr", "yuva", "gbrap")


def init_transition_routes(db: Database, storage: StorageLayout, settings: Settings) -> None:
    global _repo, _storage, _settings, _ffmpeg, _db
    _db = db
    _repo = TransitionAssetRepository(db)
    _storage = storage
    _settings = settings
    _ffmpeg = FFmpegService.from_settings(settings)


def _services() -> tuple[TransitionAssetRepository, StorageLayout, Settings, FFmpegService]:
    if _repo is None or _storage is None or _settings is None or _ffmpeg is None:
        raise HTTPException(status_code=503, detail="Transition service not initialized")
    return _repo, _storage, _settings, _ffmpeg


def _response(asset: TransitionAsset) -> dict[str, Any]:
    return {**asset.to_dict(), "file_url": f"/transitions/{asset.id}/file"}


@router.get("")
def list_transitions() -> dict[str, Any]:
    repo, _, settings, _ = _services()
    return {
        "enabled": settings.transitions_enabled,
        "intensity": settings.transition_intensity,
        "builtins": [
            {"id": name, "name": label, "category": "builtin"}
            for name, label in BUILTIN_TRANSITIONS.items()
        ],
        "assets": [_response(asset) for asset in repo.list()],
    }


@router.get("/demo/{transition_id}")
def transition_demo(transition_id: str) -> FileResponse:
    """Render an allowlisted transition with the same FFmpeg xfade as Shorts."""
    _, storage, _, ffmpeg = _services()
    if transition_id not in BUILTIN_TRANSITIONS:
        raise HTTPException(status_code=404, detail="Unknown transition")
    from ..render.vertical import TRANSITION_DURATION_S, _xfade_expr

    directory = storage.temp_dir / "transition-demos"
    directory.mkdir(parents=True, exist_ok=True)
    destination = directory / f"{transition_id}-v1.mp4"
    if not destination.is_file():
        temporary = directory / f"{transition_id}-{uuid.uuid4().hex}.mp4"
        try:
            ffmpeg.run(ffmpeg.ffmpeg_path, [
                "-hide_banner", "-loglevel", "error", "-y", "-filter_complex_threads", "1",
                "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=24:duration=1.5",
                "-f", "lavfi", "-i", "smptebars=size=320x180:rate=24:duration=1.5",
                "-filter_complex", f"[0:v]settb=AVTB,setpts=PTS-STARTPTS[a];"
                f"[1:v]settb=AVTB,setpts=PTS-STARTPTS[b];"
                f"[a][b]xfade=transition={_xfade_expr(transition_id)}:"
                f"duration={TRANSITION_DURATION_S}:offset=1[v]",
                "-map", "[v]", "-an", "-c:v", "libx264", "-preset", "ultrafast",
                "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(temporary),
            ], 30)
            temporary.replace(destination)
        except FFmpegError as exc:
            raise HTTPException(status_code=503, detail="Transition preview unavailable") from exc
        finally:
            temporary.unlink(missing_ok=True)
    return FileResponse(destination, media_type="video/mp4")


@router.post("/upload")
async def upload_transition(
    file: Annotated[UploadFile, File()],
    name: str | None = Form(None),
    category: Literal["action", "soft", "neutral"] = Form("neutral"),
) -> dict[str, Any]:
    repo, storage, settings, ffmpeg = _services()
    if len(repo.list()) >= settings.transition_max_assets:
        raise HTTPException(status_code=409, detail="Transition asset limit reached")
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in ALLOWED_EXTENSIONS:
        raise HTTPException(status_code=400, detail="Only alpha WEBM and MOV files are allowed")

    asset_id = f"tx_{uuid.uuid4().hex[:16]}"
    filename = f"{asset_id}{suffix}"
    destination = storage.transitions_dir / filename
    size = 0
    try:
        with destination.open("wb") as output:
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > settings.transition_upload_max_bytes:
                    raise HTTPException(status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                                        detail="Transition file exceeds upload limit")
                output.write(chunk)
    except Exception:
        destination.unlink(missing_ok=True)
        raise
    finally:
        await file.close()

    try:
        info = ffmpeg.probe(destination)
        video = info.video
        if video is None:
            raise ValueError("no video stream")
        duration = float(info.duration_s or 0.0)
        if duration <= 0 or duration > settings.transition_asset_max_duration_s:
            raise ValueError(
                f"duration must be > 0 and <= {settings.transition_asset_max_duration_s}s")
        pix_fmt = str(video.pix_fmt or "").lower()
        if not video.has_alpha and not any(marker in pix_fmt for marker in ALPHA_PIX_FMT_MARKERS):
            raise ValueError("transition video must contain an alpha channel")
    except (FFmpegError, ValueError) as exc:
        destination.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail=f"Invalid transition media: {exc}") from exc

    asset = repo.create(
        id=asset_id,
        name=(name or Path(file.filename or "transition").stem).strip()[:100] or "Transition",
        category=category,
        filename=filename,
        storage_path=str(destination),
        width=video.width,
        height=video.height,
        duration_s=round(duration, 3),
        codec=video.codec,
        pix_fmt=pix_fmt,
        file_size_bytes=size,
        checksum_sha256=sha256_file(destination),
    )
    return _response(asset)


@router.get("/{asset_id}/file")
def transition_file(asset_id: str) -> FileResponse:
    repo, storage, _, _ = _services()
    asset = repo.get(asset_id)
    if asset is None:
        raise HTTPException(status_code=404, detail="Transition asset not found")
    path = Path(asset.storage_path).resolve()
    if not path.is_relative_to(storage.transitions_dir.resolve()) or not path.is_file():
        raise HTTPException(status_code=404, detail="Transition file missing")
    media_type = "video/webm" if path.suffix == ".webm" else "video/quicktime"
    return FileResponse(path, media_type=media_type)


@router.delete("/{asset_id}")
def delete_transition(asset_id: str) -> dict[str, Any]:
    repo, storage, _, _ = _services()
    assert _db is not None
    with _db.transaction():
        asset = repo.get(asset_id)
        if asset is None:
            raise HTTPException(status_code=404, detail="Transition asset not found")
        with _db.connect() as conn:
            referenced = conn.execute(
                "SELECT 1 FROM shorts, json_each(shorts.requirements_json, "
                "'$.generation.transition_selection') WHERE json_each.value = ? LIMIT 1",
                (asset_id,),
            ).fetchone()
            pending = conn.execute(
                "SELECT 1 FROM candidate_runs, json_each(candidate_runs.requirements_json, "
                "'$.transition_selection') WHERE json_each.value = ? LIMIT 1",
                (asset_id,),
            ).fetchone()
            effect_reference = conn.execute(
                "SELECT 1 FROM shorts, json_each(shorts.requirements_json, "
                "'$.generation.effect_selection') WHERE json_each.value = ? LIMIT 1",
                (asset_id,),
            ).fetchone()
            effect_pending = conn.execute(
                "SELECT 1 FROM candidate_runs, json_each(candidate_runs.requirements_json, "
                "'$.effect_selection') WHERE json_each.value = ? LIMIT 1",
                (asset_id,),
            ).fetchone()
        if referenced or pending or effect_reference or effect_pending:
            raise HTTPException(status_code=409, detail="Transition is used by a video or run")
        repo.delete(asset_id)
    path = Path(asset.storage_path).resolve()
    if path.is_relative_to(storage.transitions_dir.resolve()):
        path.unlink(missing_ok=True)
    return {"ok": True, "deleted_id": asset_id}
