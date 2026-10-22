"""Intelligent mood-aware background music selector for Shorts generation.

Matches candidate scene mood and creator tone to the best-fitting
royalty-free BGM track.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from .bgm_library import BGMLibrary, BGMMood, BGMTrackInfo

log = logging.getLogger(__name__)


def infer_mood(
    tone: str | None = None,
    candidate_data: dict[str, Any] | None = None,
) -> BGMMood:
    """Infer scene mood from tone string and candidate evaluation signals."""
    tone_lower = (tone or "").lower()

    if any(k in tone_lower for k in ("suspense", "mystery", "cliffhanger", "thriller")):
        return "suspense"
    if any(k in tone_lower for k in ("action", "energetic", "hype", "fight")):
        return "action"
    if any(k in tone_lower for k in ("drama", "downfall", "karma", "tragic", "emotional")):
        return "drama"
    if any(k in tone_lower for k in ("comedy", "humor", "funny", "meme")):
        return "comedy"

    # Check candidate AI evaluation signals if available
    if candidate_data:
        ai_eval = candidate_data.get("ai_evaluation") or {}
        reasoning = (ai_eval.get("editorial_notes") or ai_eval.get("hook_rationale") or "").lower()
        if any(
            k in reasoning
            for k in ("tension", "danger", "secret", "threat", "suspense", "cliffhanger")
        ):
            return "suspense"
        if any(k in reasoning for k in ("punch", "fight", "speed", "action", "chase")):
            return "action"
        if any(k in reasoning for k in ("sad", "betrayal", "shock", "downfall", "loss")):
            return "drama"

    # Default to suspense for viral episodic shorts
    return "suspense"


def resolve_bgm_track(
    bgm_spec: str | None,
    *,
    tone: str | None = None,
    candidate_data: dict[str, Any] | None = None,
    library: BGMLibrary | None = None,
) -> tuple[Path | None, BGMTrackInfo | None]:
    """Resolve BGM track specification into a concrete local audio file path and track info.

    Supports:
    - "none" / "mute" -> None
    - Specific file path -> Path
    - Specific track ID -> resolves and downloads from library
    - "auto" / None -> auto-selects by scene mood
    """
    library = library or BGMLibrary()

    if not bgm_spec or bgm_spec.strip().lower() in ("none", "mute", "off", ""):
        return None, None

    # Explicit direct file path check
    direct_path = Path(bgm_spec)
    if direct_path.is_file():
        return direct_path, None

    # Check if specific track ID requested from catalog
    if bgm_spec != "auto":
        track = library.get_track(bgm_spec)
        if track:
            local_path = library.ensure_track_available(track.id)
            return local_path, track

    # Auto-detection based on scene mood
    mood = infer_mood(tone=tone, candidate_data=candidate_data)
    log.info("Auto-matching BGM track for scene mood %r (tone=%r)", mood, tone)

    # Select the best track for this mood
    candidate_tracks = [t for t in library.list_tracks() if t.get("mood") == mood]
    track_id = candidate_tracks[0]["id"] if candidate_tracks else "suspense_dark_drone"

    track = library.get_track(track_id)
    local_path = library.ensure_track_available(track_id)
    return local_path, track
