"""Single-frame thumbnail extraction (Phase 6).

FFmpeg argv only, geometry computed in Python from a real ffprobe of the
render — no filter expressions handed to the encoder blindly, no
guessing about source dimensions. The frame is centre-cropped to the
target aspect ratio, then scaled; JPEG written atomically (``.part`` →
rename) like every other artifact in this repo.
"""

from __future__ import annotations

import logging
from pathlib import Path

from ..media.ffmpeg import FFmpegError, FFmpegService

log = logging.getLogger("shorts_factory.thumbnails")


class ThumbnailError(RuntimeError):
    """Thumbnail selection, extraction or validation failed."""


def _floor_even(value: float) -> int:
    n = int(value)
    return n - (n % 2)


def crop_geometry(
    src_w: int, src_h: int, target_w: int, target_h: int
) -> tuple[int, int, int, int]:
    """Centre crop (w, h, x, y) covering the target aspect ratio."""
    if min(src_w, src_h, target_w, target_h) <= 0:
        raise ThumbnailError(
            f"invalid geometry {src_w}x{src_h} → {target_w}x{target_h}")
    target_ar = target_w / target_h
    crop_w = min(src_w, _floor_even(src_h * target_ar))
    crop_h = min(src_h, _floor_even(src_w / target_ar))
    if crop_w <= 0 or crop_h <= 0:
        raise ThumbnailError(
            f"crop degenerate for {src_w}x{src_h} → {target_w}x{target_h}")
    return crop_w, crop_h, (src_w - crop_w) // 2, (src_h - crop_h) // 2


def extract_thumbnail(
    ffmpeg: FFmpegService,
    *,
    video_path: Path,
    timestamp_s: float,
    out_path: Path,
    target_width: int,
    target_height: int,
    jpeg_quality: int = 2,
    timeout_s: float = 120.0,
) -> Path:
    """Extract one JPEG frame at ``timestamp_s`` (accurate seek).

    ``-ss`` goes AFTER ``-i`` on purpose: exact decode, not keyframe
    approximation. Shorts are short — accuracy is worth the decode.
    """
    video_path = Path(video_path)
    if not video_path.is_file():
        raise ThumbnailError(f"video not found: {video_path}")
    if timestamp_s < 0:
        raise ThumbnailError(f"timestamp must be >= 0, got {timestamp_s}")
    if not 2 <= jpeg_quality <= 31:
        raise ThumbnailError(f"jpeg_quality out of range: {jpeg_quality}")

    info = ffmpeg.probe(video_path)
    if info.video is None:
        raise ThumbnailError(f"no video stream in {video_path}")
    crop_w, crop_h, x, y = crop_geometry(
        info.video.width, info.video.height, target_width, target_height)
    vf = (
        f"crop={crop_w}:{crop_h}:{x}:{y},"
        f"scale={target_width}:{target_height}:flags=lanczos"
    )
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    part = out_path.with_name(out_path.name + ".part")
    args = [
        "-hide_banner", "-loglevel", "error", "-y",
        "-i", str(video_path),
        "-ss", f"{timestamp_s:.3f}",
        "-frames:v", "1",
        "-vf", vf,
        "-c:v", "mjpeg", "-pix_fmt", "yuvj420p", "-q:v", str(jpeg_quality),
    ]
    try:
        # Explicit image2 format: the .part temp name hides the extension.
        ffmpeg.run(ffmpeg.ffmpeg_path,
                   [*args, "-f", "image2", str(part)], timeout_s)
        if not part.is_file() or part.stat().st_size == 0:
            raise ThumbnailError("thumbnail extraction produced no file")
        part.replace(out_path)
    except FFmpegError as exc:
        raise ThumbnailError(f"thumbnail extraction failed: {exc}") from exc
    finally:
        part.unlink(missing_ok=True)
    log.info("thumbnail extracted", extra={"context": {
        "out": out_path.name, "timestamp_s": round(timestamp_s, 3),
        "size": f"{target_width}x{target_height}"}})
    return out_path


def validate_thumbnail_file(
    ffmpeg: FFmpegService,
    path: Path,
    *,
    target_width: int,
    target_height: int,
    max_bytes: int = 5_000_000,
) -> list[str]:
    """Return every problem with the produced JPEG (empty = usable)."""
    issues: list[str] = []
    path = Path(path)
    if not path.is_file():
        return [f"thumbnail file missing: {path}"]
    size = path.stat().st_size
    if size == 0:
        issues.append("thumbnail file is empty")
    if size > max_bytes:
        issues.append(f"thumbnail {size} bytes > limit {max_bytes}")
    head = path.read_bytes()[:2]
    if head != b"\xff\xd8":
        issues.append(f"not a JPEG (starts {head!r})")
    else:
        tail = path.read_bytes()[-2:]
        if tail != b"\xff\xd9":
            issues.append(f"JPEG truncated (ends {tail!r})")
    try:
        info = ffmpeg.probe(path)
    except FFmpegError as exc:
        issues.append(f"ffprobe failed: {exc}")
        return issues
    if info.video is None:
        issues.append("no video stream in thumbnail")
        return issues
    v = info.video
    if v.codec != "mjpeg":
        issues.append(f"codec is {v.codec}, expected mjpeg")
    if (v.width, v.height) != (target_width, target_height):
        issues.append(
            f"dims {v.width}x{v.height} != target "
            f"{target_width}x{target_height}")
    return issues
