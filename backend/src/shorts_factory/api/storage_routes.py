"""Storage management and disk cleanup routes."""

from __future__ import annotations

import logging
import shutil
from pathlib import Path

from fastapi import APIRouter, HTTPException, status

from ..config import Settings
from ..db.database import Database
from ..storage.layout import StorageLayout
from .schemas import (
    StorageCategoryStats,
    StorageCleanRequest,
    StorageCleanResponse,
    StorageStatsResponse,
)

log = logging.getLogger("api.storage")

router = APIRouter(prefix="/storage", tags=["storage"])

_db: Database | None = None
_storage: StorageLayout | None = None
_settings: Settings | None = None


def init_storage_routes(
    db: Database,
    storage: StorageLayout,
    settings: Settings,
) -> None:
    global _db, _storage, _settings
    _db = db
    _storage = storage
    _settings = settings


def _format_bytes(num_bytes: int) -> str:
    if num_bytes < 0:
        return "0 B"
    val = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if val < 1024.0:
            return f"{val:.1f} {unit}"
        val /= 1024.0
    return f"{val:.1f} PB"


def _category_stats(base_dir: Path, subfolder: str) -> tuple[int, int]:
    """Sum size and count of files in projects/*/<subfolder>."""
    total_bytes = 0
    file_count = 0
    if not base_dir.exists():
        return total_bytes, file_count
    for p in base_dir.iterdir():
        if not p.is_dir():
            continue
        target = p / subfolder
        if target.exists() and target.is_dir():
            for f in target.rglob("*"):
                if f.is_file():
                    try:
                        total_bytes += f.stat().st_size
                        file_count += 1
                    except OSError:
                        pass
    return total_bytes, file_count


@router.get("/stats", response_model=StorageStatsResponse)
def get_storage_stats() -> StorageStatsResponse:
    if _storage is None or _db is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="storage service not initialized",
        )

    media_root = _storage.media_root.resolve()
    temp_dir = _storage.temp_dir.resolve()

    try:
        disk = shutil.disk_usage(media_root)
        disk_total = disk.total
        disk_free = disk.free
        disk_used = disk.used
    except OSError:
        disk_total, disk_free, disk_used = 0, 0, 0

    disk_used_pct = round((disk_used / disk_total * 100.0), 1) if disk_total > 0 else 0.0

    projects_dir = media_root / "projects"

    # Category stats
    src_bytes, src_count = _category_stats(projects_dir, "source")
    # Also include root-level sources folder if present
    root_sources = media_root / "sources"
    if root_sources.exists() and root_sources.is_dir():
        for f in root_sources.rglob("*"):
            if f.is_file():
                try:
                    src_bytes += f.stat().st_size
                    src_count += 1
                except OSError:
                    pass

    render_bytes, render_count = _category_stats(projects_dir, "renders")
    narration_bytes, narration_count = _category_stats(projects_dir, "narration")
    analysis_bytes, analysis_count = _category_stats(projects_dir, "analysis")

    # Temp and scratch
    tmp_bytes, tmp_count = _category_stats(projects_dir, "tmp")
    if temp_dir.exists() and temp_dir.is_dir():
        for f in temp_dir.rglob("*"):
            if f.is_file():
                try:
                    tmp_bytes += f.stat().st_size
                    tmp_count += 1
                except OSError:
                    pass

    total_app_bytes = src_bytes + render_bytes + narration_bytes + analysis_bytes + tmp_bytes

    # Uploaded reclaimable shorts
    uploaded_reclaimable_bytes = 0
    uploaded_shorts_count = 0
    with _db.connect() as conn:
        rows = conn.execute(
            "SELECT s.id, s.output_path FROM shorts s"
            " JOIN youtube_upload u ON u.short_id = s.id"
            " WHERE u.status = 'uploaded' AND s.output_path IS NOT NULL"
        ).fetchall()
        for r in rows:
            path_str = r["output_path"]
            if path_str:
                p = Path(path_str)
                if p.is_file():
                    try:
                        uploaded_reclaimable_bytes += p.stat().st_size
                        uploaded_shorts_count += 1
                    except OSError:
                        pass

    return StorageStatsResponse(
        media_root=str(media_root),
        temp_dir=str(temp_dir),
        disk_total_bytes=disk_total,
        disk_free_bytes=disk_free,
        disk_total_human=_format_bytes(disk_total),
        disk_free_human=_format_bytes(disk_free),
        disk_used_pct=disk_used_pct,
        total_app_bytes=total_app_bytes,
        total_app_human=_format_bytes(total_app_bytes),
        sources=StorageCategoryStats(
            bytes=src_bytes, human_size=_format_bytes(src_bytes), file_count=src_count
        ),
        renders=StorageCategoryStats(
            bytes=render_bytes, human_size=_format_bytes(render_bytes), file_count=render_count
        ),
        narration=StorageCategoryStats(
            bytes=narration_bytes,
            human_size=_format_bytes(narration_bytes),
            file_count=narration_count,
        ),
        analysis=StorageCategoryStats(
            bytes=analysis_bytes,
            human_size=_format_bytes(analysis_bytes),
            file_count=analysis_count,
        ),
        temp_and_scratch=StorageCategoryStats(
            bytes=tmp_bytes, human_size=_format_bytes(tmp_bytes), file_count=tmp_count
        ),
        uploaded_reclaimable_bytes=uploaded_reclaimable_bytes,
        uploaded_reclaimable_human=_format_bytes(uploaded_reclaimable_bytes),
        uploaded_shorts_count=uploaded_shorts_count,
    )


