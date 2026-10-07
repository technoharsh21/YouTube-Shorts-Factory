"""Deterministic bounded frame sampling for VLM semantic analysis (Phase 12).

Unlike the existing vision/sampling.py (which extracts frames for detector
processing), this module samples frames specifically for VLM analysis.
The sampling strategy is configurable and independent of the detector.

Key design:
- Frames are sampled at a fixed interval from the candidate window.
- The set of frames is fully deterministic: same source + window + config
  → same frame timestamps.
- SHA-256 is computed for every extracted frame.
- Frame count is bounded by max_frames (never unlimited).
- Only selected frames are transferred to the VLM.
"""

from __future__ import annotations

import math
import struct
from dataclasses import dataclass
from pathlib import Path

from ..logging_setup import get_logger
from ..media.ffmpeg import FFmpegError, FFmpegService
from ..media.hashing import sha256_file, stable_fingerprint
from .model import VLMFrameRef

log = get_logger("vlm.sampling")


# ----------------------------------------------------------------------
# Configuration
# ----------------------------------------------------------------------


@dataclass(frozen=True)
class VLMSamplingConfig:
    """Sampling configuration for VLM analysis (fingerprinted for caching)."""

    #: Seconds between frame samples (e.g. 8.0 = ~7-8 frames per minute)
    interval_s: float = 8.0
    #: Maximum number of frames to send to VLM per call
    max_frames: int = 10
    #: Maximum width for VLM frames (images are downscaled before transfer)
    max_image_width: int = 1024
    #: JPEG quality for extracted frames (2=near-lossless, 31=high compression)
    jpeg_quality: int = 2
    #: Maximum file size per frame in bytes
    max_frame_bytes: int = 2 * 1024 * 1024  # 2 MB

    def fingerprint(self) -> dict[str, float | int]:
        return {
            "interval_s": self.interval_s,
            "max_frames": self.max_frames,
            "max_image_width": self.max_image_width,
            "jpeg_quality": self.jpeg_quality,
            "max_frame_bytes": self.max_frame_bytes,
            "schema_version": 1,
        }

    def total_fingerprint(self) -> str:
        """Fingerprint for VLM caching (includes sampling + source + range)."""
        return stable_fingerprint(self.fingerprint())


# ----------------------------------------------------------------------
# Timestamp sampling
# ----------------------------------------------------------------------


def sample_timestamps(
    start_s: float,
    end_s: float,
    cfg: VLMSamplingConfig,
) -> list[float]:
    """Deterministic timestamp grid for VLM frame sampling.

    Returns a list of seconds at regular intervals, bounded by max_frames.
    Never returns more than max_frames timestamps.
    """
    if end_s <= start_s:
        return []
    duration = end_s - start_s
    # Calculate how many samples fit in the duration
    num_samples = min(
        max(1, int(math.floor(duration / cfg.interval_s)) + 1),
        cfg.max_frames,
    )
    step = duration / max(1, num_samples - 1) if num_samples > 1 else 0
    return [
        round(start_s + i * step, 3)
        for i in range(num_samples)
    ]


# ----------------------------------------------------------------------
# Frame extraction
# ----------------------------------------------------------------------


class VLMSamplingError(RuntimeError):
    """Frame sampling failed."""
    pass


