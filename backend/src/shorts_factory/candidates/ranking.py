"""Ranking: order scored candidates, keep losers inspectable (spec §16).

Ordering is deterministic and TOTAL: (final_score desc, start_s asc,
candidate_id asc) — no float tie can reorder between runs. Losers are not
deleted: everything stays persisted, only the top ``count`` get
``status="selected"``. If fewer usable candidates exist than requested,
callers report the shortage explicitly (never pad the list).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from .model import Candidate


@dataclass
class RankingResult:
    ranked: list[Candidate] = field(default_factory=list)
    selected_ids: list[str] = field(default_factory=list)
    requested_count: int = 0
    available_count: int = 0
    shortage: int = 0
    #: True when we could not fill the request — surface to the user.
    reported_shortage: bool = False
    details: dict[str, Any] = field(default_factory=dict)


def rank_candidates(
    candidates: list[Candidate],
    requested_count: int,
    moment_types: Sequence[str] | None = None,
) -> RankingResult:
    """Assign ranks 1..N over scoreable candidates; select top-N.

    Candidates without a final_score (e.g. all AI evaluations failed) are
    left unranked and stay inspectable — they are not silently ranked
    last, they are explicitly not ranked.
    """
    scoreable = [
        c for c in candidates
        if c.final_score is not None and c.status != "duplicate"
    ]
    unranked = [
        c for c in candidates
        if c.final_score is None and c.status != "duplicate"
    ]
    def matches(c: Candidate) -> bool:
        evaluation = c.ai_evaluation or {}
        evidence = evaluation.get("type_evidence") or {}
        scores = evaluation.get("content_type_scores") or {}
        return any(
            isinstance(evidence.get(kind), str) and bool(evidence[kind].strip())
            and isinstance(scores.get(kind), (int, float)) and scores[kind] >= 0.7
            for kind in moment_types or []
        )

    ordered = sorted(
        scoreable,
        key=lambda c: (not matches(c), -c.final_score, c.start_s, c.candidate_id),  # type: ignore[operator]
    )
    for pos, c in enumerate(ordered, start=1):
        c.rank = pos
        c.status = "ranked"

    selected = ordered[:requested_count]
    for c in selected:
        c.status = "selected"

    result = RankingResult(
        ranked=ordered,
        selected_ids=[c.candidate_id for c in selected],
        requested_count=requested_count,
        available_count=len(ordered),
    )
    if len(ordered) < requested_count:
        result.shortage = requested_count - len(ordered)
        result.reported_shortage = True
    result.details = {
        "unranked_no_evaluation": [c.candidate_id for c in unranked],
        "tie_break_rule": "selected type match, final_score desc, start_s asc, candidate_id asc",
    }
    return result
