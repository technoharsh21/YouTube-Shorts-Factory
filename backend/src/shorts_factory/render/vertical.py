"""9:16 vertical short renderer (Phase 4 / Phase AI Director).

Visual layout (accepted prototype style):

    ┌──────────────┐
    │ blurred,     │   background: source frame scaled to FILL the
    │ enlarged bg  │   1080x1920 canvas (increase + center crop) and
    ├──────────────┤   Gaussian-blurred — never stretched
    │              │   foreground: source scaled to canvas WIDTH,
    │  sharp 16:9  │   centered vertically, aspect preserved
    │              │
    └──────────────┘

Phase AI Director multi-shot render: when ``shots`` is provided, renders
multiple editorial shots and concatenates them with transitions.

Everything about the render (canvas size, fps, CRF, preset, encoder, blur)
is configuration — FFmpeg always receives an argument array, never a shell
string, and never any AI-authored value. A render is NOT complete until
``validate_render`` passes ffprobe inspection (dimensions, codecs, fps,
duration bounds, streams).
"""

from __future__ import annotations

from dataclasses import dataclass, replace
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


#: Cross-fade length for a planned transition (Phase AI Director). Shots that
#: transition out receive a frozen tail this long so the overlap does not
#: shorten the finished Short or duplicate frames from the incoming shot.
TRANSITION_DURATION_S = 0.5


@dataclass(frozen=True)
class ShotRenderSpec:
    """One shot in a multi-shot render plan (Phase AI Director).

    All fields are typed configuration — no AI-authored strings.
    """

    #: Source-absolute start time (seconds).
    start_s: float
    #: Source-absolute end time (seconds); must be > start_s.
    end_s: float
    #: Layout strategy for this shot.
    layout: LayoutName
    #: Transition OUT of this shot. "" = cut.
    transition: str = ""
    purpose: str = "action"
    transition_asset_id: str | None = None
    transition_asset_path: str | None = None
    #: Punch-in scale (1.0 = no zoom, 2.0 = 2× zoom in).
    punch_in_scale: float = 1.0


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
    bg_template_path: str | None = None
    bg_template_media_type: str = "image"  # "image", "gif", "video"
    bg_template_has_alpha: bool = False
    bg_window_x: int = 0
    bg_window_y: int = 656
    bg_window_w: int = 1080
    bg_window_h: int = 608
    # Watermark overlay (branding)
    watermark_path: str | None = None
    watermark_opacity: float = 0.6
    watermark_x: int = 60
    watermark_y: int = 130
    watermark_w: int = 140
    # Zoom / punch-in scale (1.0 = normal, 1.06 = 106% zoom)
    zoom_scale: float = 1.0
    # Color grade (1.0 = unaltered, 1.05 = +5% contrast/saturation)
    contrast: float = 1.0
    saturation: float = 1.0
    brightness: float = 0.0
    # Video playback speed (1.0 = normal, 1.03 = 1.03x playback speed)
    video_speed: float = 1.0

    def fingerprint(self) -> str:
        d: dict[str, object] = {
            "width": self.width,
            "height": self.height,
            "fps": self.fps,
            "encoder": self.encoder,
            "crf": self.crf,
            "preset": self.preset,
            "audio_bitrate": self.audio_bitrate,
            "gblur_sigma": self.gblur_sigma,
            "bg_template": self.bg_template_path,
            "bg_has_alpha": self.bg_template_has_alpha,
            "bg_window": [self.bg_window_x, self.bg_window_y, self.bg_window_w, self.bg_window_h],
        }
        if self.watermark_path:
            d["watermark"] = [
                self.watermark_path,
                self.watermark_opacity,
                self.watermark_x,
                self.watermark_y,
                self.watermark_w,
            ]
        if self.zoom_scale != 1.0:
            d["zoom_scale"] = round(self.zoom_scale, 4)
        if self.contrast != 1.0 or self.saturation != 1.0 or self.brightness != 0.0:
            d["color_grade"] = [
                round(self.contrast, 4),
                round(self.saturation, 4),
                round(self.brightness, 4),
            ]
        if self.video_speed != 1.0:
            d["video_speed"] = round(self.video_speed, 4)
        return stable_fingerprint(d)

    def video_args(self) -> list[str]:
        if self.encoder == "cpu":
            return ["-c:v", "libx264", "-preset", self.preset, "-crf", str(self.crf)]
        if self.encoder == "nvenc":
            # NVENC only when explicitly configured — no GPU assumption.
            return ["-c:v", "h264_nvenc", "-preset", "p5", "-cq", str(self.crf)]
        raise RenderError(f"unknown render encoder: {self.encoder!r}")


