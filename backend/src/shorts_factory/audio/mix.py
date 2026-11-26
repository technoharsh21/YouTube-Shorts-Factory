"""Narration + source audio composition (Phase 4).

Mix policy is explicit configuration, not a magic constant:

- narration at ``narration_volume`` (default 1.0 — narration is primary);
- source audio as a quiet bed at ``source_volume`` (default 0.06, i.e. the
  accepted prototype's ~6% level);
- when narration is disabled (original-audio preference) the source audio
  plays at full volume — it *is* the primary track then;
- a source without any audio stream still renders with narration alone
  (narration-only mix is valid).

FFmpeg is invoked with an argument array only (never shell), output written
atomically (``.part`` → replace).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from ..logging_setup import get_logger
from ..media.ffmpeg import FFmpegError, FFmpegService

log = get_logger("audio.mix")


class MixError(RuntimeError):
    """Audio composition could not be performed."""


@dataclass(frozen=True)
class MixConfig:
    source_volume: float = 0.06
    narration_volume: float = 1.0
    bgm_volume: float = 0.12
    sample_rate: int = 48000
    channels: int = 2
    timeout_s: float = 600.0
    ducking: bool = False
    ducking_threshold: float = 0.08
    ducking_ratio: float = 4.0
    ducking_attack_ms: float = 20.0
    ducking_release_ms: float = 250.0
    loudness_norm: bool = False
    target_lufs: float = -11.0
    target_lra: float = 1.0
    target_tp: float = -1.5
    anti_copyright_shield: bool = False
    atempo_shift: float = 1.008


def compose_audio(
    ffmpeg: FFmpegService,
    *,
    source_path: Path,
    start_s: float,
    end_s: float,
    source_has_audio: bool,
    narration_wav: Path | None,
    out_path: Path,
    cfg: MixConfig | None = None,
    bgm_wav: Path | None = None,
) -> Path:
    """Mix the candidate's source audio with narration and optional BGM into one WAV.

    ``start_s``/``end_s`` are absolute source timestamps (already
    re-validated by the caller against the source duration). Raises
    ``MixError`` when there is nothing to mix at all.
    """
    cfg = cfg or MixConfig()
    if narration_wav is not None and not narration_wav.is_file():
        raise MixError(f"narration WAV missing: {narration_wav.name}")
    if not source_has_audio and narration_wav is None and bgm_wav is None:
        raise MixError(
            "nothing to mix: source has no audio stream and no narration "
            "was provided")

    duration_s = end_s - start_s
    if duration_s <= 0:
        raise MixError(f"non-positive mix window {start_s}..{end_s}")

    args: list[str] = [
        "-hide_banner", "-loglevel", "error",
        "-ss", f"{start_s:.3f}", "-t", f"{duration_s:.3f}",
        "-i", str(source_path),
    ]
    has_narration = narration_wav is not None
    if has_narration:
        args += ["-i", str(narration_wav)]

    has_bgm = bgm_wav is not None and bgm_wav.is_file() and cfg.bgm_volume > 0.0
    if has_bgm:
        args += ["-stream_loop", "-1", "-t", f"{duration_s:.3f}", "-i", str(bgm_wav)]

    norm_filter = (
        f",loudnorm=I={cfg.target_lufs:.1f}:LRA={cfg.target_lra:.1f}:tp={cfg.target_tp:.1f}"
        if cfg.loudness_norm else ""
    )

    shield_filters = (
        f",highpass=f=180,lowpass=f=4000,equalizer=f=2200:t=q:w=1.5:g=2.0,atempo={cfg.atempo_shift:.4f}"
        if cfg.anti_copyright_shield else ""
    )

    if has_narration and has_bgm and not source_has_audio:
        if cfg.ducking:
            filter_str = (
                f"[1:a]volume={cfg.narration_volume:.4f},apad=whole_dur={duration_s:.3f},asplit=2[voice_out][voice_side];"
                f"[2:a]volume={cfg.bgm_volume:.4f}[bgm];"
                f"[bgm][voice_side]sidechaincompress=threshold={cfg.ducking_threshold:.4f}:"
                f"ratio={cfg.ducking_ratio:.2f}:attack={cfg.ducking_attack_ms:.1f}:"
                f"release={cfg.ducking_release_ms:.1f}[ducked_bgm];"
                f"[ducked_bgm][voice_out]amix=inputs=2:duration=longest:normalize=0{norm_filter}[mix]"
            )
        else:
            filter_str = (
                f"[1:a]volume={cfg.narration_volume:.4f},apad=whole_dur={duration_s:.3f}[voice];"
                f"[2:a]volume={cfg.bgm_volume:.4f}[bgm];"
                f"[bgm][voice]amix=inputs=2:duration=longest:normalize=0{norm_filter}[mix]"
            )
        args += ["-filter_complex", filter_str, "-map", "[mix]"]
    elif has_narration and has_bgm:
        bgm_idx = 2
        if cfg.ducking:
            filter_str = (
                f"[0:a]volume={cfg.source_volume:.4f}{shield_filters}[bed];"
                f"[{bgm_idx}:a]volume={cfg.bgm_volume:.4f}[bgm];"
                f"[1:a]volume={cfg.narration_volume:.4f},apad=whole_dur={duration_s:.3f}[voice];"
                f"[voice]asplit=3[voice_out][voice_side1][voice_side2];"
                f"[bed][voice_side1]sidechaincompress="
                f"threshold={cfg.ducking_threshold:.4f}:"
                f"ratio={cfg.ducking_ratio:.2f}:"
                f"attack={cfg.ducking_attack_ms:.1f}:"
                f"release={cfg.ducking_release_ms:.1f}[ducked_bed];"
                f"[bgm][voice_side2]sidechaincompress="
                f"threshold={cfg.ducking_threshold:.4f}:"
                f"ratio={cfg.ducking_ratio:.2f}:"
                f"attack={cfg.ducking_attack_ms:.1f}:"
                f"release={cfg.ducking_release_ms:.1f}[ducked_bgm];"
                f"[ducked_bed][ducked_bgm][voice_out]amix=inputs=3:duration=longest:normalize=0{norm_filter}[mix]"
            )
        else:
            filter_str = (
                f"[0:a]volume={cfg.source_volume:.4f}{shield_filters}[bed];"
                f"[{bgm_idx}:a]volume={cfg.bgm_volume:.4f}[bgm];"
                f"[1:a]volume={cfg.narration_volume:.4f},apad=whole_dur={duration_s:.3f}[voice];"
                f"[bed][bgm][voice]amix=inputs=3:duration=longest:normalize=0{norm_filter}[mix]"
            )
        args += ["-filter_complex", filter_str, "-map", "[mix]"]
    elif has_narration and source_has_audio and cfg.source_volume > 0.0:
        if cfg.ducking:
            filter_str = (
                f"[0:a]volume={cfg.source_volume:.4f}{shield_filters}[bed];"
                f"[1:a]volume={cfg.narration_volume:.4f},apad=whole_dur={duration_s:.3f}[voice];"
                f"[voice]asplit=2[voice_out][voice_side];"
                f"[bed][voice_side]sidechaincompress="
                f"threshold={cfg.ducking_threshold:.4f}:"
                f"ratio={cfg.ducking_ratio:.2f}:"
                f"attack={cfg.ducking_attack_ms:.1f}:"
                f"release={cfg.ducking_release_ms:.1f}[ducked_bed];"
                f"[ducked_bed][voice_out]amix=inputs=2:duration=longest:normalize=0{norm_filter}[mix]"
            )
        else:
            filter_str = (
                f"[0:a]volume={cfg.source_volume:.4f}{shield_filters}[bed];"
                f"[1:a]volume={cfg.narration_volume:.4f},apad=whole_dur={duration_s:.3f}[voice];"
                f"[bed][voice]amix=inputs=2:duration=longest:normalize=0{norm_filter}[mix]"
            )
        args += ["-filter_complex", filter_str, "-map", "[mix]"]
    elif has_narration:
        args += ["-filter_complex",
                 f"[1:a]volume={cfg.narration_volume:.4f},apad=whole_dur={duration_s:.3f}{norm_filter}[voice]",
                 "-map", "[voice]"]
    elif has_bgm and source_has_audio:
        # Original Dialogue + BGM (Narration disabled)
        bgm_idx = 1
        if cfg.ducking:
            filter_str = (
                f"[0:a]volume={cfg.source_volume:.4f}{shield_filters}[dialogue];"
                f"[{bgm_idx}:a]volume={cfg.bgm_volume:.4f}[bgm];"
                f"[dialogue]asplit=2[dialogue_out][dialogue_side];"
                f"[bgm][dialogue_side]sidechaincompress="
                f"threshold={cfg.ducking_threshold:.4f}:"
                f"ratio={cfg.ducking_ratio:.2f}:"
                f"attack={cfg.ducking_attack_ms:.1f}:"
                f"release={cfg.ducking_release_ms:.1f}[ducked_bgm];"
                f"[dialogue_out][ducked_bgm]amix=inputs=2:duration=longest:normalize=0{norm_filter}[mix]"
            )
        else:
            filter_str = (
                f"[0:a]volume={cfg.source_volume:.4f}{shield_filters}[dialogue];"
                f"[{bgm_idx}:a]volume={cfg.bgm_volume:.4f}[bgm];"
                f"[dialogue][bgm]amix=inputs=2:duration=longest:normalize=0{norm_filter}[mix]"
            )
        args += ["-filter_complex", filter_str, "-map", "[mix]"]
    elif has_bgm:
        # Pure BGM only (no source audio, no narration)
        args += ["-filter_complex",
                 f"[1:a]volume={cfg.bgm_volume:.4f}{norm_filter}[bgm]",
                 "-map", "[bgm]"]
    else:
        # Narration disabled, no BGM: source audio only.
        if cfg.anti_copyright_shield or cfg.loudness_norm or cfg.source_volume != 1.0:
            args += ["-filter_complex",
                     f"[0:a]volume={cfg.source_volume:.4f}{shield_filters}{norm_filter}[out]",
                     "-map", "[out]"]
        else:
            args += ["-map", "0:a"]

    out_duration_s = (
        duration_s / cfg.atempo_shift
        if (cfg.anti_copyright_shield and cfg.atempo_shift != 1.0 and cfg.atempo_shift > 0)
        else duration_s
    )
    args += [
        "-vn",
        "-ar", str(cfg.sample_rate),
        "-ac", str(cfg.channels),
        "-c:a", "pcm_s16le",
        "-t", f"{out_duration_s:.3f}",
    ]

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    part = out_path.with_name(out_path.name + ".part")
    try:
        # Explicit format: the .part temp name hides the wav extension.
        ffmpeg.run(ffmpeg.ffmpeg_path, [*args, "-f", "wav", str(part)],
                   cfg.timeout_s)
        if not part.is_file() or part.stat().st_size == 0:
            raise MixError("mix produced an empty file")
        part.replace(out_path)
    except FFmpegError as exc:
        raise MixError(f"audio mix failed: {exc}") from exc
    finally:
        part.unlink(missing_ok=True)
    log.info("audio mix composed", extra={"context": {
        "out": out_path.name, "narration": narration_wav is not None,
        "source_has_audio": source_has_audio}})
    return out_path