def extract_vlm_frames(
    ffmpeg: FFmpegService,
    *,
    video_path: Path,
    start_s: float,
    end_s: float,
    cfg: VLMSamplingConfig,
    out_dir: Path,
    candidate_id: str,
) -> list[VLMFrameRef]:
    """Extract bounded frames for VLM analysis.

    Frames are extracted at deterministic timestamps, downscaled, and
    checksummed. The resulting VLMFrameRef list is fully deterministic.

    Raises VLMSamplingError on failure.
    """
    if end_s <= start_s:
        raise VLMSamplingError(
            f"non-positive VLM sample window {start_s}..{end_s} for {candidate_id}"
        )

    timestamps = sample_timestamps(start_s, end_s, cfg)
    if not timestamps:
        raise VLMSamplingError(
            f"no VLM sample timestamps for {candidate_id} ({start_s}..{end_s})"
        )

    out_dir.mkdir(parents=True, exist_ok=True)

    # Build FFmpeg command: extract individual frames at specific times
    # Use a loop to extract each frame at its exact timestamp
    frames: list[VLMFrameRef] = []

    for i, ts in enumerate(timestamps):
        frame_id = f"frame_{i:03d}"
        out_path = out_dir / f"{frame_id}.jpg"

        args = [
            "-hide_banner", "-loglevel", "error",
            "-ss", f"{ts:.3f}",
            "-i", str(video_path),
            "-vframes", "1",
            "-vf", f"scale={cfg.max_image_width}:-2",
            "-q:v", str(cfg.jpeg_quality),
            "-y",
            str(out_path),
        ]
        try:
            ffmpeg.run(ffmpeg.ffmpeg_path, args, ffmpeg.ffmpeg_timeout_s)
        except FFmpegError as exc:
            raise VLMSamplingError(
                f"VLM frame extraction failed at {ts:.3f}s for {candidate_id}: {exc}"
            ) from exc

        if not out_path.is_file():
            raise VLMSamplingError(
                f"VLM frame not written: {out_path} at {ts:.3f}s"
            )

        size = out_path.stat().st_size
        if size > cfg.max_frame_bytes:
            raise VLMSamplingError(
                f"VLM frame {out_path.name} size {size} exceeds "
                f"max {cfg.max_frame_bytes} bytes"
            )

        # Validate image: check magic bytes + dimensions
        dims = _validate_image(out_path)
        if dims is None:
            raise VLMSamplingError(f"VLM frame failed image validation: {out_path}")

        width, height = dims
        checksum = sha256_file(out_path)

        frames.append(VLMFrameRef(
            frame_id=frame_id,
            timestamp_s=ts,
            path=str(out_path),
            sha256=checksum,
            width=width,
            height=height,
        ))

    log.info("VLM frames extracted", extra={"context": {
        "candidate": candidate_id,
        "count": len(frames),
        "timestamps": [f"{f.timestamp_s:.3f}" for f in frames],
        "out_dir": str(out_dir)}})

    return frames


# ----------------------------------------------------------------------
# Image validation (defense-in-depth)
# ----------------------------------------------------------------------


SUPPORTED_MAGIC = {
    b"\xff\xd8\xff": "jpeg",
    b"\x89PNG\r\n\x1a\n": "png",
}


def _validate_image(path: Path) -> tuple[int, int] | None:
    """Validate image file and return (width, height). Returns None on failure."""
    try:
        raw = path.read_bytes()
    except OSError:
        return None

    if len(raw) < 12:
        return None

    # Magic byte check
    magic_ok = False
    for magic in SUPPORTED_MAGIC:
        if raw[:len(magic)] == magic:
            magic_ok = True
            break
    if not magic_ok:
        return None

    # JPEG: use SOF0 marker to get dimensions
    if raw[:2] == b"\xff\xd8":
        width, height = _jpeg_dimensions(raw)
        if width and height:
            return width, height

    # PNG: IHDR chunk contains dimensions
    if raw[:8] == b"\x89PNG\r\n\x1a\n" and len(raw) >= 24:
        width = struct.unpack(">I", raw[16:20])[0]
        height = struct.unpack(">I", raw[20:24])[0]
        if width and height:
            return width, height

    # Fallback: try OpenCV
    try:
        import cv2  # noqa: PLC0415

        img = cv2.imread(str(path))
        if img is not None:
            h, w = img.shape[:2]
            return int(w), int(h)
    except Exception:
        pass

    return None


def _jpeg_dimensions(raw: bytes) -> tuple[int, int]:
    """Extract width/height from JPEG data using SOF0 marker."""
    i = 2
    while i < len(raw) - 8:
        if raw[i] != 0xFF:
            i += 1
            continue
        marker = raw[i + 1]
        # SOF0, SOF1, SOF2 markers contain dimensions
        if marker in (0xC0, 0xC1, 0xC2):
            height = struct.unpack(">H", raw[i + 5:i + 7])[0]
            width = struct.unpack(">H", raw[i + 7:i + 9])[0]
            return width, height
        length = struct.unpack(">H", raw[i + 2:i + 4])[0]
        i += 2 + length
    return 0, 0
