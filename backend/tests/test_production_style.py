"""Tests for the reference-matched production style and quality features."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

from shorts_factory.audio.mix import MixConfig, compose_audio
from shorts_factory.director.model import CropStrategy
from shorts_factory.media.ffmpeg import FFmpegService
from shorts_factory.render.layouts import build_filter_graph
from shorts_factory.render.production_style import (
    REFERENCE_STYLE_PROFILE,
    FramingMode,
)
from shorts_factory.render.profile import (
    LayoutName,
    get_preset,
)
from shorts_factory.render.vertical import RenderConfig
from shorts_factory.subtitles.ass import render_ass
from shorts_factory.subtitles.grouping import group_timed_words
from shorts_factory.subtitles.model import (
    CaptionDocument,
    CaptionGroupingConfig,
    CaptionStyle,
)
from shorts_factory.subtitles.timing import TimedWord


def test_production_style_spec_defaults():
    """Verify reference style profile constants and fingerprinting."""
    style = REFERENCE_STYLE_PROFILE
    assert style.name == "reference_matched"
    assert style.framing == FramingMode.PRESENTATION_CARD
    assert style.pacing.avg_beat_duration_s == 2.5
    assert style.zoom.reaction_punch_scale == 1.20
    assert style.captions.max_words == 3
    assert style.captions.bold is True
    assert style.captions.italic is True
    assert style.captions.highlight_color == "#FFE600"
    assert style.audio.ducking_enabled is True
    assert style.audio.source_volume == 0.20
    assert style.narrator.target_wpm == 175.0

    fp1 = style.fingerprint()
    fp2 = style.fingerprint()
    assert fp1 == fp2
    assert len(fp1) == 64


def test_reference_matched_preset_registration():
    """Preset registry includes reference_matched and production_shorts."""
    preset = get_preset("reference_matched")
    assert preset.name == "reference_matched"
    assert preset.layout == LayoutName.PRESENTATION
    assert preset.caption_profile.enabled is True
    assert preset.audio_mix.ducking is True
    assert preset.audio_mix.source_volume == 0.20

    prod_preset = get_preset("production_shorts")
    assert prod_preset.name == "production_shorts"
    assert prod_preset.layout == LayoutName.SMART
    assert prod_preset.caption_profile.enabled is True
    assert prod_preset.audio_mix.ducking is True


def test_presentation_filter_graph():
    """Presentation / card layout builds valid filter graph with Lanczos scaling."""
    cfg = RenderConfig(width=1080, height=1920, gblur_sigma=20.0)
    graph = build_filter_graph(cfg, LayoutName.PRESENTATION, subtitle_filter=None)
    expected_bg = (
        "[bg]scale=1080:1920:force_original_aspect_ratio=increase,"
        "crop=1080:1920,gblur=sigma=28.0[bgblur]"
    )
    assert expected_bg in graph
    assert "scale=1014:-2:flags=lanczos[fgs]" in graph
    assert "[bgblur][fgs]overlay=(W-w)/2:(H-h)/2,format=yuv420p[v]" in graph


def test_sidechain_ducking_audio_filter(tmp_path: Path):
    """Audio composition constructs sidechaincompress filter graph when ducking=True."""
    cfg = MixConfig(
        source_volume=0.20,
        narration_volume=1.0,
        ducking=True,
        ducking_threshold=0.08,
        ducking_ratio=4.0,
        ducking_attack_ms=20.0,
        ducking_release_ms=250.0,
    )
    mock_ffmpeg = MagicMock(spec=FFmpegService)
    mock_ffmpeg.ffmpeg_path = "ffmpeg"

    source_wav = tmp_path / "test_src.mp4"
    source_wav.write_bytes(b"dummy")
    narration_wav = tmp_path / "test_narr.wav"
    narration_wav.write_bytes(b"dummy")
    out_wav = tmp_path / "test_out.wav"

    def fake_run(exe, args, timeout):
        # Create output part file so stat check passes
        out_part = tmp_path / "test_out.wav.part"
        out_part.write_bytes(b"fake_wav_bytes")

    mock_ffmpeg.run.side_effect = fake_run

    compose_audio(
        mock_ffmpeg,
        source_path=source_wav,
        start_s=0.0,
        end_s=10.0,
        source_has_audio=True,
        narration_wav=narration_wav,
        out_path=out_wav,
        cfg=cfg,
    )

    assert mock_ffmpeg.run.called
    args = mock_ffmpeg.run.call_args[0][1]
    filter_arg = args[args.index("-filter_complex") + 1]
    assert "sidechaincompress=" in filter_arg
    assert "threshold=0.0800" in filter_arg
    assert "ratio=4.00" in filter_arg
    assert "attack=20.0" in filter_arg
    assert "release=250.0" in filter_arg


def test_shorts_native_caption_grouping():
    """Shorts caption grouping packs into punchy 1-3 word bursts."""
    cfg = CaptionGroupingConfig(
        max_words=3,
        max_chars=24,
        min_duration_s=0.35,
        max_duration_s=1.8,
        max_lines=2,
        line_chars=16,
    )
    timed_words = [
        TimedWord(
            text="This",
            start_s=0.0,
            end_s=0.3,
            segment_id="s1",
            origin="narration-segment-word-split",
        ),
        TimedWord(
            text="secret",
            start_s=0.3,
            end_s=0.6,
            segment_id="s1",
            origin="narration-segment-word-split",
        ),
        TimedWord(
            text="gadget",
            start_s=0.6,
            end_s=0.9,
            segment_id="s1",
            origin="narration-segment-word-split",
        ),
        TimedWord(
            text="changes",
            start_s=0.9,
            end_s=1.3,
            segment_id="s1",
            origin="narration-segment-word-split",
        ),
        TimedWord(
            text="everything",
            start_s=1.3,
            end_s=1.8,
            segment_id="s1",
            origin="narration-segment-word-split",
        ),
        TimedWord(
            text="forever.",
            start_s=1.8,
            end_s=2.3,
            segment_id="s1",
            origin="narration-segment-word-split",
        ),
    ]
    captions = group_timed_words(timed_words, cfg, source="narration", duration_s=3.0)
    assert len(captions) == 3
    assert captions[0].text == "This secret gadget"
    assert captions[1].text == "changes everything"
    assert captions[2].text == "forever."
    for cap in captions:
        assert len(cap.words) <= 3


def test_ass_styling_with_bold_and_italic():
    """ASS generation respects bold and italic typography options."""
    style = CaptionStyle(
        font="DejaVu Sans",
        font_size=68,
        primary_color="#FFFFFF",
        outline_color="#000000",
        outline_width=5,
        bold=True,
        italic=True,
        highlight_color="#FFE600",
    )
    doc = CaptionDocument(
        short_id="short_test",
        candidate_id="cand_test",
        caption_source="narration",
        language="en",
        duration_s=5.0,
        timing_fingerprint="fp1",
        grouping_fingerprint="fp2",
        style_fingerprint="fp3",
        created_at="2026-10-08T20:00:00Z",
    )
    ass_text = render_ass(doc, style, canvas_width=1080, canvas_height=1920)
    expected_style = (
        "Style: Default,DejaVu Sans,68,&H00FFFFFF,&H00FFFFFF,"
        "&H00000000,&H00000000,-1,-1,0,0,0,0,1,5,2,2,96,96,480,-1"
    )
    assert expected_style in ass_text


def test_director_crop_strategy_support():
    """CropStrategy enum supports presentation and card alongside smart and full_bleed."""
    assert CropStrategy.PRESENTATION.value == "presentation"
    assert CropStrategy.CARD.value == "card"
    assert CropStrategy.SMART.value == "smart"
    assert CropStrategy.FULL_BLEED.value == "full_bleed"


def test_anime_recap_profile_and_preset():
    """Anime recap style profile and preset are registered with reference specs."""
    from shorts_factory.render.production_style import ANIME_RECAP_STYLE_PROFILE

    style = ANIME_RECAP_STYLE_PROFILE
    assert style.name == "anime_recap"
    assert style.framing == FramingMode.CENTERED
    assert style.narrator.target_wpm == 260.0
    assert style.narrator.piper_length_scale == 0.80
    assert style.narrator.sentence_silence_s == 0.08
    assert style.captions.margin_bottom == 220
    assert style.captions.highlight_color == "#FFE600"

    preset = get_preset("anime_recap")
    assert preset.name == "anime_recap"
    assert preset.layout == LayoutName.BLURRED_BACKGROUND
    assert preset.caption_profile.bottom_margin_px in (220, 480)
    assert preset.audio_mix.ducking is True


def test_ass_karaoke_word_highlighting_and_bottom_bar():
    """Karaoke ASS rendering emits per-word highlighted dialogues in bottom-bar position."""
    from shorts_factory.subtitles.ass import margin_v, render_ass
    from shorts_factory.subtitles.model import Caption, CaptionDocument, CaptionStyle, CaptionWord

    style = CaptionStyle(
        font="DejaVu Sans",
        font_size=64,
        primary_color="#FFFFFF",
        outline_color="#000000",
        highlight_color="#FFE600",
        karaoke=True,
        position="bottom-bar",
        margin_bottom=220,
    )
    assert margin_v(style, 1920) == 221  # round(1920 * 0.115)
    assert margin_v(style, 1280) == 147  # round(1280 * 0.115)

    doc = CaptionDocument(
        short_id="s_test",
        candidate_id="c_test",
        caption_source="narration",
        language="en",
        duration_s=2.0,
        timing_fingerprint="fp1",
        grouping_fingerprint="fp2",
        style_fingerprint="fp3",
        created_at="2026-10-10T12:00:00Z",
        captions=[
            Caption(
                caption_id="cap1",
                start_s=0.0,
                end_s=1.0,
                lines=["Nobita aimed"],
                source="narration",
                timing_origin="narration-word-timestamps",
                segment_id="seg1",
                words=[
                    CaptionWord(text="Nobita", start_s=0.0, end_s=0.5),
                    CaptionWord(text="aimed", start_s=0.5, end_s=1.0),
                ],
            )
        ],
    )
    ass_text = render_ass(doc, style, canvas_width=1080, canvas_height=1920)
    assert (
        "Dialogue: 0,0:00:00.00,0:00:00.50,Default,,0,0,0,,"
        "{\\c&H0000E6FF&}Nobita{\\c&H00FFFFFF&} aimed"
        in ass_text
    )
    assert (
        "Dialogue: 0,0:00:00.50,0:00:01.00,Default,,0,0,0,,"
        "Nobita {\\c&H0000E6FF&}aimed{\\c&H00FFFFFF&}"
        in ass_text
    )


def test_audio_mix_loudness_normalization(tmp_path: Path):
    """Audio composition adds loudnorm filter when loudness_norm=True."""
    cfg = MixConfig(
        source_volume=0.08,
        narration_volume=1.0,
        ducking=True,
        loudness_norm=True,
        target_lufs=-11.0,
        target_lra=1.0,
        target_tp=-1.5,
    )
    mock_ffmpeg = MagicMock(spec=FFmpegService)
    mock_ffmpeg.ffmpeg_path = "ffmpeg"

    source_wav = tmp_path / "test_src.mp4"
    source_wav.write_bytes(b"dummy")
    narration_wav = tmp_path / "test_narr.wav"
    narration_wav.write_bytes(b"dummy")
    out_wav = tmp_path / "test_out.wav"

    def fake_run(exe, args, timeout):
        out_part = tmp_path / "test_out.wav.part"
        out_part.write_bytes(b"fake_wav_bytes")

    mock_ffmpeg.run.side_effect = fake_run

    compose_audio(
        mock_ffmpeg,
        source_path=source_wav,
        start_s=0.0,
        end_s=10.0,
        source_has_audio=True,
        narration_wav=narration_wav,
        out_path=out_wav,
        cfg=cfg,
    )

    args = mock_ffmpeg.run.call_args[0][1]
    filter_arg = args[args.index("-filter_complex") + 1]
    assert "loudnorm=I=-11.0:LRA=1.0:tp=-1.5" in filter_arg


def test_anime_recap_prompt_loading():
    """Anime recap prompt loads from registry and renders variables."""
    from shorts_factory.ai.registry import ANIME_RECAP_PROMPT_PATH, load_prompt

    spec = load_prompt(ANIME_RECAP_PROMPT_PATH)
    assert spec.id == "moment-narration/anime-recap"
    assert spec.version == 2
    assert "ONE CLEAR THROUGH-LINE" in spec.body


def test_episode_recap_narration_uses_listenable_word_budget():
    """Recap style must not request the old 240-300 WPM script."""
    from datetime import UTC, datetime
    from unittest.mock import MagicMock

    from shorts_factory.candidates.model import Candidate
    from shorts_factory.candidates.requirements import ShortRequirements
    from shorts_factory.narration.generate import generate_narration

    cand = Candidate(
        candidate_id="recap_1", run_id="run_1", project_id="proj_1",
        source_id="src_1", source_sha256="0" * 64,
        start_s=0.0, end_s=50.0, duration_s=50.0,
        transcript_segment_ids=["seg_1"], text="A problem develops and is resolved.",
        generation_method="episode_recap", generation_config={},
        source_analysis_version={}, created_at=datetime(2024, 1, 1, tzinfo=UTC),
    )
    provider = MagicMock()
    provider.complete.return_value = (
        '{"candidate_id":"recap_1","segments":['
        '{"segment_id":"s1","role":"hook","text":"A problem begins."}],"notes":""}'
    )

    generate_narration(cand, ShortRequirements(), provider)
    user_prompt = provider.complete.call_args.args[1]
    assert '"target_words": 144' in user_prompt
    assert '"max_words": 170' in user_prompt
    assert "ONE CLEAR THROUGH-LINE" in user_prompt


def test_routed_recap_budget_also_fits_timing():
    """Both AI paths and the timing stage must agree on recap speech rates."""
    import json
    from datetime import UTC, datetime

    from shorts_factory.ai.routed_narration import generate_narration_routed
    from shorts_factory.ai.router import AIRouter
    from shorts_factory.ai.routing import AICapability, ModelProfile
    from shorts_factory.candidates.model import Candidate
    from shorts_factory.candidates.requirements import ShortRequirements
    from shorts_factory.narration.generate import recap_word_rates
    from shorts_factory.narration.timing import apply_timing

    candidate = Candidate(
        candidate_id="recap_1", run_id="run_1", project_id="proj_1",
        source_id="src_1", source_sha256="0" * 64,
        start_s=0.0, end_s=50.0, duration_s=50.0,
        transcript_segment_ids=["seg_1"], text="The story has a clear resolution.",
        generation_method="episode_recap", created_at=datetime(2024, 1, 1, tzinfo=UTC),
    )

    class Provider:
        name = "recap-test"

        def complete(self, system: str, user: str) -> str:
            assert '"target_words": 144' in user
            assert '"max_words": 170' in user
            return json.dumps({"candidate_id": "recap_1", "segments": [
                {"segment_id": "s1", "role": "ending", "text": "story " * 144}
            ], "notes": ""})

    provider = Provider()
    router = AIRouter(
        llm_providers={provider.name: provider},
        profiles={provider.name: ModelProfile(
            provider=provider.name, model="test",
            capabilities=(AICapability.TEXT, AICapability.STRUCTURED_JSON),
        )},
    )
    outcome = generate_narration_routed(
        candidate, ShortRequirements(), router, max_retries=0,
    )
    assert outcome.script is not None, outcome.error
    rates = recap_word_rates(150.0, 190.0)
    assert rates == (175.0, 205.0)
    assert recap_word_rates(180.0, 210.0) == (180.0, 210.0)
    timed = apply_timing(
        outcome.script, words_per_minute=rates[0],
        max_words_per_minute=rates[1], segment_gap_s=0.3,
    )
    assert timed.estimated_duration_s <= candidate.duration_s


def test_viral_hook_profile_and_preset():
    """Viral hook style profile and preset are registered with high-retention specs."""
    from shorts_factory.render.production_style import VIRAL_HOOK_STYLE_PROFILE

    style = VIRAL_HOOK_STYLE_PROFILE
    assert style.name == "viral_hook"
    assert style.framing == FramingMode.CENTERED
    assert style.zoom.reaction_punch_scale == 1.25
    assert style.narrator.target_wpm == 175.0
    assert style.captions.margin_bottom == 220

    preset = get_preset("viral_hook")
    assert preset.name == "viral_hook"
    assert preset.layout == LayoutName.BLURRED_BACKGROUND
    assert preset.caption_profile.bottom_margin_px in (220, 480)
    assert preset.audio_mix.ducking is True


def test_viral_hook_prompt_loading():
    """Viral hook prompt loads from registry and enforces hook archetypes."""
    from shorts_factory.ai.registry import VIRAL_HOOK_PROMPT_PATH, load_prompt

    spec = load_prompt(VIRAL_HOOK_PROMPT_PATH)
    assert spec.id == "moment-narration/viral-hook"
    assert spec.version == 2
    assert "ARCHETYPE A (CURIOSITY GAP)" in spec.body
    assert "ARCHETYPE B (CONTRARIAN SHOCK)" in spec.body
    assert "spoken exchange and reaction ARE the payoff" in spec.body


def test_viral_hook_narration_prompt_selection():
    """Verify that viral_hook tone selects the viral-hook prompt."""
    from datetime import UTC, datetime
    from unittest.mock import MagicMock

    from shorts_factory.candidates.model import Candidate
    from shorts_factory.candidates.requirements import ShortRequirements
    from shorts_factory.narration.generate import generate_narration

    cand = Candidate(
        candidate_id="cand_vh",
        run_id="run_1",
        project_id="proj_1",
        source_id="src_1",
        source_sha256="0" * 64,
        start_s=0.0,
        end_s=15.0,
        duration_s=15.0,
        transcript_segment_ids=["seg_1"],
        text="A fast paced scene where hero makes a daring move.",
        generation_method="transcript_window",
        generation_config={},
        source_analysis_version={},
        created_at=datetime(2024, 1, 1, tzinfo=UTC),
    )
    reqs = ShortRequirements.model_validate({"tone": "viral_hook"})
    mock_provider = MagicMock()
    mock_provider.complete.return_value = (
        '{"candidate_id": "cand_vh", "segments": [{"segment_id": "s1", "role": "hook", '
        '"text": "This is a viral hook test."}], "notes": ""}')

    generate_narration(cand, reqs, mock_provider, provider_model="test")
    call_args = mock_provider.complete.call_args[0]
    user_prompt = call_args[1]
    assert "ARCHETYPE A (CURIOSITY GAP)" in user_prompt


def test_ass_hook_banner_rendering():
    """A hook creates the HookBanner style and top dialogue event."""
    from datetime import UTC, datetime

    from shorts_factory.subtitles.ass import render_ass
    from shorts_factory.subtitles.model import Caption, CaptionDocument, CaptionStyle, CaptionWord

    doc = CaptionDocument(
        short_id="short_test",
        candidate_id="cand_test",
        caption_source="narration",
        language="en",
        duration_s=10.0,
        timing_fingerprint="fp1",
        grouping_fingerprint="fp2",
        style_fingerprint="fp3",
        captions=[
            Caption(
                caption_id="c1",
                start_s=0.0,
                end_s=3.0,
                lines=["This is the subtitle"],
                source="narration",
                segment_id="seg1",
                timing_origin="narration-segment-word-split",
                words=[
                    CaptionWord(text="This", start_s=0.0, end_s=0.7),
                    CaptionWord(text="is", start_s=0.7, end_s=1.4),
                    CaptionWord(text="the", start_s=1.4, end_s=2.1),
                    CaptionWord(text="subtitle", start_s=2.1, end_s=3.0),
                ],
            )
        ],
        created_at=datetime.now(UTC),
    )
    style = CaptionStyle()
    ass_out = render_ass(
        doc,
        style,
        canvas_width=1080,
        canvas_height=1920,
        text_hook="HE RISKED EVERYTHING",
        hook_duration_s=2.5,
    )
    assert "Style: HookBanner" in ass_out
    assert "Dialogue: 1,0:00:00.00,0:00:02.50,HookBanner,,0,0,0,,HE RISKED EVERYTHING" in ass_out


def test_ass_series_badge_rendering():
    """Verify that render_ass renders SeriesBadge style and dialogue event across short duration."""
    from datetime import UTC, datetime

    from shorts_factory.subtitles.ass import render_ass
    from shorts_factory.subtitles.model import Caption, CaptionDocument, CaptionStyle, CaptionWord

    doc = CaptionDocument(
        short_id="short_test",
        candidate_id="cand_test",
        caption_source="narration",
        language="en",
        duration_s=12.0,
        timing_fingerprint="fp1",
        grouping_fingerprint="fp2",
        style_fingerprint="fp3",
        captions=[
            Caption(
                caption_id="c1",
                start_s=0.0,
                end_s=3.0,
                lines=["This is the subtitle"],
                source="narration",
                segment_id="seg1",
                timing_origin="narration-segment-word-split",
                words=[
                    CaptionWord(text="This", start_s=0.0, end_s=0.7),
                    CaptionWord(text="is", start_s=0.7, end_s=1.4),
                    CaptionWord(text="the", start_s=1.4, end_s=2.1),
                    CaptionWord(text="subtitle", start_s=2.1, end_s=3.0),
                ],
            )
        ],
        created_at=datetime.now(UTC),
    )
    style = CaptionStyle()
    ass_out = render_ass(
        doc,
        style,
        canvas_width=1080,
        canvas_height=1920,
        series_badge="EP 16",
    )
    assert "Style: SeriesBadge" in ass_out
    assert "Dialogue: 2,0:00:00.00,0:00:12.00,SeriesBadge,,0,0,0,,[EP 16]" in ass_out


def test_compose_audio_with_bgm_and_ducking(tmp_path):
    """Background music enables three-input sidechain mixing."""
    cfg = MixConfig(
        source_volume=0.08,
        narration_volume=1.0,
        bgm_volume=0.15,
        ducking=True,
    )
    mock_ffmpeg = MagicMock(spec=FFmpegService)
    mock_ffmpeg.ffmpeg_path = "ffmpeg"

    source_wav = tmp_path / "test_src.mp4"
    source_wav.write_bytes(b"dummy")
    narration_wav = tmp_path / "test_narr.wav"
    narration_wav.write_bytes(b"dummy")
    bgm_wav = tmp_path / "test_bgm.wav"
    bgm_wav.write_bytes(b"dummy")
    out_wav = tmp_path / "test_out.wav"

    def fake_run(exe, args, timeout):
        out_part = tmp_path / "test_out.wav.part"
        out_part.write_bytes(b"fake_wav_bytes")

    mock_ffmpeg.run.side_effect = fake_run

    compose_audio(
        mock_ffmpeg,
        source_path=source_wav,
        start_s=0.0,
        end_s=15.0,
        source_has_audio=True,
        narration_wav=narration_wav,
        out_path=out_wav,
        cfg=cfg,
        bgm_wav=bgm_wav,
    )

    assert mock_ffmpeg.run.called
    args = mock_ffmpeg.run.call_args[0][1]
    assert "-stream_loop" in args
    assert str(bgm_wav) in args
    filter_arg = args[args.index("-filter_complex") + 1]
    assert "volume=0.1500[bgm]" in filter_arg
    assert "[ducked_bgm]" in filter_arg
    assert "amix=inputs=3" in filter_arg


def test_karma_downfall_prompt_and_selection():
    """Verify karma-downfall prompt loading and tone routing."""
    from datetime import UTC, datetime
    from unittest.mock import MagicMock

    from shorts_factory.ai.registry import KARMA_DOWNFALL_PROMPT_PATH, load_prompt
    from shorts_factory.candidates.model import Candidate
    from shorts_factory.candidates.requirements import ShortRequirements
    from shorts_factory.narration.generate import generate_narration

    spec = load_prompt(KARMA_DOWNFALL_PROMPT_PATH)
    assert spec.id == "moment-narration/karma-downfall"
    assert spec.version == 1
    assert "THE 5-BEAT KARMA & DOWNFALL ARCHITECTURE" in spec.body

    cand = Candidate(
        candidate_id="cand_kd",
        run_id="run_1",
        project_id="proj_1",
        source_id="src_1",
        source_sha256="0" * 64,
        start_s=0.0,
        end_s=20.0,
        duration_s=20.0,
        transcript_segment_ids=["seg_1"],
        text="A greedy character steals an advantage.",
        generation_method="transcript_window",
        generation_config={},
        source_analysis_version={},
        created_at=datetime(2024, 1, 1, tzinfo=UTC),
    )
    reqs = ShortRequirements.model_validate({"tone": "karma_downfall"})
    mock_provider = MagicMock()
    mock_provider.complete.return_value = (
        '{"candidate_id": "cand_kd", "segments": [{"segment_id": "s1", "role": "hook", '
        '"text": "Greed ruined everything."}], "notes": ""}')

    generate_narration(cand, reqs, mock_provider, provider_model="test")
    call_args = mock_provider.complete.call_args[0]
    user_prompt = call_args[1]
    assert "KARMA & DOWNFALL" in user_prompt


def test_suspense_mystery_prompt_and_selection():
    """Verify suspense-mystery prompt loading and tone routing."""
    from datetime import UTC, datetime
    from unittest.mock import MagicMock

    from shorts_factory.ai.registry import SUSPENSE_MYSTERY_PROMPT_PATH, load_prompt
    from shorts_factory.candidates.model import Candidate
    from shorts_factory.candidates.requirements import ShortRequirements
    from shorts_factory.narration.generate import generate_narration

    spec = load_prompt(SUSPENSE_MYSTERY_PROMPT_PATH)
    assert spec.id == "moment-narration/suspense-mystery"
    assert spec.version == 1
    assert "THE 5-BEAT SUSPENSE & MYSTERY ARCHITECTURE" in spec.body

    cand = Candidate(
        candidate_id="cand_sm",
        run_id="run_1",
        project_id="proj_1",
        source_id="src_1",
        source_sha256="0" * 64,
        start_s=0.0,
        end_s=20.0,
        duration_s=20.0,
        transcript_segment_ids=["seg_1"],
        text="A quiet mystery is buried under surface clues.",
        generation_method="transcript_window",
        generation_config={},
        source_analysis_version={},
        created_at=datetime(2024, 1, 1, tzinfo=UTC),
    )
    reqs = ShortRequirements.model_validate({"tone": "suspense_mystery"})
    mock_provider = MagicMock()
    mock_provider.complete.return_value = (
        '{"candidate_id": "cand_sm", "segments": [{"segment_id": "s1", "role": "hook", '
        '"text": "Nobody saw it coming."}], "notes": ""}')

    generate_narration(cand, reqs, mock_provider, provider_model="test")
    call_args = mock_provider.complete.call_args[0]
    user_prompt = call_args[1]
    assert "SUSPENSE & MYSTERY" in user_prompt


def test_custom_template_filter_graphs():
    """Verify filter graph generation for custom background templates (solid & alpha)."""
    from shorts_factory.render.layouts import build_filter_graph
    from shorts_factory.render.profile import LayoutName
    from shorts_factory.render.vertical import RenderConfig

    # 1. Solid background (video on top)
    cfg_solid = RenderConfig(
        bg_template_path="/path/to/bg.mp4",
        bg_template_media_type="video",
        bg_template_has_alpha=False,
        bg_window_x=0,
        bg_window_y=656,
        bg_window_w=1080,
        bg_window_h=608,
    )
    graph_solid = build_filter_graph(cfg_solid, LayoutName.CUSTOM_TEMPLATE)
    assert (
        "[1:v]scale=1080:1920:force_original_aspect_ratio=increase:flags=lanczos,crop=1080:1920[bg]"
        in graph_solid
    )
    assert (
        "[0:v]scale=1080:608:force_original_aspect_ratio=increase:flags=lanczos,crop=1080:608[fg]"
        in graph_solid
    )
    assert "[bg][fg]overlay=0:656:shortest=1" in graph_solid

    # 2. Alpha cutout frame (video behind frame)
    cfg_alpha = RenderConfig(
        bg_template_path="/path/to/frame.png",
        bg_template_media_type="image",
        bg_template_has_alpha=True,
        bg_window_x=0,
        bg_window_y=656,
        bg_window_w=1080,
        bg_window_h=608,
    )
    graph_alpha = build_filter_graph(cfg_alpha, LayoutName.CUSTOM_TEMPLATE)
    assert "color=c=black:s=1080x1920[base]" in graph_alpha
    assert "[1:v]scale=1080:1920:flags=lanczos[frame]" in graph_alpha
    assert "[base][fg]overlay=0:656:shortest=1[mid]" in graph_alpha
    assert "[mid][frame]overlay=0:0" in graph_alpha
