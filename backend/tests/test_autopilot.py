"""Unit tests for Autonomous Folder-to-Channel Autopilot."""

from __future__ import annotations

from pathlib import Path

from shorts_factory.autopilot import (
    AutopilotConfig,
    AutopilotOrchestrator,
    ShortTypeSelection,
    build_episode_short_specs,
    calculate_shorts_per_episode,
    scan_episodes_directory,
    spec_to_generation_config,
)
from shorts_factory.db.database import Database
from shorts_factory.jobs.queue import JobQueue


def test_autopilot_models_and_config() -> None:
    types = ShortTypeSelection(
        enable_hindi_recap=True,
        enable_english_recap=True,
        enable_action_clips=True,
        action_clips_count=2,
        enable_comedy_clips=True,
        comedy_clips_count=1,
        enable_dialogue_punchlines=False,
    )
    config = AutopilotConfig(
        folder_path="/tmp/episodes",
        project_name="Anime Shorts Autopilot",
        intro_skip_s=90.0,
        outro_skip_s=30.0,
        short_types=types,
        daily_target=3,
        timezone="Asia/Kolkata",
    )

    assert config.project_name == "Anime Shorts Autopilot"
    assert config.intro_skip_s == 90.0
    assert config.outro_skip_s == 30.0
    assert config.daily_target == 3

    # Total shorts per episode: 1 (hindi) + 1 (english) + 2 (action) + 1 (comedy) = 5
    assert calculate_shorts_per_episode(config) == 5


def test_scan_episodes_directory_natural_sort(tmp_path: Path) -> None:
    # Create fake episode files with out-of-order numbers
    files = ["Episode 1.mp4", "Episode 10.mp4", "Episode 2.mkv", "Episode 3.mp4", "notes.txt"]
    for fname in files:
        fpath = tmp_path / fname
        fpath.write_bytes(b"\x00" * 3_000_000)  # 3MB fake file

    res = scan_episodes_directory(tmp_path)
    assert res.is_valid_dir is True
    assert res.total_episodes_found == 4  # notes.txt excluded

    # Natural sorting verification: Episode 1 -> Episode 2 -> Episode 3 -> Episode 10
    names = [ep.filename for ep in res.episodes]
    assert names == ["Episode 1.mp4", "Episode 2.mkv", "Episode 3.mp4", "Episode 10.mp4"]


def test_build_episode_short_specs() -> None:
    config = AutopilotConfig(
        folder_path="/tmp/episodes",
        short_types=ShortTypeSelection(
            enable_hindi_recap=True,
            enable_english_recap=True,
            enable_action_clips=True,
            action_clips_count=2,
            enable_comedy_clips=True,
            comedy_clips_count=1,
            enable_dialogue_punchlines=True,
            dialogue_punchlines_count=1,
            hindi_voice="hi_IN-pratham-medium",
            english_voice="en_US-ryan-high",
            recap_duration_s=75.0,
            clip_duration_s=30.0,
        ),
    )

    specs = build_episode_short_specs(config, episode_index=1)
    # Total specs: 1 hindi recap + 1 english recap + 2 action clips + 1 comedy clip + 1 punchline = 6
    assert len(specs) == 6

    hindi_spec = next(s for s in specs if s.kind == "hindi_recap")
    assert hindi_spec.language == "hi"
    assert hindi_spec.voice == "hi_IN-pratham-medium"
    assert hindi_spec.render_profile == "anime_recap"
    assert hindi_spec.source_volume == 0.0
    assert hindi_spec.narration_volume == 1.0

    eng_spec = next(s for s in specs if s.kind == "english_recap")
    assert eng_spec.language == "en"
    assert eng_spec.voice == "en_US-ryan-high"
    assert eng_spec.render_profile == "anime_recap"

    # Action clips must preserve original audio
    action_spec = next(s for s in specs if s.kind == "action_clip")
    assert action_spec.source_volume == 1.0
    assert action_spec.narration_volume == 0.0
    assert action_spec.target_duration_s == 30.0


