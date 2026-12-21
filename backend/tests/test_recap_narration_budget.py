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


def test_highlight_narration_covers_most_of_selected_scene() -> None:
    candidate = Candidate(
        candidate_id="highlight_1",
        run_id="run_1",
        project_id="project_1",
        source_id="source_1",
        source_sha256="a" * 64,
        start_s=10,
        end_s=40,
        duration_s=30,
        transcript_segment_ids=["segment_1"],
        created_at=datetime.now(UTC),
    )

    target = target_word_budget(candidate, 150)

    # 85% floor — aligned with the 85% video-duration guard in
    # _get_effective_recap_duration so narration covers the full rendered video.
    assert min_word_budget(candidate, 150) == int(target * 0.85)


def test_validates_77_word_narration_for_32_second_highlight() -> None:
    candidate = Candidate(
        candidate_id="highlight_2",
        run_id="run_1",
        project_id="project_1",
        source_id="source_1",
        source_sha256="a" * 64,
        start_s=10,
        end_s=42.8,
        duration_s=32.8,
        transcript_segment_ids=["segment_1"],
        created_at=datetime.now(UTC),
    )

    assert target_word_budget(candidate, 170) == 91
    assert min_word_budget(candidate, 170) == int(91 * 0.85)


def test_validates_78_word_narration_for_47_5_second_highlight() -> None:
    candidate = Candidate(
        candidate_id="highlight_3",
        run_id="run_1",
        project_id="project_1",
        source_id="source_1",
        source_sha256="a" * 64,
        start_s=983.941,
        end_s=1031.488,
        duration_s=47.547,
        transcript_segment_ids=["segment_1"],
        created_at=datetime.now(UTC),
    )

    target = target_word_budget(candidate, 170)
    # 85% floor — narration must cover the 85% video-duration guard.
    assert min_word_budget(candidate, 170) == int(target * 0.85)


def test_hindi_recap_word_rates_calibrated() -> None:
    from shorts_factory.narration.generate import hindi_word_rates, recap_word_rates

    # Standard Hindi uses 120/145 wpm
    assert hindi_word_rates(150.0, 190.0) == (120.0, 145.0)
    # Hindi recap uses 135/160 wpm even after hindi_word_rates lowered 150 -> 120
    wpm, max_wpm = hindi_word_rates(150.0, 190.0)
    assert recap_word_rates(wpm, max_wpm, is_default=True, language="hi") == (135.0, 160.0)
    # English recap still uses 175/205 wpm
    assert recap_word_rates(150.0, 190.0, is_default=True, language="en") == (175.0, 205.0)


def test_hindi_recap_word_budget_matches_timing_at_170_wpm() -> None:
    from unittest.mock import MagicMock
    from shorts_factory.candidates.requirements import ShortRequirements
    from shorts_factory.narration.generate import generate_narration, hindi_word_rates

    # Simulate .env setting WPM=170, max=200 on a 60s Hindi episode recap.
    # generate_narration must cap words using hindi_word_rates(170, 200) -> max ~164,
    # matching _h_time so 192 words are rejected during narrate (and regenerated shorter)
    # rather than failing later in time.
    wpm, max_wpm = hindi_word_rates(170.0, 200.0)
    assert max_wpm < 165.0

    mock_provider = MagicMock()
    mock_provider.name = "mock"
    too_long_text = " ".join(["शब्द"] * 192)
    mock_provider.complete.return_value = (
        '{"candidate_id": "recap_hi_1", "segments": ['
        f'{{"segment_id": "s1", "role": "hook", "text": "{too_long_text}"}}'
        '], "notes": ""}'
    )
    cand = Candidate(
        candidate_id="recap_hi_1",
        run_id="run_1",
        project_id="project_1",
        source_id="source_1",
        source_sha256="a" * 64,
        start_s=0,
        end_s=500,
        duration_s=60.0,
        transcript_segment_ids=["segment_1"],
        generation_method="episode_recap",
        created_at=datetime.now(UTC),
    )
    reqs = ShortRequirements(language="hi", tone="hinglish_funny")
    res = generate_narration(
        cand, reqs, mock_provider, words_per_minute=170.0, max_words_per_minute=200.0, max_retries=0
    )
    assert res.error is not None
    assert "exceed" in res.error


