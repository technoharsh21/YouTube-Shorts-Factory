"""Deterministic final scoring — per docs/QUALITY_MODEL.md.

``final_score = weighted_mean(available quality signals) − duplicate_penalty``

Separation is deliberate (spec §14):
- AI confidence stays inside ``ai_evaluation`` (never folded in here),
- deterministic signals stay in ``signals``,
- this module only *combines* them; every component is recorded in
  ``score_breakdown``.

Unavailable signals are NOT fabricated: their weight is dropped and the
remaining weights are renormalised, and the breakdown lists exactly which
signals were missing. Weights are configurable and fingerprinted.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field, model_validator

from ..media.hashing import stable_fingerprint
from .model import Candidate

#: The seven signals that combine into the base score (duplicate_penalty
#: is applied separately and is not a base-score signal).
SIGNAL_WEIGHT_FIELDS: tuple[str, ...] = (
    "hook_strength", "visual_interest", "audio_clarity",
    "context_completeness", "novelty", "narration_fit", "duration_fit",
)


class ScoringWeights(BaseModel):
    #: Weights apply to signals on a 0..1 scale. Values are relative; they
    #: do not need to sum to 1 (renormalised over available signals).
    hook_strength: float = Field(default=0.25, ge=0, le=10)
    visual_interest: float = Field(default=0.10, ge=0, le=10)
    audio_clarity: float = Field(default=0.10, ge=0, le=10)
    context_completeness: float = Field(default=0.15, ge=0, le=10)
    novelty: float = Field(default=0.10, ge=0, le=10)
    narration_fit: float = Field(default=0.05, ge=0, le=10)
    duration_fit: float = Field(default=0.25, ge=0, le=10)
    duplicate_penalty: float = Field(default=0.20, ge=0, le=1)

    @model_validator(mode="after")
    def _at_least_one_signal(self) -> ScoringWeights:
        """All-zero signal weights would make every base score 0 — never a
        meaningful ranking, so reject it instead of silently producing one."""
        if all(getattr(self, name) == 0
               for name in SIGNAL_WEIGHT_FIELDS):
            raise ValueError(
                "at least one signal weight must be > 0 "
                "(all-zero weights would rank nothing)")
        return self

    def config_fingerprint(self) -> str:
        return stable_fingerprint(self.model_dump())


def _signal_values(candidate: Candidate) -> dict[str, float | None]:
    """Gather each quality signal value from its proper home.

    AI-produced values come from the *validated* evaluation dict; raw None
    means unavailable (never 0).
    """
    ai = candidate.ai_evaluation or {}
    sig = candidate.signals

    def ai_val(name: str) -> float | None:
        v = ai.get(name)
        return float(v) if isinstance(v, (int, float)) else None

    audio_clarity: float | None
    if candidate.generation_method == "visual_window" or sig is None or sig.audio_available is None:
        audio_clarity = None
    else:
        # Deterministic proxy: audio extracted + speech actually present.
        audio_clarity = 1.0 if (sig.audio_available and (sig.word_count or 0) > 0) else 0.0

    # Phase 5: deterministic detector evidence takes precedence over any
    # legacy AI-assigned value; vision off → both None → still "missing".
    det_vis = sig.visual_interest if sig else None
    ai_vis = ai_val("visual_interest")
    visual_interest = det_vis if det_vis is not None else ai_vis

    return {
        "hook_strength": ai_val("hook_strength"),
        "visual_interest": visual_interest,
        "audio_clarity": audio_clarity,
        "context_completeness": ai_val("context_completeness"),
        "novelty": ai_val("novelty"),
        "narration_fit": ai_val("narration_fit"),
        "duration_fit": sig.duration_fit if sig else None,
    }


def score_candidate(
    candidate: Candidate,
    weights: ScoringWeights,
) -> None:
    """Compute final_score + breakdown in place. Deterministic."""
    values = _signal_values(candidate)
    total_weight = 0.0
    weighted_sum = 0.0
    available: dict[str, float] = {}
    missing: list[str] = []
    for name, value in values.items():
        w = getattr(weights, name)
        if value is None or w == 0:
            if value is None:
                missing.append(name)
            continue
        total_weight += w
        weighted_sum += w * value
        available[name] = value

    base = (weighted_sum / total_weight) if total_weight > 0 else 0.0

    overlap = candidate.signals.overlap_ratio if candidate.signals else None
    penalty = (weights.duplicate_penalty * (overlap or 0.0))

    candidate.final_score = round(max(0.0, min(1.0, base - penalty)), 6)
    det_vis = (
        candidate.signals.visual_interest
        if candidate.signals is not None else None)
    ai_vis_raw = (candidate.ai_evaluation or {}).get("visual_interest")
    ai_vis = float(ai_vis_raw) if isinstance(
        ai_vis_raw, (int, float)) else None
    vis_source = (
        "frame_difference" if det_vis is not None and candidate.generation_method == "visual_window"
        else "detector" if det_vis is not None
        else ("ai" if ai_vis is not None else None))
    breakdown: dict[str, Any] = {
        "weights": weights.model_dump(),
        "available_signals": available,
        "missing_signals": missing,
        "visual_interest_source": vis_source,
        "weight_total_used": round(total_weight, 6),
        "base_score": round(base, 6),
        "duplicate_penalty": round(penalty, 6),
        "final_score": candidate.final_score,
    }
    candidate.score_breakdown = breakdown
