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
from .requirements import TimelineCut, normalize_timeline_cuts


def generate_episode_recap_candidate(
    *,
    transcript: TranscriptDocument | None = None,
    scenes: ScenesDocument | None = None,
    source_id: str,
    project_id: str,
    source_sha256: str,
    target_duration_s: float = 75.0,
    intro_skip_s: float = 0.0,
    outro_skip_s: float = 0.0,
    timeline_cuts: list[TimelineCut] | list[dict[str, Any]] | None = None,
    run_id: str | None = None,
) -> Candidate:
    """Generate a single episode-recap candidate spanning the source.

    Supports optional timeline cuts (mid-episode intros, ads, theme songs) and
    intro/outro trimming.
    """
    if not transcript and not scenes:
        raise ValueError("Either transcript or scenes must be provided for episode recap candidate")

    total_source_duration = 0.0
    if transcript and transcript.source_duration_s:
        total_source_duration = transcript.source_duration_s
    elif transcript and transcript.segments:
        total_source_duration = transcript.segments[-1].end
    elif scenes and scenes.source_duration_s:
        total_source_duration = scenes.source_duration_s
    elif scenes and scenes.scenes:
        total_source_duration = scenes.scenes[-1].end
    else:
        total_source_duration = target_duration_s

    # Normalize cuts (merging legacy intro/outro + explicit timeline cuts)
    cuts = normalize_timeline_cuts(
        timeline_cuts,
        intro_skip_s=intro_skip_s,
        outro_skip_s=outro_skip_s,
        source_duration_s=total_source_duration,
    )

    def _is_in_cut(start: float, end: float) -> bool:
        dur = max(0.001, end - start)
        for c in cuts:
            mid = (start + end) / 2.0
            if c.start_s <= mid <= c.end_s:
                return True
            overlap = max(0.0, min(end, c.end_s) - max(start, c.start_s))
            if (overlap / dur) >= 0.3:
                return True
        return False

    # Filter transcript segments and scenes strictly omitting cuts
    filtered_segments = []
    if transcript and transcript.segments:
        filtered_segments = [
            s for s in transcript.segments
            if not _is_in_cut(s.start, s.end)
        ]
        if not filtered_segments:
            filtered_segments = transcript.segments

    # Boundary bounds: if an intro cut covers start, eff_start is its end; if an outro cut covers end, eff_end is its start
    start_cut = next((c for c in cuts if c.start_s <= 0.001), None)
    eff_start_s = start_cut.end_s if start_cut else 0.0

    end_cut = next((c for c in cuts if c.end_s >= total_source_duration - 0.001), None)
    eff_end_s = end_cut.start_s if end_cut else total_source_duration

    eff_start_s = max(0.0, min(eff_start_s, total_source_duration - 5.0))
    eff_end_s = max(eff_start_s + 5.0, min(total_source_duration, eff_end_s))

    seg_ids = [s.id for s in filtered_segments]
    if not seg_ids:
        seg_ids = [f"vlm_{sc.id}" for sc in scenes.scenes] if scenes and scenes.scenes else ["vlm_seg_0"]
    scene_ids = (
        [sc.id for sc in scenes.scenes if not _is_in_cut(sc.start, sc.end)]
        if scenes
        else []
    )

    # Calculate active kept story duration
    cut_duration = sum(max(0.0, c.end_s - c.start_s) for c in cuts)
    kept_duration = max(10.0, total_source_duration - cut_duration)
    duration_s = min(float(target_duration_s), kept_duration)
    duration_s = min(180.0, max(5.0, duration_s))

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
            "timeline_cuts": [c.model_dump() for c in cuts],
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
