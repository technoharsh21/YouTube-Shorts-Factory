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

    if watermark_idx is not None:
        wm_chain = (
            f";[{watermark_idx}:v]scale={cfg.watermark_w}:-2,format=rgba,"
            f"colorchannelmixer=aa={cfg.watermark_opacity:.2f}[wm];"
            f"[v_base][wm]overlay={cfg.watermark_x}:{cfg.watermark_y}:repeatlast=1:format=auto{tail}"
        )
        base_tail = "[v_base]"
    else:
        wm_chain = ""
        base_tail = tail

    pre = ("," + ",".join(crop_filters) + ",") if crop_filters else ""

    if layout is LayoutName.FULL_BLEED:
        # Sharp foreground fills the whole canvas: scale-to-cover + center
        # crop. No background layer — deterministic, no letterbox.
        return (
            f"[0:v]{pre}scale={w}:{h}:force_original_aspect_ratio=increase:flags=lanczos,"
            f"crop={w}:{h}{base_tail}{wm_chain}"
        )

    if layout in (LayoutName.PRESENTATION, LayoutName.CARD):
        # Presentation / Card layout: foreground is framed cleanly at 94% canvas width
        # with Lanczos scaling, centered vertically on a deeply blurred background canvas.
        w_card = int(w * 0.94 // 2 * 2)
        return (
            f"[0:v]split=2[bg][fg];"
            f"[bg]scale={w}:{h}:force_original_aspect_ratio=increase,"
            f"crop={w}:{h},gblur=sigma={cfg.gblur_sigma + 8.0}[bgblur];"
            f"[fg]{pre}scale={w_card}:-2:flags=lanczos[fgs];"
            f"[bgblur][fgs]overlay=(W-w)/2:(H-h)/2{base_tail}{wm_chain}"
        )

    if layout is LayoutName.TOP_BOTTOM:
        # Foreground pinned to the TOP of the canvas; blurred fill below
        # reserves the caption band (bottom safe zone) as background.
        return (
            f"[0:v]split=2[bg][fg];"
            f"[bg]scale={w}:{h}:force_original_aspect_ratio=increase,"
            f"crop={w}:{h},gblur=sigma={cfg.gblur_sigma}[bgblur];"
            f"[fg]{pre}scale={w}:-2[fgs];"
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
                f"[0:v]{pre}scale={win_w}:{win_h}:force_original_aspect_ratio=increase:flags=lanczos,crop={win_w}:{win_h}[fg];"
                f"[1:v]scale={w}:{h}:flags=lanczos[frame];"
                f"[base][fg]overlay={win_x}:{win_y}:shortest=1[mid];"
                f"[mid][frame]overlay=0:0{base_tail}{wm_chain}"
            )
        # Solid image / video / gif background: template scaled to canvas, video overlaid in window
        return (
            f"[1:v]scale={w}:{h}:force_original_aspect_ratio=increase:flags=lanczos,crop={w}:{h}[bg];"
            f"[0:v]{pre}scale={win_w}:{win_h}:force_original_aspect_ratio=increase:flags=lanczos,crop={win_w}:{win_h}[fg];"
            f"[bg][fg]overlay={win_x}:{win_y}:shortest=1{base_tail}{wm_chain}"
        )

    raise ValueError(f"unsupported layout: {layout!r}")


def layout_requires_plan(layout: LayoutName) -> bool:
    return layout is LayoutName.SMART
