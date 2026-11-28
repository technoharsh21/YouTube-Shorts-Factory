"""The Core renderer must select converted sound, never blend in source speech."""

from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest

from shorts_factory.core.style import CoreStyle
from shorts_factory.core.voice import convert_core_moment
from shorts_factory.media.ffmpeg import FFmpegService
from shorts_factory.render.core import CoreMoment, render_core


class MediaStub:
    ffmpeg_path = "ffmpeg"

    def __init__(self) -> None:
        self.args: list[str] = []

    def probe(self, path: Path) -> SimpleNamespace:
        return SimpleNamespace(video=object(), audio=object(), duration_s=20)

    def run(self, exe: str, args: list[str], timeout_s: float) -> None:
        self.args = args


def test_converted_core_moment_uses_converted_audio_input(tmp_path: Path) -> None:
    media = MediaStub()
    audio = tmp_path / "new-voice.wav"
    render_core(
        cast(FFmpegService, media), [CoreMoment(tmp_path / "source.mp4", 2, 7, audio)], "CORE",
        tmp_path / "output.mp4", style=CoreStyle(),
    )
    filters = media.args[media.args.index("-filter_complex") + 1]
    assert str(audio) in media.args
    assert "[1:a]asetpts=PTS-STARTPTS" in filters
    assert "[0:a]asetpts=PTS-STARTPTS" not in filters
    assert CoreStyle().voice == "original"


def test_original_audio_option_keeps_source_audio(tmp_path: Path) -> None:
    media = MediaStub()
    render_core(
        cast(FFmpegService, media), [CoreMoment(tmp_path / "source.mp4", 2, 7)], "CORE",
        tmp_path / "output.mp4", style=CoreStyle(voice="original"),
    )
    filters = media.args[media.args.index("-filter_complex") + 1]
    assert "[0:a]asetpts=PTS-STARTPTS" in filters
    assert CoreStyle(voice="original").voice == "original"


def test_multiple_converted_moments_keep_transition_input_separate(tmp_path: Path) -> None:
    media = MediaStub()
    render_core(
        cast(FFmpegService, media), [
            CoreMoment(tmp_path / "source1.mp4", 2, 7, tmp_path / "voice1.wav"),
            CoreMoment(tmp_path / "source2.mp4", 9, 13, tmp_path / "voice2.wav"),
        ], "CORE", tmp_path / "output.mp4", cue_path=tmp_path / "buzz.wav",
        style=CoreStyle(),
    )
    filters = media.args[media.args.index("-filter_complex") + 1]
    assert "[2:a]asetpts=PTS-STARTPTS" in filters
    assert "[3:a]asetpts=PTS-STARTPTS" in filters
    assert "[4:a]atrim=duration=0.6" in filters


def test_missing_model_fails_instead_of_using_original_audio(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="Caleb voice files are missing"):
        convert_core_moment(
            cast(FFmpegService, MediaStub()),
            CoreMoment(tmp_path / "source.mp4", 0, 5), tmp_path / "converted.wav",
            tmp_path / "missing", tmp_path / "python",
        )
