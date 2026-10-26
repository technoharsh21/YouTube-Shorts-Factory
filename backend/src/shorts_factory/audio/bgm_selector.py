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

    if any(k in tone_lower for k in ("phonk", "drift", "sigma", "cold", "villain")):
        return "phonk"
    if any(k in tone_lower for k in ("epic", "heroic", "triumph", "climax", "victory")):
        return "epic"
    if any(k in tone_lower for k in ("chill", "lofi", "relax", "cozy", "explain", "study")):
        return "chill"
    if any(k in tone_lower for k in ("comedy", "humor", "funny", "meme", "quirky")):
        return "comedy"
    if any(k in tone_lower for k in ("action", "energetic", "hype", "fight", "combat", "battle")):
        return "action"
    if any(k in tone_lower for k in ("drama", "downfall", "karma", "tragic", "emotional", "sad")):
        return "drama"
    if any(k in tone_lower for k in ("suspense", "cliffhanger", "thriller", "tension")):
        return "suspense"
    if any(k in tone_lower for k in ("mystery", "detective", "investigation", "clue", "secret")):
        return "mystery"

    # Check candidate AI evaluation signals and spoken dialogue if available
    if candidate_data:
        ai_eval = candidate_data.get("ai_evaluation") or {}
        reasoning = " ".join([
            str(ai_eval.get("editorial_notes") or ""),
            str(ai_eval.get("hook_rationale") or ""),
            str(ai_eval.get("hook_headline") or ""),
            str(candidate_data.get("text") or "")[:400],
        ]).lower()

        if any(k in reasoning for k in ("laugh", "joke", "funny", "hilarious", "ridiculous", "meme", "prank", "awkward")):
            return "comedy"
        if any(k in reasoning for k in ("punch", "fight", "speed", "action", "chase", "combat", "battle", "attack")):
            return "action"
        if any(k in reasoning for k in ("sad", "betrayal", "shock", "downfall", "loss", "grief", "crying", "tears", "goodbye")):
            return "drama"
        if any(k in reasoning for k in ("secret", "clue", "hidden", "investigate", "mystery", "truth")):
            return "mystery"
        if any(k in reasoning for k in ("triumph", "hero", "victory", "legendary", "unstoppable", "epic")):
            return "epic"
        if any(k in reasoning for k in ("drift", "sigma", "ruthless", "badass")):
            return "phonk"
        if any(k in reasoning for k in ("calm", "relax", "peaceful", "explain", "history", "lore")):
            return "chill"
        if any(k in reasoning for k in ("tension", "danger", "threat", "suspense", "cliffhanger", "trap", "countdown")):
            return "suspense"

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

    # Select the best track for this mood with nuance
    candidate_tracks = [t for t in library.list_tracks() if t.get("mood") == mood]
    track_id = candidate_tracks[0]["id"] if candidate_tracks else "suspense_dark_drone"

    if len(candidate_tracks) > 1 and candidate_data:
        text_content = str(candidate_data.get("text") or "").lower()
        if mood == "suspense" and any(w in text_content for w in ("hurry", "time", "clock", "second", "run", "fast")):
            track_id = "suspense_ticking_pulse"
        elif mood == "action" and any(w in text_content for w in ("robot", "cyber", "power", "system", "blast")):
            track_id = "action_cyber_momentum"
        elif mood == "drama" and any(w in text_content for w in ("alone", "sorry", "forgive", "goodbye", "rest")):
            track_id = "drama_somber_piano"
        elif mood == "comedy" and any(w in text_content for w in ("wait", "what", "really", "bro")):
            track_id = "comedy_snappy_bass"

    track = library.get_track(track_id)
    local_path = library.ensure_track_available(track_id)
    return local_path, track
