"""DirectorPlan domain models (Phase AI Director).

Schema design principles:
- Versioned (every schema change bumps schema_version)
- Frozen and strictly validated
- Source-bound: every timestamp must be within [candidate_start, candidate_end]
- Provenance-aware: records prompt version, provider, model
- No invented timestamps; validation is non-negotiable

The DirectorPlan is NOT a video editing timeline — it is an editorial intent
document consumed by the renderer and narration stages.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from ..media.hashing import stable_fingerprint

#: Bump whenever schema fields or semantics change.
DIRECTOR_SCHEMA_VERSION = 1


class DirectorPlanError(ValueError):
    """DirectorPlan validation failed."""


# ────────────────────────────────────────────────────────────────────────────
# Shot purpose taxonomy
# ────────────────────────────────────────────────────────────────────────────


class ShotPurpose(StrEnum):
    """Why this shot exists in the editorial plan."""

    #: First seconds — curiosity, surprise, emotional hook
    HOOK = "hook"
    #: Establish the setup / context of the moment
    SETUP = "setup"
    #: Background / broader scene context
    CONTEXT = "context"
    #: Main action or event
    ACTION = "action"
    #: Reaction to the action (character response, emotional beat)
    REACTION = "reaction"
    #: Close-up or detail shot
    DETAIL = "detail"
    #: The payoff / reveal / climax
    PAYOFF = "payoff"
    #: Deliberate ending beat
    ENDING = "ending"


# ────────────────────────────────────────────────────────────────────────────
# Crop strategy for 9:16 composition
# ────────────────────────────────────────────────────────────────────────────


class CropStrategy(StrEnum):
    """How the foreground subject is composed in the 9:16 canvas."""

    #: Smart subject-aware crop (requires ReframingPlan; prefer first)
    SMART = "smart"
    #: Sharp foreground fills canvas, crop if source is wider
    FULL_BLEED = "full_bleed"
    #: Foreground centered vertically, blurred bg fills canvas (legacy default)
    CENTERED = "centered"
    #: Foreground pinned to top, blurred fill below for caption space
    TOP_BOTTOM = "top_bottom"
    #: Elevated card presentation with dedicated safe zones
    PRESENTATION = "presentation"
    CARD = "card"


# ────────────────────────────────────────────────────────────────────────────
# Shot plan
# ────────────────────────────────────────────────────────────────────────────


class ShotPlan(BaseModel):
    """One selected shot within the candidate window.

    All timestamps are relative to the source video (absolute).
    The renderer maps these to FFmpeg -ss/-t ranges.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    shot_id: str = Field(min_length=1, max_length=64)
    #: Source-absolute start time (seconds).
    source_start_s: float = Field(ge=0)
    #: Source-absolute end time (seconds). Must be > source_start_s.
    source_end_s: float = Field(ge=0)
    #: Editorial purpose of this shot.
    purpose: ShotPurpose
    #: Which narration segment_id this shot is primarily accompanied by.
    narration_segment_id: str = ""
    #: Visual emphasis for caption styling.
    emphasis: Literal["none", "highlight", "keyword"] = "none"
    #: Transition OUT of this shot (into the next). "" = hard cut.
    transition_out: Literal["", "fade", "dissolve"] = ""
    #: 9:16 composition strategy for this shot.
    crop_strategy: CropStrategy = CropStrategy.CENTERED
    #: Optional punch-in scale (1.0 = no zoom, 1.5 = 50% zoom in).
    punch_in_scale: float = Field(default=1.0, ge=1.0, le=3.0)
    #: Why this shot was chosen (evidence from transcript/scene/visual signals).
    rationale: str = ""

    @field_validator("source_start_s", "source_end_s")
    @classmethod
    def _round_ms(cls, v: float) -> float:
        """Round to milliseconds to avoid floating-point noise."""
        return round(v, 3)

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        if self.source_end_s <= self.source_start_s:
            raise ValueError(
                f"shot {self.shot_id}: source_end_s ({self.source_end_s}) "
                f"must be > source_start_s ({self.source_start_s})"
            )
        return self

    @property
    def duration_s(self) -> float:
        return round(self.source_end_s - self.source_start_s, 3)


# ────────────────────────────────────────────────────────────────────────────
# Caption plan
# ────────────────────────────────────────────────────────────────────────────


