"""Phase 11: batch domain model.

A batch coordinates N Shorts from one source using existing candidate runs.
It is NOT a separate queue — individual shorts are independent jobs on the
existing queue. The batch tracks selection metadata and durable progress.

Lifecycle:
  created → selecting → generating → rendering → reviewing → completed
            ↓             ↓            ↓
          failed        failed       failed
            ↓             ↓            ↓
        cancelled      cancelled     cancelled
                                           ↓
                                     partial

Partial success is honest: some shorts may complete while others fail or
remain pending. Retry-failed replans only the failed items.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, Field, model_validator

from ..candidates.scoring import ScoringWeights

if TYPE_CHECKING:
    from ..candidates.model import Candidate

BatchStatus = Literal[
    "created", "selecting", "generating", "rendering",
    "reviewing", "completed", "failed", "cancelled", "partial"
]


VALID_BATCH_STATUSES: frozenset[str] = frozenset({
    "created", "selecting", "generating", "rendering",
    "reviewing", "completed", "failed", "cancelled", "partial",
})

#: Terminal states
TERMINAL_BATCH: frozenset[str] = frozenset({
    "completed", "failed", "cancelled", "partial",
})

BATCH_ITEM_STATUSES: frozenset[str] = frozenset({
    "pending", "selecting", "narrating", "timing", "tts",
    "composing", "rendering", "validating", "completed",
    "failed", "cancelled",
})

#: Batch transitions that advance the batch status.
#:
#: ``completed``/``partial`` are reachable directly from the active work
#: states: batch status is DERIVED from item states, and items can go from
#: ``pending`` straight to terminal on the very first progress sync (fast
#: shorts, reuse, or a worker that processed several stages before the last
#: sync). A batch may also pass through ``reviewing``; that stays valid.
BATCH_STATUS_TRANSITIONS: dict[str, set[str]] = {
    "created": {"selecting", "failed", "cancelled"},
    "selecting": {"generating", "completed", "partial", "failed", "cancelled"},
    "generating": {"rendering", "completed", "partial", "failed", "cancelled"},
    "rendering": {"reviewing", "completed", "partial", "failed", "cancelled"},
    "reviewing": {"completed", "partial", "failed", "cancelled"},
    # Retry re-entry (Stabilize phase): a terminal batch whose failed items
    # are retried (per-item retry or retry-failed) re-enters generation.
    # Only meaningful when at least one item left a non-terminal state — the
    # endpoints enforce that; completed batches never reach these edges.
    "failed": {"generating"},
    "partial": {"generating"},
    "cancelled": {"generating"},
}


@dataclass
class BatchSelectionConfig:
    """How the batch selects candidates (diversity-aware)."""

    # IoU threshold for temporal overlap rejection
    iou_threshold: float = 0.6
    # Containment threshold
    containment_threshold: float = 0.85
    # Soft scene-reuse penalty (applied to second+ Short from same scene)
    scene_reuse_penalty: float = 0.15
    # Max shorts from one scene (soft cap; higher = more from same scene allowed)
    max_per_scene: int = 3
    # Prefer higher content type diversity when true
    prefer_content_diversity: bool = True
    # Prefer duration variety when true
    prefer_duration_diversity: bool = False

    def fingerprint(self) -> dict[str, Any]:
        return {
            "iou_threshold": self.iou_threshold,
            "containment_threshold": self.containment_threshold,
            "scene_reuse_penalty": self.scene_reuse_penalty,
            "max_per_scene": self.max_per_scene,
            "prefer_content_diversity": self.prefer_content_diversity,
            "prefer_duration_diversity": self.prefer_duration_diversity,
        }


@dataclass
class BatchItemSelection:
    """Selection metadata for one batch item."""

    candidate_id: str
    # Selection scores
    base_score: float
    diversity_bonus: float = 0.0
    overlap_penalty: float = 0.0
    scene_penalty: float = 0.0
    selection_score: float = 0.0
    # Human-readable reason
    selection_reason: str = ""
    # Why rejected (for non-selected candidates)
    rejection_reason: str = ""
    # Temporal info for overlap checking
    start_s: float = 0.0
    end_s: float = 0.0
    duration_s: float = 0.0
    scene_ids: list[str] = field(default_factory=list)
    content_type_score: float | None = None


class BatchRequirements(BaseModel):
    """User requirements for a batch request."""

    min_duration_s: float = Field(default=15.0, gt=0, le=600)
    max_duration_s: float = Field(default=60.0, gt=0, le=600)
    content_type: str = Field(default="interesting")
    language: str = Field(default="en", min_length=2, max_length=10)
    custom_instruction: str = ""
    narration_preference: Literal["any", "narrated", "original_audio"] = "any"
    tone: str = ""
    exclude: list[str] = Field(default_factory=list)
    #: Relative candidate-scoring weights (defaults == historical behavior).
    scoring_weights: ScoringWeights = Field(default_factory=ScoringWeights)

    @model_validator(mode="after")
    def _coherent(self) -> BatchRequirements:
        if self.min_duration_s >= self.max_duration_s:
            raise ValueError(
                f"min_duration_s ({self.min_duration_s}) must be < "
                f"max_duration_s ({self.max_duration_s})"
            )
        return self


class BatchProgress(BaseModel):
    """Durable progress snapshot derived from batch_items rows."""

    requested: int = 0
    selected: int = 0
    narrating: int = 0
    tts: int = 0
    rendering: int = 0
    completed: int = 0
    failed: int = 0
    cancelled: int = 0
    pending: int = 0

    @property
    def processing(self) -> int:
        return self.narrating + self.tts + self.rendering

    @property
    def total(self) -> int:
        return self.requested


class BatchProvenance(BaseModel):
    """Provenance record for the batch selection decision."""

    selection_algorithm: str = "diversity_greedy_v1"
    selection_config: dict[str, Any] = Field(default_factory=dict)
    candidates_evaluated: int = 0
    candidates_rejected: int = 0
    selection_reasons: dict[str, str] = Field(default_factory=dict)
    # AI evaluation fingerprint (if batch evaluation was performed)
    ai_evaluation_fingerprint: str | None = None
    # Provider/model used for selection (may differ from per-short narration)
    ai_provider: str | None = None
    ai_model: str | None = None
    prompt_id: str | None = None
    prompt_version: int | None = None
    # Timestamp of selection
    selected_at: str = ""


def compute_batch_progress(
    items: list[dict[str, Any]],
) -> BatchProgress:
    """Derive progress from batch_items rows (DB-queryable)."""
    prog = BatchProgress(requested=len(items))
    for item in items:
        status = item.get("status", "pending")
        if status == "completed":
            prog.completed += 1
        elif status == "failed":
            prog.failed += 1
        elif status == "cancelled":
            prog.cancelled += 1
        elif status == "selecting":
            prog.selected += 1
        elif status in ("narrating", "timing"):
            prog.narrating += 1
        elif status == "tts":
            prog.tts += 1
        elif status in ("composing", "rendering", "validating"):
            prog.rendering += 1
        elif status == "pending":
            prog.pending += 1
    return prog


@dataclass
class BatchSelectionResult:
    """Result of diversity-aware candidate selection."""

    selected: list[Candidate]
    rejected: list[BatchItemSelection]
    requested_count: int
    available_count: int
    shortage: int
    shortage_reason: str
    selection_details: dict[str, Any]
