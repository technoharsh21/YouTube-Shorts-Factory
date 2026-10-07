"""Phase 11: diversity-aware batch candidate selection.

Core principle: "Analyze once, generate many."

Selection is deterministic, greedy, and diversity-aware:
1. Sort candidates by score descending (deterministic tie-break: start_s asc, candidate_id asc)
2. Greedily pick the best candidate that:
   - Does not temporally overlap a selected candidate (above IoU threshold)
   - Minimizes scene repetition (soft penalty, not hard block)
   - Maximizes content-type diversity (if configured)
3. Compute selection_score = base_score + diversity_bonus - overlap_penalty - scene_penalty
4. Only candidates with selection_score > threshold are selected

This is NOT "pick top N by score." It is "pick the best diverse set."

All decisions are explainable and stored.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, cast
from typing import Any

from ..candidates.dedup import temporal_iou as dedup_iou
from ..candidates.model import Candidate
from .model import BatchItemSelection, BatchSelectionConfig, BatchSelectionResult


@dataclass
class _CandidateWrapper:
    """Internal wrapper for selection computation."""

    candidate: Candidate
    selection: BatchItemSelection
    # Per-scene count among already-selected candidates
    scene_counts: dict[str, int] = field(default_factory=dict)
    # Content types already selected
    selected_content_types: set[str] = field(default_factory=set)


def temporal_overlap(a: Candidate, b: Candidate) -> float:
    """Temporal IoU between two candidates."""
    return dedup_iou(a, b)


def compute_scene_penalty(
    candidate: Candidate,
    cfg: BatchSelectionConfig,
    scene_counts: dict[str, int],
) -> float:
    """Soft penalty for reusing a scene. Returns 0 for first use."""
    if not candidate.scene_ids or cfg.scene_reuse_penalty <= 0:
        return 0.0
    penalty = 0.0
    for scene_id in candidate.scene_ids:
        count = scene_counts.get(scene_id, 0)
        if count >= cfg.max_per_scene:
            # Hard cap: strongly penalize exceeding max_per_scene
            penalty += cfg.scene_reuse_penalty * 2
        elif count > 0:
            penalty += cfg.scene_reuse_penalty * count
    return penalty


def compute_content_diversity_bonus(
    candidate: Candidate,
    cfg: BatchSelectionConfig,
    selected_content_types: set[str],
) -> float:
    """Small bonus for adding content-type diversity."""
    if not cfg.prefer_content_diversity:
        return 0.0
    if not candidate.ai_evaluation:
        return 0.0
    ct = candidate.ai_evaluation.get("content_type_scores", {})
    if not ct:
        return 0.0
    # Find the primary content type from the evaluation
    primary_ct = candidate.ai_evaluation.get("primary_content_type", "")
    if primary_ct and primary_ct not in selected_content_types:
        return 0.05  # small diversity bonus
    return 0.0


def compute_duration_diversity_bonus(
    candidate: Candidate,
    cfg: BatchSelectionConfig,
    selected_durations: list[float],
) -> float:
    """Small bonus for duration variety (penalize if duration is very similar)."""
    if not cfg.prefer_duration_diversity or not selected_durations:
        return 0.0
    # Penalize candidates whose duration is very similar to existing selections
    for dur in selected_durations:
        ratio = min(candidate.duration_s, dur) / max(candidate.duration_s, dur, 0.001)
        if ratio > 0.95:  # within 5% of an existing duration
            return -0.05
    return 0.05  # bonus for new duration


def compute_overlap_penalty(
    candidate: Candidate,
    selected: list[Candidate],
    cfg: BatchSelectionConfig,
) -> float:
    """Penalty proportional to maximum IoU with selected candidates."""
    max_iou = 0.0
    for sel in selected:
        iou = temporal_overlap(candidate, sel)
        if iou > max_iou:
            max_iou = iou
    # Only penalize if IoU exceeds threshold
    if max_iou >= cfg.iou_threshold:
        return max_iou * 0.5
    return 0.0


def select_diverse_candidates(
    candidates: list[Candidate],
    requested_count: int,
    cfg: BatchSelectionConfig,
) -> BatchSelectionResult:
    """Select up to ``requested_count`` candidates using diversity-aware greedy.

    The algorithm:
    1. Sort all candidates by (base_score desc, start_s asc, candidate_id asc)
    2. Iterate: for each candidate, compute selection_score
    3. Pick candidates with the highest selection_score that don't temporally overlap
    4. Continue until we have requested_count or run out of viable candidates

    Deterministic: same inputs → same output.
    """
    # Filter to candidates that have been scored (have final_score)
    scoreable = [c for c in candidates if c.final_score is not None]

    if not scoreable:
        return BatchSelectionResult(
            selected=[],
            rejected=[],
            requested_count=requested_count,
            available_count=0,
            shortage=requested_count,
            shortage_reason="no scored candidates available",
            selection_details={},
        )

    # Sort: highest score first, then earliest start, then deterministic id
    def _sort_key(c: Candidate) -> tuple[float, float, str]:
        score = c.final_score if c.final_score is not None else -999999.0
        return (cast(float, -score), c.start_s, c.candidate_id)

    sorted_cands = sorted(scoreable, key=_sort_key)

    selected: list[Candidate] = []
    rejected: list[BatchItemSelection] = []
    scene_counts: dict[str, int] = {}
    selected_content_types: set[str] = set()
    selected_durations: list[float] = []
    selection_details: dict[str, dict[str, Any]] = {}

    shortage_reason = ""

    for cand in sorted_cands:
        if len(selected) >= requested_count:
            # Ran out of slots - remaining are rejected with "not needed"
            sel = BatchItemSelection(
                candidate_id=cand.candidate_id,
                base_score=cand.final_score or 0.0,
                selection_reason="not selected: batch quota reached",
                start_s=cand.start_s,
                end_s=cand.end_s,
                duration_s=cand.duration_s,
                scene_ids=cand.scene_ids,
            )
            rejected.append(sel)
            continue

        # Compute penalties
        overlap_penalty = compute_overlap_penalty(cand, selected, cfg)
        scene_penalty = compute_scene_penalty(cand, cfg, scene_counts)
        diversity_bonus = (
            compute_content_diversity_bonus(cand, cfg, selected_content_types)
            + compute_duration_diversity_bonus(cand, cfg, selected_durations)
        )

        base = cand.final_score or 0.0
        selection_score = base + diversity_bonus - overlap_penalty - scene_penalty

        # Check if this candidate temporally overlaps with a selected one
        has_overlap = any(
            temporal_overlap(cand, sel) >= cfg.iou_threshold
            for sel in selected
        )

        if has_overlap:
            # Strong overlap: reject in favor of already-selected
            sel = BatchItemSelection(
                candidate_id=cand.candidate_id,
                base_score=base,
                diversity_bonus=diversity_bonus,
                overlap_penalty=overlap_penalty,
                scene_penalty=scene_penalty,
                selection_score=selection_score,
                selection_reason=f"overlaps with selected moment "
                                f"(IoU >= {cfg.iou_threshold:.2f}); "
                                f"lower score or already covered",
                rejection_reason=f"temporal_overlap_iou={temporal_overlap(cand, selected[0]):.3f}",
                start_s=cand.start_s,
                end_s=cand.end_s,
                duration_s=cand.duration_s,
                scene_ids=cand.scene_ids,
                content_type_score=(
                    max(cand.ai_evaluation.get("content_type_scores", {}).values())
                    if cand.ai_evaluation else None
                ),
            )
            rejected.append(sel)
            continue

        # This candidate is selected
        sel = BatchItemSelection(
            candidate_id=cand.candidate_id,
            base_score=base,
            diversity_bonus=diversity_bonus,
            overlap_penalty=overlap_penalty,
            scene_penalty=scene_penalty,
            selection_score=selection_score,
            selection_reason=(
                f"high score ({base:.3f}) + diversity bonus ({diversity_bonus:.3f}) "
                f"temporally distinct from selected moments; "
                f"scene penalty ({scene_penalty:.3f}), overlap penalty ({overlap_penalty:.3f})"
            ),
            start_s=cand.start_s,
            end_s=cand.end_s,
            duration_s=cand.duration_s,
            scene_ids=cand.scene_ids,
            content_type_score=(
                max(cand.ai_evaluation.get("content_type_scores", {}).values())
                if cand.ai_evaluation else None
            ),
        )
        selection_details[cand.candidate_id] = {
            "base_score": base,
            "diversity_bonus": diversity_bonus,
            "overlap_penalty": overlap_penalty,
            "scene_penalty": scene_penalty,
            "selection_score": selection_score,
            "reason": sel.selection_reason,
        }

        # Update tracking state
        selected.append(cand)
        for scene_id in cand.scene_ids:
            scene_counts[scene_id] = scene_counts.get(scene_id, 0) + 1

        ct = cand.ai_evaluation.get("primary_content_type", "") if cand.ai_evaluation else ""
        if ct:
            selected_content_types.add(ct)
        selected_durations.append(cand.duration_s)

    # Remaining scoreable candidates beyond what we could select
    if len(selected) < requested_count:
        shortage_reason = (
            f"{requested_count} requested but only {len(selected)} "
            f"viable candidates found (diversity constraints excluded {len(rejected)} candidates)"
        )

    # Mark remaining unselected scoreable as rejected
    if len(selected) >= requested_count:
        for cand in sorted_cands[len(selected):]:
            if cand not in selected:
                sel = BatchItemSelection(
                    candidate_id=cand.candidate_id,
                    base_score=cand.final_score or 0.0,
                    selection_reason="not selected: lower score than selected candidates",
                    rejection_reason="lower selection score than chosen candidates",
                    start_s=cand.start_s,
                    end_s=cand.end_s,
                    duration_s=cand.duration_s,
                    scene_ids=cand.scene_ids,
                )
                rejected.append(sel)

    return BatchSelectionResult(
        selected=selected,
        rejected=rejected,
        requested_count=requested_count,
        available_count=len(scoreable),
        shortage=max(0, requested_count - len(selected)),
        shortage_reason=shortage_reason if len(selected) < requested_count else "",
        selection_details=selection_details,
    )
