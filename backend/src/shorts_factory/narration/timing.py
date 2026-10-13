"""Deterministic narration timing (Phase 4).

The LLM writes *text*; this module alone decides *when words are spoken*.
Timing is derived from word counts at a configured words-per-minute rate,
with a fixed gap between segments. Two-stage tightening when the script
does not fit the candidate window (per spec):

1. compress the inter-segment gap toward zero;
2. raise the speech rate up to ``max_words_per_minute``.

If it still does not fit, this module **fails loudly** — narration is never
silently truncated or spliced mid-sentence; the caller regenerates the
narration with an explicit length constraint instead.

Timestamps are relative to the candidate start and are clamped inside
``[0, candidate_duration_s]``; candidates' own source timestamps are
untouched (the candidate remains an immutable input).
"""

from __future__ import annotations

from shorts_factory.narration.model import NarrationScript, count_words


class TimingError(ValueError):
    """Narration cannot fit its candidate window after deterministic tightening."""


def estimate_duration_s(word_count: int, words_per_minute: float) -> float:
    """Speech duration of ``word_count`` words at ``words_per_minute``."""
    if words_per_minute <= 0:
        raise ValueError("words_per_minute must be positive")
    return round(word_count * 60.0 / words_per_minute, 3)


def apply_timing(
    script: NarrationScript,
    *,
    words_per_minute: float,
    segment_gap_s: float,
    max_words_per_minute: float,
) -> NarrationScript:
    """Return a copy of ``script`` with deterministic per-segment timing.

    Raises ``TimingError`` when even the tightest legal allocation exceeds
    the candidate duration. Disabled (empty) scripts pass through untouched.
    """
    if script.narration_disabled:
        return script
    if not script.segments:
        raise TimingError("script has no segments to time")

    words = [count_words(seg.text) for seg in script.segments]
    total_words = sum(words)

    # Progressively tighter allocations, in spec order: normal → gap 0 →
    # max rate + gap 0. First allocation that fits wins.
    rates = [words_per_minute]
    if max_words_per_minute > words_per_minute:
        rates.append(max_words_per_minute)
    allocations = [(wpm, gap_) for wpm in rates for gap_ in (segment_gap_s, 0.0)]
    allocations.sort(key=lambda a: (a[0], -a[1]))  # loosest first
    seen: set[tuple[float, float]] = set()
    for wpm, gap in allocations:
        if (wpm, gap) in seen:
            continue
        seen.add((wpm, gap))
        total_s = total_words * 60.0 / wpm + gap * (len(words) - 1)
        if total_s <= script.candidate_duration_s + 1e-9:
            break
    else:
        raise TimingError(
            f"narration too long: {total_words} words exceed "
            f"{script.candidate_duration_s:.1f}s even at "
            f"{max_words_per_minute:.0f} wpm — regenerate with at most "
            f"{int(script.candidate_duration_s * max_words_per_minute / 60.0)} words"
        )

    # If there is headroom in the candidate window, distribute pauses between segments
    # proportionally (up to 0.35s per gap) so the voiceover breathes naturally with visual
    # cuts across the entire Short without dead audio gaps.
    eff_gap = gap
    if len(words) > 1 and wpm == words_per_minute:
        speech_s = total_words * 60.0 / wpm
        slack = script.candidate_duration_s - speech_s
        if slack > gap * (len(words) - 1):
            end_buffer = max(0.2, min(0.5, slack * 0.05))
            distributed = (slack - end_buffer) / (len(words) - 1)
            max_allowed_gap = min(max(gap, 0.35), 0.40)
            eff_gap = max(gap, min(distributed, max_allowed_gap))

    timed = []
    cursor = 0.0
    for i, seg in enumerate(script.segments):
        start = round(cursor, 3)
        end = round(start + words[i] * 60.0 / wpm, 3)
        if end > script.candidate_duration_s + 1e-9:
            # Defensive: fit math above should guarantee this never trips.
            raise TimingError(
                f"segment {seg.segment_id} ends at {end:.3f}s beyond "
                f"candidate duration {script.candidate_duration_s:.3f}s"
            )
        timed.append(
            seg.model_copy(
                update={
                    "relative_start_s": start,
                    "relative_end_s": end,
                    "word_count": words[i],
                }
            )
        )
        cursor = end + eff_gap

    return script.model_copy(
        update={
            "segments": timed,
            "estimated_duration_s": round(cursor - eff_gap, 3),
            "word_count": total_words,
            "full_text": " ".join(seg.text for seg in script.segments),
            "words_per_minute": wpm,
        }
    )