def escape_filter_path(path: str) -> str:
    """Escape a filesystem path for use inside a filtergraph quoted value.

    FFmpeg's filtergraph parser applies two escaping layers; inside single
    quotes a literal ``'`` must become ``\\'``, a literal ``\\`` ``\\\\``,
    and ``:`` (e.g. Windows drive letters like ``G:``) must become ``\\:``
    so it is not parsed as an option separator.
    Callers pass plain filesystem paths (never AI text, never raw filter
    strings); this just makes the emitted argument correct for any path.
    """
    return path.replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")


def ass_subtitle_filter(ass_path: Path, font_dir: str | None = None) -> str:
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
    watermark_idx: int | None = None,
) -> str:
    """Filter graph. ``crop_filters=None``, ``subtitle_filter=None`` and
    ``watermark_idx=None`` → the EXACT Phase 4/5 centered graph, byte for byte.

    ``crop_filters`` (smart framing): ordered list of one-argument-safe
    filter strings applied to the sharp foreground BEFORE scaling —
    normally a single ``crop=…`` whose x/y are per-frame expressions
    (piecewise-linear from the validated reframing plan). The crop window
    already matches the output aspect exactly, so the following
    ``scale=w:h`` neither stretches nor distorts. The blurred background
    path is unchanged in both modes.

    ``watermark_idx`` (Channel branding): index of the watermark image input.
    Overlaid on the composited base frame in the safe zone with configurable
    opacity and scaling before captions.

    ``subtitle_filter`` (Phase 6): a renderer-built ``ass=filename=…``
    argument burned on the COMPOSITED frame (after overlay), so captions
    sit over the finished 9:16 image at their safe-area margins.
    """
    w, h = cfg.width, cfg.height
    post = f",{subtitle_filter}" if subtitle_filter else ""
    tail = f"{post},format=yuv420p[v]"

    color_filt = ""
    if cfg.contrast != 1.0 or cfg.saturation != 1.0 or cfg.brightness != 0.0:
        c_parts = [f"contrast={cfg.contrast:.2f}", f"saturation={cfg.saturation:.2f}"]
        if cfg.brightness != 0.0:
            c_parts.append(f"brightness={cfg.brightness:.2f}")
        color_filt = f",eq={':'.join(c_parts)}"

    if watermark_idx is not None:
        wm_chain = (
            f";[{watermark_idx}:v]scale={cfg.watermark_w}:-2,format=rgba,"
            f"colorchannelmixer=aa={cfg.watermark_opacity:.2f}[wm];"
            f"[v_base][wm]overlay={cfg.watermark_x}:{cfg.watermark_y}:repeatlast=1:format=auto{tail}"
        )
        base_tail = f"{color_filt}[v_base]"
    else:
        wm_chain = ""
        base_tail = f"{color_filt}{tail}"

    # Speed shift: setpts on input 0:v
    v_in = "[0:v]"
    speed_chain = ""
    if cfg.video_speed != 1.0 and cfg.video_speed > 0:
        speed_chain = f"[0:v]setpts=PTS/{cfg.video_speed:.4f}[v_spd];"
        v_in = "[v_spd]"

    # Zoom crop on foreground
    zoom_crop = ""
    if cfg.zoom_scale > 1.0:
        s = f"{cfg.zoom_scale:.3f}"
        zoom_crop = f"crop=trunc(iw/{s}/2)*2:trunc(ih/{s}/2)*2:(iw-ow)/2:(ih-oh)/2,"

    if crop_filters is None:
        return (
            f"{speed_chain}{v_in}split=2[bg][fg];"
            f"[bg]scale={w}:{h}:force_original_aspect_ratio=increase,"
            f"crop={w}:{h},gblur=sigma={cfg.gblur_sigma}[bgblur];"
            f"[fg]{zoom_crop}scale={w}:-2[fgs];"
            f"[bgblur][fgs]overlay=(W-w)/2:(H-h)/2{base_tail}{wm_chain}"
        )
    pre = ",".join(crop_filters) + ","
    return (
        f"{speed_chain}{v_in}split=2[bg][fg];"
        f"[bg]scale={w}:{h}:force_original_aspect_ratio=increase,"
        f"crop={w}:{h},gblur=sigma={cfg.gblur_sigma}[bgblur];"
        f"[fg]{pre}{zoom_crop}scale={w}:{h}[fgs];"
        f"[bgblur][fgs]overlay=(W-w)/2:(H-h)/2{base_tail}{wm_chain}"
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
    return [f"crop={plan.crop_width}:{plan.crop_height}:x='{x_expr}':y='{y_expr}'"]


def _append_effect_overlays(
    graph: str, overlays: list[tuple[Path, float]], first_input: int, cfg: RenderConfig,
) -> tuple[str, str]:
    """Append timestamped local overlays using only application-built filters."""
    import math

    joined = "[v]"
    statements = [graph]
    for index, (_, start_s) in enumerate(overlays):
        if not math.isfinite(start_s) or start_s < 0:
            raise RenderError("invalid effect timestamp")
        layer = f"[effect{index}]"
        output = f"[effect_out{index}]"
        statements.append(
            f"[{first_input + index}:v]scale={cfg.width}:{cfg.height}:"
            f"force_original_aspect_ratio=increase,crop={cfg.width}:{cfg.height},"
            f"format=rgba,setpts=PTS-STARTPTS+{start_s:.3f}/TB{layer}"
        )
        statements.append(f"{joined}{layer}overlay=0:0:eof_action=pass:repeatlast=0{output}")
        joined = output
    return ";".join(statements), joined


def _overlay_input_args(ffmpeg: FFmpegService, path: Path) -> list[str]:
    """Use libvpx decoders for WebM alpha, which native VPx decoders drop."""
    if not path.is_file():
        raise RenderError(f"overlay missing: {path.name}")
    if path.suffix.lower() == ".webm":
        try:
            video = ffmpeg.probe(path).video
        except FFmpegError as exc:
            raise RenderError(f"cannot probe overlay: {path.name}") from exc
        if video and video.codec in ("vp8", "vp9"):
            decoder = "libvpx" if video.codec == "vp8" else "libvpx-vp9"
            return ["-c:v", decoder, "-i", str(path)]
    return ["-i", str(path)]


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
    shots: list[ShotRenderSpec] | None = None,
    effect_overlays: list[tuple[Path, float]] | None = None,
) -> Path:
    """Render the selected candidate window as a 9:16 H.264/AAC MP4.

    ``start_s``/``end_s`` are absolute source timestamps; the caller has
    already re-validated them against the source duration. ``audio_wav`` is
    the composed mix track (None → silent video). Atomic ``.part`` write.

    ``shots`` (Phase AI Director): when provided, renders multiple editorial
    shots from the DirectorPlan and concatenates them with transitions.
    When ``shots`` is None, renders the single continuous window
    (exact Phase 4/5/14 behavior).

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
                f"!= render {cfg.width}x{cfg.height}"
            )
        crop_filters = _smart_crop_filters(plan, start_s)

    subtitle_filter: str | None = None
    if subtitle_ass_path is not None:
        if not Path(subtitle_ass_path).is_file():
            raise RenderError(
                f"subtitle file missing: {subtitle_ass_path} — captions "
                "were requested but never generated (run the caption "
                "stage); refusing to render an uncaptioned short"
            )
        subtitle_filter = ass_subtitle_filter(Path(subtitle_ass_path), subtitle_font_dir)

    # Phase AI Director multi-shot render: when shots is provided, render each
    # editorial shot separately and concatenate them with transitions.
    if shots is not None:
        return _render_multi_shot(
            ffmpeg,
            source_path,
            audio_wav,
            out_path,
            cfg,
            shots,
            subtitle_filter,
            plan,
            effect_overlays,
        )

    args: list[str] = [
        "-hide_banner",
        "-loglevel",
        "error",
        "-ss",
        f"{start_s:.3f}",
        "-t",
        f"{duration_s:.3f}",
        "-i",
        str(source_path),
    ]

    from .layouts import build_filter_graph
    from .profile import LayoutName

    effective_layout = layout or LayoutName.CENTERED
    template_idx: int | None = None
    if (
        effective_layout is LayoutName.CUSTOM_TEMPLATE
        and cfg.bg_template_path
        and Path(cfg.bg_template_path).is_file()
    ):
        template_idx = 1
        t_path = Path(cfg.bg_template_path)
        is_loopable = cfg.bg_template_media_type in ("video", "gif")
        if is_loopable:
            args += ["-stream_loop", "-1", "-t", f"{duration_s:.3f}", "-i", str(t_path)]
        else:
            args += ["-loop", "1", "-t", f"{duration_s:.3f}", "-i", str(t_path)]

    # Branding watermark input
    watermark_idx: int | None = None
    if cfg.watermark_path and Path(cfg.watermark_path).is_file():
        watermark_idx = 1 if template_idx is None else 2
        args += ["-i", str(cfg.watermark_path)]

    overlay_idx = 1 + (1 if template_idx is not None else 0) + (
        1 if watermark_idx is not None else 0
    )
    for effect_path, _ in effect_overlays or []:
        args += _overlay_input_args(ffmpeg, effect_path)
    audio_idx = overlay_idx + len(effect_overlays or [])
    if audio_wav is not None:
        args += ["-i", str(audio_wav)]

    out_duration_s = duration_s / cfg.video_speed if cfg.video_speed > 0 else duration_s
    graph = build_filter_graph(cfg, effective_layout, crop_filters, subtitle_filter, watermark_idx)
    graph, output_label = _append_effect_overlays(graph, effect_overlays or [], overlay_idx, cfg)
    args += [
        "-filter_complex",
        graph,
        "-map",
        output_label,
        "-r",
        str(cfg.fps),
        *cfg.video_args(),
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        "-t",
        f"{out_duration_s:.3f}",
    ]
    if audio_wav is not None:
        args += [
            "-map",
            f"{audio_idx}:a",
            "-c:a",
            "aac",
            "-b:a",
            cfg.audio_bitrate,
            "-t",
            f"{out_duration_s:.3f}",
        ]
    else:
        args += ["-an"]

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    part = out_path.with_name(out_path.name + ".part")
    try:
        # Explicit mp4 format: the .part temp name hides the extension.
        ffmpeg.run(ffmpeg.ffmpeg_path, [*args, "-f", "mp4", str(part)], cfg.timeout_s)
        if not part.is_file() or part.stat().st_size == 0:
            raise RenderError("render produced an empty file")
        part.replace(out_path)
    except FFmpegError as exc:
        raise RenderError(f"render failed: {exc}") from exc
    finally:
        part.unlink(missing_ok=True)
    log.info(
        "vertical render written",
        extra={"context": {"out": out_path.name, "duration_s": round(duration_s, 3)}},
    )
    return out_path


def _render_multi_shot(
    ffmpeg: FFmpegService,
    source_path: Path,
    audio_wav: Path | None,
    out_path: Path,
    cfg: RenderConfig,
    shots: list[ShotRenderSpec],
    subtitle_filter: str | None,
    plan: ReframingPlan | None = None,
    effect_overlays: list[tuple[Path, float]] | None = None,
) -> Path:
    """Render an editorial multi-shot Short in ONE FFmpeg pass.

    Phase AI Director. Each shot is a separately seeked input of the SAME
    source file — real footage only, every range already validated against
    the candidate window by the DirectorPlan. Per-shot layout, punch-in and
    smart crop are application-built filter chains (never AI-authored
    strings); the chains are then joined into one timeline: hard cuts use
    ``concat``, transitions use ``xfade``.

    A shot that transitions out is rendered ``TRANSITION_DURATION_S`` longer
    than planned so the cross-fade overlap consumes the pad. The finished
    duration therefore equals the sum of the planned shot durations exactly,
    which keeps the narration track and caption timings aligned.

    Captions are burned once onto the COMPOSITED timeline, and the audio mix
    is muxed once — identical treatment to the single-window render.
    """
    from .layouts import build_filter_graph
    from .profile import LayoutName

    if not shots:
        raise RenderError("multi-shot render requires at least one shot")
    for i, shot in enumerate(shots):
        if shot.end_s <= shot.start_s:
            raise RenderError(f"shot {i}: non-positive window {shot.start_s}..{shot.end_s}")

    t = TRANSITION_DURATION_S

    # Build per-shot chains at 1.0x video speed and 1.0x zoom so cuts/transitions
    # join cleanly without pad collisions, and punch-in/zoom is applied cleanly via eff_punch
    shot_cfg = replace(cfg, video_speed=1.0, zoom_scale=1.0)

    # ── per-shot chains (layout + punch-in + smart crop) ───────────────
    statements: list[str] = []
    seg_lens: list[float] = []
    for i, shot in enumerate(shots):
        dur = round(shot.end_s - shot.start_s, 3)
        transitions_out = bool(shot.transition) and i < len(shots) - 1
        seg_len = round(dur + (t if transitions_out else 0.0), 3)
        seg_lens.append(seg_len)

        layout = shot.layout or LayoutName.CENTERED
        crop_filters: list[str] | None = None
        if layout is LayoutName.SMART:
            if plan is None:
                # No tracking geometry for this window: fall back to
                # centered blurred-background framing.
                log.info(
                    "smart shot has no reframing plan — using centered fallback",
                    extra={"context": {"shot": i}},
                )
                layout = LayoutName.CENTERED
            else:
                crop_filters = _smart_crop_filters(plan, shot.start_s)

        graph = build_filter_graph(shot_cfg, layout, crop_filters, None)
        # The shared graph is written for a single input; retarget it at
        # this shot's input index and give its output a unique label.
        chain = graph.replace("[0:v]", f"[{i}:v]", 1)
        # Intermediate pad labels must be unique across the whole graph: the
        # layered layouts (centered/blurred/smart) all name theirs [bg]/[fg]/…
        # and two shots in one filter_complex would otherwise collide.
        for label in ("bg", "fg", "bgblur", "fgs", "v_base"):
            chain = chain.replace(f"[{label}]", f"[{label}{i}]")
        if not chain.endswith("[v]"):  # defensive — graphs end with [v]
            raise RenderError(f"unexpected filter graph for shot {i}")
        chain = chain[: -len("[v]")].rstrip(",")

        # Global zoom is an explicit effect on top of the Director's per-shot punch-in.
        eff_punch = min(3.0, shot.punch_in_scale * cfg.zoom_scale)
        if eff_punch > 1.0:
            # Punch-in = tighter CENTER crop of the same real frame, then the
            # layout scales it back up to the canvas. No stretching, no zoom
            # filter, no invented pixels.
            s = f"{eff_punch:.3f}"
            chain = (
                f"[{i}:v]crop=trunc(iw/{s}/2)*2:trunc(ih/{s}/2)*2"
                f":(iw-ow)/2:(ih-oh)/2[p{i}];"
                f"{chain.replace(f'[{i}:v]', f'[p{i}]', 1)}"
            )
        # settb/setpts: each seeked input arrives with the CONTAINER's
        # timebase (e.g. 1/1000000 for MP4), which xfade refuses to mix with a
        # sibling chain at 1/fps ("First input link main timebase … do not
        # match"). Normalising both the timebase and the start stamp is what
        # makes the join legal; concat needs the same treatment for cuts.
        statements.append(
            f"{chain},fps={cfg.fps},setsar=1,settb=AVTB,"
            f"setpts=PTS-STARTPTS,tpad=stop_mode=clone:stop_duration={seg_len:.3f},"
            f"trim=duration={seg_len:.3f}[sv{i}]"
        )

    # ── join the timeline ──────────────────────────────────────────────
    transition_overlays: list[tuple[Path, float]] = []
    if len(shots) == 1:
        joined = "[sv0]"
        total_s = seg_lens[0]
    else:
        left = "[sv0]"
        total_s = seg_lens[0]
        for i in range(1, len(shots)):
            out = "[jv]" if i < len(shots) - 1 else "[sv_end]"
            transition = shots[i - 1].transition
            if transition:
                offset = round(total_s - t, 3)
                statements.append(
                    f"{left}[sv{i}]xfade=transition={_xfade_expr(transition)}"
                    f":duration={t}:offset={offset}{out}"
                )
                overlay_path = shots[i - 1].transition_asset_path
                if overlay_path and Path(overlay_path).is_file():
                    transition_overlays.append((Path(overlay_path), offset))
                total_s = round(total_s + seg_lens[i] - t, 3)
            else:
                statements.append(f"{left}[sv{i}]concat=n=2:v=1:a=0{out}")
                total_s = round(total_s + seg_lens[i], 3)
            left = out
        joined = left

        for overlay_number, (_, start_s) in enumerate(transition_overlays):
            input_index = len(shots) + overlay_number
            overlay_label = f"tx{overlay_number}"
            output_label = f"vtx{overlay_number}"
            statements.append(
                f"[{input_index}:v]scale={cfg.width}:{cfg.height}:"
                "force_original_aspect_ratio=increase,"
                f"crop={cfg.width}:{cfg.height},format=rgba,"
                f"trim=duration={t:.3f},setpts=PTS-STARTPTS+{start_s:.3f}/TB"
                f"[{overlay_label}]"
            )
            statements.append(
                f"{joined}[{overlay_label}]overlay=0:0:eof_action=pass:shortest=0"
                f"[{output_label}]"
            )
            joined = f"[{output_label}]"

    # Speed shift: accelerate the joined timeline so all cuts and transitions stay in lockstep
    if cfg.video_speed != 1.0 and cfg.video_speed > 0:
        statements.append(f"{joined}setpts=PTS/{cfg.video_speed:.4f}[v_spd]")
        joined = "[v_spd]"
        out_total_s = total_s / cfg.video_speed
    else:
        out_total_s = total_s

    # ``joined`` is a bare pad label: in filtergraph syntax the label attaches
    # DIRECTLY to the first filter — a comma there declares an empty filter
    # name and FFmpeg fails with ``No such filter: ''``.
    watermark_idx: int | None = None
    if cfg.watermark_path and Path(cfg.watermark_path).is_file():
        watermark_idx = len(shots) + len(transition_overlays)
        statements.append(
            f"[{watermark_idx}:v]scale={cfg.watermark_w}:-2,format=rgba,"
            f"colorchannelmixer=aa={cfg.watermark_opacity:.2f}[wm]"
        )
        statements.append(
            f"{joined}[wm]overlay={cfg.watermark_x}:{cfg.watermark_y}:repeatlast=1:format=auto[v_wm]"
        )
        joined = "[v_wm]"

    if subtitle_filter:
        statements.append(f"{joined}{subtitle_filter},format=yuv420p[v]")
    else:
        statements.append(f"{joined}format=yuv420p[v]")

    args: list[str] = ["-hide_banner", "-loglevel", "error"]
    for shot in shots:
        duration = shot.end_s - shot.start_s
        args += ["-ss", f"{shot.start_s:.3f}", "-t", f"{duration:.3f}", "-i", str(source_path)]
    for input_overlay_path, _ in transition_overlays:
        args += ["-stream_loop", "-1", *_overlay_input_args(ffmpeg, input_overlay_path)]
    if watermark_idx is not None:
        args += ["-i", str(cfg.watermark_path)]

    effect_index = len(shots) + len(transition_overlays) + (1 if watermark_idx is not None else 0)
    for effect_overlay_path, _ in effect_overlays or []:
        args += _overlay_input_args(ffmpeg, effect_overlay_path)
    audio_index = effect_index + len(effect_overlays or [])
    if audio_wav is not None:
        args += ["-i", str(audio_wav)]

    graph, output_label = _append_effect_overlays(
        ";".join(statements), effect_overlays or [], effect_index, cfg,
    )
    args += [
        "-filter_complex",
        graph,
        "-map",
        output_label,
        "-r",
        str(cfg.fps),
        *cfg.video_args(),
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        "-t",
        f"{out_total_s:.3f}",
    ]
    if audio_wav is not None:
        args += [
            "-map",
            f"{audio_index}:a",
            "-c:a",
            "aac",
            "-b:a",
            cfg.audio_bitrate,
            "-t",
            f"{out_total_s:.3f}",
        ]
    else:
        args += ["-an"]

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    part = out_path.with_name(out_path.name + ".part")
    try:
        ffmpeg.run(ffmpeg.ffmpeg_path, [*args, "-f", "mp4", str(part)], cfg.timeout_s)
        if not part.is_file() or part.stat().st_size == 0:
            raise RenderError("multi-shot render produced an empty file")
        part.replace(out_path)
    except FFmpegError as exc:
        raise RenderError(f"multi-shot render failed: {exc}") from exc
    finally:
        part.unlink(missing_ok=True)
    log.info(
        "multi-shot render written",
        extra={"context": {
            "out": out_path.name, "shots": len(shots),
            "duration_s": round(out_total_s, 3),
        }},
    )
    return out_path


def _xfade_expr(transition: str) -> str:
    """Map our transition name to the FFmpeg ``xfade`` transition name."""
    return {
        "fade": "fade",
        "dissolve": "dissolve",
        "smoothleft": "smoothleft",
        "circleopen": "circleopen",
        "smoothright": "smoothright",
        "wipeup": "wipeup",
        "fadeblack": "fadeblack",
        "zoomin": "zoomin",
        "radial": "radial",
    }.get(transition, "fade")


def validate_render(
    ffmpeg: FFmpegService,
    *,
    path: Path,
    cfg: RenderConfig,
    expected_duration_s: float,
    duration_tolerance_s: float = 1.25,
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
            problems.append(f"dimensions {v.width}x{v.height} != {cfg.width}x{cfg.height}")
        if v.frame_rate is None or abs(v.frame_rate - cfg.fps) > 0.5:
            problems.append(f"frame rate {v.frame_rate} != target {cfg.fps}")
        if v.pix_fmt != "yuv420p":
            problems.append(f"pixel format {v.pix_fmt!r}, expected yuv420p")
    a = info.audio
    if expect_audio:
        if a is None:
            problems.append("expected an audio stream, found none")
        elif a.codec != "aac":
            problems.append(f"audio codec {a.codec!r}, expected aac")
    target_dur = (
        expected_duration_s / cfg.video_speed if cfg.video_speed > 0 else expected_duration_s
    )
    if info.duration_s is None or abs(info.duration_s - target_dur) > duration_tolerance_s:
        problems.append(
            f"duration {info.duration_s} outside {target_dur:.3f}±{duration_tolerance_s}s"
        )

    if problems:
        raise RenderError("render validation failed: " + "; ".join(problems))
    return info
