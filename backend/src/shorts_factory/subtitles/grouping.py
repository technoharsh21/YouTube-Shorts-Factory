"""Deterministic caption grouping (Phase 6).

Greedy word packing with hard limits and forced breaks. Pure function of
its inputs: same timed words + same config → same captions, always.

Break before a word when ANY of:

* it belongs to a different narration/transcript segment (segments are
  never merged across — narration beats stay separate beats);
* the silence gap before it exceeds ``silence_gap_s``;
* the previous word ended a sentence (``.``, ``!``, ``?``, ``…``);
* adding it would exceed ``max_words``, ``max_chars`` or ``max_duration_s``.

Post-passes:

* brief captions are *extended* (never shortened) toward
  ``min_duration_s``, clamped by the next caption start / window end;
* caption words are wrapped into ≤ ``max_lines`` display lines with a
  per-line char budget — a single over-long word stays on its line rather
  than being split (words are never broken).
"""

from __future__ import annotations

from typing import Any

from .model import Caption, CaptionGroupingConfig, CaptionSource, CaptionWord
from .timing import SENTENCE_END, TimedWord

_SENT_PUNCT = set(SENTENCE_END)
_TRAILING = "".join(_SENT_PUNCT | {",", ";", ":", '"', "'", ")", "]"})


def _ends_sentence(text: str) -> bool:
    """True when the word's trailing punctuation contains a sentence
    ender (``.\"`` and ``.\"!`` count, a bare comma does not)."""
    stripped = text.rstrip(_TRAILING)
    return any(c in _SENT_PUNCT for c in text[len(stripped):])


def split_overlong_word(text: str, max_len: int) -> list[str]:
    """Split a single word exceeding max_len into pieces of at most max_len.

    Prefers splitting after punctuation delimiters (. - _ / @ : ? &).
    Falls back to hyphenated chunks when no delimiter is available.
    """
    if len(text) <= max_len:
        return [text]
    delims = (".", "-", "_", "/", "@", ":", "?", "&")
    chunks: list[str] = []
    rem = text
    while len(rem) > max_len:
        split_idx = -1
        for d in delims:
            idx = rem[:max_len].rfind(d)
            if idx > 0 and idx + 1 > split_idx:
                split_idx = idx + 1
        if split_idx <= 2 or split_idx > max_len:
            chunk = rem[: max_len - 1] + "-"
            rem = rem[max_len - 1 :]
        else:
            chunk = rem[:split_idx]
            rem = rem[split_idx:]
        chunks.append(chunk)
    if rem:
        chunks.append(rem)
    return chunks


