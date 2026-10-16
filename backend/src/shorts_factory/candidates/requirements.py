"""What the user wants from generated Shorts (typed, validated).

``ShortRequirements`` is the ONLY place user intent enters the candidate
pipeline. It is validated at the API boundary, stored verbatim on the
candidate run, fingerprinted for idempotency, and passed to the AI
evaluator as data — never interpolated blindly into a prompt.
"""

from __future__ import annotations

import re
from typing import Any, Final, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from ..media.hashing import stable_fingerprint
from .scoring import ScoringWeights

#: Well-known content types. The field is an extensible slug — values
#: outside this set are allowed (validated as slugs), so new content types
#: never require a code change.
KNOWN_CONTENT_TYPES: Final[frozenset[str]] = frozenset({
    "funny",
    "surprising",
    "emotional",
    "action",
    "reaction",
    "interesting",
    "best_dialogue",
    "unexpected",
    "custom",
})

_SLUG_RE = re.compile(r"^[a-z][a-z0-9_]{0,39}$")


class ShortRequirements(BaseModel):
    """Validated user specification for a candidate generation run."""

    count: int = Field(default=5, ge=1, le=50,
                       description="Requested number of Shorts.")
    min_duration_s: float = Field(default=15.0, gt=0, le=600)
    max_duration_s: float = Field(default=60.0, gt=0, le=600)
    #: Skip beginning / intro theme & credits (seconds).
    intro_skip_s: float = Field(default=0.0, ge=0.0)
    #: Skip ending / outro credits & preview (seconds).
    outro_skip_s: float = Field(default=0.0, ge=0.0)
    #: Content type slug (extensible). See KNOWN_CONTENT_TYPES.
    content_type: str = "interesting"
    language: str = Field(default="en", min_length=2, max_length=10)
    #: Specific character / person / subject the user cares about.
    subject: str = ""
    #: Specific situation / topic.
    topic: str = ""
    #: Free-form instruction shown to the AI evaluator verbatim (as data).
    custom_instruction: str = ""
    narration_preference: Literal["any", "narrated", "original_audio"] = "any"
    tone: str = ""
    production_style: str = ""
    series_badge: str = ""
    #: Things the user explicitly does not want (e.g. "long exposition").
    exclude: list[str] = Field(default_factory=list, max_length=20)
    #: Relative signal weights for deterministic candidate scoring. The
    #: defaults are the historical (Phase 3) constants — an omitted or
    #: default-valued field scores byte-identically to any pre-Stabilize run.
    scoring_weights: ScoringWeights = Field(default_factory=ScoringWeights)

    @field_validator("content_type")
    @classmethod
    def _slug(cls, v: str) -> str:
        if not _SLUG_RE.match(v):
            raise ValueError(
                f"content_type must be a lowercase slug [a-z][a-z0-9_] "
                f"up to 40 chars, got {v!r}")
        return v

    @field_validator("exclude")
    @classmethod
    def _strip_excludes(cls, v: list[str]) -> list[str]:
        return [item.strip() for item in v if item.strip()]

    @model_validator(mode="after")
    def _coherent(self) -> ShortRequirements:
        if self.min_duration_s >= self.max_duration_s:
            raise ValueError(
                f"min_duration_s ({self.min_duration_s}) must be < "
                f"max_duration_s ({self.max_duration_s})")
        if self.max_duration_s > 180:
            raise ValueError(
                "max_duration_s > 180 is not a Short; raise the cap "
                "deliberately in a later phase if needed")
        return self

    def config_fingerprint(self) -> str:
        """Stable fingerprint for idempotency / reuse decisions."""
        payload: dict[str, Any] = self.model_dump()
        return stable_fingerprint(payload)
