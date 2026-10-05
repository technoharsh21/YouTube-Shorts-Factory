"""Deterministic temporal deduplication — IoU + containment. No LLM.

Two candidate strategies share this module:

1. ``suppress_overlapping`` (pre-AI, cost control): before paying for AI
   evaluation, collapse windows whose temporal IoU exceeds the threshold
   and keep ONE representative per cluster chosen by a deterministic
   heuristic (strongest signals first, then earliest start — tie-breaks
   are total, so the choice is reproducible).
2. ``suppress_after_scoring`` (post-score): same math, keeper chosen by
   final_score.

The losing candidates are NOT deleted — they get
``status="duplicate"`` + a machine-readable reason (spec §15).
"""

from __future__ import annotations

from dataclasses import dataclass

from .model import Candidate


def temporal_iou(a: Candidate, b: Candidate) -> float:
    inter = max(0.0, min(a.end_s, b.end_s) - max(a.start_s, b.start_s))
    union = (a.end_s - a.start_s) + (b.end_s - b.start_s) - inter
    return inter / union if union > 0 else 0.0


def containment(a: Candidate, b: Candidate) -> float:
    """Fraction of the SMALLER candidate contained in the other."""
    smaller = min(a.end_s - a.start_s, b.end_s - b.start_s)
    if smaller <= 0:
        return 0.0
    inter = max(0.0, min(a.end_s, b.end_s) - max(a.start_s, b.start_s))
    return inter / smaller


@dataclass(frozen=True)
class DedupConfig:
    iou_threshold: float = 0.6
    containment_threshold: float = 0.85


def _overlaps(a: Candidate, b: Candidate, cfg: DedupConfig) -> bool:
    return (
        temporal_iou(a, b) >= cfg.iou_threshold
        or containment(a, b) >= cfg.containment_threshold
    )


def _deterministic_strength(c: Candidate) -> tuple[float, float, float, float]:
    """Pre-AI keeper heuristic: tuple compared descending; total order."""
    s = c.signals
    if s is None:
        return (0.0, 0.0, 0.0, -c.start_s)
    fit = s.duration_fit if s.duration_fit is not None else 0.0
    dens = s.transcript_density if s.transcript_density is not None else 0.0
    align = s.scene_boundary_alignment if s.scene_boundary_alignment is not None else 0.0
    return (fit, dens, align, -c.start_s)


def suppress_overlapping(
    candidates: list[Candidate],
    cfg: DedupConfig,
    *,
    score_key: str = "deterministic",
) -> int:
    """Cluster overlapping candidates, keep one per cluster, mark rest.

    ``score_key``: "deterministic" (pre-AI heuristic) or "final_score"
    (post-scoring). Mutates candidates in place; returns dup count.
    """
    if score_key == "final_score":
        def key(c: Candidate) -> tuple[float, float]:
            fs = c.final_score if c.final_score is not None else float("-inf")
            return (fs, -c.start_s)
    else:
        def key(c: Candidate) -> tuple[float, float, float, float]:  # type: ignore[misc]
            return _deterministic_strength(c)

    # Union-find style greedy clustering, deterministic order:
    # process candidates strongest-first so the first seen of a cluster
    # is the keeper.
    order = sorted(candidates, key=lambda c: (*key(c), c.candidate_id), reverse=True)
    keepers: list[Candidate] = []
    dup_count = 0
    for c in order:
        conflict = next((k for k in keepers if _overlaps(c, k, cfg)), None)
        if conflict is None:
            keepers.append(c)
        else:
            c.status = "duplicate"
            c.rejection_reason = (
                f"duplicate_of:{conflict.candidate_id} "
                f"iou={temporal_iou(c, conflict):.3f} "
                f"containment={containment(c, conflict):.3f}")
            dup_count += 1
    return dup_count


def compute_overlap_ratios(candidates: list[Candidate]) -> None:
    """Fill signals.overlap_ratio = max IoU against any other live
    candidate. In place; raw evidence for the score breakdown."""
    live = [c for c in candidates if c.signals is not None]
    for c in live:
        assert c.signals is not None
        ratios = [
            temporal_iou(c, other)
            for other in live
            if other.candidate_id != c.candidate_id
            and other.status != "duplicate"
        ]
        c.signals.overlap_ratio = max(ratios) if ratios else 0.0
