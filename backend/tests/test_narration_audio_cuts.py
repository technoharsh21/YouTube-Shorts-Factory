"""Tests for trimming narration audio according to timeline_cuts."""

from __future__ import annotations

import urllib.error
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from shorts_factory.ai.providers import GeminiProvider, ProviderError
from shorts_factory.candidates.requirements import (
    ShortRequirements,
    TimelineCut,
    kept_intervals_for_cuts,
    normalize_timeline_cuts,
)
from shorts_factory.media.ffmpeg import FFmpegService
from shorts_factory.media.transcribe import RawSegment, RawTranscription, RawWord
from shorts_factory.models import Job
from shorts_factory.pipeline.shorts import _prepare_narration_audio, _wav_duration_s
from shorts_factory.pipeline.stages import (
    _kept_intervals_for_transcribe,
    _transcribe_kept_intervals,
)


def _write_silence_wav(path: Path, duration_s: float, sample_rate: int = 16000) -> Path:
    n_frames = int(duration_s * sample_rate)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(b"\x00\x00" * n_frames)
    return path


def test_kept_intervals_for_cuts_handles_single_and_multiple_cuts() -> None:
    cuts = normalize_timeline_cuts(
        [TimelineCut(start_s=600.0, end_s=5449.0, label="End")],
        source_duration_s=5449.48,
    )
    assert kept_intervals_for_cuts(cuts, 5449.48) == [(0.0, 600.0)]

    multi = normalize_timeline_cuts(
        [
            TimelineCut(start_s=0.0, end_s=10.0, label="Intro"),
            TimelineCut(start_s=50.0, end_s=70.0, label="Mid"),
            TimelineCut(start_s=100.0, end_s=120.0, label="Outro"),
        ],
        source_duration_s=120.0,
    )
    assert kept_intervals_for_cuts(multi, 120.0) == [(10.0, 50.0), (70.0, 100.0)]

    full = normalize_timeline_cuts([TimelineCut(start_s=0.0, end_s=120.0)], source_duration_s=120.0)
    assert kept_intervals_for_cuts(full, 120.0) == []


def test_ffmpeg_slice_kept_audio_single_and_multi_interval(tmp_path: Path) -> None:
    ffmpeg = FFmpegService()
    if not ffmpeg.is_available():
        pytest.skip("ffmpeg not available")

    src = _write_silence_wav(tmp_path / "full.wav", 6.0)
    out_single = ffmpeg.slice_kept_audio(src, tmp_path / "single.wav", [(0.0, 2.0)])
    assert abs(_wav_duration_s(out_single) - 2.0) < 0.05

    out_multi = ffmpeg.slice_kept_audio(src, tmp_path / "multi.wav", [(0.5, 1.5), (3.0, 4.5)])
    assert abs(_wav_duration_s(out_multi) - 2.5) < 0.05


@pytest.mark.parametrize("language", ["gu", "hi", "en"])
def test_prepare_narration_audio_trims_cuts_for_all_languages(
    tmp_path: Path, language: str
) -> None:
    ffmpeg = FFmpegService()
    if not ffmpeg.is_available():
        pytest.skip("ffmpeg not available")

    src = _write_silence_wav(tmp_path / "source.wav", 6.0)
    deps = SimpleNamespace(media=ffmpeg, sources=None)
    short = {"id": "short-1", "source_id": "src-1"}

    reqs = ShortRequirements(
        language=language,
        timeline_cuts=[TimelineCut(start_s=2.0, end_s=6.0, label="Rest")],
    )
    upload_path, tmp_dir = _prepare_narration_audio(src, short, reqs, deps)  # type: ignore[arg-type]
    assert upload_path is not None and upload_path != src
    assert tmp_dir is not None
    try:
        assert abs(_wav_duration_s(upload_path) - 2.0) < 0.05
    finally:
        tmp_dir.cleanup()
    assert not upload_path.exists()


def test_prepare_narration_audio_returns_original_when_no_cuts(tmp_path: Path) -> None:
    src = _write_silence_wav(tmp_path / "source.wav", 4.0)
    deps = SimpleNamespace(media=FFmpegService(), sources=None)
    short = {"id": "short-1", "source_id": "src-1"}
    reqs = ShortRequirements(language="hi")

    upload_path, tmp_dir = _prepare_narration_audio(src, short, reqs, deps)  # type: ignore[arg-type]
    assert upload_path == src
    assert tmp_dir is None


def test_uploaded_audio_surfaces_url_error_reason(tmp_path: Path) -> None:
    wav = _write_silence_wav(tmp_path / "clip.wav", 1.0)
    provider = GeminiProvider(api_key="test-key", model="gemini-2.5-flash")

    with patch("urllib.request.urlopen", side_effect=urllib.error.URLError("connection reset")):
        with pytest.raises(ProviderError, match="URLError: connection reset"):
            with provider.uploaded_audio(wav):
                pass


def test_transcribe_kept_intervals_slices_and_offsets_timestamps(tmp_path: Path) -> None:
    ffmpeg = FFmpegService()
    if not ffmpeg.is_available():
        pytest.skip("ffmpeg not available")

    src = _write_silence_wav(tmp_path / "full.wav", 6.0)
    seen_durations: list[float] = []

    class FakeTranscriber:
        def transcribe(self, audio_path: Path, language: str | None = None) -> RawTranscription:
            dur = _wav_duration_s(audio_path)
            seen_durations.append(round(dur, 2))
            return RawTranscription(
                language=language or "gu",
                language_probability=0.99,
                duration_s=dur,
                segments=[
                    RawSegment(
                        start=0.2,
                        end=0.8,
                        text="hello",
                        words=[RawWord(start=0.2, end=0.5, word="hello")],
                    )
                ],
            )

    raw = _transcribe_kept_intervals(
        FakeTranscriber(),
        src,
        [(1.0, 2.0), (4.0, 5.5)],
        "gu",
        6.0,
        ffmpeg,
    )
    assert seen_durations == [1.0, 1.5]
    assert len(raw.segments) == 2
    assert (raw.segments[0].start, raw.segments[0].end) == (1.2, 1.8)
    assert (raw.segments[0].words[0].start, raw.segments[0].words[0].end) == (1.2, 1.5)
    assert (raw.segments[1].start, raw.segments[1].end) == (4.2, 4.8)


def test_kept_intervals_for_transcribe_reads_job_cuts() -> None:
    job = SimpleNamespace(
        id="j1",
        project_id="p1",
        type="transcribe",
        input={"timeline_cuts": [{"start_s": 600.0, "end_s": 5449.0}]},
    )
    src = SimpleNamespace(duration_s=5449.48)
    deps = SimpleNamespace(sources=SimpleNamespace())
    assert _kept_intervals_for_transcribe(job, "s1", "p1", src, deps) == [(0.0, 600.0)]  # type: ignore[arg-type]
