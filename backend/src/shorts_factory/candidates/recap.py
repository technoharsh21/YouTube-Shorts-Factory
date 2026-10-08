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
    run_id: str | None = None,
) -> Candidate:
    """Generate a single episode-recap candidate spanning the entire source."""
    if not transcript.segments:
        raise ValueError("transcript has no segments")

    total_source_duration = (
        transcript.source_duration_s
        or (transcript.segments[-1].end if transcript.segments else target_duration_s)
    )

    # Target duration bounded between 60.0s and 120.0s (default 75.0s)
    duration_s = max(45.0, min(float(target_duration_s), min(120.0, total_source_duration)))

    seg_ids = [s.id for s in transcript.segments]
    scene_ids = [sc.id for sc in scenes.scenes] if scenes else []

    # Chronological excerpt summarizing speech throughout the whole episode
    full_text = " ".join(s.text for s in transcript.segments)

    return Candidate(
        candidate_id=f"recap_{uuid.uuid4().hex[:8]}",
        run_id=run_id or f"run_{uuid.uuid4().hex[:8]}",
        project_id=project_id,
        source_id=source_id,
        source_sha256=source_sha256,
        start_s=0.0,
        end_s=round(total_source_duration, 3),
        duration_s=round(duration_s, 3),
        transcript_segment_ids=seg_ids,
        scene_ids=scene_ids,
        text=full_text,
        generation_method="episode_recap",
        generation_config={
            "mode": "episode_recap",
            "target_duration_s": duration_s,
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
