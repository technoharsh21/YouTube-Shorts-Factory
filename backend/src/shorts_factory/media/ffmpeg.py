"""FFmpeg / FFprobe service.

The ONLY place subprocess calls to media tools happen. Commands are built as
argument arrays (never shell strings), run with timeouts, and failures are
surfaced as typed errors with captured (truncated) stderr.

Paths to the executables are configuration values (``SSF_FFMPEG_PATH`` /
``SSF_FFPROBE_PATH``), resolved via ``PATH`` when bare.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..logging_setup import get_logger

if TYPE_CHECKING:
    from ..config import Settings

log = get_logger("media.ffmpeg")

#: Target audio format for transcription input: deterministic and widely
#: supported by ASR models.
AUDIO_SAMPLE_RATE = 16000
AUDIO_CHANNELS = 1
AUDIO_CODEC = "pcm_s16le"  # 16-bit PCM WAV


class FFmpegError(RuntimeError):
    """A media tool invocation failed or produced unusable output."""


def _parse_fraction(value: str | None) -> float | None:
    """Parse ffprobe rational fields like ``30000/1001``. 0 denominators and
    ``N/A`` yield ``None``."""
    if not value or value in {"N/A", "0/0"}:
        return None
    try:
        if "/" in value:
            num, den = value.split("/", 1)
            den_f = float(den)
            if den_f == 0:
                return None
            return float(num) / den_f
        return float(value)
    except ValueError:
        return None


@dataclass(frozen=True)
class VideoStreamInfo:
    codec: str
    width: int
    height: int
    pix_fmt: str | None
    frame_rate: float | None
    bitrate: int | None  # bits per second, when available
    start_time_s: float | None
    has_alpha: bool = False


@dataclass(frozen=True)
class AudioStreamInfo:
    codec: str
    sample_rate: int | None
    channels: int | None
    duration_s: float | None
    bitrate: int | None


@dataclass(frozen=True)
class SubtitleStreamInfo:
    index: int
    stream_index: int
    codec: str
    language: str | None
    title: str | None
    is_default: bool
    is_forced: bool


@dataclass(frozen=True)
class MediaInfo:
    container_format: str
    duration_s: float | None
    size_bytes: int | None
    video: VideoStreamInfo | None
    audio: AudioStreamInfo | None
    subtitles: list[SubtitleStreamInfo] = field(default_factory=list)

    @property
    def has_audio(self) -> bool:
        return self.audio is not None

    @property
    def has_subtitles(self) -> bool:
        return len(self.subtitles) > 0

    def to_dict(self) -> dict[str, Any]:
        """JSON-safe dict for persistence in ``source_videos.media_info_json``."""

        def _as_dict(obj: object) -> dict[str, Any]:
            return {
                k: v for k, v in vars(obj).items()  # dataclass fields
            }

        return {
            "container_format": self.container_format,
            "duration_s": self.duration_s,
            "size_bytes": self.size_bytes,
            "has_audio": self.has_audio,
            "has_subtitles": self.has_subtitles,
            "video": _as_dict(self.video) if self.video else None,
            "audio": _as_dict(self.audio) if self.audio else None,
            "subtitles": [_as_dict(s) for s in self.subtitles],
        }


@dataclass(frozen=True)
class FFmpegService:
    """Typed wrapper around ffmpeg/ffprobe."""

    ffmpeg_path: str = "ffmpeg"
    ffprobe_path: str = "ffprobe"
    ffmpeg_timeout_s: float = 1800.0
    ffprobe_timeout_s: float = 60.0

    @classmethod
    def from_settings(cls, settings: Settings) -> FFmpegService:
        return cls(
            ffmpeg_path=settings.ffmpeg_path,
            ffprobe_path=settings.ffprobe_path,
            ffmpeg_timeout_s=settings.ffmpeg_timeout_s,
            ffprobe_timeout_s=settings.ffprobe_timeout_s,
        )

    # -- availability -----------------------------------------------------

    def is_available(self) -> bool:
        """True iff both binaries exist and pass their version check."""
        try:
            self.check_available()
        except (FFmpegError, OSError, subprocess.SubprocessError):
            return False
        return True

    def resolve(self, exe: str) -> str:
        path = shutil.which(exe)
        if path is None:
            raise FFmpegError(f"media tool not found: {exe!r}")
        return path

    def check_available(self) -> dict[str, str]:
        """Validate both tools exist. Returns versions. Raises FFmpegError."""
        versions: dict[str, str] = {}
        for name, exe in (("ffmpeg", self.ffmpeg_path), ("ffprobe", self.ffprobe_path)):
            resolved = self.resolve(exe)
            result = subprocess.run(  # noqa: S603 — fixed argv, no user input
                [resolved, "-version"],
                capture_output=True,
                text=True,
                timeout=15,
            )
            first = (result.stdout or "").splitlines()
            if result.returncode != 0 or not first:
                raise FFmpegError(f"{name} failed its own version check")
            versions[name] = first[0]
        log.info("media tools validated", extra={"context": versions})
        return versions

    def encoder_available(self, encoder: str) -> bool:
        """True iff the local ffmpeg build lists this encoder.

        Used to resolve ``gpu_mode=auto`` honestly: NVENC is chosen only
        when this build actually offers ``h264_nvenc`` — otherwise the
        renderer falls back to CPU and records that it did.
        """
        try:
            result = self.run(
                self.ffmpeg_path,
                ["-hide_banner", "-encoders"], 15.0)
        except FFmpegError:
            return False
        # -encoders lists one encoder per line as "<flags> <name> <desc>".
        for line in result.stdout.splitlines():
            fields = line.split()
            if len(fields) >= 2 and fields[1] == encoder:
                return True
        return False

    def nvenc_usable(self) -> bool:
        """Test actual CUDA/NVENC initialization, not just FFmpeg's encoder list."""
        try:
            self.run(
                self.ffmpeg_path,
                ["-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                 "color=c=black:s=64x64:r=1:d=1", "-frames:v", "1",
                 "-c:v", "h264_nvenc", "-f", "null", "-"],
                timeout_s=15.0,
            )
        except (FFmpegError, OSError):
            return False
        return True

    # -- raw execution ----------------------------------------------------

    def run(self, exe: str, args: list[str], timeout_s: float) -> subprocess.CompletedProcess[str]:
        """Run a media tool with an argument array. Never shell=True."""
        argv = [self.resolve(exe), *args]
        log.debug(
            "running media tool", extra={"context": {"argv0": argv[0], "n_args": len(argv)}}
        )
        try:
            result = subprocess.run(  # noqa: S603 — argv arrays only, no shell
                argv,
                capture_output=True,
                text=True,
                timeout=timeout_s,
            )
        except subprocess.TimeoutExpired as exc:
            raise FFmpegError(f"{exe} timed out after {timeout_s}s") from exc
        if result.returncode != 0:
            stderr_tail = (result.stderr or "")[-2000:]
            raise FFmpegError(
                f"{exe} exited {result.returncode}: {stderr_tail.strip() or 'no stderr'}"
            )
        return result

    # -- inspection -------------------------------------------------------

    def probe(self, path: Path) -> MediaInfo:
        """ffprobe a media file. Raises FFmpegError for malformed/unsupported
        media (an unusable container produces a non-zero exit or no streams —
        extensions are never trusted)."""
        path = Path(path)
        if not path.is_file():
            raise FFmpegError(f"media file not found: {path.name}")
        result = self.run(
            self.ffprobe_path,
            [
                "-v", "error",
                "-print_format", "json",
                "-show_format",
                "-show_streams",
                str(path),
            ],
            timeout_s=self.ffprobe_timeout_s,
        )
        try:
            payload = json.loads(result.stdout)
        except json.JSONDecodeError as exc:
            raise FFmpegError("ffprobe produced unparseable JSON") from exc

        streams = payload.get("streams") or []
        fmt = payload.get("format") or {}
        if not streams and not fmt.get("format_name"):
            raise FFmpegError(f"not usable media (no streams): {path.name}")

        video = self._video_stream(streams)
        audio = self._audio_stream(streams)
        subtitles = self._subtitle_streams(streams)
        if video is None and audio is None:
            raise FFmpegError(f"media has neither video nor audio: {path.name}")

        duration = _parse_fraction(fmt.get("duration"))
        size = fmt.get("size")
        return MediaInfo(
            container_format=str(fmt.get("format_name", "unknown")),
            duration_s=duration,
            size_bytes=int(size) if size is not None else None,
            video=video,
            audio=audio,
            subtitles=subtitles,
        )

    @staticmethod
    def _video_stream(streams: list[dict[str, Any]]) -> VideoStreamInfo | None:
        for s in streams:
            if s.get("codec_type") == "video":
                return VideoStreamInfo(
                    codec=str(s.get("codec_name", "unknown")),
                    width=int(s.get("width", 0)),
                    height=int(s.get("height", 0)),
                    pix_fmt=s.get("pix_fmt"),
                    frame_rate=_parse_fraction(s.get("avg_frame_rate")),
                    bitrate=int(s["bit_rate"]) if s.get("bit_rate") not in (None, "N/A") else None,
                    start_time_s=_parse_fraction(s.get("start_time")),
                    has_alpha=str((s.get("tags") or {}).get("alpha_mode", "0")) == "1",
                )
        return None

    @staticmethod
    def _audio_stream(streams: list[dict[str, Any]]) -> AudioStreamInfo | None:
        for s in streams:
            if s.get("codec_type") == "audio":
                return AudioStreamInfo(
                    codec=str(s.get("codec_name", "unknown")),
                    sample_rate=int(s["sample_rate"]) if s.get("sample_rate") else None,
                    channels=int(s["channels"]) if s.get("channels") is not None else None,
                    duration_s=_parse_fraction(s.get("duration")),
                    bitrate=int(s["bit_rate"]) if s.get("bit_rate") not in (None, "N/A") else None,
                )
        return None

    @staticmethod
    def _subtitle_streams(streams: list[dict[str, Any]]) -> list[SubtitleStreamInfo]:
        subtitles: list[SubtitleStreamInfo] = []
        sub_idx = 0
        for s in streams:
            if s.get("codec_type") == "subtitle":
                disp = s.get("disposition") or {}
                tags = s.get("tags") or {}
                lang = tags.get("language") or tags.get("lang")
                title = tags.get("title")
                subtitles.append(
                    SubtitleStreamInfo(
                        index=int(s.get("index", sub_idx)),
                        stream_index=sub_idx,
                        codec=str(s.get("codec_name", "unknown")),
                        language=str(lang).lower() if lang else None,
                        title=str(title) if title else None,
                        is_default=bool(disp.get("default", 0)),
                        is_forced=bool(disp.get("forced", 0)),
                    )
                )
                sub_idx += 1
        return subtitles

    def extract_subtitles(self, src: Path, stream_index: int = 0) -> str:
        """Extract a subtitle stream as SRT text from a video file."""
        src = Path(src)
        if not src.is_file():
            raise FFmpegError(f"source video not found: {src.name}")
        result = self.run(
            self.ffmpeg_path,
            [
                "-y",
                "-v", "error",
                "-i", str(src),
                "-map", f"0:s:{stream_index}",
                "-f", "srt",
                "-",
            ],
            timeout_s=60.0,
        )
        return result.stdout or ""

    # -- processing -------------------------------------------------------

    def extract_audio(self, src: Path, dst: Path) -> Path:
        """Extract first audio track as 16 kHz mono PCM WAV.

        Writes atomically (temp file in the destination directory, then
        ``os.replace``) so an interrupted run never leaves a half-written
        artifact. The caller decides overwrite/reuse policy.
        """
        dst = Path(dst)
        dst.parent.mkdir(parents=True, exist_ok=True)
        tmp = dst.with_name(dst.name + ".part")
        try:
            self.run(
                self.ffmpeg_path,
                [
                    "-hide_banner", "-nostdin", "-loglevel", "error", "-y",
                    "-i", str(src),
                    "-vn", "-map", "0:a:0",
                    # .part temp name defeats extension-based muxer guessing
                    "-f", "wav",
                    "-ac", str(AUDIO_CHANNELS),
                    "-ar", str(AUDIO_SAMPLE_RATE),
                    "-c:a", AUDIO_CODEC,
                    str(tmp),
                ],
                timeout_s=self.ffmpeg_timeout_s,
            )
            if not tmp.is_file() or tmp.stat().st_size == 0:
                raise FFmpegError("audio extraction produced an empty file")
            tmp.replace(dst)
        finally:
            tmp.unlink(missing_ok=True)
        return dst

    def slice_kept_audio(
        self,
        src: Path,
        dst: Path,
        kept_intervals: list[tuple[float, float]],
    ) -> Path:
        """Extract and concatenate *kept_intervals* from *src* as 16 kHz mono WAV."""
        if not kept_intervals:
            raise FFmpegError("no kept audio intervals to extract")
        dst = Path(dst)
        dst.parent.mkdir(parents=True, exist_ok=True)
        tmp = dst.with_name(dst.name + ".part")
        try:
            if len(kept_intervals) == 1:
                start_s, end_s = kept_intervals[0]
                dur_s = max(0.05, end_s - start_s)
                args = [
                    "-hide_banner", "-nostdin", "-loglevel", "error", "-y",
                    "-ss", f"{start_s:.3f}",
                    "-i", str(src),
                    "-t", f"{dur_s:.3f}",
                    "-vn", "-f", "wav",
                    "-ac", str(AUDIO_CHANNELS),
                    "-ar", str(AUDIO_SAMPLE_RATE),
                    "-c:a", AUDIO_CODEC,
                    str(tmp),
                ]
            else:
                filters = []
                labels = []
                for idx, (start_s, end_s) in enumerate(kept_intervals):
                    filters.append(
                        f"[0:a]atrim=start={start_s:.3f}:end={end_s:.3f},asetpts=PTS-STARTPTS[a{idx}]"
                    )
                    labels.append(f"[a{idx}]")
                filters.append(f"{''.join(labels)}concat=n={len(kept_intervals)}:v=0:a=1[out]")
                args = [
                    "-hide_banner", "-nostdin", "-loglevel", "error", "-y",
                    "-i", str(src),
                    "-filter_complex", ";".join(filters),
                    "-map", "[out]",
                    "-f", "wav",
                    "-ac", str(AUDIO_CHANNELS),
                    "-ar", str(AUDIO_SAMPLE_RATE),
                    "-c:a", AUDIO_CODEC,
                    str(tmp),
                ]
            self.run(self.ffmpeg_path, args, timeout_s=self.ffmpeg_timeout_s)
            if not tmp.is_file() or tmp.stat().st_size == 0:
                raise FFmpegError("audio slicing produced an empty file")
            tmp.replace(dst)
        finally:
            tmp.unlink(missing_ok=True)
        return dst