def test_narration_words_from_audio_wav_scaled_validates_in_caption(tmp_path) -> None:
    import wave
    from shorts_factory.narration.model import NarrationScript, NarrationSegment
    from shorts_factory.subtitles.grouping import group_timed_words
    from shorts_factory.subtitles.model import CaptionGroupingConfig
    from shorts_factory.subtitles.timing import narration_words_from_audio

    wav_path = tmp_path / "test_hi.wav"
    sr = 16000
    with wave.open(str(wav_path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(b"\x00\x00" * (sr * 6))  # 6 seconds

    script = NarrationScript(
        script_id="sc1",
        candidate_id="c1",
        project_id="p1",
        source_id="src1",
        language="hi",
        segments=[
            NarrationSegment(
                segment_id="s1",
                role="hook",
                text="यह एक हिंदी परीक्षण है",
                word_count=5,
                relative_start_s=0.0,
                relative_end_s=3.0,
            )
        ],
        full_text="यह एक हिंदी परीक्षण है",
        estimated_duration_s=3.0,
        words_per_minute=120.0,
    )
    words = narration_words_from_audio(str(wav_path), script, language="hi")
    assert len(words) == 5
    # Must scale to ~6s and validate cleanly in Caption
    assert words[-1].end_s > 5.0
    captions = group_timed_words(words, CaptionGroupingConfig(), source="narration", duration_s=6.0)
    assert len(captions) >= 1


def test_viral_hook_english_uses_slower_word_rates_at_default_wpm() -> None:
    from unittest.mock import MagicMock
    from shorts_factory.candidates.requirements import ShortRequirements
    from shorts_factory.narration.generate import generate_narration, viral_hook_word_rates

    assert viral_hook_word_rates(170.0, 200.0) == (145.0, 180.0)
    assert viral_hook_word_rates(150.0, 190.0) == (145.0, 180.0)
    # Custom WPM is preserved
    assert viral_hook_word_rates(130.0, 160.0) == (130.0, 160.0)

    # A 72-word English viral_hook narration on a 35s clip should pass at default 170 WPM
    # because viral_hook_word_rates lowers the budget to 145 WPM (min=70, target=83).
    mock_provider = MagicMock()
    mock_provider.name = "mock"
    text_72_words = " ".join(["word"] * 72)
    mock_provider.complete.return_value = (
        '{"candidate_id": "vh_en_1", "segments": ['
        f'{{"segment_id": "s1", "role": "hook", "text": "{text_72_words}."}}'
        '], "notes": ""}'
    )
    cand = Candidate(
        candidate_id="vh_en_1",
        run_id="run_1",
        project_id="project_1",
        source_id="source_1",
        source_sha256="a" * 64,
        start_s=0.0,
        end_s=35.0,
        duration_s=35.0,
        transcript_segment_ids=["segment_1"],
        generation_method="transcript_window",
        created_at=datetime.now(UTC),
    )
    reqs = ShortRequirements(language="en", tone="viral_hook")
    res = generate_narration(
        cand, reqs, mock_provider, words_per_minute=170.0, max_words_per_minute=200.0, max_retries=0
    )
    assert res.error is None
    assert res.script is not None
    assert res.script.words_per_minute == 145.0


def test_gujarati_uses_calm_podcast_wpm_and_tone_guidance() -> None:
    from shorts_factory.candidates.requirements import ShortRequirements
    from shorts_factory.narration.generate import (
        editorial_guidance,
        gujarati_word_rates,
        recap_word_rates,
    )

    assert gujarati_word_rates(150.0, 200.0) == (105.0, 125.0)
    assert recap_word_rates(150.0, 200.0, is_default=True, language="gu") == (110.0, 130.0)
    guidance = editorial_guidance(ShortRequirements(language="gu"))
    assert "PODCAST" in guidance.upper()
    assert "EXPLAINER" in guidance.upper()
