"""Semantic diversity integration into Phase 11 batch selection (Phase 12).

Adds VLM semantic evidence as an optional dimension in the batch selection
algorithm. Semantic diversity is only applied when evidence exists — missing
semantic data is NOT treated as a diversity signal.

This is additive to Phase 11's existing temporal/scene/content-type diversity.
SemanticBonusResult carries the semantic contribution without modifying the
existing BatchItemSelection dataclass.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ..candidates.model import Candidate
from .model import SemanticEvidence


@dataclass
class SemanticBonusResult:
    """Semantic diversity contribution for batch selection."""

    bonus: float = 0.0
    reason: str = ""
    candidate_profile: dict[str, Any] | None = None
    semantic_summary: str = ""


# ----------------------------------------------------------------------
# Semantic profile builder
# ----------------------------------------------------------------------


def build_semantic_profile(
    evidence: SemanticEvidence | None,
) -> dict[str, Any] | None:
    """Build a lightweight semantic profile for diversity comparison.

    Only includes high-confidence (>0.7) claims for reliable comparison.
    Returns None if no valid semantic evidence exists.
    """
    if evidence is None or evidence.visual is None:
        return None

    visual = evidence.visual

    # Only use confident claims
    subjects = frozenset(
        s.label for s in visual.subjects if s.confidence >= 0.7
    )
    actions = frozenset(
        a.label for a in visual.actions if a.confidence >= 0.7
    )
    events = frozenset(
        e.label for e in visual.visual_events if e.confidence >= 0.7
    )
    setting = (
        visual.setting.label if (visual.setting and visual.setting.confidence >= 0.7)
        else None
    )
    tone = (
        visual.tone.label if (visual.tone and visual.tone.confidence >= 0.7) else None
    )

    if not (subjects or actions or events):
        return None

    return {
        "subjects": subjects,
        "actions": actions,
        "events": events,
        "setting": setting,
        "tone": tone,
    }


def summarize_semantic(evidence: SemanticEvidence | None) -> str:
    """Build a short human-readable semantic summary."""
    if evidence is None or evidence.visual is None:
        return ""

    visual = evidence.visual
    parts: list[str] = []

    if visual.subjects:
        primary = max(visual.subjects, key=lambda s: s.confidence)
        parts.append(primary.label)

    if visual.visual_events:
        primary_event = max(visual.visual_events, key=lambda e: e.confidence)
        parts.append(primary_event.label)

    if visual.setting:
        parts.append(f"in {visual.setting.label}")

    if visual.tone:
        parts.append(f"({visual.tone.label})")

    return "; ".join(parts)


# ----------------------------------------------------------------------
# Similarity computation
# ----------------------------------------------------------------------


def profile_similarity(a: dict[str, Any], b: dict[str, Any]) -> float:
    """Compute Jaccard-like similarity between two semantic profiles (0..1)."""
    if not a or not b:
        return 0.0

    total_overlap = 0.0
    total_fields = 0.0

    for field_name in ("subjects", "actions", "events"):
        set_a = a.get(field_name, frozenset())
        set_b = b.get(field_name, frozenset())
        if not set_a or not set_b:
            continue
        intersection = len(set_a & set_b)
        union = len(set_a | set_b)
        if union > 0:
            total_overlap += intersection / union
            total_fields += 1

    # Binary fields
    for field_name in ("setting", "tone"):
        val_a = a.get(field_name)
        val_b = b.get(field_name)
        if val_a and val_b:
            total_overlap += 1.0 if val_a == val_b else 0.0
            total_fields += 1

    return total_overlap / total_fields if total_fields > 0 else 0.0


# ----------------------------------------------------------------------
# Diversity bonus computation
# ----------------------------------------------------------------------


def compute_semantic_diversity_bonus(
    candidate: Candidate,
    selected_profiles: list[dict[str, Any]],
) -> SemanticBonusResult:
    """Compute semantic diversity bonus for a candidate.

    Returns a SemanticBonusResult. The bonus is:
    - +0.05 for novel semantic content (similarity < 0.3 with all selected)
    - -0.05..0 for redundancy (similarity > 0.7 with selected)
    - 0.0 when no semantic data or semantic diversity disabled
    """
    # Get candidate's semantic profile
    evidence: SemanticEvidence | None = getattr(candidate, "visual_semantics", None)
    profile = build_semantic_profile(evidence)

    if profile is None:
        return SemanticBonusResult()  # No semantic data = no contribution

    if not selected_profiles:
        # First selected candidate with semantic data gets a small bonus
        return SemanticBonusResult(
            bonus=0.05,
            reason="first candidate with semantic evidence",
            candidate_profile=profile,
            semantic_summary=summarize_semantic(evidence),
        )

    # Check max similarity with already-selected profiles
    max_sim = max(profile_similarity(profile, p) for p in selected_profiles)

    if max_sim > 0.7:
        # Redundant: small penalty
        penalty = (max_sim - 0.7) * 0.15
        return SemanticBonusResult(
            bonus=-penalty,
            reason=f"semantic redundancy vs selected (similarity={max_sim:.2f})",
            candidate_profile=profile,
            semantic_summary=summarize_semantic(evidence),
        )
    elif max_sim < 0.3:
        # Novel: small bonus
        return SemanticBonusResult(
            bonus=0.05,
            reason=f"novel semantic content (similarity={max_sim:.2f} vs selected)",
            candidate_profile=profile,
            semantic_summary=summarize_semantic(evidence),
        )

    return SemanticBonusResult(
        bonus=0.0,
        reason=f"moderate semantic overlap (similarity={max_sim:.2f})",
        candidate_profile=profile,
        semantic_summary=summarize_semantic(evidence),
    )


# ----------------------------------------------------------------------
# Selection context
# ----------------------------------------------------------------------


@dataclass
class SemanticSelectionContext:
    """Tracks semantic state during batch selection iterations."""

    selected_profiles: list[dict[str, Any]] = field(default_factory=list)

    def record(self, profile: dict[str, Any] | None) -> None:
        """Record a selected candidate's semantic profile."""
        if profile is not None:
            self.selected_profiles.append(profile)

    def compute_bonus(
        self,
        candidate: Candidate,
    ) -> SemanticBonusResult:
        """Compute the semantic diversity bonus for a candidate."""
        return compute_semantic_diversity_bonus(candidate, self.selected_profiles)
