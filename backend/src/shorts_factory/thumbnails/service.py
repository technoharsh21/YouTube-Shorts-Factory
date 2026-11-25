"""Thumbnail service (Phase 6) — select, extract, validate, persist.

Idempotent and fingerprint-keyed like the caption service: the
fingerprint covers the RENDER BYTES (not just a config), the chosen
timestamp + strategy and the output spec, so a re-render always
invalidates the old thumbnail while a re-run of the same short never
re-extracts. Regeneration writes a NEW fingerprinted file — previous
versions stay on disk for provenance.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..db.repos import ArtifactRepository
from ..media.ffmpeg import FFmpegService
from ..media.hashing import sha256_file, stable_fingerprint
from ..narration.model import NarrationScript
from ..vision.model import VisionAnalysis
from .design import (
    compose_designed_thumbnail,
    normalize_title,
    support_timestamps,
    title_from_script,
)
from .extract import ThumbnailError, extract_thumbnail, validate_thumbnail_file
from .selection import ThumbnailSelection, select_thumbnail_timestamp

log = logging.getLogger("shorts_factory.thumbnails")

KIND_THUMBNAIL = "thumbnail-jpeg"


@dataclass(frozen=True)
class ThumbnailArtifacts:
    path: Path
    fingerprint: str
    selection: ThumbnailSelection
    width: int
    height: int
    size_bytes: int
    checksum_sha256: str
    reused: bool
    style: str
    title: str
    title_source: str
    support_timestamps_s: tuple[float, ...]
    title_font: str
    emoji_font: str


def thumbnail_fingerprint(
    *,
    render_sha256: str,
    selection: ThumbnailSelection,
    target_width: int,
    target_height: int,
    jpeg_quality: int,
    style: str,
    title: str,
    title_source: str,
    support_timestamps_s: tuple[float, ...],
    title_font: str,
    emoji_font: str,
) -> str:
    return stable_fingerprint({
        "schema": 2,
        "render_sha256": render_sha256,
        "strategy": selection.strategy,
        "timestamp_s": selection.timestamp_s,
        "target": [target_width, target_height],
        "jpeg_quality": jpeg_quality,
        "style": style,
        "title": title,
        "title_source": title_source,
        "support_timestamps_s": support_timestamps_s,
        "title_font": title_font,
        "emoji_font": emoji_font,
    })


def ensure_thumbnail(
    *,
    ffmpeg: FFmpegService,
    artifact_repo: ArtifactRepository,
    renders_dir: Path,
    source_id: str,
    project_id: str,
    short_id: str,
    candidate_id: str,
    render_path: Path,
    duration_s: float,
    target_width: int = 1280,
    target_height: int = 720,
    jpeg_quality: int = 2,
    max_bytes: int = 5_000_000,
    hook_window_s: float = 8.0,
    analysis: VisionAnalysis | None = None,
    script: NarrationScript | None = None,
    style: str = "designed",
    title_max_words: int = 6,
    title_max_chars: int = 48,
    title_override: str = "",
    title_font: str = "Noto Sans:style=Bold",
    emoji_font: str = "Noto Color Emoji",
    job_id: str | None = None,
    source_video_path: Path | None = None,
    source_offset_s: float = 0.0,
    force: bool = False,
) -> ThumbnailArtifacts:
    """Produce (or reuse) the validated JPEG thumbnail for one short."""
    render_path = Path(render_path)
    if not render_path.is_file():
        raise ThumbnailError(f"render not found: {render_path}")
    if style not in {"designed", "frame"}:
        raise ThumbnailError(f"unsupported thumbnail style: {style}")

    selection = select_thumbnail_timestamp(
        duration_s=duration_s, analysis=analysis, script=script,
        hook_window_s=hook_window_s)
    editorial_title = normalize_title(
        title_override, max_words=title_max_words, max_chars=title_max_chars,
    ) if style == "designed" and title_override else ""
    title = editorial_title or (
        title_from_script(
            script, max_words=title_max_words, max_chars=title_max_chars,
        ) if style == "designed" else ""
    )
    title_source = (
        "editorial-hook" if editorial_title
        else "narration-hook" if title
        else "none"
    )
    support = support_timestamps(selection.timestamp_s, duration_s) if style == "designed" else ()
    render_sha = sha256_file(render_path)
    fp = thumbnail_fingerprint(
        render_sha256=render_sha, selection=selection,
        target_width=target_width, target_height=target_height,
        jpeg_quality=jpeg_quality, style=style, title=title,
        title_source=title_source, support_timestamps_s=support, title_font=title_font,
        emoji_font=emoji_font)

    for existing in ([] if force else reversed(
            artifact_repo.list_for_source(source_id, KIND_THUMBNAIL))):
        if existing.meta.get("fingerprint") != fp:
            continue
        stored = existing.storage_path
        if stored and Path(stored).is_file() and Path(stored).stat().st_size:
            p = Path(stored)
            log.info("thumbnail reused", extra={"context": {
                "short": short_id, "path": stored}})
            return ThumbnailArtifacts(
                path=p, fingerprint=fp, selection=selection,
                width=int(existing.meta.get("width") or target_width),
                height=int(existing.meta.get("height") or target_height),
                size_bytes=p.stat().st_size,
                checksum_sha256=existing.checksum_sha256
                or sha256_file(p), reused=True,
                style=str(existing.meta.get("style") or style),
                title=str(existing.meta.get("title") or title),
                title_source=str(existing.meta.get("title_source") or title_source),
                support_timestamps_s=tuple(
                    float(t) for t in existing.meta.get("support_timestamps_s", support)
                ),
                title_font=str(existing.meta.get("title_font") or title_font),
                emoji_font=str(existing.meta.get("emoji_font") or emoji_font))

    # Prefer uncropped original source video when available so 16:9 faces/action
    # aren't cropped out; extract at landscape 16:9 and let compose_designed_thumbnail
    # frame it cleanly inside the 9:16 Shorts thumbnail canvas.
    extract_src = render_path
    offset_s = 0.0
    extract_w, extract_h = target_width, target_height
    if (
        style == "designed"
        and source_video_path is not None
        and Path(source_video_path).is_file()
    ):
        extract_src = Path(source_video_path)
        offset_s = max(0.0, float(source_offset_s))
        extract_w = max(target_width, target_height)
        extract_h = min(target_width, target_height)

    renders_dir.mkdir(parents=True, exist_ok=True)
    out = renders_dir / f"{short_id}.thumb-{fp[:12]}.jpg"
    if style == "designed":
        frame_paths = [
            out.with_name(f".{out.stem}.source-{index}.jpg")
            for index in range(3)
        ]
        try:
            for timestamp, frame_path in zip(
                (selection.timestamp_s, *support), frame_paths, strict=True,
            ):
                extract_thumbnail(
                    ffmpeg,
                    video_path=extract_src,
                    timestamp_s=offset_s + timestamp,
                    out_path=frame_path,
                    target_width=extract_w,
                    target_height=extract_h,
                    jpeg_quality=jpeg_quality,
                )
            compose_designed_thumbnail(
                frame_paths=frame_paths,
                out_path=out,
                target_width=target_width,
                target_height=target_height,
                title=title,
                jpeg_quality=jpeg_quality,
                title_font=title_font,
                emoji_font=emoji_font,
            )
        finally:
            for frame_path in frame_paths:
                frame_path.unlink(missing_ok=True)
    else:
        extract_thumbnail(
            ffmpeg,
            video_path=render_path,
            timestamp_s=selection.timestamp_s,
            out_path=out,
            target_width=target_width,
            target_height=target_height,
            jpeg_quality=jpeg_quality,
        )
    issues = validate_thumbnail_file(
        ffmpeg, out, target_width=target_width, target_height=target_height,
        max_bytes=max_bytes)
    if issues:
        out.unlink(missing_ok=True)
        raise ThumbnailError(
            "thumbnail failed validation: " + "; ".join(issues))

    checksum = sha256_file(out)
    artifact_repo.record(
        kind=KIND_THUMBNAIL,
        storage_path=str(out),
        project_id=project_id,
        job_id=job_id,
        source_id=source_id,
        checksum_sha256=checksum,
        size_bytes=out.stat().st_size,
        meta={
            "fingerprint": fp,
            "short_id": short_id,
            "candidate_id": candidate_id,
            "strategy": selection.strategy,
            "reason": selection.reason,
            "evidence": selection.evidence,
            "timestamp_s": selection.timestamp_s,
            "width": target_width,
            "height": target_height,
            "render_sha256": render_sha,
            "style": style,
            "title": title,
            "title_source": title_source,
            "support_timestamps_s": list(support),
            "title_font": title_font,
            "emoji_font": emoji_font,
        },
    )
    log.info("thumbnail generated", extra={"context": {
        "short": short_id, "strategy": selection.strategy,
        "timestamp_s": selection.timestamp_s, "fingerprint": fp[:12]}})
    return ThumbnailArtifacts(
        path=out, fingerprint=fp, selection=selection,
        width=target_width, height=target_height,
        size_bytes=out.stat().st_size, checksum_sha256=checksum,
        reused=False, style=style, title=title,
        title_source=title_source, support_timestamps_s=support, title_font=title_font,
        emoji_font=emoji_font)


def thumbnail_meta(arts: ThumbnailArtifacts) -> dict[str, Any]:
    """Shape stored in shorts.meta_json under ``thumbnail``."""
    return {
        "generated": True,
        "path": str(arts.path),
        "fingerprint": arts.fingerprint,
        "strategy": arts.selection.strategy,
        "reason": arts.selection.reason,
        "evidence": arts.selection.evidence,
        "timestamp_s": arts.selection.timestamp_s,
        "width": arts.width,
        "height": arts.height,
        "size_bytes": arts.size_bytes,
        "checksum_sha256": arts.checksum_sha256,
        "reused": arts.reused,
        "style": arts.style,
        "title": arts.title,
        "title_source": arts.title_source,
        "support_timestamps_s": list(arts.support_timestamps_s),
        "title_font": arts.title_font,
        "emoji_font": arts.emoji_font,
    }
