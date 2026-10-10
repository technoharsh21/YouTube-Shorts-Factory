"""Episode story recap candidate generator.

Synthesizes the full episode transcript and scene boundaries into a single
macro-candidate suitable for 60-120s full-story Short generation.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from ..media.scenes import ScenesDocument
from ..media.transcript import TranscriptDocument
from .model import Candidate, CandidateSignals


def generate_episode_recap_candidate(
    *,
    transcript: TranscriptDocument,
    scenes: ScenesDocument | None = None,
    source_id: str,
    project_id: str,
    source_sha256: str,
    target_duration_s: float = 75.0,
    intro_skip_s: float = 0.0,
    outro_skip_s: float = 0.0,
    run_id: str | None = None,
) -> Candidate:
    """Generate a single episode-recap candidate spanning the source.

    Supports optional intro and outro trimming to exclude theme songs and credits.
    """
    if not transcript.segments:
        raise ValueError("transcript has no segments")

    total_source_duration = (
        transcript.source_duration_s
        or (transcript.segments[-1].end if transcript.segments else target_duration_s)
    )

    # Calculate effective story sampling window
    eff_start_s = max(0.0, min(float(intro_skip_s), total_source_duration - 10.0))
    eff_end_s = max(
        eff_start_s + 10.0, min(total_source_duration, total_source_duration - float(outro_skip_s))
    )

    # Filter transcript segments and scenes strictly overlapping [eff_start_s, eff_end_s]
    filtered_segments = [
        s for s in transcript.segments
        if (s.end > eff_start_s and s.start < eff_end_s)
    ]
    if not filtered_segments:
        filtered_segments = transcript.segments

    seg_ids = [s.id for s in filtered_segments]
    scene_ids = (
        [sc.id for sc in scenes.scenes if (sc.end > eff_start_s and sc.start < eff_end_s)]
        if scenes
        else []
    )

    # Target duration bounded by the available story window (default 75.0s, clamped to window_len)
    window_len = max(0.1, eff_end_s - eff_start_s)
    duration_s = min(float(target_duration_s), window_len)
    duration_s = min(180.0, max(min(5.0, window_len), duration_s))

    # Chronological excerpt summarizing speech throughout the trimmed story window
    full_text = " ".join(s.text for s in filtered_segments)

    return Candidate(
        candidate_id=f"recap_{uuid.uuid4().hex[:8]}",
        run_id=run_id or f"run_{uuid.uuid4().hex[:8]}",
        project_id=project_id,
        source_id=source_id,
        source_sha256=source_sha256,
        start_s=round(eff_start_s, 3),
        end_s=round(eff_end_s, 3),
        duration_s=round(duration_s, 3),
        transcript_segment_ids=seg_ids,
        scene_ids=scene_ids,
        text=full_text,
        generation_method="episode_recap",
        generation_config={
            "mode": "episode_recap",
            "target_duration_s": duration_s,
            "intro_skip_s": round(eff_start_s, 3),
            "outro_skip_s": round(total_source_duration - eff_end_s, 3),
            "total_source_duration_s": total_source_duration,
            "segment_count": len(seg_ids),
            "scene_count": len(scene_ids),
        },
        created_at=datetime.now(UTC),
        signals=CandidateSignals(
            duration_fit=1.0,
            transcript_density=1.0,
            dialogue_density=1.0,
            scene_count=len(scene_ids),
            audio_available=True,
            word_count=len(full_text.split()),
        ),
    )
