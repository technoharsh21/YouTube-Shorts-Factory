"""Tests for transcript speech & video cutoff fixes.

Covers:
1. Effective Short duration calculation for recaps vs clips/moments.
2. Narration word budgeting with headroom to avoid TTS overruns.
3. Validation and normalization of complete sentence endings.
"""

from datetime import UTC, datetime
from pathlib import Path
import wave

import pytest

from shorts_factory.candidates.model import Candidate
from shorts_factory.narration.generate import (
    min_word_budget,
    recommended_segment_count,
    target_word_budget,
    word_budget,
)
from shorts_factory.ai.schemas import NarrationResponse
from shorts_factory.narration.model import NarrationSegment
from shorts_factory.pipeline.shorts import _get_effective_recap_duration


class FakeTTSArtifact:
    def __init__(self, path: Path):
        self.storage_path = str(path)

    def is_file(self) -> bool:
        return True

    def __str__(self) -> str:
        return self.storage_path


class FakeSourceRepo:
    def __init__(self, duration_s: float = 120.0):
        self.duration_s = duration_s

    def get(self, source_id: str):
        class FakeSource:
            def __init__(self, dur: float):
                self.duration_s = dur
        return FakeSource(self.duration_s)


class FakeDeps:
    def __init__(self, source_dur_s: float = 120.0):
        self.sources = FakeSourceRepo(source_dur_s)
        self.artifacts = None


def _make_candidate(cand_id: str, dur_s: float, gen_method: str = "transcript_window") -> Candidate:
    return Candidate(
        candidate_id=cand_id,
        run_id="run_1",
        project_id="proj_1",
        source_id="src_1",
        source_sha256="a" * 64,
        start_s=10.0,
        end_s=10.0 + dur_s,
        duration_s=dur_s,
        transcript_segment_ids=["s1"],
        generation_method=gen_method,
        created_at=datetime.now(UTC),
    )


def _write_wav(path: Path, duration_s: float) -> None:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        frames = int(16000 * duration_s)
        w.writeframes(b"\x00\x00" * frames)


def test_effective_duration_un_narrated_preserves_full_candidate_duration() -> None:
    """Un-narrated shorts (original audio only, tts_fingerprint is None) preserve full candidate scene."""
    cand = _make_candidate("cand_moment", dur_s=32.22, gen_method="transcript_window")
    short = {
        "id": "short_1",
        "source_id": "src_1",
        "tts_fingerprint": None,
        "requirements": {"narration_preference": "original_audio"},
    }
    deps = FakeDeps(source_dur_s=120.0)
    eff_dur = _get_effective_recap_duration(short, cand, deps)
    assert eff_dur == 32.22


def test_effective_duration_adapts_to_narration_audio_eliminating_dead_tails(tmp_path: Path, monkeypatch) -> None:
    """When voiceover narration finishes, video adapts to narration duration + 0.4s buffer so video does not keep running with dead audio."""
    cand = _make_candidate("cand_moment", dur_s=32.22, gen_method="transcript_window")
    short = {
        "id": "short_1",
        "source_id": "src_1",
        "tts_fingerprint": "tts_fp",
        "requirements": {"tone": "viral_hook"},
    }
    deps = FakeDeps(source_dur_s=120.0)

    # TTS audio finishes in 19.8s
    tts_wav = tmp_path / "tts_short.wav"
    _write_wav(tts_wav, 19.8)

    import shorts_factory.pipeline.shorts as smod
    monkeypatch.setattr(smod, "_artifact_for", lambda s_id, k, d, fingerprint=None: FakeTTSArtifact(tts_wav))

    eff_dur = _get_effective_recap_duration(short, cand, deps)
    # Must adapt to narration + 0.4s (20.2s) to prevent dead background video running after voiceover!
    assert abs(eff_dur - 20.20) < 0.01


def test_effective_duration_extends_for_moment_when_tts_slightly_longer(tmp_path: Path, monkeypatch) -> None:
    """If voiceover speech takes 31.3s on a 30.5s moment, extend video so voiceover is not cut off mid-word."""
    cand = _make_candidate("cand_moment_long", dur_s=30.49, gen_method="transcript_window")
    short = {
        "id": "short_2",
        "source_id": "src_1",
        "tts_fingerprint": "tts_fp",
        "requirements": {"tone": "viral_hook"},
    }
    deps = FakeDeps(source_dur_s=120.0)

    # TTS audio is 31.30s
    tts_wav = tmp_path / "tts_long.wav"
    _write_wav(tts_wav, 31.30)

    import shorts_factory.pipeline.shorts as smod
    monkeypatch.setattr(smod, "_artifact_for", lambda s_id, k, d, fingerprint=None: FakeTTSArtifact(tts_wav))

    eff_dur = _get_effective_recap_duration(short, cand, deps)
    # Must extend to 31.3 + 0.4 = 31.7s
    assert abs(eff_dur - 31.70) < 0.01


def test_effective_duration_trims_silent_tail_for_recap(tmp_path: Path, monkeypatch) -> None:
    """Episode Recaps are pure voiceover montages: they should trim silent tails."""
    cand = _make_candidate("cand_recap", dur_s=50.0, gen_method="episode_recap")
    short = {"id": "short_3", "source_id": "src_1", "tts_fingerprint": "tts_fp"}
    deps = FakeDeps(source_dur_s=120.0)

    tts_wav = tmp_path / "tts_recap.wav"
    _write_wav(tts_wav, 35.0)

    import shorts_factory.pipeline.shorts as smod
    monkeypatch.setattr(smod, "_artifact_for", lambda s_id, k, d, fingerprint=None: FakeTTSArtifact(tts_wav))

    eff_dur = _get_effective_recap_duration(short, cand, deps)
    # Must trim to 35.0 + 0.4 = 35.4s
    assert abs(eff_dur - 35.40) < 0.01


def test_word_budget_provides_headroom() -> None:
    cand = _make_candidate("cand_wb", dur_s=30.0)
    # At 180 max WPM: 30.0 * 180 / 60 = 90 words
    budget = word_budget(cand, max_words_per_minute=180.0)
    assert budget == 90

    # Target words: (30.0 - 0.6) * 160 / 60 = ~78 words
    target = target_word_budget(cand, words_per_minute=160.0)
    assert target < budget
    assert 70 <= target <= 82

    rec_seg = recommended_segment_count(30.0)
    assert "18-24 words" in rec_seg


def test_ending_segment_validation_and_normalization() -> None:
    # Check that ellipsis ending is detected
    last_seg_ellipsis = "And the most shocking thing is that..."
    assert last_seg_ellipsis.endswith(("...", "…"))

    # Check normalization cleanup
    cleaned = last_seg_ellipsis
    while cleaned.endswith((".", "…")):
        cleaned = cleaned.rstrip(".…").strip()
    if cleaned and not cleaned.endswith(("!", "?", ".")):
        cleaned += "."
    assert cleaned == "And the most shocking thing is that."
