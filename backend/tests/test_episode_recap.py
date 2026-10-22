"""Unit tests for episode recap candidate generation and rendering configuration."""

from datetime import UTC, datetime

import pytest

from shorts_factory.candidates.recap import generate_episode_recap_candidate
from shorts_factory.media.scenes import SceneItem, ScenesDocument
from shorts_factory.media.transcript import TranscriptDocument, TranscriptSegment
from shorts_factory.render.profile import LayoutName, get_preset


def _sample_transcript() -> TranscriptDocument:
    return TranscriptDocument(
        source_sha256="a" * 64,
        source_duration_s=1200.0,
        language="en",
        language_probability=0.98,
        created_at=datetime.now(UTC),
        segments=[
            TranscriptSegment(id="s1", start=10.0, end=20.0, text="Nobita finds an odd hammer."),
            TranscriptSegment(
                id="s2", start=250.0, end=270.0, text="Doraemon warns not to abuse it."
            ),
            TranscriptSegment(
                id="s3", start=600.0, end=620.0, text="Giant takes the hammer and wishes big."
            ),
            TranscriptSegment(
                id="s4", start=1100.0, end=1150.0, text="Everything shrinks back to normal."
            ),
        ],
    )


def _sample_scenes() -> ScenesDocument:
    return ScenesDocument(
        source_sha256="a" * 64,
        threshold=27.0,
        min_scene_len=15,
        source_duration_s=1200.0,
        created_at=datetime.now(UTC),
        scenes=[
            SceneItem(id="sc1", start=0.0, end=50.0, duration=50.0),
            SceneItem(id="sc2", start=50.0, end=300.0, duration=250.0),
            SceneItem(id="sc3", start=300.0, end=700.0, duration=400.0),
            SceneItem(id="sc4", start=700.0, end=1200.0, duration=500.0),
        ],
    )


def test_recap_shots_never_cross_excluded_timeline_ranges():
    from shorts_factory.director.semantic_matcher import build_semantic_recap_director_plan
    from shorts_factory.narration.model import NarrationScript, NarrationSegment

    candidate = generate_episode_recap_candidate(
        transcript=_sample_transcript(), scenes=_sample_scenes(),
        source_id="s", project_id="p", source_sha256="a" * 64,
        target_duration_s=30,
        timeline_cuts=[{"start_s": 40, "end_s": 800}],
    )
    script = NarrationScript(
        script_id="n", candidate_id=candidate.candidate_id,
        project_id="p", source_id="s", language="en",
        candidate_duration_s=30, estimated_duration_s=30,
        full_text="A hammer. Back to normal.", segments=[
            NarrationSegment(segment_id="n1", role="hook", text="A hammer.",
                             relative_start_s=0, relative_end_s=15),
            NarrationSegment(segment_id="n2", role="ending", text="Back to normal.",
                             relative_start_s=15, relative_end_s=30),
        ],
    )
    kwargs = dict(candidate=candidate, script=script, transcript=_sample_transcript(),
                  scenes=_sample_scenes(), project_id="p", source_id="s")
    plan = build_semantic_recap_director_plan(**kwargs)
    assert plan.shots
    for shot in plan.shots:
        assert shot.source_end_s <= 40 or shot.source_start_s >= 800
    candidate.generation_config["timeline_cuts"] = [{"start_s": 0, "end_s": 1200}]
    with pytest.raises(ValueError, match="no unexcluded source interval"):
        build_semantic_recap_director_plan(**kwargs)


def test_generate_episode_recap_candidate_bounds() -> None:
    tx = _sample_transcript()
    sc = _sample_scenes()

    cand = generate_episode_recap_candidate(
        transcript=tx,
        scenes=sc,
        source_id="src_123",
        project_id="proj_123",
        source_sha256="a" * 64,
        target_duration_s=75.0,
    )

    assert cand.generation_method == "episode_recap"
    assert cand.start_s == 0.0
    assert cand.end_s == 1200.0
    assert cand.duration_s == 75.0
    assert len(cand.transcript_segment_ids) == 4
    assert len(cand.scene_ids) == 4
    assert "Nobita finds an odd hammer." in cand.text


