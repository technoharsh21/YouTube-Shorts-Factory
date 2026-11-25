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
from difflib import SequenceMatcher

from ..media.transcript import TranscriptDocument
from ..narration.model import NarrationScript
from .model import CaptionTimingOrigin

_WORD_RE = re.compile(r"\S+")

SENTENCE_END = (".", "!", "?", "…", "।", "॥")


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


def _even_split(
    text: str, start: float, end: float, segment_id: str, origin: CaptionTimingOrigin
) -> list[TimedWord]:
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
                "timing stage before captions"
            )
        out.extend(
            _even_split(
                seg.text,
                seg.relative_start_s,
                seg.relative_end_s,
                seg.segment_id,
                "narration-segment-word-split",
            )
        )
    return out


def narration_words_from_audio(
    audio_path: str | None,
    script: NarrationScript,
    *,
    language: str = "en",
    max_duration_s: float | None = None,
) -> list[TimedWord]:
    """Derive word timestamps from synthesized narration audio when usable.

    The text of each TimedWord is ALWAYS taken directly from the authoritative
    script (preserving 100% clean Devanagari Hindi and English, preventing
    Whisper Romanization/Hinglish/Urdu corruption), while boundaries are aligned
    to the synthesized audio.
    """
    if not audio_path:
        return narration_words(script)
    p = str(audio_path)
    import os

    if not os.path.isfile(p):
        return narration_words(script)

    script_words: list[tuple[str, str]] = []
    for seg in script.segments or []:
        for w in split_words(seg.text):
            script_words.append((seg.segment_id, w))

    if not script_words:
        return []

    try:
        from faster_whisper import WhisperModel  # type: ignore[import-untyped]

        from ..compute import gpu_slot, resolve_device
        from ..config import get_settings

        target_device = resolve_device(get_settings().compute_mode)
        lang = language.split("-", 1)[0].lower() if language and language != "auto" else None
        with gpu_slot(target_device):
            try:
                compute_type = "float16" if target_device == "cuda" else "int8"
                model = WhisperModel("base", device=target_device, compute_type=compute_type)
                segments_gen, _ = model.transcribe(
                    p,
                    word_timestamps=True,
                    language=lang,
                )
            except Exception:  # noqa: BLE001 — fall back to CPU int8 if CUDA CTranslate2 unavailable
                if target_device != "cuda":
                    raise
                model = WhisperModel("base", device="cpu", compute_type="int8")
                segments_gen, _ = model.transcribe(
                    p,
                    word_timestamps=True,
                    language=lang,
                )
        raw_intervals: list[tuple[float, float, str, str]] = []
        seg_list = script.segments or []

        for seg in segments_gen:
            for w in seg.words or []:
                if not w.word.strip():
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
                raw_intervals.append((w_start, w_end, w.word.strip(), matched_seg_id))

        aligned = _align_script_words_to_audio(
            script_words, raw_intervals, max_duration_s=max_duration_s
        )
        if aligned is not None:
            return aligned
    except Exception:  # noqa: BLE001 — fallback to WAV-scaled timing
        pass

    fallback = narration_words(script)
    # If Whisper alignment failed (common when Hindi/Hinglish Devanagari script
    # is transcribed as Roman/Urdu), scale theoretical word timestamps to match
    # the actual synthesized WAV duration so subtitles stay synced to audio.
    if fallback:
        try:
            import wave

            with wave.open(p, "rb") as _w:
                actual_dur_s = _w.getnframes() / float(_w.getframerate())
            if max_duration_s is not None:
                actual_dur_s = min(actual_dur_s, max_duration_s)
            est_end_s = fallback[-1].end_s
            if actual_dur_s > 0.2 and est_end_s > 0.2:
                scale = actual_dur_s / est_end_s
                return [
                    TimedWord(
                        text=w.text,
                        start_s=round(w.start_s * scale, 3),
                        end_s=round(max(w.start_s * scale + 0.02, w.end_s * scale), 3),
                        segment_id=w.segment_id,
                        origin="narration-segment-word-split",
                    )
                    for w in fallback
                ]
        except Exception:  # noqa: BLE001 — fall through to unscaled theoretical timing
            pass
    return fallback


