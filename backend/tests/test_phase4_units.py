"""Phase 4 unit tests — isolated components, no I/O."""

from __future__ import annotations

import dataclasses
import json
import subprocess
import wave
from datetime import UTC, datetime
from pathlib import Path

import pytest

from shorts_factory.audio.mix import MixConfig, MixError, compose_audio
from shorts_factory.candidates.model import Candidate
from shorts_factory.candidates.requirements import ShortRequirements
from shorts_factory.media.ffmpeg import FFmpegService
from shorts_factory.media.hashing import stable_fingerprint
from shorts_factory.narration.generate import (
    disabled_narration,
    generate_narration,
)
from shorts_factory.narration.model import (
    NarrationScript,
    NarrationSegment,
    count_words,
)
from shorts_factory.narration.timing import TimingError, apply_timing, estimate_duration_s
from shorts_factory.render.vertical import (
    RenderConfig,
    RenderError,
    validate_render,
)
from shorts_factory.tts.engine import (
    MockTTS,
    TTSConfig,
    inspect_wav,
    make_tts,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def make_candidate(
    cid: str = "cand_test_001",
    duration_s: float = 8.0,
    text: str = "This is a sample candidate transcript.",
) -> Candidate:
    """Minimal Candidate for unit tests."""
    return Candidate(
        candidate_id=cid,
        run_id="run_001",
        project_id="proj_001",
        source_id="src_001",
        source_sha256="a" * 64,
        start_s=0.0,
        end_s=duration_s,
        duration_s=duration_s,
        transcript_segment_ids=["seg_1"],
        text=text,
        generation_method="transcript_window",
        generation_config={},
        source_analysis_version={},
        created_at=datetime(2024, 1, 1, tzinfo=UTC),
    )


class DummyFFmpeg:
    """FFmpegService that records calls instead of running ffmpeg."""

    ffmpeg_path = "ffmpeg"
    ffprobe_path = "ffprobe"

    def __init__(self) -> None:
        self.calls: list[tuple[str, list[str]]] = []

    def run(
        self, exe: str, args: list[str], timeout_s: float
    ) -> subprocess.CompletedProcess[str]:
        self.calls.append((exe, args))
        # Pretend success: write a stub output file at the final path so
        # callers' post-run existence checks pass.
        out_path = Path(args[-1])
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(b"stub-output")
        return subprocess.CompletedProcess(args=[exe] + args, returncode=0, stdout="", stderr="")

    def probe(self, path: Path):
        raise NotImplementedError("DummyFFmpeg does not probe")


# ---------------------------------------------------------------------------
# count_words
# ---------------------------------------------------------------------------

class TestCountWords:
    def test_basic(self):
        assert count_words("hello world") == 2

    def test_empty(self):
        assert count_words("") == 0

    def test_punctuation_kept(self):
        assert count_words("Hello, world! How are you?") == 5

    def test_multiline(self):
        text = "line one\nline two\n\nline three"
        assert count_words(text) == 6


# ---------------------------------------------------------------------------
# estimate_duration_s
# ---------------------------------------------------------------------------

class TestEstimateDuration:
    def test_basic(self):
        # 30 words at 150 wpm = 12 seconds
        assert estimate_duration_s(30, 150.0) == pytest.approx(12.0, abs=0.1)

    def test_zero_wpm_raises(self):
        with pytest.raises(ValueError, match="positive"):
            estimate_duration_s(10, 0.0)


# ---------------------------------------------------------------------------
# apply_timing
# ---------------------------------------------------------------------------

class TestApplyTiming:
    def _mkseg(self, sid: str, text: str) -> NarrationSegment:
        return NarrationSegment(
            segment_id=sid,
            text=text,
            role="hook",
            relative_start_s=0.0,
            relative_end_s=0.0,
            word_count=0,
        )

    def _script(self, segments: list[NarrationSegment], duration_s: float = 8.0) -> NarrationScript:
        return NarrationScript(
            script_id="s1",
            candidate_id="c1",
            project_id="p1",
            source_id="src1",
            language="en",
            narration_disabled=False,
            segments=segments,
            estimated_duration_s=0.0,
            candidate_duration_s=duration_s,
        )

    def test_disabled_passthrough(self):
        s = NarrationScript(
            script_id="s1",
            candidate_id="c1",
            project_id="p1",
            source_id="src1",
            language="en",
            narration_disabled=True,
            segments=[],
            estimated_duration_s=0.0,
            candidate_duration_s=10.0,
            origin="disabled",
        )
        result = apply_timing(s, words_per_minute=150.0, segment_gap_s=0.3,
                              max_words_per_minute=190.0)
        assert result.narration_disabled is True

    def test_no_segments_raises(self):
        # Valid script, then strip segments via model_copy (bypasses
        # construction validation) to hit apply_timing's empty guard.
        seg = self._mkseg("m1", "one two three")
        s = self._script([seg], duration_s=8.0).model_copy(
            update={"segments": []})
        with pytest.raises(TimingError, match="no segments"):
            apply_timing(s, words_per_minute=150.0, segment_gap_s=0.3, max_words_per_minute=190.0)

    def test_fits_at_normal_rate(self):
        # 8 words at 150 wpm = 3.2s, gap=0.3s → 3.5s, well under 8s
        seg = self._mkseg("m1", "one two three four five six seven eight")
        s = self._script([seg], duration_s=8.0)
        result = apply_timing(s, words_per_minute=150.0, segment_gap_s=0.3,
                              max_words_per_minute=190.0)
        assert result.words_per_minute == 150.0
        assert result.segments[0].relative_start_s == 0.0
        assert result.segments[0].relative_end_s > 0

    def test_timing_error_too_long(self):
        # 1000 words at 150 wpm = 400s, far over 5s window
        words = " ".join(["word"] * 200)
        seg = self._mkseg("m1", words)
        s = self._script([seg], duration_s=5.0)
        with pytest.raises(TimingError, match="too long"):
            apply_timing(s, words_per_minute=150.0, segment_gap_s=0.3, max_words_per_minute=190.0)

    def test_gap_compressed_before_rate(self):
        # 14 words = 5.6s at 150 wpm; with gap 0.3 → 5.9s > 5.7s window.
        # Tightening compresses the gap FIRST (rate stays at 150).
        seg1 = self._mkseg("m1", " ".join(["w"] * 7))
        seg2 = self._mkseg("m2", " ".join(["w"] * 7))
        s = self._script([seg1, seg2], duration_s=5.7)
        result = apply_timing(s, words_per_minute=150.0, segment_gap_s=0.3,
                              max_words_per_minute=190.0)
        assert result.words_per_minute == 150.0  # rate untouched
        assert result.estimated_duration_s <= 5.7 + 1e-9  # gap dropped to 0

    def test_rate_raised_when_gap_zero_insufficient(self):
        # 16 words = 6.4s at 150 wpm even with gap 0 → raises to 190 wpm.
        seg1 = self._mkseg("m1", " ".join(["w"] * 8))
        seg2 = self._mkseg("m2", " ".join(["w"] * 8))
        s = self._script([seg1, seg2], duration_s=6.0)
        result = apply_timing(s, words_per_minute=150.0, segment_gap_s=0.3,
                              max_words_per_minute=190.0)
        assert result.words_per_minute == 190.0
        assert result.estimated_duration_s <= 6.0 + 1e-9


# ---------------------------------------------------------------------------
# NarrationScript model
# ---------------------------------------------------------------------------

class TestNarrationScript:
    def test_disabled_requires_no_segments(self):
        s = NarrationScript(
            script_id="s1",
            candidate_id="c1",
            project_id="p1",
            source_id="src1",
            language="en",
            narration_disabled=True,
            segments=[],
            estimated_duration_s=0.0,
            candidate_duration_s=10.0,
            origin="disabled",
        )
        assert s.narration_disabled is True
        assert s.full_text == ""

    def test_disabled_with_segments_rejected(self):
        seg = NarrationSegment(
            segment_id="m1", text="hello", role="hook",
            relative_start_s=0.0, relative_end_s=1.0, word_count=1,
        )
        with pytest.raises(ValueError, match="carry no text"):
            NarrationScript(
                script_id="s1",
                candidate_id="c1",
                project_id="p1",
                source_id="src1",
                language="en",
                narration_disabled=True,
                segments=[seg],
                estimated_duration_s=1.0,
                candidate_duration_s=10.0,
                origin="disabled",
            )

    def test_word_count_recomputed(self):
        seg = NarrationSegment(
            segment_id="m1", text="hello world", role="hook",
            relative_start_s=0.0, relative_end_s=1.0, word_count=2,
        )
        s = NarrationScript(
            script_id="s1",
            candidate_id="c1",
            project_id="p1",
            source_id="src1",
            language="en",
            narration_disabled=False,
            segments=[seg],
            full_text="hello world",
            estimated_duration_s=1.0,
            candidate_duration_s=10.0,
            word_count=2,
            origin="generated",
        )
        assert s.recomputed_word_count() == 2

    def test_full_text_from_segments(self):
        seg1 = NarrationSegment(
            segment_id="m1", text="hello", role="hook",
            relative_start_s=0.0, relative_end_s=0.5, word_count=1,
        )
        seg2 = NarrationSegment(
            segment_id="m2", text="world", role="commentary",
            relative_start_s=0.5, relative_end_s=1.0, word_count=1,
        )
        s = NarrationScript(
            script_id="s1",
            candidate_id="c1",
            project_id="p1",
            source_id="src1",
            language="en",
            narration_disabled=False,
            segments=[seg1, seg2],
            full_text="hello world",
            estimated_duration_s=1.0,
            candidate_duration_s=10.0,
            word_count=2,
            origin="generated",
        )
        assert s.recomputed_text() == "hello world"


# ---------------------------------------------------------------------------
# generate_narration + MockProvider
# ---------------------------------------------------------------------------

class StubProvider:
    """Provider that always returns a valid narration matching the word budget."""

    name = "stub"

    def complete(self, system: str, user: str) -> str:
        import re
        # The prompt template also contains an example candidate_id — the
        # real payload is the LAST occurrence.
        matches = re.findall(r'"candidate_id"\s*:\s*"([^"]+)"', user)
        cid = next((m for m in reversed(matches) if "<" not in m), "")
        m2 = re.search(r'"max_words"\s*:\s*(\d+)', user)
        max_words = int(m2.group(1)) if m2 else 40
        segments = []
        used = 0
        for i, role in enumerate(["hook", "commentary"], start=1):
            text = f"Segment {i} of mock narration."
            w = len(text.split())
            if segments and used + w > max_words:
                break
            segments.append({"segment_id": f"s{i}", "role": role, "text": text})
            used += w
        return json.dumps({
            "candidate_id": cid,
            "segments": segments,
            "notes": "stub provider narration",
        })


class TestGenerateNarration:
    def test_produces_valid_script(self):
        cand = make_candidate(duration_s=8.0)
        reqs = ShortRequirements.model_validate({})
        outcome = generate_narration(
            cand, reqs, StubProvider(),
            provider_model="stub",
            max_retries=1,
            words_per_minute=150.0,
            max_words_per_minute=190.0,
            segment_gap_s=0.3,
        )
        assert outcome.error is None
        assert outcome.script is not None
        assert outcome.script.origin == "generated"
        assert outcome.script.narration_disabled is False
        assert outcome.script.candidate_id == cand.candidate_id

    def test_word_count_recomputed_not_trusted(self):
        cand = make_candidate(duration_s=8.0)
        reqs = ShortRequirements.model_validate({})
        outcome = generate_narration(
            cand, reqs, StubProvider(),
            provider_model="stub",
            max_retries=1,
            words_per_minute=150.0,
            max_words_per_minute=190.0,
            segment_gap_s=0.3,
        )
        # word_count must equal sum of per-segment counts, not whatever model said.
        expected = sum(count_words(s.text) for s in outcome.script.segments)
        assert outcome.script.word_count == expected

    def test_metadata_fields_set(self):
        cand = make_candidate(duration_s=8.0)
        reqs = ShortRequirements.model_validate({})
        outcome = generate_narration(
            cand, reqs, StubProvider(),
            provider_model="stub-model",
            max_retries=1,
            words_per_minute=150.0,
            max_words_per_minute=190.0,
            segment_gap_s=0.3,
        )
        assert outcome.metadata["provider"] == "stub"
        assert outcome.metadata["model"] == "stub-model"
        assert "prompt_id" in outcome.metadata


class TestWordBudgetEnforcement:
    """The prompt states a word budget and validation ENFORCES it (Phase Core):
    an overlong script is retried with feedback instead of sailing through to
    fail at the timing stage after other stages already ran."""

    @staticmethod
    def _cid(user: str) -> str:
        import re
        matches = re.findall(r'"candidate_id"\s*:\s*"([^"]+)"', user)
        return next((m for m in reversed(matches) if "<" not in m), "")

    class _AlwaysOverlong:
        name = "overlong"

        def __init__(self, cid_fn):
            self._cid_fn = cid_fn
            self.calls = 0

        def complete(self, system: str, user: str) -> str:
            self.calls += 1
            return json.dumps({
                "candidate_id": self._cid_fn(user),
                "segments": [{
                    "segment_id": "s1", "role": "hook",
                    # 100 words — far over any short-window budget.
                    "text": " ".join(f"word{i}" for i in range(100)),
                }],
            })

    class _OverlongThenFit:
        name = "overlong-then-fit"

        def __init__(self, cid_fn):
            self._cid_fn = cid_fn
            self.calls = 0

        def complete(self, system: str, user: str) -> str:
            self.calls += 1
            failed_before = "FAILED validation" in user
            text = (
                "A tight hook. Then the payoff."
                if failed_before
                else " ".join(f"word{i}" for i in range(100))
            )
            return json.dumps({
                "candidate_id": self._cid_fn(user),
                "segments": [{"segment_id": "s1", "role": "hook", "text": text}],
            })

    def test_overlong_always_fails_at_narrate_not_timing(self):
        cand = make_candidate(duration_s=8.0)  # budget = ceil(8*190/60) = 26
        reqs = ShortRequirements.model_validate({})
        provider = self._AlwaysOverlong(self._cid_fn)
        outcome = generate_narration(
            cand, reqs, provider, provider_model="x", max_retries=1,
        )
        assert provider.calls == 2  # initial + one retry with feedback
        assert outcome.script is None
        assert outcome.error is not None
        assert "too long" in outcome.error

    def test_overlong_retried_with_feedback_then_accepted(self):
        cand = make_candidate(duration_s=8.0)
        reqs = ShortRequirements.model_validate({})
        provider = self._OverlongThenFit(self._cid_fn)
        outcome = generate_narration(
            cand, reqs, provider, provider_model="x", max_retries=2,
        )
        assert outcome.error is None
        assert outcome.script is not None
        assert outcome.attempts == 2
        assert outcome.script.word_count <= 26

    _cid_fn = _cid


class TestDisabledNarration:
    def test_returns_disabled_script(self):
        cand = make_candidate(duration_s=8.0)
        reqs = ShortRequirements.model_validate({})
        script = disabled_narration(cand, reqs)
        assert script.narration_disabled is True
        assert script.origin == "disabled"
        assert script.full_text == ""
        assert script.segments == []


# ---------------------------------------------------------------------------
# TTSConfig
# ---------------------------------------------------------------------------

class TestTTSConfig:
    def test_fingerprint_stable(self):
        cfg1 = TTSConfig(provider="piper", executable="piper", model=Path("/model.onnx"))
        cfg2 = TTSConfig(provider="piper", executable="piper", model=Path("/model.onnx"))
        fp1 = cfg1.fingerprint("hello world")
        fp2 = cfg2.fingerprint("hello world")
        assert fp1 == fp2

    def test_different_text_different_fingerprint(self):
        cfg = TTSConfig(provider="piper", executable="piper")
        fp1 = cfg.fingerprint("hello")
        fp2 = cfg.fingerprint("hello world")
        assert fp1 != fp2

    def test_different_config_different_fingerprint(self):
        cfg1 = TTSConfig(provider="piper", executable="piper", length_scale=1.0)
        cfg2 = TTSConfig(provider="piper", executable="piper", length_scale=0.8)
        fp1 = cfg1.fingerprint("hello world")
        fp2 = cfg2.fingerprint("hello world")
        assert fp1 != fp2


class TestPiperTTS:
    def test_missing_exe_raises_tts_error(self, tmp_path: Path):
        from shorts_factory.tts.engine import PiperTTS
        adapter = PiperTTS()
        cfg = TTSConfig(provider="piper", executable="nonexistent-piper-xyz")
        out = tmp_path / "out.wav"
        with pytest.raises(Exception, match="not found"):
            adapter.synthesize("hello", out, cfg)

    def test_text_written_to_file_not_argv(self, tmp_path: Path, monkeypatch):
        """Narration text must reach piper via an input FILE, never argv.

        Shell metacharacters in the text prove injection is impossible:
        argv only ever contains paths and flags.
        """
        import shutil

        from shorts_factory.tts.engine import PiperTTS
        captured: list[list[str]] = []

        def fake_run(cmd, **kw):
            captured.append(list(cmd))
            wav_path = Path(cmd[cmd.index("-f") + 1])
            with wave.open(str(wav_path), "wb") as wav:
                wav.setnchannels(1)
                wav.setsampwidth(2)
                wav.setframerate(22050)
                wav.writeframes(b"\x00\x00" * 2205)
            return subprocess.CompletedProcess(
                args=cmd, returncode=0, stdout="", stderr="")

        monkeypatch.setattr(subprocess, "run", fake_run)
        monkeypatch.setattr(shutil, "which", lambda x: "/fake/piper")

        model = tmp_path / "model.onnx"
        model.write_text("fake model")
        adapter = PiperTTS()
        cfg = TTSConfig(provider="piper", executable="piper", model=model)
        out = tmp_path / "out.wav"
        dangerous = '$(rm -rf /) `id` ; echo pwned > /tmp/pwn "quote" \'squote\''
        adapter.synthesize(dangerous, out, cfg)

        assert out.is_file()
        assert captured, "piper was never invoked"
        argv_text = " ".join(captured[0])
        for fragment in ("rm -rf", "echo pwned", "`id`", "$(rm"):
            assert fragment not in argv_text
        # The dangerous text went into the input file, which is cleaned up
        assert not out.with_suffix(".wav.txt").exists()


class TestMockTTS:
    def test_produces_valid_wav(self, tmp_path: Path):
        adapter = MockTTS()
        cfg = TTSConfig(provider="mock", executable="mock", length_scale=1.0)
        out = tmp_path / "mock.wav"
        adapter.synthesize("hello world from the mock tts", out, cfg)
        assert out.is_file()
        assert out.stat().st_size > 0
        # Inspect the WAV
        dur = inspect_wav(out)
        assert dur > 0

    def test_uses_length_scale(self, tmp_path: Path):
        adapter = MockTTS()
        cfg = TTSConfig(provider="mock", executable="mock", length_scale=2.0)
        out = tmp_path / "slow.wav"
        adapter.synthesize("a b c d e f g h", out, cfg)
        dur = inspect_wav(out)
        # 8 words at 75 wpm (150/2) = 6.4s
        assert dur >= 6.0


class TestMakeTTS:
    def test_piper(self):
        adapter = make_tts("piper")
        assert adapter.name == "piper"

    def test_mock(self):
        adapter = make_tts("mock")
        assert adapter.name == "mock"

    def test_unknown_raises(self):
        with pytest.raises(Exception, match="unknown"):
            make_tts("nonexistent")


# ---------------------------------------------------------------------------
# MixConfig
# ---------------------------------------------------------------------------

class TestMixConfig:
    def test_default_volumes(self):
        cfg = MixConfig()
        assert cfg.source_volume == 0.06
        assert cfg.narration_volume == 1.0

    def test_frozen(self):
        cfg = MixConfig()
        with pytest.raises(dataclasses.FrozenInstanceError):
            cfg.source_volume = 0.1  # type: ignore[misc]


# ---------------------------------------------------------------------------
# compose_audio
# ---------------------------------------------------------------------------

class TestComposeAudio:
    def test_narration_only(self, tmp_path: Path):
        """No source audio: narration WAV alone is valid."""
        src = tmp_path / "noaudio.mp4"
        # Use ffmpeg to create a video-only file
        subprocess.run(
            ["ffmpeg", "-y", "-f", "lavfi", "-i", "color=c=black:s=64x64:d=1",
             "-c:v", "mpeg4", str(src)],
            capture_output=True, check=True)
        nar = tmp_path / "narration.wav"
        with wave.open(str(nar), "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(22050)
            wav.writeframes(b"\x00" * 8820)  # 0.2s

        ffmpeg = DummyFFmpeg()
        out = tmp_path / "mix.wav"
        compose_audio(
            ffmpeg, source_path=src, start_s=0.0, end_s=1.0,
            source_has_audio=False, narration_wav=nar, out_path=out,
        )
        assert len(ffmpeg.calls) == 1
        args = ffmpeg.calls[0][1]
        # No source audio stream, so no volume filter for source
        assert "-filter_complex" in args

    def test_narration_plus_source(self, tmp_path: Path):
        """Source audio + narration: both volumes applied."""
        src = tmp_path / "withaudio.mp4"
        subprocess.run(
            ["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=f=440:d=1",
             "-f", "lavfi", "-i", "color=c=black:s=64x64:d=1",
             "-c:a", "aac", "-shortest", str(src)],
            capture_output=True, check=True)
        nar = tmp_path / "narration.wav"
        with wave.open(str(nar), "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(22050)
            wav.writeframes(b"\x00" * 8820)

        ffmpeg = DummyFFmpeg()
        out = tmp_path / "mix.wav"
        compose_audio(
            ffmpeg, source_path=src, start_s=0.0, end_s=1.0,
            source_has_audio=True, narration_wav=nar, out_path=out,
        )
        args = ffmpeg.calls[0][1]
        assert "volume=0.0600" in "".join(args)
        assert "volume=1.0000" in "".join(args)

    def test_both_missing_raises(self, tmp_path: Path):
        """Nothing to mix: raises MixError."""
        src = tmp_path / "noaudio.mp4"
        subprocess.run(
            ["ffmpeg", "-y", "-f", "lavfi", "-i", "color=c=black:s=64x64:d=1",
             "-c:v", "mpeg4", str(src)],
            capture_output=True, check=True)
        ffmpeg = DummyFFmpeg()
        out = tmp_path / "mix.wav"
        with pytest.raises(MixError, match="nothing to mix"):
            compose_audio(
                ffmpeg, source_path=src, start_s=0.0, end_s=1.0,
                source_has_audio=False, narration_wav=None, out_path=out,
            )


# ---------------------------------------------------------------------------
# RenderConfig
# ---------------------------------------------------------------------------

class TestRenderConfig:
    def test_fingerprint_cpu(self):
        cfg = RenderConfig()
        fp = cfg.fingerprint()
        assert len(fp) == 64  # sha256 hex

    def test_fingerprint_nvenc_different(self):
        cfg_cpu = RenderConfig(encoder="cpu")
        cfg_nv = RenderConfig(encoder="nvenc")
        assert cfg_cpu.fingerprint() != cfg_nv.fingerprint()

    def test_video_args_cpu(self):
        cfg = RenderConfig(encoder="cpu", crf=18, preset="slow")
        args = cfg.video_args()
        assert "libx264" in args
        assert "-crf" in args
        assert "18" in args
        assert "slow" in args

    def test_video_args_nvenc(self):
        cfg = RenderConfig(encoder="nvenc", crf=23)
        args = cfg.video_args()
        assert "h264_nvenc" in args
        assert "-cq" in args
        assert "23" in args


# ---------------------------------------------------------------------------
# validate_render
# ---------------------------------------------------------------------------

class TestValidateRender:
    def test_missing_video_raises(self, tmp_path: Path):
        """Video-less file fails validation."""
        # Create an audio-only MP3
        mp3 = tmp_path / "audio.mp3"
        subprocess.run(
            ["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=f=440:d=1",
             "-q:a", "0", str(mp3)],
            capture_output=True, check=True)
        cfg = RenderConfig()
        real_ff = FFmpegService()
        with pytest.raises(RenderError, match="no video stream"):
            validate_render(
                real_ff, path=mp3, cfg=cfg,
                expected_duration_s=1.0, expect_audio=True,
            )

    def test_silent_render_passes_without_audio(self, tmp_path: Path, silent_video: Path):
        """Render of a silent source validates with expect_audio=False."""
        from shorts_factory.render.vertical import render_vertical
        real_ff = FFmpegService()
        cfg = RenderConfig(width=270, height=480, fps=15, crf=30,
                           preset="ultrafast", gblur_sigma=5.0)
        out = tmp_path / "silent_short.mp4"
        render_vertical(real_ff, source_path=silent_video, start_s=0.0,
                        end_s=1.0, audio_wav=None, out_path=out, cfg=cfg)
        info = validate_render(real_ff, path=out, cfg=cfg,
                               expected_duration_s=1.0, expect_audio=False)
        assert info.video is not None
        assert info.audio is None


# ---------------------------------------------------------------------------
# Stable fingerprint
# ---------------------------------------------------------------------------

class TestStableFingerprint:
    def test_same_input_same_output(self):
        d = {"a": 1, "b": "hello"}
        fp1 = stable_fingerprint(d)
        fp2 = stable_fingerprint(d)
        assert fp1 == fp2

    def test_different_key_order_same(self):
        d1 = {"a": 1, "b": 2}
        d2 = {"b": 2, "a": 1}
        assert stable_fingerprint(d1) == stable_fingerprint(d2)

    def test_different_value_different(self):
        d1 = {"a": 1}
        d2 = {"a": 2}
        assert stable_fingerprint(d1) != stable_fingerprint(d2)


# ---------------------------------------------------------------------------
# Narration Segment Roles and Aliases
# ---------------------------------------------------------------------------

class TestNarrationRoles:
    def test_escalation_role_valid(self):
        from shorts_factory.ai.schemas import NarrationResponseSegment
        seg = NarrationResponseSegment(
            segment_id="seg1",
            role="escalation",
            text="The greed began to show.",
        )
        assert seg.role == "escalation"

        domain_seg = NarrationSegment(
            segment_id="seg1",
            role="escalation",
            text="The greed began to show.",
        )
        assert domain_seg.role == "escalation"

    def test_role_aliases_normalization(self):
        from shorts_factory.ai.schemas import NarrationResponseSegment
        seg = NarrationResponseSegment(
            segment_id="seg2",
            role="body",
            text="They took more than agreed.",
        )
        assert seg.role == "commentary"

        seg_clues = NarrationResponseSegment(
            segment_id="seg3",
            role="clues",
            text="Strange details were everywhere.",
        )
        assert seg_clues.role == "escalation"

        seg_twist = NarrationResponseSegment(
            segment_id="seg4",
            role="twist",
            text="Then the alarm tripped.",
        )
        assert seg_twist.role == "payoff"

        domain_seg = NarrationSegment(
            segment_id="seg5",
            role="intro",
            text="Wait until you see this.",
        )
        assert domain_seg.role == "hook"

