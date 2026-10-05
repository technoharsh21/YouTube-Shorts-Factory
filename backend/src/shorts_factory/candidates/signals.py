"""Deterministic candidate signals — raw evidence, not semantic truth.

Each signal is computed independently and stored as its own field (never
collapsed into one opaque number here). ``None`` means *not measurable*
for this source (e.g. no scenes → scene_count None, not 0). Semantic
judgement ("is this funny?") is deliberately absent — that is the AI
evaluation layer's job (spec §7/§8).
"""

from __future__ import annotations

from ..media.scenes import ScenesDocument
from ..media.transcript import TranscriptDocument
from .model import CandidateSignals
from .requirements import ShortRequirements
from .windows import WindowCandidate

#: Words-per-minute treated as "speech present" for density signals.
_SPEECH_RATE_CEILING = 240.0


def compute_signals(
    window: WindowCandidate,
    transcript: TranscriptDocument,
    scenes: ScenesDocument | None,
    requirements: ShortRequirements,
    audio_available: bool | None,
) -> CandidateSignals:
    """Compute raw signals for one window. Pure function."""
    duration = window.duration_s

    # duration_fit: 1.0 inside [min, max], tapering linearly outside.
    lo, hi = requirements.min_duration_s, requirements.max_duration_s
    duration_fit: float | None
    if duration <= 0:
        duration_fit = None
    elif lo <= duration <= hi:
        duration_fit = 1.0
    elif duration < lo:
        duration_fit = max(0.0, duration / lo)
    else:
        duration_fit = max(0.0, 1.0 - (duration - hi) / hi)

    # word / speech stats from the window's own segments only
    word_count = 0
    for seg in window.segments:
        if seg.words:
            word_count += len(seg.words)
        else:
            word_count += max(1, len(seg.text.split()))
    minutes = duration / 60.0
    speech_rate = (word_count / minutes) if minutes > 0 else None

    # transcript_density: fraction of window duration covered by speech
    speech_s = sum(min(s.end, window.end_s) - max(s.start, window.start_s)
                   for s in window.segments)
    transcript_density = min(1.0, max(0.0, speech_s / duration)) if duration > 0 else None

    # dialogue_density: speech coverage weighted toward multi-speaker-like
    # short segments — deterministic proxy: fraction of window occupied by
    # segments shorter than 8 s (rapid exchange) ∩ speech coverage.
    quick_s = sum(
        min(s.end, window.end_s) - max(s.start, window.start_s)
        for s in window.segments
        if (s.end - s.start) < 8.0
    )
    dialogue_density = min(1.0, max(0.0, quick_s / duration)) if duration > 0 else None

    scene_count: int | None = None
    boundary_alignment: float | None = None
    if scenes is not None:
        scene_count = len(window.scene_ids)
        edges = [e for sc in scenes.scenes for e in (sc.start, sc.end)]
        if edges:
            def _edge_dist(t: float) -> float:
                d = min(abs(e - t) for e in edges)
                return max(0.0, 1.0 - d / max(1.0, duration * 0.1))
            boundary_alignment = (_edge_dist(window.start_s) + _edge_dist(window.end_s)) / 2.0

    # context_completeness (deterministic part only): do window edges land
    # on segment boundaries (complete utterances)? AI layer refines this.
    starts = {s.start for s in transcript.segments}
    ends = {s.end for s in transcript.segments}
    start_ok = any(abs(window.start_s - t) < 0.05 for t in starts)
    end_ok = any(abs(window.end_s - t) < 0.05 for t in ends)
    context_completeness = (0.5 * start_ok + 0.5 * end_ok) if (starts or ends) else None

    if speech_rate is not None and speech_rate > _SPEECH_RATE_CEILING:
        speech_rate = _SPEECH_RATE_CEILING

    return CandidateSignals(
        duration_fit=duration_fit,
        transcript_density=transcript_density,
        dialogue_density=dialogue_density,
        scene_count=scene_count,
        scene_boundary_alignment=boundary_alignment,
        context_completeness=context_completeness,
        audio_available=audio_available,
        word_count=word_count,
        speech_rate_wpm=round(speech_rate, 2) if speech_rate is not None else None,
        overlap_ratio=None,  # filled by dedup pass
    )


def prefilter(
    signals: CandidateSignals,
    requirements: ShortRequirements,
) -> str | None:
    """Deterministic pre-filter ONLY (spec §8).

    Returns a rejection reason, or None to keep the candidate.
    Deliberately minimal: no keyword semantics ("funny" detection is the
    AI layer's job). Drops windows that cannot possibly satisfy hard
    constraints.
    """
    if signals.duration_fit is not None and signals.duration_fit <= 0.0:
        return "duration_fit_zero: window cannot satisfy requested duration"
    if signals.word_count == 0:
        return "no_transcript_content: silent window"
    return None
