"""Deterministic semantic window generation.

NO blind N-second splits. Windows are built from transcript segments only:

Algorithm (documented per spec §4)
----------------------------------
1. Walk transcript segments in time order.
2. Grow a window by appending whole segments until adding the next segment
   would exceed ``max_duration_s`` AND the window already reaches
   ``min_duration_s``. This keeps every window boundary on a real segment
   boundary (speech never cut mid-segment).
3. If a single segment alone exceeds ``max_duration_s`` it is emitted as
   its own oversized window flagged in ``generation_config``
   (``segment_exceeds_max=true``) — it will simply fail duration fit later;
   we never invent mid-segment timestamps here.
4. Once a window closes, the next window restarts from the segment that
   begins no later than ``window_end - overlap_s`` (configurable overlap so
   a moment straddling a boundary appears in at least one window whole).
5. Windows shorter than ``min_duration_s`` at the end of the transcript
   are merged into the previous window when adjacent, else dropped.
6. Scene snapping (optional, deterministic): if a scene boundary lies
   within ``scene_snap_s`` of a window edge, the edge moves to the scene
   boundary (still an original timestamp from scene data, never invented).

Context padding (``context_padding_s``) extends each window's *display*
context for the AI evaluator without changing the clip window itself; the
padded range only selects extra transcript segments as context, it never
trims the candidate boundaries beyond source duration.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, Field, model_validator

from ..media.hashing import stable_fingerprint
from ..media.scenes import ScenesDocument
from ..media.transcript import TranscriptDocument, TranscriptSegment
from .requirements import TimelineCut, normalize_timeline_cuts


class WindowConfig(BaseModel):
    target_duration_s: float = Field(default=30.0, gt=0)
    min_duration_s: float = Field(default=15.0, gt=0)
    max_duration_s: float = Field(default=60.0, gt=0)
    overlap_s: float = Field(default=5.0, ge=0)
    #: Skip beginning / intro theme & credits (seconds).
    intro_skip_s: float = Field(default=0.0, ge=0)
    #: Skip ending / outro credits & preview (seconds).
    outro_skip_s: float = Field(default=0.0, ge=0)
    #: Arbitrary time intervals excluded from candidate extraction (mid-intros, ads, etc.)
    timeline_cuts: list[TimelineCut] = Field(default_factory=list)
    #: Extra seconds of transcript context shown to the evaluator on each
    #: side (does NOT change candidate boundaries).
    context_padding_s: float = Field(default=5.0, ge=0, le=120)
    #: Snap window edges to scene boundaries within this many seconds.
    scene_snap_s: float = Field(default=1.0, ge=0, le=10)

    @model_validator(mode="after")
    def _coherent(self) -> WindowConfig:
        if self.min_duration_s >= self.max_duration_s:
            raise ValueError("window min must be < max")
        if not (self.min_duration_s <= self.target_duration_s <= self.max_duration_s):
            raise ValueError("window target must sit between min and max")
        if self.overlap_s >= self.min_duration_s:
            raise ValueError(
                "overlap_s must be < min_duration_s or windows never advance")
        return self

    def config_fingerprint(self) -> str:
        return stable_fingerprint(self.model_dump())


@dataclass
class WindowCandidate:
    """A proposed window prior to persistence. Boundaries are always
    original transcript (or scene) timestamps."""

    start_s: float
    end_s: float
    segments: list[TranscriptSegment] = field(default_factory=list)
    #: Segments included purely as context (padding), not part of the clip.
    context_segments: list[TranscriptSegment] = field(default_factory=list)
    scene_ids: list[str] = field(default_factory=list)
    generation_config: dict[str, Any] = field(default_factory=dict)

    @property
    def duration_s(self) -> float:
        return self.end_s - self.start_s


def _snap(value: float, boundaries: list[float], tolerance: float) -> float:
    if tolerance <= 0 or not boundaries:
        return value
    best = min(boundaries, key=lambda b: abs(b - value))
    return best if abs(best - value) <= tolerance else value


def generate_windows(
    transcript: TranscriptDocument,
    scenes: ScenesDocument | None,
    config: WindowConfig,
) -> list[WindowCandidate]:
    """Deterministic window pass over a transcript. Pure function."""
    segments = sorted(transcript.segments, key=lambda s: s.start)

    cuts = normalize_timeline_cuts(
        config.timeline_cuts,
        intro_skip_s=config.intro_skip_s,
        outro_skip_s=config.outro_skip_s,
        source_duration_s=transcript.source_duration_s,
    )

    def _cuts_intersect(t0: float, t1: float) -> bool:
        for c in cuts:
            overlap = max(0.0, min(t1, c.end_s) - max(t0, c.start_s))
            if overlap > 0.5:
                return True
        return False

    if cuts:
        def _in_any_cut(seg_start: float, seg_end: float) -> bool:
            dur = max(0.001, seg_end - seg_start)
            for c in cuts:
                mid = (seg_start + seg_end) / 2.0
                if c.start_s <= mid <= c.end_s:
                    return True
                overlap = max(0.0, min(seg_end, c.end_s) - max(seg_start, c.start_s))
                if (overlap / dur) >= 0.3:
                    return True
            return False

        segments = [s for s in segments if not _in_any_cut(s.start, s.end)]

    if not segments:
        return []

    duration_limit = transcript.source_duration_s
    scene_edges: list[float] = []
    if scenes is not None:
        for sc in scenes.scenes:
            scene_edges.extend([sc.start, sc.end])

    windows: list[WindowCandidate] = []
    i = 0
    n = len(segments)
    while i < n:
        seg = segments[i]
        # Single oversized segment: emit as-is, flagged (never split).
        if seg.end - seg.start > config.max_duration_s:
            if not _cuts_intersect(seg.start, seg.end):
                windows.append(
                    WindowCandidate(
                        start_s=seg.start,
                        end_s=seg.end,
                        segments=[seg],
                        generation_config={"segment_exceeds_max": True},
                    )
                )
            i += 1
            continue

        j = i
        while j < n:
            span = segments[j].end - segments[i].start
            if j > i and span > config.max_duration_s:
                break  # adding this segment overflows; close before it
            if j > i and _cuts_intersect(segments[i].start, segments[j].end):
                break  # do not allow window to cross a cut
            if j > i and span >= config.target_duration_s:
                j += 1
                break  # include this segment, then close (target reached)
            j += 1

        # j is exclusive end index of the window
        if j <= i:
            j = i + 1
        win_segments = segments[i:j]
        start_s = win_segments[0].start
        end_s = win_segments[-1].end

        # Scene snapping of edges (uses original scene timestamps only).
        start_s = _snap(start_s, scene_edges, config.scene_snap_s)
        end_s = _snap(end_s, scene_edges, config.scene_snap_s)
        if end_s <= start_s:
            end_s = win_segments[-1].end
        if duration_limit is not None and end_s > duration_limit:
            end_s = duration_limit
        if end_s - start_s > config.max_duration_s:
            start_s = win_segments[0].start
            end_s = min(win_segments[-1].end, duration_limit or win_segments[-1].end)

        # If snapped window touches a cut, clamp edges away from cut
        for c in cuts:
            if c.start_s <= start_s < c.end_s:
                start_s = c.end_s
            if c.start_s < end_s <= c.end_s:
                end_s = c.start_s

        if end_s <= start_s or (end_s - start_s) < max(5.0, config.min_duration_s * 0.5):
            i += 1
            continue

        # Context padding: extra neighboring segments for the evaluator.
        ctx_before = [
            s for s in segments[:i]
            if s.end >= start_s - config.context_padding_s
        ]
        ctx_after = [
            s for s in segments[j:]
            if s.start <= end_s + config.context_padding_s
        ]

        scene_ids: list[str] = []
        if scenes is not None:
            scene_ids = [
                sc.id for sc in scenes.scenes
                if sc.start < end_s and sc.end > start_s
            ]

        windows.append(
            WindowCandidate(
                start_s=start_s,
                end_s=end_s,
                segments=win_segments,
                context_segments=ctx_before + ctx_after,
                scene_ids=scene_ids,
                generation_config={
                    "segment_exceeds_max": False,
                    "snapped_start": start_s != win_segments[0].start,
                    "snapped_end": end_s != win_segments[-1].end,
                },
            )
        )

        # Advance with overlap: next window starts at the last segment
        # beginning before (end_s - overlap), guaranteed strictly ahead.
        next_i = j
        while next_i > i + 1 and segments[next_i - 1].start > end_s - config.overlap_s:
            next_i -= 1
        if next_i <= i:
            next_i = i + 1
        i = next_i

    # Merge trailing too-short window into its predecessor.
    merged: list[WindowCandidate] = []
    for w in windows:
        if (
            merged
            and w.duration_s < config.min_duration_s
            and not w.generation_config.get("segment_exceeds_max")
            and max(merged[-1].end_s, w.end_s) - merged[-1].start_s <= config.max_duration_s
            and not _cuts_intersect(merged[-1].start_s, max(merged[-1].end_s, w.end_s))
        ):
            prev = merged[-1]
            prev.segments = prev.segments + w.segments
            prev.end_s = max(prev.end_s, w.end_s)
            prev.scene_ids = sorted(set(prev.scene_ids) | set(w.scene_ids))
        else:
            merged.append(w)

    # Drop still-too-short windows (only possible if it is the only window).
    usable = [
        w for w in merged
        if w.duration_s >= config.min_duration_s
        or w.generation_config.get("segment_exceeds_max")
        or len(merged) == 1
    ]
    return usable
