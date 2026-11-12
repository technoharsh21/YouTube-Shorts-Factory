"""Bounded editorial overlay placement; model output is always untrusted."""

from __future__ import annotations

import json
import math
from typing import Any


def validate_placements(
    result: Any, asset_ids: list[str], duration_s: float,
) -> list[dict[str, Any]]:
    if not isinstance(result, list) or not result or len(result) > len(asset_ids):
        raise ValueError("invalid placement count")
    used: set[str] = set()
    validated = []
    for item in result:
        asset_id = item["asset_id"]
        start = float(item["start_s"])
        if (asset_id not in asset_ids or asset_id in used or not math.isfinite(start)
                or not 0 <= start < duration_s):
            raise ValueError("invalid placement")
        used.add(asset_id)
        validated.append({"asset_id": asset_id, "start_s": round(start, 3)})
    return validated


def place_effects(
    asset_ids: list[str], duration_s: float, provider: Any = None,
    context: dict[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], str]:
    """Place selected overlays using the configured provider or a stable fallback."""
    if not asset_ids or duration_s <= 0:
        return [], "fallback"
    fallback = [
        {"asset_id": asset_id, "start_s": round(duration_s * (i + 1) / (len(asset_ids) + 1), 3)}
        for i, asset_id in enumerate(asset_ids)
    ]
    if provider is None:
        return fallback, "fallback"
    try:
        raw = provider.complete(
            "Choose tasteful video overlay placements. Return JSON only, no markdown. "
            "Use only the supplied asset IDs and timestamps within the duration.",
            json.dumps({"asset_ids": asset_ids, "duration_s": duration_s,
                        "context": context or {},
                        "format": {"placements": [{"asset_id": "id", "start_s": 0.0}]}}),
        )
        return validate_placements(json.loads(raw)["placements"], asset_ids, duration_s), "ai"
    except Exception:  # noqa: BLE001 — invalid/unavailable AI uses deterministic fallback
        return fallback, "fallback"