def _align_script_words_to_audio(
    script_words: list[tuple[str, str]],
    audio_words: list[tuple[float, float, str, str]],
    *,
    max_duration_s: float | None,
) -> list[TimedWord] | None:
    """Align authoritative script text to ASR word times despite recognition edits."""
    if not script_words or not audio_words:
        return None

    def normalize(word: str) -> str:
        return re.sub(r"[^\w]", "", word.casefold())

    script_tokens = [normalize(word) for _, word in script_words]
    audio_tokens = [normalize(word) for _, _, word, _ in audio_words]
    matcher = SequenceMatcher(None, script_tokens, audio_tokens, autojunk=False)
    if matcher.ratio() < 0.55:
        return None

    aligned: list[tuple[float, float] | None] = [None] * len(script_words)
    for tag, s0, s1, a0, a1 in matcher.get_opcodes():
        if tag == "equal":
            for offset in range(s1 - s0):
                aligned[s0 + offset] = audio_words[a0 + offset][:2]
        elif tag == "replace" and a1 > a0:
            span_start, span_end = audio_words[a0][0], audio_words[a1 - 1][1]
            count = s1 - s0
            step = max(0.0, span_end - span_start) / count
            for offset in range(count):
                aligned[s0 + offset] = (
                    span_start + offset * step,
                    span_end if offset == count - 1 else span_start + (offset + 1) * step,
                )

    # Interpolate words Whisper omitted between the nearest aligned words.
    index = 0
    while index < len(aligned):
        if aligned[index] is not None:
            index += 1
            continue
        start = index
        while index < len(aligned) and aligned[index] is None:
            index += 1
        count = index - start
        previous = aligned[start - 1] if start else None
        left = previous[1] if previous is not None else 0.0
        following = aligned[index] if index < len(aligned) else None
        right = (
            following[0]
            if following is not None
            else max_duration_s or audio_words[-1][1]
        )
        step = max(0.0, right - left) / count
        for offset in range(count):
            aligned[start + offset] = (left + offset * step, left + (offset + 1) * step)

    result: list[TimedWord] = []
    previous_end = 0.0
    for (segment_id, text), interval in zip(script_words, aligned, strict=True):
        assert interval is not None
        start, end = interval
        start = max(previous_end, start, 0.0)
        end = max(start + 0.01, end)
        if max_duration_s is not None:
            if start >= max_duration_s:
                return None
            end = min(end, max_duration_s)
        if end <= start:
            return None
        result.append(TimedWord(
            text=text,
            start_s=round(start, 3),
            end_s=round(end, 3),
            segment_id=segment_id,
            origin="narration-word-timestamps",
        ))
        previous_end = end
    return result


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
            w
            for w in (seg.words or [])
            if w.word.strip() and w.end > candidate_start_s and w.start < candidate_end_s
        ]
        if real_words:
            for w in real_words:
                w_start = max(0.0, w.start - candidate_start_s)
                w_end = min(duration, w.end - candidate_start_s)
                if w_end <= w_start:
                    continue
                out.append(
                    TimedWord(
                        text=w.word.strip(),
                        start_s=round(w_start, 3),
                        end_s=round(w_end, 3),
                        segment_id=seg.id,
                        origin="transcript-word-timestamps",
                    )
                )
        else:
            for word in _even_split(
                seg.text, seg.start, seg.end, seg.id, "transcript-segment-word-split"
            ):
                if word.end_s <= candidate_start_s or word.start_s >= candidate_end_s:
                    continue
                out.append(TimedWord(
                    text=word.text,
                    start_s=round(max(0.0, word.start_s - candidate_start_s), 3),
                    end_s=round(min(duration, word.end_s - candidate_start_s), 3),
                    segment_id=word.segment_id,
                    origin=word.origin,
                ))
    return out
