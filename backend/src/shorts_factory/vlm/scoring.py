"""Semantic signal injection into candidate scoring (Phase 12).

Adds optional VLM-derived signals to the scoring pipeline WITHOUT replacing
the existing deterministic scoring. Every semantic signal is:
- Only applied when reliable VLM evidence exists
- Accompanied by source="vlm", confidence, and evidence references
- Missing when VLM is disabled or analysis unavailable

The existing scoring system handles missing signals (renormalizing weights).
"""

from __future__ import annotations

from typing import Any

from ..candidates.model import Candidate
from .model import SemanticEvidence

# ----------------------------------------------------------------------
# Semantic signal names
# ----------------------------------------------------------------------


class SemanticSignalName:
    ACTION_RICHNESS = "vlm_action_richness"
    SUBJECT_CLARITY = "vlm_subject_clarity"
    VISUAL_NOVELTY = "vlm_visual_novelty"
    VISUAL_EVENT_SCORE = "vlm_visual_event_score"
    REQUIREMENT_MATCH = "vlm_requirement_match"


# ----------------------------------------------------------------------
# Signal extraction
# ----------------------------------------------------------------------


def compute_semantic_signals(
    evidence: SemanticEvidence | None,
) -> dict[str, dict[str, Any]]:
    """Extract semantic signals from VLM evidence.

    Returns a dict of signal_name -> signal_value_with_metadata.
    Each signal includes source, confidence, and value.
    Returns empty dict when evidence is None.
    """
    if evidence is None:
        return {}

    signals: dict[str, dict[str, Any]] = {}

    if evidence.visual is not None:
        visual = evidence.visual

        # Action richness: number of distinct high-confidence actions
        strong_actions = [a for a in visual.actions if a.confidence >= 0.7]
        if strong_actions:
            action_score = min(1.0, len(strong_actions) / 5.0)
            signals[SemanticSignalName.ACTION_RICHNESS] = {
                "value": round(action_score, 3),
                "source": "vlm",
                "confidence": round(
                    sum(a.confidence for a in strong_actions) / len(strong_actions), 3
                ),
                "evidence_frame_ids": _unique_evidence_frames(visual.actions),
                "count": len(strong_actions),
            }

        # Subject clarity: average confidence of primary subjects
        if visual.subjects:
            primary_confidences = [s.confidence for s in visual.subjects[:3]]
            avg_conf = sum(primary_confidences) / len(primary_confidences)
            signals[SemanticSignalName.SUBJECT_CLARITY] = {
                "value": round(avg_conf, 3),
                "source": "vlm",
                "confidence": round(avg_conf, 3),
                "evidence_frame_ids": _unique_evidence_frames(visual.subjects[:3]),
            }

        # Visual novelty: diversity of detected content types
        content_types = (
            len(visual.subjects)
            + len(visual.actions)
            + len(visual.objects)
            + len(visual.visual_events)
        )
        if content_types > 0:
            novelty = min(1.0, content_types / 10.0)
            signals[SemanticSignalName.VISUAL_NOVELTY] = {
                "value": round(novelty, 3),
                "source": "vlm",
                "confidence": 0.8,
                "evidence_frame_ids": _unique_evidence_frames(
                    visual.subjects + visual.actions + visual.objects + visual.visual_events
                )[:5],
                "content_count": content_types,
            }

        # Visual event presence: average confidence of detected events
        if visual.visual_events:
            avg_event_conf = sum(e.confidence for e in visual.visual_events) / len(
                visual.visual_events
            )
            signals[SemanticSignalName.VISUAL_EVENT_SCORE] = {
                "value": round(avg_event_conf, 3),
                "source": "vlm",
                "confidence": round(avg_event_conf, 3),
                "evidence_frame_ids": _unique_evidence_frames(visual.visual_events),
                "event_count": len(visual.visual_events),
            }

    # Requirement match (if available)
    if evidence.requirement_match_score is not None:
        signals[SemanticSignalName.REQUIREMENT_MATCH] = {
            "value": evidence.requirement_match_score,
            "source": "vlm",
            "confidence": (
                evidence.requirement_match_confidence
                if evidence.requirement_match_confidence is not None
                else 0.7
            ),
            "evidence_frame_ids": [],
            "reason": evidence.requirement_match_reason,
        }

    return signals


def _unique_evidence_frames(
    claims: list[Any],
) -> list[str]:
    """Collect unique frame IDs from a list of claim objects."""
    seen: set[str] = set()
    result: list[str] = []
    for claim in claims:
        for fid in getattr(claim, "evidence_frame_ids", []):
            if fid not in seen:
                seen.add(fid)
                result.append(fid)
    return result


# ----------------------------------------------------------------------
# Score integration
# ----------------------------------------------------------------------


def inject_semantic_signals(
    candidate: Candidate,
    semantic_evidence: SemanticEvidence | None,
) -> Candidate:
    """Add VLM-derived signals to a candidate's score_breakdown.

    Modifies the candidate in-place. Does NOT compute final_score — callers
    should call the existing scoring.score_candidate() after injection.
    """
    if semantic_evidence is None:
        return candidate

    signals = compute_semantic_signals(semantic_evidence)
    if not signals:
        return candidate

    # Inject into score_breakdown under "semantic_signals"
    if candidate.score_breakdown is None:
        candidate.score_breakdown = {}

    semantic_breakdown = candidate.score_breakdown.get("semantic_signals", {})
    for name, signal_data in signals.items():
        semantic_breakdown[name] = signal_data

    candidate.score_breakdown["semantic_signals"] = semantic_breakdown
    return candidate


def get_semantic_score(
    score_breakdown: dict[str, Any] | None,
    signal_name: str,
) -> tuple[float | None, float | None, str | None]:
    """Extract (value, confidence, source) for a semantic signal from breakdown.

    Returns (value, confidence, source) or (None, None, None) if not present.
    """
    if score_breakdown is None:
        return None, None, None

    semantic = score_breakdown.get("semantic_signals", {})
    signal = semantic.get(signal_name)
    if signal is None:
        return None, None, None

    return (
        signal.get("value"),
        signal.get("confidence"),
        signal.get("source"),
    )
