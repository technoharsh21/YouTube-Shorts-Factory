"""Tests for BGM Library, AI Scene Mood Matcher, and Anti-Copyright Dialogue Shield."""

from __future__ import annotations

from pathlib import Path

from shorts_factory.audio.bgm_library import BGMLibrary
from shorts_factory.audio.bgm_selector import infer_mood, resolve_bgm_track
from shorts_factory.audio.mix import MixConfig
from shorts_factory.generation import GenerationConfig


def test_bgm_library_list_tracks(tmp_path: Path):
    lib = BGMLibrary(storage_dir=tmp_path / "music")
    tracks = lib.list_tracks()
    assert len(tracks) >= 5
    ids = [t["id"] for t in tracks]
    assert "suspense_dark_drone" in ids
    assert "suspense_ticking_pulse" in ids
    assert "drama_melancholy_pad" in ids


def test_bgm_library_get_track(tmp_path: Path):
    lib = BGMLibrary(storage_dir=tmp_path / "music")
    t = lib.get_track("suspense_dark_drone")
    assert t is not None
    assert t.mood == "suspense"
    assert t.id == "suspense_dark_drone"


def test_bgm_library_procedural_fallback(tmp_path: Path):
    """When remote download fails or offline, procedural synthesis guarantees track generation."""
    lib = BGMLibrary(storage_dir=tmp_path / "music")
    path = lib.ensure_track_available("suspense_dark_drone")
    assert path.exists()
    assert path.stat().st_size > 0


def test_bgm_library_custom_upload(tmp_path: Path):
    lib = BGMLibrary(storage_dir=tmp_path / "music")
    fake_audio = b"FAKE_AUDIO_BYTES_TEST_STREAM"
    track = lib.add_custom_track(
        file_bytes=fake_audio, original_filename="my_epic_beat.mp3", title="My Epic Beat"
    )
    assert track.is_custom is True
    assert track.title == "My Epic Beat"
    resolved_path = lib.ensure_track_available(track.id)
    assert resolved_path.exists()
    assert resolved_path.read_bytes() == fake_audio

    # Verify custom tracks show up in list_tracks
    all_tracks = lib.list_tracks()
    custom_ids = [t["id"] for t in all_tracks if t.get("is_custom")]
    assert track.id in custom_ids


def test_bgm_selector_infer_mood():
    assert infer_mood(tone="suspense_mystery") == "suspense"
    assert infer_mood(tone="action_pulse") == "action"
    assert infer_mood(tone="story_drama") == "drama"
    assert infer_mood(tone="comedy_funny") == "comedy"
    assert infer_mood(tone="phonk_drift") == "phonk"
    assert infer_mood(tone="epic_heroic") == "epic"
    assert infer_mood(tone="chill_lofi") == "chill"
    assert (
        infer_mood(
            tone="viral_hook",
            candidate_data={"ai_evaluation": {"hook_rationale": "Cliffhanger and tension"}},
        )
        == "suspense"
    )
    assert (
        infer_mood(
            tone="viral_hook",
            candidate_data={"ai_evaluation": {"editorial_notes": "Fast fight sequence"}},
        )
        == "action"
    )
    assert (
        infer_mood(
            tone="viral_hook",
            candidate_data={"text": "Haha that is so funny, what a hilarious joke bro"},
        )
        == "comedy"
    )


def test_bgm_selector_resolve_track(tmp_path: Path):
    lib = BGMLibrary(storage_dir=tmp_path / "music")

    # Explicit track
    path, info = resolve_bgm_track("suspense_ticking_pulse", library=lib)
    assert info is not None
    assert info.id == "suspense_ticking_pulse"
    assert path is not None and path.exists()

    # Auto mode with suspense tone
    path2, info2 = resolve_bgm_track("auto", tone="suspense_mystery", library=lib)
    assert info2 is not None
    assert info2.mood == "suspense"
    assert path2 is not None and path2.exists()

    # Mute mode
    path_mute, info_mute = resolve_bgm_track("mute", library=lib)
    assert path_mute is None
    assert info_mute is None


def test_mix_config_anti_copyright_shield():
    cfg = MixConfig(anti_copyright_shield=True)
    assert cfg.anti_copyright_shield is True
    assert cfg.atempo_shift == 1.008

    cfg_off = MixConfig(anti_copyright_shield=False)
    assert cfg_off.anti_copyright_shield is False


def test_generation_config_shield_field():
    cfg = GenerationConfig(anti_copyright_shield=True, bgm_track="suspense_dark_drone")
    assert cfg.anti_copyright_shield is True
    assert cfg.bgm_track == "suspense_dark_drone"

    merged = cfg.merged_requirements({"other_key": 123})
    assert merged["anti_copyright_shield"] is True
    assert merged["bgm_track"] == "suspense_dark_drone"
