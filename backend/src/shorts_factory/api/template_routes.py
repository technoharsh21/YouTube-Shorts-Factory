"""Custom Background Template API routes.

Allows creators to upload, list, preview, and delete custom background frames
(static images, animated GIFs, or looping videos) for video framing.
"""

from __future__ import annotations

import re
import shutil
import uuid
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, File, Form, HTTPException, UploadFile, status
from fastapi.responses import FileResponse

from ..config import Settings
from ..db.database import Database
from ..db.repos import BackgroundTemplate, BackgroundTemplateRepository
from ..logging_setup import get_logger
from ..media.ffmpeg import FFmpegError, FFmpegService
from ..storage.layout import StorageLayout

log = get_logger("api.templates")

router = APIRouter(prefix="/templates", tags=["templates"])

_db: Database | None = None
_storage: StorageLayout | None = None
_settings: Settings | None = None
_repo: BackgroundTemplateRepository | None = None
_ffmpeg: FFmpegService | None = None

ALLOWED_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
ALLOWED_GIF_EXTS = {".gif"}
ALLOWED_VIDEO_EXTS = {".mp4", ".webm", ".mov"}
ALLOWED_EXTS = ALLOWED_IMAGE_EXTS | ALLOWED_GIF_EXTS | ALLOWED_VIDEO_EXTS

_SAFE_FILENAME = re.compile(r"[^A-Za-z0-9._-]")


def _sanitize_filename(name: str) -> str:
    cleaned = _SAFE_FILENAME.sub("_", name)
    return cleaned[:100] or "template"


def init_template_routes(
    db: Database,
    storage: StorageLayout,
    settings: Settings,
) -> None:
    global _db, _storage, _settings, _repo, _ffmpeg
    _db = db
    _storage = storage
    _settings = settings
    _repo = BackgroundTemplateRepository(db)
    _ffmpeg = FFmpegService.from_settings(settings)


def _get_services() -> tuple[BackgroundTemplateRepository, StorageLayout, FFmpegService]:
    if _repo is None or _storage is None or _ffmpeg is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Template service not initialized",
        )
    return _repo, _storage, _ffmpeg


def _detect_media_type(suffix: str) -> str:
    s = suffix.lower()
    if s in ALLOWED_GIF_EXTS:
        return "gif"
    if s in ALLOWED_VIDEO_EXTS:
        return "video"
    if s in ALLOWED_IMAGE_EXTS:
        return "image"
    raise ValueError(f"unsupported extension {suffix}")


def _detect_alpha(path: Path, media_info: Any) -> bool:
    """Detect if image or video has an alpha/transparency channel."""
    # Check probed stream pixel format
    video_stream = getattr(media_info, "video", None)
    if video_stream and video_stream.pix_fmt:
        pix = video_stream.pix_fmt.lower()
        if any(
            token in pix
            for token in ("alpha", "rgba", "bgra", "argb", "abgr", "yuva", "gbrap", "pal8")
        ):
            return True
    return False


@router.get("")
def list_templates() -> dict[str, Any]:
    """List all available custom background frame templates."""
    repo, _, _ = _get_services()
    templates = repo.list()
    return {"templates": [_template_response(t) for t in templates]}


def _template_response(template: BackgroundTemplate) -> dict[str, Any]:
    return {
        **template.to_dict(),
        "file_url": f"/templates/{template.id}/file",
        "thumbnail_url": f"/templates/{template.id}/thumbnail",
    }


