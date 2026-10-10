"""Subtitle/caption domain models (Phase 6).

Hard rules (ADR-018):

* caption timing is DERIVED — from :class:`NarrationScript` relative
  segment times or :class:`TranscriptDocument` segment/word timestamps.
  No component here asks an LLM for timestamps, and none invents them;
* the source of captions is explicit and typed: ``source`` (spoken source
  dialogue), ``narration`` (generated AI narration — the primary mode for
  the commentary-Shorts format), or ``none`` (captions off). The two
  spoken-text systems are never mixed inside one document;
* documents are frozen, strict, and fingerprintable: the same inputs
  always produce the same document and the same fingerprint, which is
  what makes artifact reuse safe;
* text may not contain control characters or ASS override braces — the
  writers escape/normalise defensively and the validator rejects
  anything a renderer could misinterpret.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Final, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from ..media.hashing import stable_fingerprint

CAPTION_DOCUMENT_VERSION: Final = 1

CaptionSource = Literal["source", "narration", "none"]

#: Which timing system the caption words came from (honest provenance).
CaptionTimingOrigin = Literal[
    "narration-segment-word-split",   # derived: word slots inside a segment
    "narration-word-timestamps",      # real whisper word timing on synthesized narration
    "transcript-word-timestamps",     # real whisper word timing
    "transcript-segment-word-split",  # derived: word slots inside a segment
]

_HEX_COLOR = re.compile(r"^#[0-9A-Fa-f]{6}$")
_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f\u2028\u2029]")


class CaptionError(RuntimeError):
    """Caption generation, grouping, validation or rendering failed."""


def ass_color(hex_color: str) -> str:
    """``#RRGGBB`` → ASS ``&H00BBGGRR`` (opaque). Raises on bad input."""
    if not _HEX_COLOR.match(hex_color):
        raise CaptionError(f"invalid color {hex_color!r}, expected #RRGGBB")
    r, g, b = hex_color[1:3], hex_color[3:5], hex_color[5:7]
    return f"&H00{b.upper()}{g.upper()}{r.upper()}"


class CaptionWord(BaseModel):
    """One caption word with timing relative to the SHORT start (seconds)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    text: str = Field(min_length=1, max_length=100)
    start_s: float = Field(ge=0)
    end_s: float = Field(ge=0)

    @field_validator("text")
    @classmethod
    def _clean(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("word text must not be blank")
        if _CONTROL_CHARS.search(v):
            raise ValueError("word text must not contain control characters")
        return v

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.end_s < self.start_s:
            raise ValueError("word end before start")
        return self


class Caption(BaseModel):
    """One displayed caption block (1–2 lines) with relative timing.

    Invariant: ``lines`` are a re-wrapping of ``words`` — joining the
    lines with a single space must reproduce the words joined with a
    single space. This keeps burned text, SRT text and word timings
    provably consistent.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    caption_id: str = Field(min_length=1, max_length=64)
    start_s: float = Field(ge=0)
    end_s: float = Field(ge=0)
    #: Display lines (already line-split, in display order).
    lines: list[str] = Field(min_length=1, max_length=2)
    #: Which caption system produced this caption.
    source: CaptionSource
    timing_origin: CaptionTimingOrigin
    #: Originating narration/transcript segment id (traceability).
    segment_id: str = Field(min_length=1, max_length=64)
    words: list[CaptionWord] = Field(min_length=1)

    @field_validator("lines")
    @classmethod
    def _clean_lines(cls, v: list[str]) -> list[str]:
        out = []
        for line in v:
            line = line.strip()
            if not line:
                raise ValueError("caption lines must not contain blank lines")
            if _CONTROL_CHARS.search(line) or any(c in line for c in "{}"):
                raise ValueError(
                    "caption line has control chars or ASS braces")
            out.append(line)
        return out

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.end_s <= self.start_s:
            raise ValueError("caption duration must be positive")
        if " ".join(self.lines) != " ".join(w.text for w in self.words):
            raise ValueError("lines must be a re-wrapping of words")
        for w in self.words:
            if w.start_s < self.start_s - 1e-6 or w.end_s > self.end_s + 1e-6:
                raise ValueError(
                    f"word {w.text!r} timing {w.start_s}-{w.end_s} outside "
                    f"caption window {self.start_s}-{self.end_s}")
        return self

    @property
    def text(self) -> str:
        return " ".join(self.lines)

    @property
    def line_count(self) -> int:
        return len(self.lines)


