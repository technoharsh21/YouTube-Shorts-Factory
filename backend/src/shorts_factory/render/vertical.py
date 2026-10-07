"""9:16 vertical short renderer (Phase 4).

Visual layout (accepted prototype style):

    ┌──────────────┐
    │ blurred,     │   background: source frame scaled to FILL the
    │ enlarged bg  │   1080x1920 canvas (increase + center crop) and
    ├──────────────┤   Gaussian-blurred — never stretched
    │              │   foreground: source scaled to canvas WIDTH,
    │  sharp 16:9  │   centered vertically, aspect preserved
    │              │
    └──────────────┘

Everything about the render (canvas size, fps, CRF, preset, encoder, blur)
is configuration — FFmpeg always receives an argument array, never a shell
string, and never any AI-authored value. A render is NOT complete until
``validate_render`` passes ffprobe inspection (dimensions, codecs, fps,
duration bounds, streams).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from ..logging_setup import get_logger
from ..media.ffmpeg import FFmpegError, FFmpegService, MediaInfo
from ..media.hashing import stable_fingerprint
from ..vision.model import ReframingPlan

if TYPE_CHECKING:
    from .profile import LayoutName

log = get_logger("render.vertical")


class RenderError(RuntimeError):
    """Rendering or post-render validation failed."""


@dataclass(frozen=True)
class RenderConfig:
    """All knobs of the visual render. Defaults = accepted prototype style."""

    width: int = 1080
    height: int = 1920
    fps: int = 30
    #: cpu → libx264 (CRF + preset); nvenc → h264_nvenc (CQ + p-preset).
    encoder: str = "cpu"
    crf: int = 18
    preset: str = "slow"
    audio_bitrate: str = "192k"
    gblur_sigma: float = 20.0
    timeout_s: float = 1800.0

    def fingerprint(self) -> str:
        return stable_fingerprint({
            "width": self.width, "height": self.height, "fps": self.fps,
            "encoder": self.encoder, "crf": self.crf, "preset": self.preset,
            "audio_bitrate": self.audio_bitrate,
            "gblur_sigma": self.gblur_sigma,
        })

    def video_args(self) -> list[str]:
        if self.encoder == "cpu":
            return ["-c:v", "libx264", "-preset", self.preset,
                    "-crf", str(self.crf)]
        if self.encoder == "nvenc":
            # NVENC only when explicitly configured — no GPU assumption.
            return ["-c:v", "h264_nvenc", "-preset", "p5", "-cq",
                    str(self.crf)]
        raise RenderError(f"unknown render encoder: {self.encoder!r}")


def escape_filter_path(path: str) -> str:
    """Escape a filesystem path for use inside a filtergraph quoted value.

    FFmpeg's filtergraph parser applies two escaping layers; inside single
    quotes a literal ``'`` must become ``\\'`` and a literal ``\\`` ``\\\\``.
    Callers pass plain filesystem paths (never AI text, never raw filter
    strings); this just makes the emitted argument correct for any path.
    """
    return path.replace("\\", "\\\\").replace("'", "\\'")


def ass_subtitle_filter(ass_path: Path,
                        font_dir: str | None = None) -> str:
    """The ``ass`` libass filter argument, built by the renderer.

    Only the validated subtitle path (and an optional font directory) go
    in; styling lives inside the ASS file, not in the filter string.
    """
    arg = f"ass=filename='{escape_filter_path(str(ass_path))}'"
    if font_dir:
        arg += f":fontsdir='{escape_filter_path(font_dir)}'"
    return arg


def _filter_graph(
    cfg: RenderConfig,
    crop_filters: list[str] | None = None,
    subtitle_filter: str | None = None,
) -> str:
    """Filter graph. ``crop_filters=None`` and ``subtitle_filter=None`` →
    the EXACT Phase 4/5 centered graph, byte for byte.

    ``crop_filters`` (smart framing): ordered list of one-argument-safe
    filter strings applied to the sharp foreground BEFORE scaling —
    normally a single ``crop=…`` whose x/y are per-frame expressions
    (piecewise-linear from the validated reframing plan). The crop window
    already matches the output aspect exactly, so the following
    ``scale=w:h`` neither stretches nor distorts. The blurred background
    path is unchanged in both modes.

    ``subtitle_filter`` (Phase 6): a renderer-built ``ass=filename=…``
    argument burned on the COMPOSITED frame (after overlay), so captions
    sit over the finished 9:16 image at their safe-area margins.
    """
    w, h = cfg.width, cfg.height
    post = f",{subtitle_filter}" if subtitle_filter else ""
    tail = f"{post},format=yuv420p[v]"
    if crop_filters is None:
        return (
            f"[0:v]split=2[bg][fg];"
            f"[bg]scale={w}:{h}:force_original_aspect_ratio=increase,"
            f"crop={w}:{h},gblur=sigma={cfg.gblur_sigma}[bgblur];"
            f"[fg]scale={w}:-2[fgs];"
            f"[bgblur][fgs]overlay=(W-w)/2:(H-h)/2{tail}"
        )
    pre = ",".join(crop_filters)
    return (
        f"[0:v]split=2[bg][fg];"
        f"[bg]scale={w}:{h}:force_original_aspect_ratio=increase,"
        f"crop={w}:{h},gblur=sigma={cfg.gblur_sigma}[bgblur];"
        f"[fg]{pre},scale={w}:{h}[fgs];"
        f"[bgblur][fgs]overlay=(W-w)/2:(H-h)/2{tail}"
    )


def _smart_crop_filters(plan: ReframingPlan, start_s: float) -> list[str]:
    """Build the foreground ``crop`` filter from PLAN GEOMETRY ONLY.

    The reframing plan carries numbers, never commands (Part 19): the
    expressions below are produced by our own string builder from
    validated integer pixel keyframes and embedded into this renderer's
    own argument array. Single-quote escaping is safe here because the
    builder emits no quote characters. Plan is validated by the caller.
    """
    from ..vision.reframing import plan_crop_expressions

    x_expr, y_expr = plan_crop_expressions(plan, start_s)
    return [
        f"crop={plan.crop_width}:{plan.crop_height}"
        f":x='{x_expr}':y='{y_expr}'"
    ]


def render_vertical(
    ffmpeg: FFmpegService,
    *,
    source_path: Path,
    start_s: float,
    end_s: float,
    audio_wav: Path | None,
    out_path: Path,
    cfg: RenderConfig | None = None,
    plan: ReframingPlan | None = None,
    subtitle_ass_path: Path | None = None,
    subtitle_font_dir: str | None = None,
    layout: LayoutName | None = None,
) -> Path:
    """Render the selected candidate window as a 9:16 H.264/AAC MP4.

    ``start_s``/``end_s`` are absolute source timestamps; the caller has
    already re-validated them against the source duration. ``audio_wav`` is
    the composed mix track (None → silent video). Atomic ``.part`` write.

    ``plan`` (Phase 5 smart framing): a validated ``ReframingPlan``; the
    sharp foreground becomes the dynamically cropped subject window. The
    plan is geometry only — this function re-validates it and rejects
    invalid plans or output-size mismatch instead of rendering garbage.
    ``plan=None`` keeps the exact Phase 4 centered layout.

    ``subtitle_ass_path`` (Phase 6): a validated ASS sidecar burned via
    libass onto the composited frame. The file must exist — captions are
    never silently dropped. ``None`` leaves the filter graph byte-identical
    to Phase 5.
    """
    from ..vision.model import ReframingPlanError, validate_plan

    cfg = cfg or RenderConfig()
    duration_s = end_s - start_s
    if duration_s <= 0:
        raise RenderError(f"non-positive render window {start_s}..{end_s}")
    if audio_wav is not None and not audio_wav.is_file():
        raise RenderError(f"audio track missing: {audio_wav.name}")

    crop_filters: list[str] | None = None
    if plan is not None:
        try:
            validate_plan(plan)
        except ReframingPlanError as exc:
            raise RenderError(f"reframing plan invalid: {exc}") from exc
        if (plan.output_width, plan.output_height) != (cfg.width, cfg.height):
            raise RenderError(
                f"plan output {plan.output_width}x{plan.output_height} "
                f"!= render {cfg.width}x{cfg.height}")
        crop_filters = _smart_crop_filters(plan, start_s)

    subtitle_filter: str | None = None
    if subtitle_ass_path is not None:
        if not Path(subtitle_ass_path).is_file():
            raise RenderError(
                f"subtitle file missing: {subtitle_ass_path} — captions "
                "were requested but never generated (run the caption "
                "stage); refusing to render an uncaptioned short")
        subtitle_filter = ass_subtitle_filter(
            Path(subtitle_ass_path), subtitle_font_dir)

    args: list[str] = [
        "-hide_banner", "-loglevel", "error",
        "-ss", f"{start_s:.3f}", "-t", f"{duration_s:.3f}",
        "-i", str(source_path),
    ]
    if audio_wav is not None:
        args += ["-i", str(audio_wav)]

    from .layouts import build_filter_graph
    from .profile import LayoutName

    graph = build_filter_graph(
        cfg, layout or LayoutName.CENTERED, crop_filters, subtitle_filter)
    args += [
        "-filter_complex", graph,
        "-map", "[v]",
        "-r", str(cfg.fps),
        *cfg.video_args(),
        "-pix_fmt", "yuv420p",
        "-movflags", "+faststart",
    ]
    if audio_wav is not None:
        args += ["-map", "1:a", "-c:a", "aac", "-b:a", cfg.audio_bitrate,
                 "-t", f"{duration_s:.3f}"]
    else:
        args += ["-an"]

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    part = out_path.with_name(out_path.name + ".part")
    try:
        # Explicit mp4 format: the .part temp name hides the extension.
        ffmpeg.run(ffmpeg.ffmpeg_path,
                   [*args, "-f", "mp4", str(part)], cfg.timeout_s)
        if not part.is_file() or part.stat().st_size == 0:
            raise RenderError("render produced an empty file")
        part.replace(out_path)
    except FFmpegError as exc:
        raise RenderError(f"render failed: {exc}") from exc
    finally:
        part.unlink(missing_ok=True)
    log.info("vertical render written", extra={"context": {
        "out": out_path.name, "duration_s": round(duration_s, 3)}})
    return out_path


def validate_render(
    ffmpeg: FFmpegService,
    *,
    path: Path,
    cfg: RenderConfig,
    expected_duration_s: float,
    duration_tolerance_s: float = 0.35,
    expect_audio: bool = True,
) -> MediaInfo:
    """Post-render validation. Raises RenderError with ALL problems found.

    'A render is not COMPLETE until post-render validation succeeds.'
    """
    try:
        info = ffmpeg.probe(path)
    except FFmpegError as exc:
        raise RenderError(f"post-render probe failed: {exc}") from exc

    problems: list[str] = []
    if "mp4" not in (info.container_format or "").lower():
        problems.append(f"container is {info.container_format!r}, not mp4")
    v = info.video
    if v is None:
        problems.append("no video stream")
    else:
        if v.codec != "h264":
            problems.append(f"video codec {v.codec!r}, expected h264")
        if (v.width, v.height) != (cfg.width, cfg.height):
            problems.append(
                f"dimensions {v.width}x{v.height} != "
                f"{cfg.width}x{cfg.height}")
        if v.frame_rate is None or abs(v.frame_rate - cfg.fps) > 0.5:
            problems.append(
                f"frame rate {v.frame_rate} != target {cfg.fps}")
        if v.pix_fmt != "yuv420p":
            problems.append(f"pixel format {v.pix_fmt!r}, expected yuv420p")
    a = info.audio
    if expect_audio:
        if a is None:
            problems.append("expected an audio stream, found none")
        elif a.codec != "aac":
            problems.append(f"audio codec {a.codec!r}, expected aac")
    if info.duration_s is None or abs(
            info.duration_s - expected_duration_s) > duration_tolerance_s:
        problems.append(
            f"duration {info.duration_s} outside "
            f"{expected_duration_s}±{duration_tolerance_s}s")

    if problems:
        raise RenderError(
            "render validation failed: " + "; ".join(problems))
    return info