def test_spec_to_generation_config() -> None:
    config = AutopilotConfig(
        folder_path="/tmp/episodes",
        short_types=ShortTypeSelection(
            enable_hindi_recap=True,
            hindi_voice="hi_IN-pratham-medium",
            recap_duration_s=75.0,
        ),
    )
    specs = build_episode_short_specs(config, episode_index=1)
    hindi_spec = specs[0]

    gen_cfg = spec_to_generation_config(hindi_spec)
    assert gen_cfg.render_profile == "anime_recap"
    assert gen_cfg.narration_voice == "hi_IN-pratham-medium"
    assert gen_cfg.output_language == "hi"
    assert gen_cfg.source_audio_volume == 0.0
    assert gen_cfg.narration_audio_volume == 1.0


def test_orchestrator_initialization_and_registration(tmp_path: Path) -> None:
    # Setup test DB
    db_path = tmp_path / "test_autopilot.db"
    db = Database(db_path)
    db.migrate()
    queue = JobQueue(db)

    # Setup fake episode directory
    ep_dir = tmp_path / "episodes"
    ep_dir.mkdir()
    (ep_dir / "Episode 1.mp4").write_bytes(b"\x00" * 3_000_000)
    (ep_dir / "Episode 2.mp4").write_bytes(b"\x00" * 3_000_000)

    config = AutopilotConfig(
        folder_path=str(ep_dir),
        project_name="Doraemon Season 1 Autopilot",
    )

    orchestrator = AutopilotOrchestrator(db=db, queue=queue)
    state = orchestrator.initialize_run(config)

    assert state.status == "running"
    assert state.total_episodes == len(state.episodes)
    assert len(state.episodes) == 2
    assert state.current_episode_name == "Episode 1.mp4"

    # Register first episode as SourceVideo
    source_id = orchestrator.register_episode_source(
        state.project_id, state.episodes[0], subtitle_preference="english"
    )
    assert bool(source_id)
    assert len(source_id) == 32


def test_detect_and_match_subtitles(tmp_path: Path) -> None:
    from shorts_factory.subtitles.detect import (
        detect_subtitles_for_file,
        match_subtitle_track,
    )

    # 1. Create a video file with fake sidecar subtitle files
    video_file = tmp_path / "Attack on Titan S1E01.mkv"
    video_file.write_bytes(b"\x00" * 100_000)

    (tmp_path / "Attack on Titan S1E01.eng.srt").write_text(
        "1\n00:00:01,000 --> 00:00:04,000\nTo you, in 2000 years.\n"
    )
    (tmp_path / "Attack on Titan S1E01.hi.srt").write_text(
        "1\n00:00:01,000 --> 00:00:04,000\nतुमसे, २००० साल बाद।\n"
    )

    # Probed embedded tracks
    fake_media_info = {
        "subtitles": [
            {
                "stream_index": 2,
                "codec": "subrip",
                "language": "jpn",
                "title": "Japanese [Original]",
                "is_default": False,
                "is_forced": False,
            },
            {
                "stream_index": 3,
                "codec": "subrip",
                "language": "eng",
                "title": "English [Full Dialogue]",
                "is_default": True,
                "is_forced": False,
            },
        ]
    }

    tracks = detect_subtitles_for_file(video_file, media_info=fake_media_info)
    # Total tracks: 2 embedded (jpn, eng) + 2 sidecars (eng, hi) = 4 tracks
    assert len(tracks) == 4

    # Test preference matching: English
    en_match = match_subtitle_track(tracks, "english")
    assert en_match is not None
    assert en_match.language in ("en", "eng")

    # Test preference matching: Hindi
    hi_match = match_subtitle_track(tracks, "hindi")
    assert hi_match is not None
    assert hi_match.language in ("hi", "hin")

    # Test preference matching: First available
    first_match = match_subtitle_track(tracks, "first_available")
    assert first_match is not None
    assert first_match.id == tracks[0].id

    # Test preference matching: Force Whisper ASR
    asr_match = match_subtitle_track(tracks, "whisper_asr")
    assert asr_match is None

    # Test preference matching: Missing language (e.g. Russian) falls back to None (so system uses Whisper ASR)
    ru_match = match_subtitle_track(tracks, "russian")
    assert ru_match is None
