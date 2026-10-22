"""Typed layout strategies → deterministic FFmpeg filter graphs.

Each :class:`~.profile.LayoutName` maps to ONE application-generated
filter graph. Graphs are built from validated integers only — the same
guarantee the centered renderer has always had: no caller, user or model
supplies filter text. ``CENTERED``/``SMART`` graphs are produced by the
original ``vertical._filter_graph`` unchanged, so existing renders stay
byte-identical.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from .profile import LayoutName

if TYPE_CHECKING:
    from .vertical import RenderConfig


def build_filter_graph(
    cfg: RenderConfig,
    layout: LayoutName,
    crop_filters: list[str] | None = None,
    subtitle_filter: str | None = None,
    watermark_idx: int | None = None,
) -> str:
    """Compose the ``-filter_complex`` graph for ``layout``.

    ``crop_filters`` carries the validated smart-framing crop (SMART
    layout); ``subtitle_filter`` the renderer-built ``ass=…`` burn. Both
    are produced elsewhere by application code, never by callers.
    ``watermark_idx`` overlays the channel branding logo scaled to
    ``cfg.watermark_w`` at safe-zone ``(watermark_x, watermark_y)`` with
    opacity ``watermark_opacity``.
    """
    from .vertical import _filter_graph

    if layout in (LayoutName.CENTERED, LayoutName.SMART,
                  LayoutName.BLURRED_BACKGROUND):
        # Original graph — unchanged, byte-for-byte, for every existing
        # fingerprint when watermark_idx is None.
        return _filter_graph(cfg, crop_filters, subtitle_filter, watermark_idx)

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

    fg_chain: list[str] = []
    if crop_filters:
        fg_chain.extend(crop_filters)
    if cfg.zoom_scale > 1.0:
        s = f"{cfg.zoom_scale:.3f}"
        fg_chain.append(f"crop=trunc(iw/{s}/2)*2:trunc(ih/{s}/2)*2:(iw-ow)/2:(ih-oh)/2")
    fg_lead = ("," + ",".join(fg_chain) + ",") if fg_chain else ""
    fg_lead_strip = (",".join(fg_chain) + ",") if fg_chain else ""

    if layout is LayoutName.WINDOW_60:
        # 60% cropped window layout: video covers ~60% of canvas height (1152px)
        # cropped to fill that window, with blurred background fill top & bottom.
        win_w = w
        win_h = (
            cfg.bg_window_h if (cfg.bg_window_h and cfg.bg_window_h != 608)
            else int(h * 0.60 // 2 * 2)
        )
        win_x = 0
        win_y = (
            cfg.bg_window_y if (cfg.bg_window_y and cfg.bg_window_y != 656)
            else (h - win_h) // 2
        )
        return (
            f"{speed_chain}{v_in}split=2[bg][fg];"
            f"[bg]scale={w}:{h}:force_original_aspect_ratio=increase,"
            f"crop={w}:{h},gblur=sigma={cfg.gblur_sigma}[bgblur];"
            f"[fg]{fg_lead_strip}scale={win_w}:{win_h}:force_original_aspect_ratio=increase:flags=lanczos,"
            f"crop={win_w}:{win_h}[fgs];"
            f"[bgblur][fgs]overlay={win_x}:{win_y}{base_tail}{wm_chain}"
        )

    if layout is LayoutName.FULL_BLEED:
        # Sharp foreground fills the whole canvas: scale-to-cover + center
        # crop. No background layer — deterministic, no letterbox.
        return (
            f"{speed_chain}{v_in}{fg_lead}scale={w}:{h}:force_original_aspect_ratio=increase:flags=lanczos,"
            f"crop={w}:{h}{base_tail}{wm_chain}"
        )

    if layout in (LayoutName.PRESENTATION, LayoutName.CARD):
        # Presentation / Card layout: foreground is framed cleanly at 94% canvas width
        # with Lanczos scaling, centered vertically on a deeply blurred background canvas.
        w_card = int(w * 0.94 // 2 * 2)
        return (
            f"{speed_chain}{v_in}split=2[bg][fg];"
            f"[bg]scale={w}:{h}:force_original_aspect_ratio=increase,"
            f"crop={w}:{h},gblur=sigma={cfg.gblur_sigma + 8.0}[bgblur];"
            f"[fg]{fg_lead_strip}scale={w_card}:-2:flags=lanczos[fgs];"
            f"[bgblur][fgs]overlay=(W-w)/2:(H-h)/2{base_tail}{wm_chain}"
        )

    if layout is LayoutName.TOP_BOTTOM:
        # Foreground pinned to the TOP of the canvas; blurred fill below
        # reserves the caption band (bottom safe zone) as background.
        return (
            f"{speed_chain}{v_in}split=2[bg][fg];"
            f"[bg]scale={w}:{h}:force_original_aspect_ratio=increase,"
            f"crop={w}:{h},gblur=sigma={cfg.gblur_sigma}[bgblur];"
            f"[fg]{fg_lead_strip}scale={w}:-2[fgs];"
            f"[bgblur][fgs]overlay=(W-w)/2:0{base_tail}{wm_chain}"
        )

    if layout is LayoutName.CUSTOM_TEMPLATE:
        win_x = cfg.bg_window_x
        win_y = cfg.bg_window_y
        win_w = cfg.bg_window_w or w
        win_h = cfg.bg_window_h or int(win_w * 9 / 16)
        if cfg.bg_template_has_alpha:
            # Alpha cutout frame: foreground video placed onto base, template overlayed on top
            return (
                f"color=c=black:s={w}x{h}[base];"
                f"{speed_chain}{v_in}{fg_lead}scale={win_w}:{win_h}:force_original_aspect_ratio=increase:flags=lanczos,crop={win_w}:{win_h}[fg];"
                f"[1:v]scale={w}:{h}:flags=lanczos[frame];"
                f"[base][fg]overlay={win_x}:{win_y}:shortest=1[mid];"
                f"[mid][frame]overlay=0:0{base_tail}{wm_chain}"
            )
        # Solid image / video / gif background: template scaled to canvas, video overlaid in window
        return (
            f"[1:v]scale={w}:{h}:force_original_aspect_ratio=increase:flags=lanczos,crop={w}:{h}[bg];"
            f"{speed_chain}{v_in}{fg_lead}scale={win_w}:{win_h}:force_original_aspect_ratio=increase:flags=lanczos,crop={win_w}:{win_h}[fg];"
            f"[bg][fg]overlay={win_x}:{win_y}:shortest=1{base_tail}{wm_chain}"
        )

    raise ValueError(f"unsupported layout: {layout!r}")


def layout_requires_plan(layout: LayoutName) -> bool:
    return layout is LayoutName.SMART
