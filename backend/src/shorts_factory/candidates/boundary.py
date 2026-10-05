"""Deterministic boundary resolution.

AI output never contains timestamps. It references *transcript segment IDs*
(optionally word indexes within a segment); this module resolves those
references to timestamps that exist in the source data. Invalid references
are REJECTED (exception), never repaired by guessing (spec §6).

Guarantees enforced here:
- 0 <= start < end
- end <= source duration (when known)
- resolved bounds come only from segment/word timestamps present in the
  transcript document
"""

from __future__ import annotations

from dataclasses import dataclass

from ..media.scenes import ScenesDocument
from ..media.transcript import TranscriptDocument


class BoundaryError(ValueError):
    """AI referenced something that does not exist in source data."""


@dataclass(frozen=True)
class ResolvedWindow:
    start_s: float
    end_s: float
    segment_ids: tuple[str, ...]


def resolve_segment_refs(
    transcript: TranscriptDocument,
    start_segment_id: str,
    end_segment_id: str,
    *,
    scenes: ScenesDocument | None = None,
    scene_snap_s: float = 0.0,
) -> ResolvedWindow:
    """Resolve (start_segment_id, end_segment_id) to absolute timestamps.

    Raises :class:`BoundaryError` for unknown IDs, reversed order, or
    windows exceeding the source duration.
    """
    segs = {seg.id: seg for seg in transcript.segments}
    start_seg = segs.get(start_segment_id)
    end_seg = segs.get(end_segment_id)
    if start_seg is None:
        raise BoundaryError(f"unknown start segment id {start_segment_id!r}")
    if end_seg is None:
        raise BoundaryError(f"unknown end segment id {end_segment_id!r}")

    start = start_seg.start
    end = end_seg.end
    if end <= start:
        raise BoundaryError(
            f"resolved window [{start}, {end}] is empty/reversed for "
            f"{start_segment_id}..{end_segment_id}")

    limit = transcript.source_duration_s
    if limit is not None and end > limit:
        raise BoundaryError(
            f"resolved end {end} exceeds source duration {limit}")

    if scenes is not None and scene_snap_s > 0:
        edges = [e for sc in scenes.scenes for e in (sc.start, sc.end)]
        start, end = _snap_pair(start, end, edges, scene_snap_s, limit)

    covered = tuple(
        seg.id for seg in transcript.segments
        if seg.start < end and seg.end > start
    )
    if not covered:
        raise BoundaryError("resolved window covers no transcript segment")
    return ResolvedWindow(start_s=start, end_s=end, segment_ids=covered)


def resolve_word_refs(
    transcript: TranscriptDocument,
    segment_id: str,
    start_word_index: int,
    end_word_index: int,
) -> ResolvedWindow:
    """Resolve (segment_id, word_index_range) to absolute timestamps.

    Word indexes are inclusive-first, exclusive-last (Python slice
    semantics) and must fall inside the segment's word list.
    """
    seg = next((s for s in transcript.segments if s.id == segment_id), None)
    if seg is None:
        raise BoundaryError(f"unknown segment id {segment_id!r}")
    words = seg.words
    if not words:
        raise BoundaryError(
            f"segment {segment_id} has no word timestamps; word-level "
            "references are not resolvable for this source")
    if not (0 <= start_word_index < end_word_index <= len(words)):
        raise BoundaryError(
            f"word index range [{start_word_index}, {end_word_index}) "
            f"invalid for segment {segment_id} with {len(words)} words")

    start = words[start_word_index].start
    end = words[end_word_index - 1].end
    limit = transcript.source_duration_s
    if limit is not None and end > limit:
        raise BoundaryError(
            f"resolved end {end} exceeds source duration {limit}")
    if end <= start:
        raise BoundaryError(
            f"word-resolved window [{start}, {end}] is empty/reversed")
    return ResolvedWindow(start_s=start, end_s=end, segment_ids=(segment_id,))


def _snap_pair(
    start: float,
    end: float,
    edges: list[float],
    tolerance: float,
    limit: float | None,
) -> tuple[float, float]:
    def snap(value: float, other: float) -> float:
        if not edges:
            return value
        best = min(edges, key=lambda e: abs(e - value))
        if abs(best - value) > tolerance:
            return value
        if best <= other or best < 0:
            return value
        if limit is not None and best > limit:
            return value
        return best

    return snap(start, end), snap(end, start)