def test_episode_recap_preset_has_zero_source_audio() -> None:
    preset = get_preset("episode_recap")
    assert preset.layout is LayoutName.PRESENTATION
    assert preset.audio_mix.source_volume == 0.18
    assert preset.audio_mix.narration_volume == 1.0
    assert preset.caption_profile.enabled is True
    assert preset.caption_profile.bottom_margin_px == 480


def test_generate_episode_recap_candidate_with_intro_outro_skip() -> None:
    tx = _sample_transcript()
    sc = _sample_scenes()

    # Skip first 100s (intro) and last 100s (outro/credits)
    cand = generate_episode_recap_candidate(
        transcript=tx,
        scenes=sc,
        source_id="src_123",
        project_id="proj_123",
        source_sha256="a" * 64,
        target_duration_s=60.0,
        intro_skip_s=100.0,
        outro_skip_s=100.0,
    )

    assert cand.generation_method == "episode_recap"
    assert cand.start_s == 100.0
    assert cand.end_s == 1100.0
    assert cand.duration_s == 60.0
    # s1 (10-20s) and s4 (1100-1150s) are excluded; only s2 (250-270s) and s3 (600-620s) remain
    assert cand.transcript_segment_ids == ["s2", "s3"]
    assert "Nobita finds an odd hammer." not in cand.text
    assert "Doraemon warns not to abuse it." in cand.text
    assert cand.generation_config["intro_skip_s"] == 100.0
    assert cand.generation_config["outro_skip_s"] == 100.0


def test_build_semantic_recap_director_plan() -> None:
    """Semantic scene matcher maps narration segments to chronological episode scenes."""
    from shorts_factory.director.semantic_matcher import build_semantic_recap_director_plan
    from shorts_factory.narration.model import NarrationScript, NarrationSegment

    tx = _sample_transcript()
    sc = _sample_scenes()
    cand = generate_episode_recap_candidate(
        transcript=tx,
        scenes=sc,
        source_id="src_123",
        project_id="proj_123",
        source_sha256="a" * 64,
        target_duration_s=60.0,
    )

    script = NarrationScript(
        script_id="scr_123",
        project_id="proj_123",
        source_id="src_123",
        candidate_id=cand.candidate_id,
        language="en",
        candidate_duration_s=60.0,
        words_per_minute=180.0,
        estimated_duration_s=60.0,
        full_text=("Nobita finds an odd hammer. Doraemon warns him not to abuse the strange tool. "
                   "Giant takes the hammer and wishes big with chaos. "
                   "Everything shrinks back to normal in the end."),
        segments=[
            NarrationSegment(
                segment_id="seg1",
                role="hook",
                text="Nobita finds an odd hammer.",
                relative_start_s=0.0,
                relative_end_s=15.0,
            ),
            NarrationSegment(
                segment_id="seg2",
                role="context",
                text="Doraemon warns him not to abuse the strange tool.",
                relative_start_s=15.0,
                relative_end_s=30.0,
            ),
            NarrationSegment(
                segment_id="seg3",
                role="payoff",
                text="Giant takes the hammer and wishes big with chaos.",
                relative_start_s=30.0,
                relative_end_s=45.0,
            ),
            NarrationSegment(
                segment_id="seg4",
                role="ending",
                text="Everything shrinks back to normal in the end.",
                relative_start_s=45.0,
                relative_end_s=60.0,
            ),
        ],
    )

    plan = build_semantic_recap_director_plan(
        candidate=cand,
        script=script,
        transcript=tx,
        scenes=sc,
        project_id="proj_123",
        source_id="src_123",
    )

    assert len(plan.shots) == 4
    assert plan.narration_aligned is True
    assert plan.planned_duration_s == 60.0

    # Verify chronological distribution spanning the whole 1200s episode
    assert plan.shots[0].source_start_s < 100.0
    assert plan.shots[1].source_start_s >= 50.0
    assert plan.shots[2].source_start_s >= 300.0
    assert plan.shots[3].source_start_s >= 700.0

    # Verify shot durations match narration segments (15s each)
    for shot in plan.shots:
        assert abs((shot.source_end_s - shot.source_start_s) - 15.0) < 0.1