@router.post("/clean", response_model=StorageCleanResponse)
def clean_storage(body: StorageCleanRequest) -> StorageCleanResponse:
    if _storage is None or _db is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="storage service not initialized",
        )

    freed_bytes = 0
    files_removed = 0
    cleaned_temp_files = 0
    cleaned_uploaded_shorts = 0

    # 1. Clean temp & scratch
    if body.clean_temp:
        temp_dir = _storage.temp_dir.resolve()
        if temp_dir.exists() and temp_dir.is_dir():
            for item in list(temp_dir.iterdir()):
                try:
                    if item.is_file():
                        sz = item.stat().st_size
                        item.unlink()
                        freed_bytes += sz
                        files_removed += 1
                        cleaned_temp_files += 1
                    elif item.is_dir():
                        for sub in list(item.rglob("*")):
                            if sub.is_file():
                                sz = sub.stat().st_size
                                sub.unlink()
                                freed_bytes += sz
                                files_removed += 1
                                cleaned_temp_files += 1
                        shutil.rmtree(item, ignore_errors=True)
                except OSError as exc:
                    log.warning("failed to clean temp item %s: %s", item, exc)

        projects_dir = _storage.media_root.resolve() / "projects"
        if projects_dir.exists() and projects_dir.is_dir():
            for p in projects_dir.iterdir():
                tmp_dir = p / "tmp"
                if tmp_dir.exists() and tmp_dir.is_dir():
                    for f in list(tmp_dir.iterdir()):
                        try:
                            if f.is_file():
                                sz = f.stat().st_size
                                f.unlink()
                                freed_bytes += sz
                                files_removed += 1
                                cleaned_temp_files += 1
                            elif f.is_dir():
                                shutil.rmtree(f, ignore_errors=True)
                        except OSError as exc:
                            log.warning("failed to clean project tmp file %s: %s", f, exc)

    # 2. Clean uploaded shorts video files
    if body.clean_uploaded_shorts:
        with _db.connect() as conn:
            rows = conn.execute(
                "SELECT s.id, s.output_path FROM shorts s"
                " JOIN youtube_upload u ON u.short_id = s.id"
                " WHERE u.status = 'uploaded' AND s.output_path IS NOT NULL"
            ).fetchall()
            for r in rows:
                path_str = r["output_path"]
                short_id = r["id"]
                if path_str:
                    p = Path(path_str)
                    if p.is_file():
                        try:
                            sz = p.stat().st_size
                            p.unlink(missing_ok=True)
                            freed_bytes += sz
                            files_removed += 1
                            cleaned_uploaded_shorts += 1
                            conn.execute(
                                "UPDATE shorts SET output_path = NULL WHERE id = ?",
                                (short_id,),
                            )
                        except OSError as exc:
                            log.warning("failed to remove uploaded video file %s: %s", p, exc)

    log.info(
        "storage clean executed",
        extra={"context": {"freed_bytes": freed_bytes, "files_removed": files_removed}},
    )

    return StorageCleanResponse(
        freed_bytes=freed_bytes,
        freed_human=_format_bytes(freed_bytes),
        files_removed=files_removed,
        cleaned_temp_files=cleaned_temp_files,
        cleaned_uploaded_shorts=cleaned_uploaded_shorts,
    )
