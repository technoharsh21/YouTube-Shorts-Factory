"""ASS writer (Phase 6) — the styled format libass burns into the video.

Built entirely from validated :class:`CaptionDocument` /
:class:`CaptionStyle` models; callers never pass raw ASS text. Escape
policy (defense-in-depth — the model validators already reject most of
this):

* ``{`` / ``}`` stripped — ASS override blocks are the injection vector;
* backslashes stripped — a lone ``\\`` before letters parses as a tag;
* control characters stripped;
* caption lines joined with ``\\N`` (never a raw newline inside an event).
"""

from __future__ import annotations

import re

from .model import CaptionDocument, CaptionStyle, ass_color

_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


def _escape(text: str) -> str:
    return _CONTROL.sub("", text.replace("{", "").replace("}", "")
                        ).replace("\\", "")


def ass_timestamp(seconds: float) -> str:
    """ASS timing is ``H:MM:SS.cc`` — centiseconds, hours unpadded."""
    cs = round(seconds * 100)
    h, rem = divmod(cs, 360_000)  # 3600 s/h × 100 cs/s
    m, rem = divmod(rem, 6_000)   # 60 s/min × 100 cs/s
    s, cs = divmod(rem, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def margin_v(style: CaptionStyle, canvas_height: int) -> int:
    """ASS MarginV = distance from the BOTTOM for bottom-aligned text.

    ``lower-middle`` keeps the configured bottom margin; ``lower-third``
    anchors at the lower-third line (one third of the canvas up from the
    bottom), never closer than the configured margin; ``bottom-bar``
    places subtitles squarely inside the bottom blurred background bar
    (roughly 11.5% of canvas height from the bottom)."""
    if style.position == "lower-third":
        return max(style.margin_bottom, round(canvas_height / 3))
    if style.position == "bottom-bar":
        return max(120, round(canvas_height * 0.115))
    return style.margin_bottom


def render_ass(
    document: CaptionDocument,
    style: CaptionStyle,
    *,
    canvas_width: int,
    canvas_height: int,
    text_hook: str | None = None,
    hook_duration_s: float = 2.5,
    series_badge: str | None = None,
    hook_x: int | None = None,
    hook_y: int | None = None,
    series_badge_x: int | None = None,
    series_badge_y: int | None = None,
    caption_y: int | None = None,
) -> str:
    boundary = 3 if style.background else 1
    shadow = max(1, style.outline_width // 2) if style.shadow else 0
    if caption_y is not None and caption_y > 0:
        mv = max(40, canvas_height - caption_y)
    else:
        mv = margin_v(style, canvas_height)
    bold_val = -1 if getattr(style, "bold", True) else 0
    italic_val = -1 if getattr(style, "italic", False) else 0
    style_lines = [
        f"Style: Default,{style.font},{style.font_size},"
        f"{ass_color(style.primary_color)},{ass_color(style.primary_color)},"
        f"{ass_color(style.outline_color)},{ass_color(style.outline_color)},"
        f"{bold_val},{italic_val},0,0,0,0,"
        f"{boundary},{style.outline_width},{shadow},2,"
        f"{style.margin_left},{style.margin_right},{mv},-1"
    ]
    if text_hook and text_hook.strip():
        # HookBanner: top-center (Alignment 8), bold yellow text with thick black outline
        if hook_y is not None and hook_y > 0:
            top_mv = max(40, hook_y)
        else:
            top_mv = max(144, round(canvas_height * 0.08))
        hook_font_size = 54 if len(text_hook.strip()) > 35 else 62
        style_lines.append(
            f"Style: HookBanner,{style.font},{hook_font_size},"
            f"&H0000FFFF&,&H0000FFFF&,&H00000000&,&H00000000&,"
            f"-1,0,0,0,0,0,1,5,2,8,80,80,{top_mv},-1"
        )
    if series_badge and series_badge.strip():
        # SeriesBadge: top-left (Alignment 7), compact white font with shadow/box
        if series_badge_y is not None and series_badge_y > 0:
            badge_mv = max(40, series_badge_y)
        elif hook_y is not None and hook_y > 0:
            badge_mv = max(40, hook_y)
        else:
            badge_mv = max(144, round(canvas_height * 0.08))
        style_lines.append(
            f"Style: SeriesBadge,{style.font},38,"
            f"&H00FFFFFF&,&H00FFFFFF&,&H00000000&,&H80000000&,"
            f"-1,0,0,0,0,0,3,3,1,7,48,48,{badge_mv},-1"
        )
    events = []
    if series_badge and series_badge.strip():
        clean_badge = _escape(series_badge.strip().upper())
        badge_pos_tag = f"{{\\an7\\pos({series_badge_x},{badge_mv})}}" if series_badge_x is not None else ""
        events.append(
            f"Dialogue: 2,0:00:00.00,{ass_timestamp(document.duration_s)},SeriesBadge,,0,0,0,,{badge_pos_tag}[{clean_badge}]"
        )
    if text_hook and text_hook.strip():
        raw_hook = text_hook.strip().upper()
        raw_lines = [l.strip() for l in raw_hook.split("\n") if l.strip()]
        if not raw_lines:
            raw_lines = [raw_hook]
        if len(raw_lines) == 1 and len(raw_lines[0]) > 28:
            words = raw_lines[0].split()
            if len(words) >= 4:
                mid = len(words) // 2
                raw_lines = [" ".join(words[:mid]), " ".join(words[mid:])]
        clean_hook = "\\N".join(_escape(l) for l in raw_lines)
        hook_pos_tag = f"{{\\an8\\pos({hook_x},{top_mv})}}" if hook_x is not None else ""
        events.append(
            f"Dialogue: 1,0:00:00.00,{ass_timestamp(hook_duration_s)},HookBanner,,0,0,0,,{hook_pos_tag}{clean_hook}"
        )
    hl_c = ass_color(style.highlight_color)
    pri_c = ass_color(style.primary_color)

    for cap in document.captions:
        if getattr(style, "karaoke", False) and cap.words:
            # Word-by-word karaoke highlight
            for w_idx, active_word in enumerate(cap.words):
                w_start = max(cap.start_s, active_word.start_s)
                w_end = min(cap.end_s, active_word.end_s)
                if w_end <= w_start:
                    continue

                hl_words = []
                for idx, w in enumerate(cap.words):
                    clean_w = _escape(w.text)
                    if idx == w_idx:
                        hl_words.append(f"{{\\c{hl_c}&}}{clean_w}{{\\c{pri_c}&}}")
                    else:
                        hl_words.append(clean_w)

                line_word_counts = [len(line.split()) for line in cap.lines]
                rebuilt_lines = []
                cursor = 0
                for count in line_word_counts:
                    chunk = hl_words[cursor : cursor + count]
                    rebuilt_lines.append(" ".join(chunk))
                    cursor += count
                if cursor < len(hl_words):
                    rebuilt_lines.append(" ".join(hl_words[cursor:]))

                line_text = "\\N".join(rebuilt_lines)
                events.append(
                    f"Dialogue: 0,{ass_timestamp(w_start)},{ass_timestamp(w_end)},Default,,0,0,0,,{line_text}"
                )
        else:
            events.append(
                "Dialogue: "
                f"0,{ass_timestamp(cap.start_s)},{ass_timestamp(cap.end_s)},Default,,0,0,0,,"
                + "\\N".join(_escape(line) for line in cap.lines)
            )
    header = [
        "[Script Info]",
        "; Generated by shorts_factory (deterministic). Do not edit by hand.",
        "ScriptType: v4.00+",
        f"PlayResX: {canvas_width}",
        f"PlayResY: {canvas_height}",
        "WrapStyle: 2",
        "ScaledBorderAndShadow: yes",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, "
        "OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, "
        "Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, "
        "MarginR, MarginV, Encoding",
        *style_lines,
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, "
        "Effect, Text",
    ]
    return "\n".join(header + events) + "\n"


def write_ass(
    document: CaptionDocument,
    style: CaptionStyle,
    path: str,
    *,
    canvas_width: int,
    canvas_height: int,
    text_hook: str | None = None,
    hook_duration_s: float = 2.5,
    series_badge: str | None = None,
    hook_x: int | None = None,
    hook_y: int | None = None,
    series_badge_x: int | None = None,
    series_badge_y: int | None = None,
    caption_y: int | None = None,
) -> None:
    with open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write(render_ass(document, style,
                            canvas_width=canvas_width,
                            canvas_height=canvas_height,
                            text_hook=text_hook,
                            hook_duration_s=hook_duration_s,
                            series_badge=series_badge,
                            hook_x=hook_x,
                            hook_y=hook_y,
                            series_badge_x=series_badge_x,
                            series_badge_y=series_badge_y,
                            caption_y=caption_y))
