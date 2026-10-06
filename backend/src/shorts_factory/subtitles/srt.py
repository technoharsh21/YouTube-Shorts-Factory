"""SRT writer (Phase 6).

Plain-text sidecar — required format for review/reuse even when ASS is
what gets burned. Deterministic: same document → same bytes.
"""

from __future__ import annotations

from .model import CaptionDocument


def _timestamp(seconds: float) -> str:
    ms = round(seconds * 1000)
    h, rem = divmod(ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def render_srt(document: CaptionDocument) -> str:
    """SRT text, LF on every line (Linux convention); callers call
    write_srt() for file I/O, which handles the OS-native newline."""
    lines: list[str] = []
    for i, cap in enumerate(document.captions, start=1):
        lines.append(str(i))
        lines.append(f"{_timestamp(cap.start_s)} --> {_timestamp(cap.end_s)}")
        lines.extend(cap.lines)
        lines.append("")
    return "\n".join(lines) if lines else ""


def write_srt(document: CaptionDocument, path: str) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(render_srt(document))