def group_timed_words(
    words: list[TimedWord],
    cfg: CaptionGroupingConfig,
    *,
    source: CaptionSource,
    duration_s: float,
) -> list[Caption]:
    """Pack timed words into captions. Timed words must be non-overlapping
    and ordered by start; segments keep their own words contiguous."""
    sanitized_words: list[TimedWord] = []
    max_word_len = max(4, min(cfg.line_chars, cfg.max_chars))
    for w in words:
        if w.start_s >= duration_s - 0.001:
            continue
        w_start = max(0.0, min(w.start_s, duration_s - 0.01))
        w_end = max(w_start + 0.001, min(duration_s, w.end_s))

        chunks = split_overlong_word(w.text, max_word_len)
        if len(chunks) == 1:
            sanitized_words.append(
                TimedWord(
                    text=chunks[0],
                    start_s=round(w_start, 3),
                    end_s=round(w_end, 3),
                    segment_id=w.segment_id,
                    origin=w.origin,
                )
            )
        else:
            span = w_end - w_start
            step = span / len(chunks)
            for i, chunk in enumerate(chunks):
                c_start = round(w_start + i * step, 3)
                c_end = round(w_start + (i + 1) * step, 3)
                if c_end <= c_start:
                    c_end = round(c_start + 0.001, 3)
                sanitized_words.append(
                    TimedWord(
                        text=chunk,
                        start_s=c_start,
                        end_s=c_end,
                        segment_id=w.segment_id,
                        origin=w.origin,
                    )
                )

    ordered = sorted(sanitized_words, key=lambda w: (w.start_s, w.end_s))
    groups: list[list[TimedWord]] = []
    current: list[TimedWord] = []
    for w in ordered:
        if current and _must_break(current, w, cfg):
            groups.append(current)
            current = []
        current.append(w)
    if current:
        groups.append(current)

    raw: list[list[Any]] = []
    for g in groups:
        g_start = g[0].start_s
        g_end = max(g_start + 0.001, max(w.end_s for w in g))
        raw.append([g, g_start, g_end])

    # Enforce non-decreasing starts and non-overlapping raw boundaries
    for i in range(len(raw) - 1):
        if raw[i + 1][1] <= raw[i][1]:
            raw[i + 1][1] = min(duration_s - 0.001, round(raw[i][1] + 0.001, 3))
        if raw[i][2] > raw[i + 1][1]:
            raw[i][2] = raw[i + 1][1]

    # Min-duration extension pass (needs the NEXT caption's start).
    adjusted: list[tuple[list[TimedWord], float, float]] = []
    prev_cap_end = 0.0
    for i in range(len(raw)):
        g, start_s, end_s = raw[i]
        limit = raw[i + 1][1] if i + 1 < len(raw) else duration_s
        limit = min(limit, duration_s)

        start_s = max(prev_cap_end, start_s)
        if start_s >= duration_s - 0.001 or limit <= start_s:
            continue

        if end_s - start_s < cfg.min_duration_s:
            end_s = min(start_s + cfg.min_duration_s, limit)
        else:
            end_s = min(end_s, limit)

        # Enforce max_duration_s ceiling
        end_s = min(end_s, round(start_s + cfg.max_duration_s, 3), duration_s)
        start_s = min(start_s, duration_s)
        if end_s <= start_s:
            end_s = min(duration_s, round(start_s + 0.001, 3))
        if start_s >= duration_s or end_s <= start_s:
            continue

        start_s = round(start_s, 3)
        end_s = round(end_s, 3)
        adjusted.append((g, start_s, end_s))
        prev_cap_end = end_s

    captions: list[Caption] = []
    for i, (g, start_s, end_s) in enumerate(adjusted):
        lines = wrap_lines([w.text for w in g], cfg)
        c_words = [
            CaptionWord(
                text=w.text,
                start_s=round(max(start_s, min(w.start_s, end_s - 0.001)), 3),
                end_s=round(min(end_s, max(w.end_s, start_s + 0.001)), 3),
            )
            for w in g
        ]
        # Ensure word timings inside caption never invert
        for idx_w, cw in enumerate(c_words):
            if cw.end_s < cw.start_s:
                c_words[idx_w] = CaptionWord(text=cw.text, start_s=cw.start_s, end_s=cw.start_s)

        captions.append(Caption(
            caption_id=f"cap-{i + 1:03d}",
            start_s=start_s,
            end_s=end_s,
            lines=lines,
            source=source,
            timing_origin=g[0].origin,
            segment_id=g[0].segment_id,
            words=c_words,
        ))
    return captions


def _must_break(current: list[TimedWord], w: TimedWord,
                cfg: CaptionGroupingConfig) -> bool:
    last = current[-1]
    if w.segment_id != last.segment_id:
        return True
    if w.start_s - last.end_s > cfg.silence_gap_s + 1e-9:
        return True
    if _ends_sentence(last.text):
        return True
    if len(current) >= cfg.max_words:
        return True
    chars = sum(len(t.text) for t in current) + len(current)  # spaces
    if chars + 1 + len(w.text) > cfg.max_chars:
        return True
    if w.end_s - current[0].start_s > cfg.max_duration_s + 1e-9:
        return True
    # Width guarantee: adding this word must not force a display line (of
    # more than one word) wider than the per-line budget — the renderer's
    # safe-area check would reject the whole caption document otherwise.
    # A single word longer than the budget is allowed alone on its line
    # (words are never broken).
    lines = wrap_lines([t.text for t in current] + [w.text], cfg)
    if len(lines) > cfg.max_lines:
        return True
    return any(len(ln) > cfg.line_chars and " " in ln for ln in lines)


def _greedy_wrap(texts: list[str], budget: int) -> list[str]:
    lines: list[str] = []
    cur: list[str] = []
    cur_len = 0
    for t in texts:
        add = len(t) + (1 if cur else 0)
        if cur and cur_len + add > budget:
            lines.append(" ".join(cur))
            cur, cur_len = [t], len(t)
        else:
            cur.append(t)
            cur_len += add
    if cur:
        lines.append(" ".join(cur))
    return lines


def wrap_lines(texts: list[str], cfg: CaptionGroupingConfig) -> list[str]:
    """Wrap caption words into ≤ max_lines lines.

    Finds the SMALLEST per-line budget that yields at most ``max_lines``
    lines (never below ``line_chars``, never below the longest single word).
    The old implementation blindly merged the overflow tail into the last
    line, which could produce a line wider than the render safe area — the
    budget search guarantees both the line cap and the line-width budget.
    """
    if not texts:
        return []
    total = sum(len(t) for t in texts) + len(texts) - 1
    longest = max(len(t) for t in texts)
    lo = max(cfg.line_chars, longest)
    if total <= lo:
        return [" ".join(texts)]
    hi = total
    while lo < hi:
        mid = (lo + hi) // 2
        if len(_greedy_wrap(texts, mid)) <= cfg.max_lines:
            hi = mid
        else:
            lo = mid + 1
    return _greedy_wrap(texts, lo)
