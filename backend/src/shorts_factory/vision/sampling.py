"""Deterministic, bounded frame sampling (spec Parts 3–4).

Frames are extracted with a single FFmpeg pass at a fixed grid of low fps
(default 1–2 fps). The frame set for a window is fully determined by
(source bytes, range, sampling config) — no decoder seek ambiguity, because
exactly one command runs and the output sequence files define the result.

Frame lifetime bound: ``max_frames`` caps analysis work per candidate window
regardless of window length, and frames are downscaled to
``frame_width`` before any detector sees them (memory safety, Part 28 —
frames are processed one at a time, never the whole video in RAM).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

from ..logging_setup import get_logger
from ..media.ffmpeg import FFmpegError, FFmpegService
from ..media.hashing import sha256_file
from .model import FrameSample, VisionError

log = get_logger("vision.sampling")


@dataclass(frozen=True)
class SamplingConfig:
    """Bounded sampling knobs (fingerprinted for artifact reuse)."""

    sample_fps: float
    max_frames: int
    frame_width: int
    jpeg_quality: int

    def fingerprint(self) -> dict[str, float | int]:
        return {
            "sample_fps": self.sample_fps,
            "max_frames": self.max_frames,
            "frame_width": self.frame_width,
            "jpeg_quality": self.jpeg_quality,
        }


def expected_timestamps(
    start_s: float, end_s: float, cfg: SamplingConfig
) -> list[float]:
    """Deterministic sample grid: start, start+1/fps, …, bounded by end and
    max_frames. Empty for a non-positive window."""
    if end_s <= start_s:
        return []
    count = min(
        int(math.floor((end_s - start_s) * cfg.sample_fps)) + 1,
        cfg.max_frames,
    )
    return [
        round(start_s + i / cfg.sample_fps, 6) for i in range(count)
    ]


def extract_frames(
    ffmpeg: FFmpegService,
    *,
    video_path: Path,
    start_s: float,
    end_s: float,
    cfg: SamplingConfig,
    out_dir: Path,
) -> list[FrameSample]:
    """Extract the sample grid as checksummed JPEGs into ``out_dir``.

    One FFmpeg invocation (argument array only, never a shell string).
    Existing files are overwritten (``-y``) — reuse of a *complete* prior
    extraction is decided by the caller via the analysis fingerprint, so a
    half-finished extraction is always redone whole.
    """
    if end_s <= start_s:
        raise VisionError(f"non-positive sample window {start_s}..{end_s}")
    out_dir.mkdir(parents=True, exist_ok=True)
    pattern = out_dir / "f_%05d.jpg"
    duration_s = end_s - start_s
    args = [
        "-hide_banner", "-loglevel", "error", "-y",
        "-ss", f"{start_s:.3f}", "-i", str(video_path),
        "-t", f"{duration_s:.3f}",
        "-vf", f"fps={cfg.sample_fps},"
               f"scale={cfg.frame_width}:-2",
        "-frames:v", str(cfg.max_frames),
        "-q:v", str(cfg.jpeg_quality),
        "-an", str(pattern),
    ]
    try:
        ffmpeg.run(ffmpeg.ffmpeg_path, args, ffmpeg.ffmpeg_timeout_s)
    except FFmpegError as exc:
        raise VisionError(f"frame extraction failed: {exc}") from exc

    files = sorted(out_dir.glob("f_*.jpg"))
    expected = expected_timestamps(start_s, end_s, cfg)
    if len(files) > len(expected):
        # Trust the deterministic grid: extra decoder frames are dropped.
        for extra in files[len(expected):]:
            extra.unlink(missing_ok=True)
        files = files[:len(expected)]

    samples: list[FrameSample] = []
    for i, path in enumerate(files):
        import cv2  # noqa: PLC0415 — lazy: only needed when vision runs

        img = cv2.imread(str(path))
        if img is None:
            raise VisionError(f"decoded frame unreadable: {path.name}")
        h, w = img.shape[:2]
        samples.append(FrameSample(
            frame_id=f"f{i:05d}",
            timestamp_s=expected[i],
            path=str(path),
            width=int(w),
            height=int(h),
            checksum_sha256=sha256_file(path),
        ))
    log.info("frames sampled", extra={"context": {
        "count": len(samples), "fps": cfg.sample_fps,
        "window": [round(start_s, 3), round(end_s, 3)]}})
    return samples
