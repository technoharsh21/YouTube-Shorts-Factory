"""Evidence-backed transition assignment for multi-shot Shorts.

AI/VLM evidence is numeric input only. The planner emits a fixed allowlist of
application-owned FFmpeg transition names and never accepts filter expressions.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Any, Literal

from ..render.vertical import ShotRenderSpec

BUILTIN_TRANSITIONS: dict[str, str] = {
    "fade": "Gentle fade",
    "dissolve": "Soft dissolve",
    "smoothleft": "Motion slide",
    "circleopen": "Reveal",
    "smoothright": "Motion slide right",
    "wipeup": "Upward wipe",
    "fadeblack": "Cinematic fade to black",
    "zoomin": "Quick zoom",
    "radial": "Radial spin",
}

TransitionCategory = Literal["action", "soft", "neutral"]


@dataclass(frozen=True)
class TransitionDecision:
    boundary_index: int
    transition: str
    category: TransitionCategory
    score: float
    reason: str
    evidence_source: str
    asset_id: str | None = None


def choose_transition_styles(
    decisions: Sequence[TransitionDecision], allowed: Sequence[str], provider: Any,
    saved: Any = None,
) -> tuple[list[TransitionDecision], str]:
    """Choose only allowlisted user-selected styles, or retain deterministic choices."""
    choices = [value for value in allowed if value in BUILTIN_TRANSITIONS]
    if (provider is None and saved is None) or not decisions or not choices:
        return list(decisions), "fallback"
    try:
        if saved is None:
            assert provider is not None
            raw = provider.complete(
                "Select tasteful transitions for these boundaries. Return JSON only. "
                "Use only the supplied boundary indices and allowed transition IDs.",
                json.dumps({"allowed": choices, "boundaries": [
                    {"boundary_index": item.boundary_index, "category": item.category,
                     "score": item.score, "reason": item.reason} for item in decisions
                ], "format": {"choices": [{"boundary_index": 0, "transition": "fade"}]}}),
            )
            proposed = json.loads(raw)["choices"]
        else:
            proposed = saved
        if not isinstance(proposed, list) or len(proposed) != len(decisions):
            raise ValueError("invalid transition choices")
        by_index = {}
        for item in proposed:
            index, style = item["boundary_index"], item["transition"]
            if type(index) is not int or index in by_index or style not in choices:
                raise ValueError("invalid transition choice")
            by_index[index] = style
        if set(by_index) != {item.boundary_index for item in decisions}:
            raise ValueError("invalid transition boundaries")
        return [replace(item, transition=by_index[item.boundary_index]) for item in decisions], (
            "ai" if saved is None else "cached"
        )
    except Exception:  # noqa: BLE001 — invalid or unavailable AI uses bounded fallback
        return list(decisions), "fallback"


def _category(shot: ShotRenderSpec, next_shot: ShotRenderSpec, score: float) -> TransitionCategory:
    if next_shot.purpose in {"ending", "context"} or shot.purpose == "payoff":
        return "soft"
    if score >= 6.5 or next_shot.purpose in {"hook", "action", "escalation"}:
        return "action"
    return "neutral"


def _builtin(category: TransitionCategory, source_gap_s: float) -> str:
    if category == "soft":
        return "dissolve"
    if category == "action":
        return "smoothleft"
    return "circleopen" if source_gap_s >= 1.0 else "fade"


def assign_transitions(
    shots: Sequence[ShotRenderSpec],
    *,
    intensity: Literal["minimal", "balanced", "high"] = "balanced",
    motion_score: float | None = None,
    boundary_action_scores: Sequence[float | None] = (),
    assets: Sequence[Any] = (),
    selected: Sequence[str] | None = None,
) -> tuple[list[ShotRenderSpec], list[TransitionDecision]]:
    """Assign bounded transitions, preferring VLM evidence when available."""
    planned = list(shots)
    if selected is not None:
        planned = [replace(shot, transition="", transition_asset_id=None,
                           transition_asset_path=None) for shot in planned]
    boundaries = max(0, len(planned) - 1)
    if boundaries == 0:
        return planned, []
    if intensity == "minimal":
        limit = 1
    elif intensity == "high":
        limit = boundaries
    else:
        limit = max(1, boundaries // 2)

    ranked: list[tuple[float, int, float, str]] = []
    for index in range(boundaries):
        current, nxt = planned[index], planned[index + 1]
        source_gap = abs(nxt.start_s - current.end_s)
        vlm_score = boundary_action_scores[index] if index < len(boundary_action_scores) else None
        base = float(vlm_score) if vlm_score is not None else float(motion_score or 0.0) * 10.0
        purpose_bonus = 2.0 if nxt.purpose in {"hook", "payoff", "action"} else 0.0
        discontinuity_bonus = min(2.0, source_gap)
        score = round(min(10.0, base + purpose_bonus + discontinuity_bonus), 3)
        source = "vlm-action" if vlm_score is not None else "local-motion-purpose"
        ranked.append((score, index, source_gap, source))

    selected_boundaries: list[tuple[float, int, float, str]] = []
    for item in sorted(ranked, key=lambda value: (-value[0], value[1])):
        if intensity != "high" and any(
            abs(item[1] - chosen[1]) <= 1 for chosen in selected_boundaries
        ):
            continue
        selected_boundaries.append(item)
        if len(selected_boundaries) >= limit:
            break

    decisions: list[TransitionDecision] = []
    allowed = [name for name in selected or () if name in BUILTIN_TRANSITIONS]
    for score, index, source_gap, source in sorted(selected_boundaries, key=lambda value: value[1]):
        category = _category(planned[index], planned[index + 1], score)
        transition = _builtin(category, source_gap)
        if selected is not None and allowed and transition not in allowed:
            transition = allowed[index % len(allowed)]
        matching = sorted(
            (asset for asset in assets if getattr(asset, "category", None) == category
             and (str(asset.id) in selected if selected is not None
                  else not str(asset.id).startswith("starter_"))),
            key=lambda asset: str(getattr(asset, "id", "")),
        )
        asset = matching[index % len(matching)] if matching else None
        if selected is not None and not allowed and asset is None:
            continue
        planned[index] = replace(
            planned[index],
            transition=transition,
            transition_asset_id=str(asset.id) if asset else None,
            transition_asset_path=str(asset.storage_path) if asset else None,
        )
        decisions.append(TransitionDecision(
            boundary_index=index,
            transition=transition,
            category=category,
            score=score,
            reason=f"{category} boundary; source gap {source_gap:.3f}s",
            evidence_source=source,
            asset_id=str(asset.id) if asset else None,
        ))
    return planned, decisions
