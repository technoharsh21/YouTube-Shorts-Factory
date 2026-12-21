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
KNOWN_CONTENT_TYPES: Final[frozenset[str]] = frozenset(
    {
        "funny",
        "surprising",
        "emotional",
        "action",
        "reaction",
        "interesting",
        "best_dialogue",
        "unexpected",
        "custom",
    }
)

_SLUG_RE = re.compile(r"^[a-z][a-z0-9_]{0,39}$")


class TimelineCut(BaseModel):
    """A user-defined time interval excluded from candidate extraction and rendering."""

    start_s: float = Field(ge=0.0, description="Cut start timestamp in seconds")
    end_s: float = Field(gt=0.0, description="Cut end timestamp in seconds")
    label: str = Field(
        default="", max_length=100, description="Optional label: 'intro', 'outro', 'ad', etc."
    )

    @model_validator(mode="after")
    def validate_interval(self) -> TimelineCut:
        if self.end_s <= self.start_s:
            raise ValueError(
                f"Cut end_s ({self.end_s}) must be greater than start_s ({self.start_s})"
            )
        return self


def normalize_timeline_cuts(
    cuts: list[TimelineCut] | list[dict[str, Any]] | None,
    intro_skip_s: float = 0.0,
    outro_skip_s: float = 0.0,
    source_duration_s: float | None = None,
) -> list[TimelineCut]:
    """Merge legacy intro/outro skips into a unified, non-overlapping sorted cut list."""
    merged: list[TimelineCut] = []
    if cuts:
        for c in cuts:
            if isinstance(c, TimelineCut):
                merged.append(c)
            elif isinstance(c, dict):
                merged.append(TimelineCut.model_validate(c))

    if intro_skip_s > 0:
        merged.append(TimelineCut(start_s=0.0, end_s=float(intro_skip_s), label="intro"))
    if outro_skip_s > 0 and source_duration_s and source_duration_s > outro_skip_s:
        merged.append(
            TimelineCut(
                start_s=max(0.0, float(source_duration_s - outro_skip_s)),
                end_s=float(source_duration_s),
                label="outro",
            )
        )

    if not merged:
        return []

    sorted_cuts = sorted(merged, key=lambda c: (c.start_s, c.end_s))
    collapsed: list[TimelineCut] = [sorted_cuts[0]]
    for cur in sorted_cuts[1:]:
        prev = collapsed[-1]
        if cur.start_s <= prev.end_s:
            prev.end_s = max(prev.end_s, cur.end_s)
            if cur.label and cur.label not in prev.label:
                prev.label = f"{prev.label}, {cur.label}" if prev.label else cur.label
        else:
            collapsed.append(cur)
    return collapsed


def kept_intervals_for_cuts(
    cuts: list[TimelineCut],
    total_duration_s: float,
    *,
    min_interval_s: float = 1.0,
) -> list[tuple[float, float]]:
    """Return sorted ``(start_s, end_s)`` intervals kept after removing *cuts*."""
    if total_duration_s <= 0:
        return []
    if not cuts:
        return [(0.0, float(total_duration_s))]

    kept: list[tuple[float, float]] = []
    cursor = 0.0
    for cut in cuts:
        start = max(0.0, min(float(cut.start_s), float(total_duration_s)))
        end = max(0.0, min(float(cut.end_s), float(total_duration_s)))
        if start - cursor >= min_interval_s:
            kept.append((round(cursor, 3), round(start, 3)))
        cursor = max(cursor, end)
    if float(total_duration_s) - cursor >= min_interval_s:
        kept.append((round(cursor, 3), round(float(total_duration_s), 3)))
    return kept


class SeriesContext(BaseModel):
    """Grounded continuity shared by every part of one generated series."""

    series_id: str = Field(min_length=1, max_length=100)
    part: int = Field(ge=1, le=100)
    total_parts: int = Field(ge=1, le=100)
    previous_excerpt: str = Field(default="", max_length=1200)
    next_excerpt: str = Field(default="", max_length=1200)

    @model_validator(mode="after")
    def ordered_parts(self) -> SeriesContext:
        if self.part > self.total_parts:
            raise ValueError("series part must not exceed total_parts")
        return self


class ShortRequirements(BaseModel):
    """Validated user specification for a candidate generation run."""

    count: int = Field(default=5, ge=1, le=50, description="Requested number of Shorts.")
    discovery_mode: Literal["standard", "gemini_audio"] = "standard"
    min_duration_s: float = Field(default=15.0, gt=0, le=600)
    max_duration_s: float = Field(default=60.0, gt=0, le=600)
    #: Skip beginning / intro theme & credits (seconds).
    intro_skip_s: float = Field(default=0.0, ge=0.0)
    #: Skip ending / outro credits & preview (seconds).
    outro_skip_s: float = Field(default=0.0, ge=0.0)
    #: Arbitrary time intervals excluded from candidate extraction (mid-episode intros, ads, etc.)
    timeline_cuts: list[TimelineCut] = Field(default_factory=list)
    #: Content type slug (extensible). See KNOWN_CONTENT_TYPES.
    content_type: str = "interesting"
    moment_types: list[
        Literal["funny", "emotional", "action", "suspense", "inspiring", "surprise"]
    ] = Field(default_factory=list, max_length=6)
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
    series_context: SeriesContext | None = None
    transition_selection: list[str] | None = Field(default=None, min_length=1, max_length=39)
    effect_selection: list[str] | None = Field(default=None, min_length=1, max_length=10)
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
                f"content_type must be a lowercase slug [a-z][a-z0-9_] up to 40 chars, got {v!r}"
            )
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
                f"max_duration_s ({self.max_duration_s})"
            )
        if self.max_duration_s > 180:
            raise ValueError(
                "max_duration_s > 180 is not a Short; raise the cap "
                "deliberately in a later phase if needed"
            )
        return self

    def config_fingerprint(self) -> str:
        """Stable fingerprint for idempotency / reuse decisions."""
        payload: dict[str, Any] = self.model_dump()
        if self.discovery_mode == "standard":
            payload.pop("discovery_mode")
        return stable_fingerprint(payload)
