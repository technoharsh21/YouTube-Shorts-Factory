"""Narration domain models (Phase 4).

A :class:`NarrationScript` is *original commentary* written about a selected
candidate. Hard invariants:

* it references exactly one candidate (``candidate_id``) and inherits its
  project/source IDs — the candidate itself is immutable input, never mutated;
* segment timing is deterministic (``timing.py``): word-count-derived
  ``relative_start_s`` / ``relative_end_s`` measured from the *candidate
  start*, always inside ``[0, candidate_duration]``;
* word count and full text are recomputed from segments, never trusted from
  the model;
* ``narration_disabled=True`` is the honest "narration not requested" state
  (``narration_preference == "original_audio"``) — an empty script, not a
  fabricated one.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

NarrationSegmentRole = Literal[
    "hook", "context", "commentary", "escalation", "payoff", "ending"
]

SEGMENT_ROLES: tuple[str, ...] = (
    "hook",
    "context",
    "commentary",
    "escalation",
    "payoff",
    "ending",
)

_WORD_RE = re.compile(r"\S+")


def count_words(text: str) -> int:
    """Deterministic word count: whitespace-separated tokens.

    Deliberately trivial (no tokenizers): the same function is used for the
    duration estimate, the fit check and the TTS fingerprint, so a "word" is
    whatever this says it is — consistently.
    """
    return len(_WORD_RE.findall(text))


class NarrationSegment(BaseModel):
    """One narrated beat with deterministic relative timing."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    segment_id: str = Field(min_length=1, max_length=64)
    text: str = Field(min_length=1, max_length=2000)
    #: Role in the short's story arc (documentation + validation, not timing).
    role: NarrationSegmentRole
    #: Seconds from candidate start. Set by timing stage; 0 before that.
    relative_start_s: float = Field(default=0.0, ge=0)
    relative_end_s: float = Field(default=0.0, ge=0)
    #: Word count recomputed from text (model-supplied values are discarded).
    word_count: int = Field(default=0, ge=0)

    @field_validator("role", mode="before")
    @classmethod
    def _normalize_role(cls, v: Any) -> Any:
        if isinstance(v, str):
            from ..ai.schemas import _ROLE_ALIASES

            norm = v.strip().lower()
            return _ROLE_ALIASES.get(norm, norm)
        return v

    @field_validator("text")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("segment text must not be blank")
        return v

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if self.relative_end_s < self.relative_start_s:
            raise ValueError("segment duration must be non-negative")
        expected = count_words(self.text)
        if self.word_count and self.word_count != expected:
            raise ValueError(f"word_count {self.word_count} != recomputed {expected}")
        return self

    @property
    def duration_s(self) -> float:
        return round(self.relative_end_s - self.relative_start_s, 3)


class NarrationScript(BaseModel):
    """Validated narration for one selected candidate."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    script_id: str = Field(min_length=1, max_length=64)
    candidate_id: str = Field(min_length=1, max_length=64)
    project_id: str = Field(min_length=1, max_length=64)
    source_id: str = Field(min_length=1, max_length=64)
    language: str = Field(min_length=2, max_length=10)
    tone: str = Field(default="", max_length=100)
    #: True = honest "narration not requested" state (original audio only).
    narration_disabled: bool = False
    #: Script body segments in order; empty when narration_disabled.
    segments: list[NarrationSegment] = Field(default_factory=list)
    #: Full narration text, joined in segment order (recomputed, not trusted).
    full_text: str = Field(default="", max_length=8000)
    word_count: int = Field(default=0, ge=0)
    #: Deterministic speech-duration estimate at the configured word rate.
    estimated_duration_s: float = Field(default=0.0, ge=0)
    #: Candidate duration this script was validated against (fit bound).
    candidate_duration_s: float = Field(default=0.0, gt=0)

    # Provenance of the generating request (never secrets, never raw output).
    prompt_id: str = ""
    prompt_version: int | None = None
    provider: str = ""
    model: str = ""
    #: 'generated' | 'disabled' — how this script came to exist.
    origin: Literal["generated", "disabled"] = "generated"
    #: Words/minute the timing was computed at (recorded for reproducibility).
    words_per_minute: float | None = None
    created_at: datetime | None = None

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if self.narration_disabled:
            if self.segments or self.full_text:
                raise ValueError("disabled narration scripts must carry no text or segments")
            if self.origin != "disabled":
                raise ValueError("disabled scripts must have origin='disabled'")
        else:
            if not self.segments:
                raise ValueError("enabled scripts must have at least one segment")
            if self.origin != "generated":
                raise ValueError("generated scripts must have origin='generated'")
            joined = " ".join(seg.text for seg in self.segments)
            if self.full_text and self.full_text != joined:
                raise ValueError("full_text must equal segments joined by spaces")
            expected_words = sum(count_words(s.text) for s in self.segments)
            if self.word_count and self.word_count != expected_words:
                raise ValueError(f"word_count {self.word_count} != recomputed {expected_words}")
        return self

    def recomputed_text(self) -> str:
        return " ".join(seg.text for seg in self.segments)

    def recomputed_word_count(self) -> int:
        return sum(count_words(seg.text) for seg in self.segments)
