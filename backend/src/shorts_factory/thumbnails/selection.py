"""Evidence-backed thumbnail frame selection (Phase 6).

Deterministic strategy chain, best-evidence first. Every choice records
the evidence that produced it, so "why this frame" is answerable from the
artifact metadata alone. NO model is consulted — an LLM does not get to
pick frames, and nothing here guesses at content it cannot measure.

1. ``visual-peak``     — the frame where tracked subjects are largest
                         (Phase 5 track evidence). Per-frame motion is not
                         persisted in the analysis document, so tracked
                         subject area is the measurable signal — documented,
                         not invented. ``Box`` is normalized, so ``area`` is
                         already the subject's share of the frame.
2. ``narration-hook``  — the middle of the first narration segment: the
                         beat the viewer hears first.
3. ``midpoint``        — dead centre of the short. Honest last resort.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from ..narration.model import NarrationScript
from ..vision.model import VisionAnalysis

ThumbnailStrategy = Literal["visual-peak", "narration-hook", "midpoint"]

#: Frames this close to either end are excluded (black-frame / fade risk).
EDGE_GUARD_S = 0.25


class ThumbnailSelection(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    timestamp_s: float = Field(ge=0)
    strategy: ThumbnailStrategy
    reason: str
    #: What the choice was computed from (frame ids, segment ids, …).
    evidence: dict[str, Any] = Field(default_factory=dict)


def _clamp(t: float, duration_s: float) -> float:
    lo = min(EDGE_GUARD_S, max(0.0, duration_s / 4))
    hi = max(lo, duration_s - EDGE_GUARD_S)
    return round(min(max(t, lo), hi), 3)


def select_thumbnail_timestamp(
    *,
    duration_s: float,
    analysis: VisionAnalysis | None = None,
    script: NarrationScript | None = None,
    hook_window_s: float = 8.0,
) -> ThumbnailSelection:
    """Pick the thumbnail timestamp from available evidence."""
    if duration_s <= 0:
        raise ValueError(f"duration_s must be > 0, got {duration_s}")

    peak = _visual_peak(analysis, duration_s)
    if peak is not None:
        t, evidence = peak
        return ThumbnailSelection(
            timestamp_s=_clamp(t, duration_s), strategy="visual-peak",
            reason="largest tracked subject in the rendered short",
            evidence=evidence)

    hook = _narration_hook(script, duration_s, hook_window_s)
    if hook is not None:
        t, evidence = hook
        return ThumbnailSelection(
            timestamp_s=_clamp(t, duration_s), strategy="narration-hook",
            reason="middle of the opening narration beat (hook)",
            evidence=evidence)

    return ThumbnailSelection(
        timestamp_s=_clamp(duration_s / 2, duration_s), strategy="midpoint",
        reason="no vision or narration evidence available",
        evidence={"duration_s": round(duration_s, 3)})


def _visual_peak(
    analysis: VisionAnalysis | None, duration_s: float
) -> tuple[float, dict[str, Any]] | None:
    if analysis is None or not analysis.tracks:
        return None
    by_frame: dict[str, float] = {}
    for tp in analysis.tracks:
        by_frame[tp.frame_id] = max(
            by_frame.get(tp.frame_id, 0.0), tp.box.area)
    if not by_frame:
        return None
    stamps = {f.frame_id: f.timestamp_s for f in analysis.frames}
    start = analysis.start_s

    def score(frame_id: str) -> tuple[float, float]:
        t = stamps.get(frame_id)
        if t is None:
            return (-1.0, 0.0)
        # Shorts thumbnails read best early: full weight in the first half
        # of the short, half after. Documented and deterministic.
        rel = max(0.0, t - start)
        recency = 1.0 if rel <= duration_s / 2 else 0.5
        return (by_frame[frame_id] * recency, -rel)

    best = max(by_frame, key=score)
    rel = stamps.get(best)
    if rel is None:
        return None
    return (
        rel - start,
        {
            "frame_id": best,
            "max_subject_area_ratio": round(by_frame[best], 4),
            "analysis_fingerprint": analysis.fingerprint,
            "tracks": len(analysis.tracks),
        },
    )


def _narration_hook(
    script: NarrationScript | None, duration_s: float, hook_window_s: float
) -> tuple[float, dict[str, Any]] | None:
    if script is None or script.narration_disabled or not script.segments:
        return None
    timed = [
        s for s in script.segments if s.relative_end_s > s.relative_start_s]
    if not timed:
        return None
    first = min(timed, key=lambda s: s.relative_start_s)
    mid = (first.relative_start_s + first.relative_end_s) / 2
    if mid > hook_window_s:
        # Hook beat lands late; the earliest timed word is still the best
        # "what the viewer hears first" evidence available.
        mid = first.relative_start_s
    return mid, {
        "segment_id": first.segment_id,
        "segment_window": [
            round(first.relative_start_s, 3), round(first.relative_end_s, 3)],
        "hook_window_s": hook_window_s,
        "duration_s": round(duration_s, 3),
    }
