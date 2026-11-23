from datetime import UTC, datetime

from shorts_factory.candidates.model import Candidate
from shorts_factory.narration.generate import min_word_budget, target_word_budget


def test_episode_recap_minimum_requires_nearly_full_selected_runtime() -> None:
    candidate = Candidate(
        candidate_id="recap_1",
        run_id="run_1",
        project_id="project_1",
        source_id="source_1",
        source_sha256="a" * 64,
        start_s=0,
        end_s=500,
        duration_s=90,
        transcript_segment_ids=["segment_1"],
        generation_method="episode_recap",
        created_at=datetime.now(UTC),
    )

    target = target_word_budget(candidate, 175)

    assert min_word_budget(candidate, 175) == int(target * 0.85)


def test_slightly_shorter_recap_script_is_not_rejected() -> None:
    candidate = Candidate(
        candidate_id="recap_2",
        run_id="run_1",
        project_id="project_1",
        source_id="source_1",
        source_sha256="a" * 64,
        start_s=0,
        end_s=500,
        duration_s=50,
        transcript_segment_ids=["segment_1"],
        generation_method="episode_recap",
        created_at=datetime.now(UTC),
    )

    assert target_word_budget(candidate, 170) == 140
    assert min_word_budget(candidate, 170) <= 125
