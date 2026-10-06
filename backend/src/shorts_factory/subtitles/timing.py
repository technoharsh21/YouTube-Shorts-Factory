"""Caption timing derivation (Phase 6).

Two authoritative inputs, never an LLM:

* **narration** — ``NarrationSegment.relative_start_s/relative_end_s`` are
  already the deterministic word-count timing the TTS was cut against.
  Word positions inside a segment come from an even split of that window
  by word count — the same word-count model the timing stage used, so
  the split is the *honest refinement* of the authoritative segment, not
  an invented timestamp (flagged ``word_timing_derived``).
* **source transcript** — whisper word timestamps when present (real
  timing); otherwise an even split of the segment window, flagged.

All outputs are relative to the short (candidate) start and clamped to
``[0, duration_s]``. Segments that start past the window end are dropped;
timestamps that would invert are rejected, never repaired.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from ..media.transcript import TranscriptDocument
from ..narration.model import NarrationScript
from .model import CaptionTimingOrigin

_WORD_RE = re.compile(r"\S+")

SENTENCE_END = (".", "!", "?", "…")


@dataclass(frozen=True)
class TimedWord:
    """One word with short-relative timing + its originating segment."""

    text: str
    start_s: float
    end_s: float
    segment_id: str
    origin: CaptionTimingOrigin


def split_words(text: str) -> list[str]:
    return _WORD_RE.findall(text)


def _even_split(text: str, start: float, end: float,
                segment_id: str, origin: CaptionTimingOrigin) -> list[TimedWord]:
    """Deterministic word-slot allocation inside a segment window."""
    words = split_words(text)
    if not words:
        return []
    span = end - start
    step = span / len(words)
    return [
        TimedWord(
            text=w,
            start_s=round(start + i * step, 3),
            end_s=round(start + (i + 1) * step, 3),
            segment_id=segment_id,
            origin=origin,
        )
        for i, w in enumerate(words)
    ]


def narration_words(script: NarrationScript) -> list[TimedWord]:
    """Timed words from a TIMED narration script (relative seconds).

    Raises ValueError when the script is untimed (all-zero windows with
    text) — the timing stage must run first; captions never guess.
    """
    if script.narration_disabled or not script.segments:
        return []
    out: list[TimedWord] = []
    for seg in script.segments:
        words = split_words(seg.text)
        if not words:
            continue
        if seg.relative_end_s <= seg.relative_start_s:
            raise ValueError(
                f"narration segment {seg.segment_id} is untimed "
                f"({seg.relative_start_s}–{seg.relative_end_s}); run the "
                "timing stage before captions")
        out.extend(_even_split(
            seg.text, seg.relative_start_s, seg.relative_end_s,
            seg.segment_id, "narration-segment-word-split"))
    return out


def transcript_words(
    transcript: TranscriptDocument,
    *,
    candidate_start_s: float,
    candidate_end_s: float,
) -> list[TimedWord]:
    """Timed words from source dialogue inside a candidate window.

    Absolute transcript timestamps → short-relative seconds; clamped to
    the window. Word-level timing preferred; segment even-split only as
    the documented fallback (flagged per word via its origin).
    """
    duration = candidate_end_s - candidate_start_s
    if duration <= 0:
        raise ValueError(f"invalid window {candidate_start_s}..{candidate_end_s}")
    out: list[TimedWord] = []
    for seg in transcript.segments:
        if seg.end <= candidate_start_s or seg.start >= candidate_end_s:
            continue
        rel_start = max(0.0, seg.start - candidate_start_s)
        rel_end = min(duration, seg.end - candidate_start_s)
        if rel_end <= rel_start:
            continue
        real_words = [
            w for w in (seg.words or [])
            if w.word.strip()
            and w.end > candidate_start_s
            and w.start < candidate_end_s
        ]
        if real_words:
            for w in real_words:
                w_start = max(0.0, w.start - candidate_start_s)
                w_end = min(duration, w.end - candidate_start_s)
                if w_end <= w_start:
                    continue
                out.append(TimedWord(
                    text=w.word.strip(),
                    start_s=round(w_start, 3),
                    end_s=round(w_end, 3),
                    segment_id=seg.id,
                    origin="transcript-word-timestamps"))
        else:
            out.extend(_even_split(
                seg.text, rel_start, rel_end, seg.id,
                "transcript-segment-word-split"))
    return out
