import json
from datetime import UTC, datetime

from shorts_factory.candidates.model import Candidate
from shorts_factory.candidates.requirements import ShortRequirements
from shorts_factory.narration.generate import _build_payload


def test_narration_payload_includes_time_aligned_visual_scenes() -> None:
    candidate = Candidate(
        candidate_id="candidate_1",
        run_id="run_1",
        project_id="project_1",
        source_id="source_1",
        source_sha256="a" * 64,
        start_s=12,
        end_s=32,
        duration_s=20,
        transcript_segment_ids=["segment_1"],
        text="He opens the door.",
        created_at=datetime.now(UTC),
    )
    visual_scenes = [{
        "start_s": 12.0,
        "end_s": 20.0,
        "visual_summary": "A character opens a door and looks surprised.",
        "characters": ["Nobita"],
        "visual_mood": "surprise",
    }]

    payload = json.loads(_build_payload(candidate, ShortRequirements(), 150, 190, visual_scenes))

    assert payload["candidate"]["visual_scenes"] == visual_scenes
