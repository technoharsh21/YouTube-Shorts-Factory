"""Channel Branding and Watermark API routes.

Provides endpoints to manage channel branding assets (storage/branding/logo.png)
and watermarking options for transformative video composition.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, File, HTTPException, UploadFile, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from ..config import Settings
from ..db.database import Database
from ..db.repos import YouTubeConnectionRepository
from ..logging_setup import get_logger
from ..media.ffmpeg import FFmpegService

log = get_logger("api.branding")

router = APIRouter(prefix="/branding", tags=["branding"])

_db: Database | None = None
_settings: Settings | None = None
_ffmpeg: FFmpegService | None = None

ALLOWED_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}


def init_branding_routes(
    db: Database,
    settings: Settings,
) -> None:
    global _db, _settings, _ffmpeg
    _db = db
    _settings = settings
    _ffmpeg = FFmpegService.from_settings(settings)


def _get_channel_title() -> str:
    """Return the connected YouTube channel title or fallback."""
    if _db is not None:
        try:
            repo = YouTubeConnectionRepository(_db)
            conn = repo.get()
            if conn and conn.get("channel_title"):
                return str(conn["channel_title"])
        except Exception as exc:
            log.debug("failed to fetch channel title from db: %s", exc)
    return "Harsh Gaming"


def _get_logo_path(settings: Settings) -> Path:
    branding_dir = Path(getattr(settings, "branding_dir", Path("storage/branding")))
    branding_dir.mkdir(parents=True, exist_ok=True)
    return branding_dir / "logo.png"


def _load_branding_config(settings: Settings) -> dict[str, Any]:
    cfg_file = _get_logo_path(settings).with_name("branding.json")
    if cfg_file.is_file():
        try:
            value = json.loads(cfg_file.read_text(encoding="utf-8"))
            return value if isinstance(value, dict) else {}
        except Exception:
            pass
    return {}


def _save_branding_config(settings: Settings, data: dict[str, Any]) -> None:
    cfg_file = _get_logo_path(settings).with_name("branding.json")
    cfg_file.write_text(json.dumps(data, indent=2), encoding="utf-8")


class BrandingPositionUpdate(BaseModel):
    x: int = Field(ge=0, le=1920)
    y: int = Field(ge=0, le=1920)
    w: int = Field(default=140, ge=20, le=1080)
    opacity: float = Field(default=0.6, ge=0.05, le=1.0)


@router.get("/logo")
def get_branding_logo() -> dict[str, Any]:
    """Return current branding watermark status and metadata."""
    if _settings is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Branding service not ready",
        )
    logo_path = _get_logo_path(_settings)
    channel_name = _get_channel_title()
    exists = logo_path.is_file()
    size_bytes = logo_path.stat().st_size if exists else 0

    cfg = _load_branding_config(_settings)
    default_opacity = cfg.get("opacity", getattr(_settings, "watermark_opacity", 0.6))
    default_x = cfg.get("x", getattr(_settings, "watermark_x", 60))
    default_y = cfg.get("y", getattr(_settings, "watermark_y", 130))
    default_w = cfg.get("w", getattr(_settings, "watermark_width", 140))

    return {
        "exists": exists,
        "filename": logo_path.name,
        "path": str(logo_path),
        "url": "/branding/logo/file" if exists else None,
        "channel_name": channel_name,
        "size_bytes": size_bytes,
        "default_opacity": default_opacity,
        "default_x": default_x,
        "default_y": default_y,
        "default_w": default_w,
    }


@router.post("/logo/position")
def update_branding_position(payload: BrandingPositionUpdate) -> dict[str, Any]:
    """Save custom default branding watermark position and dimensions."""
    if _settings is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Branding service not ready",
        )
    cfg = _load_branding_config(_settings)
    cfg["x"] = payload.x
    cfg["y"] = payload.y
    cfg["w"] = payload.w
    cfg["opacity"] = payload.opacity
    _save_branding_config(_settings, cfg)
    log.info(
        "branding position updated: x=%d y=%d w=%d opacity=%.2f",
        payload.x,
        payload.y,
        payload.w,
        payload.opacity,
    )
    return get_branding_logo()


@router.get("/logo/file")
def get_branding_logo_file() -> FileResponse:
    """Serve the raw branding logo image file."""
    if _settings is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Branding service not ready",
        )
    logo_path = _get_logo_path(_settings)
    if not logo_path.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No branding logo found in storage/branding/logo.png",
        )
    return FileResponse(
        logo_path,
        media_type="image/png",
        headers={"Cache-Control": "no-cache, must-revalidate"},
    )


@router.post("/logo")
async def upload_branding_logo(
    file: Annotated[UploadFile, File()],
) -> dict[str, Any]:
    """Upload or replace the channel branding logo (storage/branding/logo.png)."""
    if _settings is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Branding service not ready",
        )
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in ALLOWED_IMAGE_EXTS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported image type '{suffix}'. Allowed: {sorted(ALLOWED_IMAGE_EXTS)}",
        )

    logo_path = _get_logo_path(_settings)
    temp_dest = logo_path.with_name(f"logo_upload_tmp{suffix}")
    png_dest = logo_path.with_name("logo_converted_tmp.png")
    try:
        with open(temp_dest, "wb") as buf:
            shutil.copyfileobj(file.file, buf)

        # PNG files are saved directly; other formats (jpg, webp) are converted via FFmpeg
        if suffix == ".png":
            temp_dest.replace(logo_path)
        elif _ffmpeg is not None:
            _ffmpeg.run(
                _ffmpeg.ffmpeg_path,
                [
                    "-y",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-i",
                    str(temp_dest),
                    "-frames:v",
                    "1",
                    "-update",
                    "1",
                    "-f",
                    "image2",
                    "-c:v",
                    "png",
                    str(png_dest),
                ],
                30.0,
            )
            png_dest.replace(logo_path)
        else:
            temp_dest.replace(logo_path)
    except Exception as exc:
        temp_dest.unlink(missing_ok=True)
        png_dest.unlink(missing_ok=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to save logo: {exc}",
        ) from exc
    finally:
        temp_dest.unlink(missing_ok=True)
        png_dest.unlink(missing_ok=True)

    log.info("branding logo updated: %s (%d bytes)", logo_path, logo_path.stat().st_size)
    return get_branding_logo()


@router.delete("/logo")
def delete_branding_logo() -> dict[str, Any]:
    """Delete the branding logo from storage."""
    if _settings is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Branding service not ready",
        )
    logo_path = _get_logo_path(_settings)
    if logo_path.is_file():
        logo_path.unlink()
        log.info("branding logo deleted: %s", logo_path)
    return {"ok": True, "message": "Branding logo deleted"}


@router.post("/logo/reset-default")
def generate_default_logo() -> dict[str, Any]:
    """Generate a clean default starter logo badge for the channel."""
    if _settings is None or _ffmpeg is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Branding service not ready",
        )
    logo_path = _get_logo_path(_settings)
    channel_name = _get_channel_title()
    clean_text = channel_name.replace("'", "").replace(":", " -")[:24]

    part = logo_path.with_name("logo_default_tmp.png")
    try:
        _ffmpeg.run(
            _ffmpeg.ffmpeg_path,
            [
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                "color=c=black@0.0:s=400x120,format=rgba",
                "-vf",
                f"drawtext=text='{clean_text}':fontcolor=white:fontsize=36:x=(w-text_w)/2:y=(h-text_h)/2:box=1:boxcolor=black@0.55:boxborderw=14",
                "-frames:v",
                "1",
                "-update",
                "1",
                "-f",
                "image2",
                "-c:v",
                "png",
                str(part),
            ],
            30.0,
        )
        part.replace(logo_path)
    except Exception as exc:
        part.unlink(missing_ok=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to generate starter logo: {exc}",
        ) from exc
    finally:
        part.unlink(missing_ok=True)

    return get_branding_logo()
