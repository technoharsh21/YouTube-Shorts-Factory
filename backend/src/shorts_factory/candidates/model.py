"""Durable candidate data model.

A *candidate* is a possible interesting source segment produced from
verified transcript/scene data — deliberately NOT the future final Short.
Timestamps in this model always originate from deterministic transcript or
scene data, never from AI output (see ``boundary.py``).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Final, Literal

from pydantic import BaseModel, Field, model_validator

from shorts_factory.vlm.model import SemanticEvidence

CandidateStatus = Literal[
    "proposed",    # generated, not yet deduplicated
    "duplicate",   # removed by deterministic dedup (kept for audit)
    "evaluated",   # has a validated AI evaluation
    "scored",      # final deterministic score computed
    "ranked",      # position assigned
    "selected",    # within the requested top-N
    "rejected",    # explicitly not usable (prefilter/dedup/failed eval)
]

VALID_CANDIDATE_STATUSES: Final[frozenset[str]] = frozenset({
    "proposed", "duplicate", "evaluated", "scored", "ranked",
    "selected", "rejected",
})

GenerationMethod = Literal["transcript_window", "episode_recap", "visual_window"]

_ZERO_SUM_TOLERANCE = 1e-6


class CandidateSignals(BaseModel):
    """Raw deterministic evidence. ``None`` means *not measurable*, and is
    never silently replaced by 0. Signals are evidence for ranking, not
    semantic truth."""

    duration_fit: float | None = Field(default=None, ge=0, le=1)
    transcript_density: float | None = Field(default=None, ge=0, le=1)
    dialogue_density: float | None = Field(default=None, ge=0, le=1)
    scene_count: int | None = Field(default=None, ge=0)
    scene_boundary_alignment: float | None = Field(default=None, ge=0, le=1)
    context_completeness: float | None = Field(default=None, ge=0, le=1)
    audio_available: bool | None = None
    word_count: int | None = Field(default=None, ge=0)
    speech_rate_wpm: float | None = Field(default=None, ge=0)
    #: Max temporal IoU with any other candidate in the same run.
    overlap_ratio: float | None = Field(default=None, ge=0, le=1)
    # --- Phase 5 visual signals (None = vision off / not measurable) ---
    #: Weighted evidence mix from vision/signals.py — never LLM-assigned.
    visual_interest: float | None = Field(default=None, ge=0, le=1)
    subject_presence: float | None = Field(default=None, ge=0, le=1)
    face_presence: float | None = Field(default=None, ge=0, le=1)
    motion_score: float | None = Field(default=None, ge=0, le=1)
    subject_count_max: int | None = Field(default=None, ge=0)

    def unavailable_signals(self) -> list[str]:
        return [
            name for name, value in self.model_dump().items()
            if value is None
        ]


class Candidate(BaseModel):
    """One candidate moment inside one source, tied to its provenance."""

    candidate_id: str = Field(min_length=1)
    run_id: str = Field(min_length=1)
    project_id: str = Field(min_length=1)
    source_id: str = Field(min_length=1)
    source_sha256: str = Field(min_length=64, max_length=64)

    start_s: float = Field(ge=0)
    end_s: float = Field(ge=0)
    duration_s: float = Field(gt=0)

    transcript_segment_ids: list[str] = Field(default_factory=list)
    scene_ids: list[str] = Field(default_factory=list)
    #: Verbatim transcript text covered by the window (context blob is a
    #: filesystem artifact; this is the bounded excerpt for DB listings).
    text: str = ""

    generation_method: GenerationMethod = "transcript_window"
    generation_config: dict[str, Any] = Field(default_factory=dict)
    #: Which analysis artifacts this candidate was derived from
    #: (transcript/scenes artifact checksums + schema versions).
    source_analysis_version: dict[str, Any] = Field(default_factory=dict)

    created_at: datetime

    status: CandidateStatus = "proposed"
    signals: CandidateSignals | None = None
    #: Set by the AI evaluation stage; None means no (valid) evaluation.
    ai_evaluation: dict[str, Any] | None = None
    final_score: float | None = None
    score_breakdown: dict[str, Any] | None = None
    rank: int | None = Field(default=None, ge=1)
    rejection_reason: str | None = None
    #: Optional VLM semantic evidence (Phase 12). None when VLM is disabled.
    visual_semantics: SemanticEvidence | None = None

    @model_validator(mode="after")
    def _check(self) -> Candidate:
        if (self.generation_method != "visual_window"
                and self.generation_config.get("proposal") != "gemini_audio"
                and not self.transcript_segment_ids):
            raise ValueError("transcript candidates require at least one transcript segment")
        if self.status not in VALID_CANDIDATE_STATUSES:
            raise ValueError(f"invalid status {self.status!r}")
        if self.end_s <= self.start_s:
            raise ValueError(
                f"candidate {self.candidate_id}: end_s ({self.end_s}) "
                f"must be > start_s ({self.start_s})")
        if (
            self.generation_method != "episode_recap"
            and abs(self.duration_s - (self.end_s - self.start_s)) > _ZERO_SUM_TOLERANCE
        ):
            raise ValueError(
                f"candidate {self.candidate_id}: duration_s "
                f"{self.duration_s} != end_s - start_s"
            )
        if self.generation_method == "episode_recap" and (
            self.duration_s <= 0 or self.duration_s > (self.end_s - self.start_s + 1e-3)
        ):
            raise ValueError(
                f"candidate {self.candidate_id}: episode_recap duration_s "
                f"{self.duration_s} must be > 0 and <= total source duration"
            )
        if self.status in ("scored", "ranked", "selected") and self.final_score is None:
            raise ValueError(
                f"status {self.status!r} requires final_score")
        if self.status in ("ranked", "selected") and self.rank is None:
            raise ValueError(f"status {self.status!r} requires rank")
        if self.status in ("duplicate", "rejected") and not self.rejection_reason:
            raise ValueError(
                f"status {self.status!r} requires rejection_reason "
                "(never drop a candidate without a reason)")
        return self
