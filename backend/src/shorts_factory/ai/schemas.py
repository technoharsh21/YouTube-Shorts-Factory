"""Typed AI evaluation schemas.

The model must return JSON matching :class:`AIEvaluationBatch`. Scores are
0..1. Any signal the model cannot ground (notably ``visual_interest`` —
we have no visual AI in Phase 3) must be ``null``, never guessed; the
scoring layer renormalises around missing values instead of trusting
fabricated ones.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

Recommendation = Literal["strong", "worth_test", "weak", "reject"]

_VALID_RECOMMENDATIONS: frozenset[str] = frozenset({
    "strong", "worth_test", "weak", "reject",
})


def _score(value: float | None) -> float | None:
    if value is None:
        return None
    v = float(value)
    if not 0.0 <= v <= 1.0:
        raise ValueError(f"score {v} outside 0..1")
    return v


class AIEvaluation(BaseModel):
    """One model judgement about ONE pre-existing candidate.

    Note there is deliberately no timestamp field anywhere: the model can
    only speak about candidate_ids we gave it.
    """

    candidate_id: str = Field(min_length=1)
    relevance_score: float | None = None
    #: Content-type slugs → score. Keys outside the requested set are kept
    #: (extensibility) but validated as 0..1.
    content_type_scores: dict[str, float] = Field(default_factory=dict)
    type_evidence: dict[str, str] = Field(default_factory=dict)
    hook_strength: float | None = None
    #: ALWAYS null in Phase 3 unless a visual model is configured —
    #: recorded as a limitation, never invented (spec §12).
    visual_interest: float | None = None
    context_completeness: float | None = None
    novelty: float | None = None
    narration_fit: float | None = None
    reasoning: str = Field(min_length=1)
    #: Evidence vs inference marker (spec §12): what in the transcript the
    #: judgement is based on. Free text, shown to humans.
    evidence_notes: str = ""
    recommendation: Recommendation
    confidence: float | None = None

    @field_validator("relevance_score", "hook_strength", "visual_interest",
                     "context_completeness", "novelty", "narration_fit",
                     "confidence")
    @classmethod
    def _bounded(cls, v: float | None) -> float | None:
        return _score(v)

    @field_validator("content_type_scores")
    @classmethod
    def _bounded_map(cls, v: dict[str, float]) -> dict[str, float]:
        for key, value in v.items():
            if not 0.0 <= float(value) <= 1.0:
                raise ValueError(
                    f"content_type_scores[{key!r}]={value} outside 0..1")
        return {k: float(val) for k, val in v.items()}

    @field_validator("recommendation")
    @classmethod
    def _rec(cls, v: str) -> str:
        if v not in _VALID_RECOMMENDATIONS:
            raise ValueError(f"unknown recommendation {v!r}")
        return v


class AIEvaluationBatch(BaseModel):
    """Full validated model output for one evaluation call."""

    evaluations: list[AIEvaluation] = Field(min_length=1)
    #: Optional model commentary; never used for decisions.
    notes: str = ""

    def by_candidate(self) -> dict[str, AIEvaluation]:
        out: dict[str, AIEvaluation] = {}
        for ev in self.evaluations:
            if ev.candidate_id in out:
                raise ValueError(
                    f"duplicate evaluation for {ev.candidate_id}")
            out[ev.candidate_id] = ev
        return out


def extract_json_object(raw: str) -> dict[str, Any]:
    """Pull the first JSON object out of a model response.

    Handles code fences and leading prose. Raises ValueError if none found
    — the caller turns that into a bounded retry with the error echoed
    back to the model (spec §13).
    """
    text = raw.strip()
    if text.startswith("```"):
        # strip ```json ... ``` fences
        first_nl = text.find("\n")
        if first_nl != -1:
            text = text[first_nl + 1:]
        fence = text.rfind("```")
        if fence != -1:
            text = text[:fence]
        text = text.strip()
    import json

    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
        raise ValueError("top-level JSON is not an object")
    except json.JSONDecodeError:
        pass
    start = text.find("{")
    if start == -1:
        raise ValueError("no JSON object found in model response")
    depth = 0
    for i in range(start, len(text)):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                parsed = json.loads(text[start:i + 1])
                if not isinstance(parsed, dict):
                    raise ValueError("extracted JSON is not an object")
                return parsed
    raise ValueError("unbalanced JSON object in model response")


_ROLE_ALIASES: dict[str, str] = {
    "escalation": "escalation",
    "body": "commentary",
    "clues": "escalation",
    "setup": "context",
    "twist": "payoff",
    "climax": "payoff",
    "revelation": "payoff",
    "loop": "ending",
    "bridge": "ending",
    "intro": "hook",
    "outro": "ending",
    "conclusion": "ending",
}


class NarrationResponseSegment(BaseModel):
    """Raw model-shaped narration segment (Phase 4). No timing allowed."""

    model_config = ConfigDict(extra="forbid")

    segment_id: str = Field(min_length=1, max_length=64)
    role: Literal["hook", "context", "commentary", "escalation", "payoff", "ending"]
    text: str = Field(min_length=1, max_length=2000)

    @field_validator("role", mode="before")
    @classmethod
    def _normalize_role(cls, v: Any) -> Any:
        if isinstance(v, str):
            norm = v.strip().lower()
            return _ROLE_ALIASES.get(norm, norm)
        return v



class NarrationResponse(BaseModel):
    """Raw model-shaped narration response (Phase 4).

    Deliberately has no timestamp fields: the schema itself rejects any
    attempt by the model to control timing.
    """

    model_config = ConfigDict(extra="forbid")

    candidate_id: str = Field(min_length=1, max_length=64)
    segments: list[NarrationResponseSegment] = Field(min_length=1, max_length=8)
    notes: str = Field(default="", max_length=2000)