class CaptionDocument(BaseModel):
    """Fingerprintable, versioned caption artifact for one short."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal[1] = CAPTION_DOCUMENT_VERSION
    short_id: str = Field(min_length=1, max_length=64)
    candidate_id: str = Field(min_length=1, max_length=64)
    caption_source: CaptionSource
    language: str = Field(min_length=2, max_length=10)
    #: Total short duration; every caption must end at or before this.
    duration_s: float = Field(gt=0)
    #: Timing input fingerprint (narration or transcript fingerprint).
    timing_fingerprint: str = Field(min_length=1)
    #: Grouping configuration fingerprint (see CaptionGroupingConfig).
    grouping_fingerprint: str = Field(min_length=1)
    #: Style fingerprint (see CaptionStyle).
    style_fingerprint: str = Field(min_length=1)
    captions: list[Caption] = Field(default_factory=list)
    #: True when word timestamps were derived from segment slots rather
    #: than real word timing (honest flag, never hidden).
    word_timing_derived: bool = False
    created_at: datetime

    @model_validator(mode="after")
    def _check(self) -> Self:
        prev_start = -1.0
        prev_end = -1.0
        for cap in self.captions:
            if cap.start_s < prev_end - 1e-6:
                raise ValueError(
                    f"caption {cap.caption_id} overlaps or is unordered "
                    f"(starts {cap.start_s}, previous ended {prev_end})")
            if cap.start_s < prev_start:
                raise ValueError("captions must be ordered by start")
            if cap.end_s > self.duration_s + 1e-6:
                raise ValueError(
                    f"caption {cap.caption_id} ends at {cap.end_s} beyond "
                    f"duration {self.duration_s}")
            prev_start, prev_end = cap.start_s, cap.end_s
        return self


class CaptionGroupingConfig(BaseModel):
    """Deterministic grouping limits. Defaults chosen for 1080x1920
    readability at the default style (64 px, max 2 lines) and documented
    in PHASE_6_REPORT.md; every value is configuration, not a magic rule."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    max_words: int = Field(default=6, ge=1, le=20)
    #: Hard char budget per caption (across all lines).
    max_chars: int = Field(default=42, ge=4, le=160)
    #: A caption never spans more than this (breaks at word boundaries).
    max_duration_s: float = Field(default=2.5, gt=0, le=10)
    #: Short captions are EXTENDED up to this floor (clamped by the window
    #: end and the next caption start) so brief words stay readable.
    min_duration_s: float = Field(default=0.8, ge=0, le=5)
    max_lines: int = Field(default=2, ge=1, le=2)
    #: Silence longer than this between adjacent words forces a break.
    silence_gap_s: float = Field(default=0.6, gt=0, le=5)
    #: Approximate chars per display line before wrapping (word-boundary).
    line_chars: int = Field(default=20, ge=2, le=80)

    def fingerprint(self) -> str:
        return stable_fingerprint(self.model_dump())


class CaptionStyle(BaseModel):
    """Renderer-owned caption style. Values are typed configuration —
    never raw ASS/filter strings from AI or callers."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    font: str = Field(default="DejaVu Sans", min_length=1, max_length=100)
    #: Optional font directory passed to libass via fontsdir. A configured
    #: directory that does not exist is a hard failure, never silently
    #: dropped (no random system-font substitution).
    font_dir: str | None = Field(default=None, max_length=500)
    font_size: int = Field(default=64, ge=12, le=200)
    primary_color: str = "#FFFFFF"
    outline_color: str = "#000000"
    #: ASS Outline width in px.
    outline_width: int = Field(default=4, ge=0, le=20)
    shadow: bool = True
    bold: bool = True
    italic: bool = False
    highlight_color: str = "#FFE600"
    karaoke: bool = False
    #: ASS BorderStyle 3 = opaque box behind text (off by default).
    background: bool = False
    #: Horizontal alignment; vertical placement via the safe-area margins.
    alignment: Literal["center"] = "center"
    #: Vertical band: ASS MarginV (from the bottom) is margin_bottom for
    #: lower-middle; lower-third shifts it up by the lower-third anchor;
    #: bottom-bar centers inside the bottom blurred background bar.
    position: Literal["lower-middle", "lower-third", "bottom-bar"] = "lower-middle"
    #: Safe-area margins (px) validated against the render canvas.
    margin_left: int = Field(default=96, ge=0, le=540)
    margin_right: int = Field(default=96, ge=0, le=540)
    margin_top: int = Field(default=144, ge=0, le=960)
    margin_bottom: int = Field(default=480, ge=0, le=960)
    #: Max rendered text width as a fraction of canvas width.
    max_width_ratio: float = Field(default=0.9, gt=0, le=1)
    #: Bold-glyph width heuristic for safe-area validation (fraction of
    #: font size per character). A documented heuristic — see report.
    char_width_factor: float = Field(default=0.62, gt=0, le=1)
    line_height_factor: float = Field(default=1.35, gt=0, le=3)

    @field_validator("primary_color", "outline_color", "highlight_color")
    @classmethod
    def _color(cls, v: str) -> str:
        if not _HEX_COLOR.match(v):
            raise ValueError(f"invalid color {v!r}, expected #RRGGBB")
        return v

    def fingerprint(self) -> str:
        return stable_fingerprint(self.model_dump())
