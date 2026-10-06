"""Pre-render caption validation (Phase 6).

Runs BEFORE FFmpeg — a caption document that would burn wrong must never
reach the encoder. Everything is measured against the actual render
canvas; nothing here trusts the document to have been built by us.

Checks (each a distinct, reportable issue):

* ordering / overlap / bounds: start ≥ 0, end ≤ duration, end > start,
  strictly ordered, non-overlapping;
* content: non-empty text, no control chars, no ASS override braces;
* word timings sit inside their caption window;
* grouping limits: max words / chars / duration / lines (min_duration is
  advisory — extension is clamped by neighbours, so not enforced);
* safe-area geometry: estimated glyph box (documented char-width
  heuristic) must fit inside the configured margins and the max width
  ratio, and must not reach into the top safe area;
* every text field must be UTF-8 encodable (writers open UTF-8).
"""

from __future__ import annotations

from .model import (
    CaptionDocument,
    CaptionError,
    CaptionGroupingConfig,
    CaptionStyle,
)


def est_text_width_px(line: str, style: CaptionStyle) -> float:
    return len(line) * style.font_size * style.char_width_factor


def est_text_height_px(lines: int, style: CaptionStyle) -> float:
    return lines * style.font_size * style.line_height_factor


def validate_caption_document(
    document: CaptionDocument,
    *,
    grouping: CaptionGroupingConfig,
    style: CaptionStyle,
    canvas_width: int,
    canvas_height: int,
) -> list[str]:
    """Return every problem found (empty list = renderable)."""
    issues: list[str] = []
    prev_end = -1.0
    available_width = canvas_width - style.margin_left - style.margin_right
    if available_width <= 0:
        issues.append(
            f"safe-area margins leave no room: {style.margin_left}+"
            f"{style.margin_right} ≥ canvas width {canvas_width}")
    for cap in document.captions:
        cid = cap.caption_id
        if cap.start_s < 0:
            issues.append(f"{cid}: start {cap.start_s} < 0")
        if cap.end_s <= cap.start_s:
            issues.append(f"{cid}: end {cap.end_s} <= start {cap.start_s}")
        if cap.end_s > document.duration_s + 1e-6:
            issues.append(
                f"{cid}: ends {cap.end_s} after duration "
                f"{document.duration_s}")
        if cap.start_s < prev_end - 1e-6:
            issues.append(
                f"{cid}: starts {cap.start_s} before previous caption ends "
                f"{prev_end} (overlap or misordered)")
        prev_end = cap.end_s

        if not cap.text.strip():
            issues.append(f"{cid}: empty text")
        if any(c in cap.text for c in "{}") or any(
                ord(c) < 32 or ord(c) == 127 for c in cap.text):
            issues.append(f"{cid}: text has control chars or ASS braces")
        try:
            cap.text.encode("utf-8")
        except UnicodeEncodeError:
            issues.append(f"{cid}: text is not UTF-8 encodable")

        if len(cap.words) > grouping.max_words:
            issues.append(
                f"{cid}: {len(cap.words)} words > max_words "
                f"{grouping.max_words}")
        if len(cap.text) > grouping.max_chars:
            issues.append(
                f"{cid}: {len(cap.text)} chars > max_chars "
                f"{grouping.max_chars}")
        if cap.end_s - cap.start_s > grouping.max_duration_s + 1e-6:
            issues.append(
                f"{cid}: duration {cap.end_s - cap.start_s:.3f} > "
                f"max_duration_s {grouping.max_duration_s}")
        if cap.line_count > grouping.max_lines:
            issues.append(
                f"{cid}: {cap.line_count} lines > max_lines "
                f"{grouping.max_lines}")
        if " ".join(cap.lines) != " ".join(w.text for w in cap.words):
            issues.append(f"{cid}: lines are not a re-wrapping of words")
        for w in cap.words:
            if w.start_s < cap.start_s - 1e-6 or w.end_s > cap.end_s + 1e-6:
                issues.append(
                    f"{cid}: word {w.text!r} timing {w.start_s}-{w.end_s} "
                    f"outside window {cap.start_s}-{cap.end_s}")

        width = max(est_text_width_px(line, style) for line in cap.lines)
        max_allowed = min(available_width, style.max_width_ratio * canvas_width)
        if width > max_allowed:
            issues.append(
                f"{cid}: estimated text width {width:.0f}px exceeds safe "
                f"area {max_allowed:.0f}px (line={cap.lines[0][:24]!r}…)")
        height = est_text_height_px(cap.line_count, style)
        mv = style.margin_bottom if style.position == "lower-middle" else max(
            style.margin_bottom, round(canvas_height / 3))
        if mv + height + style.margin_top > canvas_height:
            issues.append(
                f"{cid}: estimated text box {height:.0f}px at margin_v={mv} "
                f"collides with top safe area {style.margin_top}px")
    return issues


def assert_caption_document_renderable(
    document: CaptionDocument,
    *,
    grouping: CaptionGroupingConfig,
    style: CaptionStyle,
    canvas_width: int,
    canvas_height: int,
) -> None:
    issues = validate_caption_document(
        document, grouping=grouping, style=style,
        canvas_width=canvas_width, canvas_height=canvas_height)
    if issues:
        raise CaptionError(
            "caption document is not renderable:\n- " + "\n- ".join(issues))
