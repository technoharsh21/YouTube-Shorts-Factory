"""Fast, non-authoritative render previews (Phase 14).

A preview answers "what will this roughly look like" without paying full
render cost: low resolution, fast preset, higher CRF, short window. It is
NEVER recorded as an authoritative artifact and NEVER satisfies
validation or publishability — the full-quality render remains the only
source of truth. Same composition code path (layouts) as final renders,
so the preview cannot drift into a different-looking layout.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

from ..logging_setup import get_logger
from .profile import RenderProfile
from .vertical import RenderError, render_vertical

if TYPE_CHECKING:
    from ..media.ffmpeg import FFmpegService
    from ..vision.model import ReframingPlan

log = get_logger("render.preview")

#: Preview canvas scale relative to the profile (0.33 → 356x634-ish for
#: 1080x1920; even dims enforced below).
PREVIEW_SCALE = 0.34
#: Preview quality knobs — deliberately shabby but honest.
PREVIEW_CRF = 30
PREVIEW_PRESET = "veryfast"
#: Cap the previewed window (seconds).
PREVIEW_MAX_S = 8.0


def preview_profile(profile: RenderProfile) -> RenderProfile:
    """Derive the low-cost profile used for previews."""
    width = max(16, int(profile.width * PREVIEW_SCALE) // 2 * 2)
    height = max(16, int(profile.height * PREVIEW_SCALE) // 2 * 2)
    return replace(
        profile,
        name=profile.name + "__preview",
        width=width, height=height,
        crf=PREVIEW_CRF, preset=PREVIEW_PRESET)


def render_preview(
    ffmpeg: FFmpegService,
    *,
    profile: RenderProfile,
    source_path: Path,
    start_s: float,
    end_s: float,
    audio_wav: Path | None,
    out_path: Path,
    plan: ReframingPlan | None = None,
    subtitle_ass_path: Path | None = None,
    subtitle_font_dir: str | None = None,
) -> Path:
    """Render a preview clip. Geometry-only plans are DROPPED: the preview
    canvas size would not match the plan's validated output size, and a
    smart-framing preview is out of scope — layout style still previews
    (background, fit, caption burn) which is what reviewers check.
    """
    if end_s - start_s <= 0:
        raise RenderError("non-positive preview window")
    end_s = min(end_s, start_s + PREVIEW_MAX_S)
    prev = preview_profile(profile)
    out = render_vertical(
        ffmpeg,
        source_path=source_path, start_s=start_s, end_s=end_s,
        audio_wav=audio_wav, out_path=out_path,
        cfg=prev.to_render_config("cpu"),  # previews are always CPU
        plan=None,
        subtitle_ass_path=subtitle_ass_path,
        subtitle_font_dir=subtitle_font_dir,
        layout=prev.layout)
    log.info("preview written (non-authoritative)",
             extra={"context": {"out": out.name,
                                "window_s": round(end_s - start_s, 2)}})
    return out
