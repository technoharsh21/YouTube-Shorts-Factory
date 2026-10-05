"""FFmpeg service, hashing, and media-schema tests."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic import ValidationError

from shorts_factory.media.ffmpeg import FFmpegError, FFmpegService
from shorts_factory.media.hashing import sha256_file, stable_fingerprint
from shorts_factory.media.scenes import (
    RawScene,
    SceneError,
    build_scenes_document,
)
from shorts_factory.media.transcribe import (
    RawSegment,
    RawTranscription,
    RawWord,
    build_transcript_document,
)
from shorts_factory.media.transcript import TranscriptDocument


@pytest.fixture
def media(settings) -> FFmpegService:
    return FFmpegService.from_settings(settings)


# -- hashing ---------------------------------------------------------------

def test_sha256_file_matches_known(tmp_path: Path) -> None:
    f = tmp_path / "a.bin"
    f.write_bytes(b"abc")
    assert sha256_file(f) == (
        "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    )


def test_stable_fingerprint_deterministic_and_key_order_insensitive() -> None:
    a = stable_fingerprint({"m": "base", "d": "cpu"})
    b = stable_fingerprint({"d": "cpu", "m": "base"})
    c = stable_fingerprint({"m": "tiny", "d": "cpu"})
    assert a == b
    assert a != c


# -- ffmpeg service --------------------------------------------------------

def test_ffmpeg_available(media: FFmpegService) -> None:
    assert media.is_available()


def test_resolve_missing_tool_raises(media: FFmpegService) -> None:
    with pytest.raises(FFmpegError):
        media.resolve("definitely-not-a-real-binary")


def test_probe_parses_streams(media: FFmpegService, small_video: Path) -> None:
    info = media.probe(small_video)
    assert info.video is not None
    assert info.video.width == 320 and info.video.height == 240
    assert info.has_audio
    assert info.audio is not None and info.audio.sample_rate == 44100
    assert 1.5 < info.duration_s < 2.5
    d = info.to_dict()
    assert d["has_audio"] is True
    assert json.dumps(d)  # fully JSON-serializable


def test_probe_no_audio_flag(media: FFmpegService, silent_video: Path) -> None:
    info = media.probe(silent_video)
    assert not info.has_audio


def test_probe_rejects_garbage(media: FFmpegService, tmp_path: Path) -> None:
    junk = tmp_path / "junk.mp4"
    junk.write_bytes(b"this is not media" * 100)
    with pytest.raises(FFmpegError):
        media.probe(junk)


def test_extract_audio_format(media: FFmpegService, small_video: Path,
                              tmp_path: Path) -> None:
    out = tmp_path / "audio.wav"
    result = media.extract_audio(small_video, out)
    assert result == out
    header = out.read_bytes()[:12]
    assert header[:4] == b"RIFF" and header[8:12] == b"WAVE"
    # verify canonical format via ffprobe
    info = media.probe(out)
    assert info.audio is not None
    assert info.audio.sample_rate == 16000
    assert info.audio.channels == 1
    # no leftover temp files
    assert not list(tmp_path.glob("*.part"))


def test_extract_audio_error(media: FFmpegService, tmp_path: Path) -> None:
    junk = tmp_path / "junk.mp4"
    junk.write_bytes(b"nope")
    with pytest.raises(FFmpegError):
        media.extract_audio(junk, tmp_path / "out.wav")


# -- transcript schema -----------------------------------------------------

def _raw() -> RawTranscription:
    return RawTranscription(
        language="en",
        language_probability=0.98,
        duration_s=2.0,
        segments=[
            RawSegment(start=0.0, end=1.0, text=" hello",
                       words=[RawWord(0.0, 0.5, "hello")]),
            RawSegment(start=1.0, end=2.0, text=" world", words=[]),
        ],
    )


def test_build_transcript_document() -> None:
    doc = build_transcript_document(
        _raw(), source_sha256="a" * 64,
        provenance={"model": "base", "device": "cpu",
                    "compute_type": "int8", "word_timestamps": True,
                    "configured_language": ""},
    )
    assert doc.schema_version == 2
    assert [s.id for s in doc.segments] == ["seg_00000", "seg_00001"]
    assert doc.segments[0].words and doc.segments[1].words is None
    round = TranscriptDocument.model_validate(doc.to_json_dict())
    assert round.model_dump() == doc.model_dump()


def test_transcript_clamps_whisper_overshoot() -> None:
    """Regression (real e2e 2026-10-05): 5.952 s of audio, whisper reported
    final segment end 8.00 s. Overshoots clamp to the audio duration and the
    adjustment count is persisted; text is never touched."""
    raw = RawTranscription(
        language="en",
        language_probability=0.99,
        duration_s=5.952,
        segments=[
            RawSegment(start=0.0, end=4.0, text=" Hello there."),
            RawSegment(
                start=4.0, end=8.0, text=" The quick brown fox...",
                words=[RawWord(4.0, 7.5, "fox")],
            ),
            RawSegment(start=7.0, end=9.0, text=" phantom"),  # fully outside
        ],
    )
    doc = build_transcript_document(
        raw, source_sha256="d" * 64, provenance={"model": "base"},
    )
    assert len(doc.segments) == 2  # phantom segment dropped
    assert doc.segments[1].end == 5.952
    assert doc.segments[1].words and doc.segments[1].words[0].end == 5.952
    assert doc.segments[1].text == " The quick brown fox..."  # verbatim
    # seg_1 end + its word end + phantom segment dropped (start past audio)
    assert doc.timestamps_clamped == 3
    round = TranscriptDocument.model_validate(doc.to_json_dict())
    assert round.model_dump() == doc.model_dump()


def test_transcript_overshoot_without_duration_is_not_clamped() -> None:
    raw = RawTranscription(
        language="en", language_probability=1.0, duration_s=None,
        segments=[RawSegment(start=0.0, end=8.0, text=" x")],
    )
    doc = build_transcript_document(
        raw, source_sha256="e" * 64, provenance={"model": "base"},
    )
    assert doc.segments[0].end == 8.0  # nothing to clamp against, and the
    assert doc.source_duration_s is None  # None documents why


def test_transcript_persisted_invariant_rejects_overshoot() -> None:
    from shorts_factory.media.transcript import TranscriptSegment

    with pytest.raises(ValidationError):
        TranscriptDocument(
            source_sha256="f" * 64, created_at=datetime.now(UTC),
            source_duration_s=5.0,
            segments=[TranscriptSegment(id="s0", start=0.0, end=6.0, text="x")],
        )


def test_transcript_rejects_end_before_start() -> None:
    bad = RawTranscription(
        language="en", language_probability=1.0, duration_s=1.0,
        segments=[RawSegment(start=5.0, end=1.0, text="x")],
    )
    with pytest.raises(ValidationError):
        build_transcript_document(
            bad, source_sha256="b" * 64,
            provenance={"model": "base"})


def test_transcript_requires_full_sha() -> None:
    with pytest.raises(ValidationError):
        TranscriptDocument(source_sha256="short",
                           created_at=datetime.now(UTC), segments=[])


# -- scenes schema ---------------------------------------------------------

def test_build_scenes_document() -> None:
    raw = [RawScene(0.0, 1.0, 0, 30), RawScene(1.0, 2.0, 30, 60)]
    doc = build_scenes_document(
        raw, source_sha256="c" * 64, threshold=27.0, min_scene_len=15,
        source_duration_s=2.0,
    )
    assert len(doc.scenes) == 2
    assert doc.scenes[1].duration == pytest.approx(1.0)
    assert doc.to_json_dict()["schema_version"] == 1


def test_scene_detector_fingerprint_stable() -> None:
    from shorts_factory.media.scenes import PySceneDetectDetector

    a = PySceneDetectDetector(threshold=27.0, min_scene_len=15)
    b = PySceneDetectDetector(threshold=27.0, min_scene_len=15)
    c = PySceneDetectDetector(threshold=30.0, min_scene_len=15)
    assert a.config_fingerprint() == b.config_fingerprint()
    assert a.config_fingerprint() != c.config_fingerprint()


def test_scene_detect_garbage_raises(media: FFmpegService, tmp_path: Path) -> None:
    from shorts_factory.media.scenes import PySceneDetectDetector

    junk = tmp_path / "junk.mp4"
    junk.write_bytes(b"not a video")
    det = PySceneDetectDetector(threshold=27.0, min_scene_len=15)
    with pytest.raises(SceneError):
        det.detect(junk)
