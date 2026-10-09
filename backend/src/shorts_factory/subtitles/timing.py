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


def narration_words_from_audio(
    audio_path: str | None,
    script: NarrationScript,
    *,
    language: str = "en",
    max_duration_s: float | None = None,
) -> list[TimedWord]:
    """Derive exact word timestamps from synthesized narration audio using faster-whisper.

    Falls back cleanly to theoretical narration_words(script) if audio is
    missing, unreadable, or faster-whisper is not available.
    """
    if not audio_path:
        return narration_words(script)
    p = str(audio_path)
    import os
    if not os.path.isfile(p):
        return narration_words(script)

    try:
        from faster_whisper import WhisperModel  # type: ignore[import-untyped]

        model = WhisperModel("base", device="cpu", compute_type="int8")
        lang = language if language and language != "auto" else None
        segments_gen, _ = model.transcribe(
            p,
            word_timestamps=True,
            language=lang,
        )
        whisper_words: list[TimedWord] = []
        seg_list = script.segments or []

        for seg in segments_gen:
            for w in (seg.words or []):
                w_text = w.word.strip()
                if not w_text:
                    continue
                w_start = max(0.0, round(float(w.start), 3))
                w_end = round(float(w.end), 3)
                if max_duration_s is not None:
                    if w_start >= max_duration_s - 0.001:
                        continue
                    w_end = min(max_duration_s, w_end)
                if w_end <= w_start:
                    w_end = round(w_start + 0.1, 3)
                    if max_duration_s is not None:
                        w_end = min(max_duration_s, w_end)
                        if w_end <= w_start:
                            continue

                matched_seg_id = seg_list[0].segment_id if seg_list else "s1"
                for s in seg_list:
                    if s.relative_start_s - 0.5 <= w_start <= s.relative_end_s + 1.0:
                        matched_seg_id = s.segment_id
                        break

                whisper_words.append(
                    TimedWord(
                        text=w_text,
                        start_s=w_start,
                        end_s=w_end,
                        segment_id=matched_seg_id,
                        origin="narration-word-timestamps",
                    )
                )

        if whisper_words:
            return whisper_words
    except Exception:  # noqa: BLE001 — fallback to theoretical timing
        pass

    return narration_words(script)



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