@router.post("/upload")
async def upload_template(
    file: Annotated[UploadFile, File()],
    name: str | None = Form(None),
    window_x: int = Form(0),
    window_y: int = Form(656),
    window_w: int = Form(1080),
    window_h: int = Form(608),
) -> dict[str, Any]:
    """Upload a custom background template (PNG/JPG image, GIF, or MP4/WEBM video)."""
    repo, storage, ffmpeg = _get_services()

    orig_filename = file.filename or "template.png"
    suffix = Path(orig_filename).suffix.lower()
    if suffix not in ALLOWED_EXTS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported file type '{suffix}'. Allowed: {', '.join(sorted(ALLOWED_EXTS))}",
        )

    media_type = _detect_media_type(suffix)
    template_id = f"tpl_{uuid.uuid4().hex[:12]}"
    clean_name = _sanitize_filename(orig_filename)
    dest_filename = f"{template_id}_{clean_name}"
    dest_path = storage.templates_dir / dest_filename
    thumb_path: Path | None = storage.templates_dir / f"{template_id}_thumb.png"

    # Save incoming stream
    try:
        with dest_path.open("wb") as out_f:
            shutil.copyfileobj(file.file, out_f)
    except Exception as exc:
        if dest_path.is_file():
            dest_path.unlink()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to save uploaded file: {exc}",
        ) from exc
    finally:
        await file.close()

    # Probe media dimensions
    try:
        info = ffmpeg.probe(dest_path)
    except FFmpegError as exc:
        if dest_path.is_file():
            dest_path.unlink()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid or unreadable media file: {exc}",
        ) from exc

    video = info.video
    if video is None or not video.width or not video.height:
        if dest_path.is_file():
            dest_path.unlink()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Media file does not contain a valid visual video or image stream",
        )

    width = video.width
    height = video.height
    has_alpha = _detect_alpha(dest_path, info)

    # Generate 270x480 preview thumbnail
    try:
        if media_type in ("video", "gif"):
            ffmpeg.run(
                ffmpeg.ffmpeg_path,
                [
                    "-y",
                    "-ss",
                    "0.05",
                    "-i",
                    str(dest_path),
                    "-vframes",
                    "1",
                    "-vf",
                    "scale=270:480:force_original_aspect_ratio=increase,crop=270:480",
                    str(thumb_path),
                ],
                timeout_s=30.0,
            )
        else:
            ffmpeg.run(
                ffmpeg.ffmpeg_path,
                [
                    "-y",
                    "-i",
                    str(dest_path),
                    "-vf",
                    "scale=270:480:force_original_aspect_ratio=increase,crop=270:480",
                    str(thumb_path),
                ],
                timeout_s=30.0,
            )
    except Exception as exc:
        log.warning("failed to generate template thumbnail: %s", exc)
        thumb_path = None

    display_name = (name or Path(orig_filename).stem or "Custom Template").strip()
    file_size = dest_path.stat().st_size

    template = repo.create(
        template_id=template_id,
        name=display_name,
        media_type=media_type,
        filename=dest_filename,
        storage_path=str(dest_path),
        width=width,
        height=height,
        has_alpha=has_alpha,
        window_x=window_x,
        window_y=window_y,
        window_w=window_w,
        window_h=window_h,
        thumbnail_path=str(thumb_path) if thumb_path and thumb_path.is_file() else None,
        file_size_bytes=file_size,
    )

    log.info(
        "custom background template uploaded",
        extra={"context": {"template_id": template_id, "media_type": media_type}},
    )
    return _template_response(template)


@router.get("/{template_id}")
def get_template(template_id: str) -> dict[str, Any]:
    """Get metadata for a specific template."""
    repo, _, _ = _get_services()
    t = repo.get(template_id)
    if t is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Template not found")
    return _template_response(t)


@router.get("/{template_id}/file")
def get_template_file(template_id: str) -> FileResponse:
    """Stream the raw background template asset (image, GIF, or video)."""
    repo, _, _ = _get_services()
    t = repo.get(template_id)
    if t is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Template not found")
    path = Path(t.storage_path)
    if not path.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Template file missing on disk"
        )
    media_type = (
        "image/png"
        if t.filename.endswith(".png")
        else "image/gif"
        if t.media_type == "gif"
        else "video/mp4"
    )
    return FileResponse(path, media_type=media_type, filename=t.filename)


@router.get("/{template_id}/thumbnail")
def get_template_thumbnail(template_id: str) -> FileResponse:
    """Get the preview thumbnail for the template."""
    repo, _, _ = _get_services()
    t = repo.get(template_id)
    if t is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Template not found")
    if t.thumbnail_path and Path(t.thumbnail_path).is_file():
        return FileResponse(Path(t.thumbnail_path), media_type="image/png")
    # Fallback to main file if image
    path = Path(t.storage_path)
    if path.is_file() and t.media_type == "image":
        return FileResponse(path, media_type="image/png")
    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Thumbnail not available")


@router.delete("/{template_id}")
def delete_template(template_id: str) -> dict[str, Any]:
    """Delete a custom background template."""
    repo, _, _ = _get_services()
    t = repo.get(template_id)
    if t is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Template not found")

    # Unlink files safely
    for p_str in (t.storage_path, t.thumbnail_path):
        if p_str:
            p = Path(p_str)
            if p.is_file():
                try:
                    p.unlink()
                except OSError as exc:
                    log.warning("failed to delete template file %s: %s", p_str, exc)

    repo.delete(template_id)
    log.info("custom background template deleted", extra={"context": {"template_id": template_id}})
    return {"ok": True, "deleted_id": template_id}