class CaptionPlanItem(BaseModel):
    """Guidance for one caption beat grouping."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    #: Narration segment this caption accompanies.
    segment_id: str = Field(min_length=1, max_length=64)
    #: Preferred word grouping (comma-separated display words/phrases).
    display_grouping: str = ""
    #: "lower-middle" or "lower-third".
    position: Literal["lower-middle", "lower-third"] = "lower-middle"
    #: Additional emphasis hint.
    emphasis: Literal["none", "highlight", "keyword"] = "none"


# ────────────────────────────────────────────────────────────────────────────
# Director plan
# ────────────────────────────────────────────────────────────────────────────


class DirectorPlan(BaseModel):
    """Complete editorial plan for one Short.

    Produced by the AI Director; consumed by the renderer and narration stages.
    Frozen and validated — the plan itself is immutable once produced.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: int = DIRECTOR_SCHEMA_VERSION
    plan_id: str = Field(min_length=1, max_length=64)
    candidate_id: str = Field(min_length=1, max_length=64)
    project_id: str = Field(min_length=1, max_length=64)
    source_id: str = Field(min_length=1, max_length=64)

    #: Candidate window (absolute source timestamps). Shots must be within.
    candidate_start_s: float = Field(ge=0)
    candidate_end_s: float = Field(ge=0)

    #: The hook line (displayed in review UI, not burned into video).
    hook: str = Field(min_length=1, max_length=300)
    #: One-line story arc description.
    story_arc: str = Field(min_length=1, max_length=500)
    #: The payoff line / observation.
    payoff: str = Field(min_length=1, max_length=300)
    #: Deliberate ending beat.
    ending: str = Field(min_length=1, max_length=300)

    #: Selected shots in temporal order.
    shots: list[ShotPlan] = Field(min_length=1)
    #: Caption styling guidance per narration segment.
    caption_plan: list[CaptionPlanItem] = Field(default_factory=list)

    #: Whether narration segments map 1:1 to shots.
    narration_aligned: bool = False
    #: Default crop strategy when per-shot strategy is CENTERED.
    default_crop: CropStrategy = CropStrategy.CENTERED

    #: Total planned short duration (sum of shots, seconds).
    planned_duration_s: float = Field(ge=0)

    # Provenance
    prompt_id: str = ""
    prompt_version: int | None = None
    provider: str = ""
    model: str = ""
    execution_id: str = ""
    created_at: datetime | None = None

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.candidate_end_s <= self.candidate_start_s:
            raise ValueError(
                f"candidate_end_s ({self.candidate_end_s}) must be > "
                f"candidate_start_s ({self.candidate_start_s})"
            )
        if not self.shots:
            raise ValueError("at least one shot is required")
        for shot in self.shots:
            if shot.source_start_s < self.candidate_start_s - 1e-6:
                raise ValueError(
                    f"shot {shot.shot_id}: source_start_s {shot.source_start_s} "
                    f"is before candidate_start_s {self.candidate_start_s}"
                )
            if shot.source_end_s > self.candidate_end_s + 1e-6:
                raise ValueError(
                    f"shot {shot.shot_id}: source_end_s {shot.source_end_s} "
                    f"is after candidate_end_s {self.candidate_end_s}"
                )
        total = sum(s.duration_s for s in self.shots)
        if abs(total - self.planned_duration_s) > 0.1:
            raise ValueError(
                f"planned_duration_s {self.planned_duration_s} != "
                f"sum of shots {total:.3f}"
            )
        return self

    def fingerprint(self) -> str:
        """Stable fingerprint of the effective editorial decisions.

        Excludes provenance fields so the same plan produced by a different
        provider still reuses cached renders.
        """
        return stable_fingerprint({
            "schema_version": self.schema_version,
            "candidate_id": self.candidate_id,
            "candidate_start_s": self.candidate_start_s,
            "candidate_end_s": self.candidate_end_s,
            "hook": self.hook,
            "payoff": self.payoff,
            "ending": self.ending,
            "shots": [
                {
                    "shot_id": s.shot_id,
                    "source_start_s": s.source_start_s,
                    "source_end_s": s.source_end_s,
                    "purpose": s.purpose.value,
                    "crop_strategy": s.crop_strategy.value,
                    "punch_in_scale": s.punch_in_scale,
                    "transition_out": s.transition_out,
                }
                for s in self.shots
            ],
            "default_crop": self.default_crop.value,
            "narration_aligned": self.narration_aligned,
        })


# ────────────────────────────────────────────────────────────────────────────
# Validation helpers
# ────────────────────────────────────────────────────────────────────────────


def validate_plan_timestamps(
    plan: DirectorPlan,
    candidate_start_s: float,
    candidate_end_s: float,
) -> list[str]:
    """Validate all shot timestamps are within the candidate window.

    Returns a list of error messages (empty = valid).
    This is the non-negotiable source-boundary check.
    """
    errors: list[str] = []
    for shot in plan.shots:
        if shot.source_start_s < candidate_start_s:
            errors.append(
                f"shot {shot.shot_id}: source_start_s {shot.source_start_s} "
                f"< candidate_start_s {candidate_start_s}"
            )
        if shot.source_end_s > candidate_end_s:
            errors.append(
                f"shot {shot.shot_id}: source_end_s {shot.source_end_s} "
                f"> candidate_end_s {candidate_end_s}"
            )
        if shot.source_end_s <= shot.source_start_s:
            errors.append(
                f"shot {shot.shot_id}: non-positive duration "
                f"({shot.source_start_s}–{shot.source_end_s})"
            )
    return errors
