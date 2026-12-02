from __future__ import annotations

import io
import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

from shorts_factory.config import Settings
from shorts_factory.media import transcribe as transcribe_module
from shorts_factory.media.transcribe import (
    FasterWhisperTranscriber,
    Qwen3ASRTranscriber,
    _qwen_language,
    _QwenBridge,
    make_transcriber,
)


def test_faster_whisper_is_default_transcription_backend() -> None:
    settings = Settings.model_construct()
    assert isinstance(make_transcriber(settings), FasterWhisperTranscriber)


def test_qwen_backend_selected_when_configured() -> None:
    settings = Settings.model_construct(transcription_backend="qwen3-asr")
    assert isinstance(make_transcriber(settings), Qwen3ASRTranscriber)


def test_faster_whisper_transcriber_language_override(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = Settings.model_construct(
        whisper_model="base",
        whisper_device="cpu",
        whisper_compute_type="int8",
        whisper_language="",
        whisper_word_timestamps=True,
    )
    seen: list[dict[str, Any]] = []

    class FakeWord:
        start = 0.2
        end = 0.8
        word = " Hello"

    class FakeSeg:
        start = 0.0
        end = 1.0
        text = " Hello"
        words = [FakeWord()]

    class FakeInfo:
        language = "hi"
        language_probability = 0.99
        duration = 1.5

    class FakeModel:
        def transcribe(self, path: str, **kwargs: Any) -> tuple[list[FakeSeg], FakeInfo]:
            seen.append({"path": path, **kwargs})
            return [FakeSeg()], FakeInfo()

    transcriber = FasterWhisperTranscriber(settings)
    monkeypatch.setattr(transcriber, "_load_model", lambda: FakeModel())

    assert transcriber.config_fingerprint(language="hi") != transcriber.config_fingerprint()
    assert transcriber.provenance(language="hi")["configured_language"] == "hi"
    assert transcriber.provenance(language="hi")["backend"] == "faster-whisper"

    raw = transcriber.transcribe(Path("audio.wav"), language="hi")
    assert raw.language == "hi"
    assert raw.duration_s == 1.5
    assert raw.segments[0].text == "Hello"
    assert raw.segments[0].words[0].word == " Hello"
    assert seen == [{
        "path": "audio.wav",
        "language": "hi",
        "word_timestamps": True,
        "vad_filter": True,
    }]


def test_qwen_language_code_is_converted_to_model_name() -> None:
    assert _qwen_language("en") == "English"
    assert _qwen_language("") is None


def test_qwen_bridge_uses_json_lines(monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeProcess:
        def __init__(self) -> None:
            self.stdin = io.StringIO()
            self.stdout = io.StringIO('{"language":"English","words":[]}\n')

        def poll(self) -> None:
            return None

        def terminate(self) -> None:
            pass

        def wait(self, timeout: int | None = None) -> int:
            return 0

    processes: list[FakeProcess] = []

    def fake_popen(*args: Any, **kwargs: Any) -> FakeProcess:
        process = FakeProcess()
        processes.append(process)
        return process

    monkeypatch.setattr(subprocess, "Popen", fake_popen)
    bridge = _QwenBridge(Path("/bin/true"), "asr", "aligner")

    result = bridge.transcribe(Path("audio.wav"), "en")

    assert result["language"] == "English"
    request = json.loads(processes[0].stdin.getvalue())
    assert request == {"audio": "audio.wav", "language": "English"}


def test_qwen_transcriber_converts_aligned_words(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = Settings.model_construct()

    class FakeBridge(_QwenBridge):
        def __init__(self) -> None:
            pass

        def transcribe(self, audio_path: Path, language: str) -> dict[str, Any]:
            return {
                "language": "English",
                "duration_s": 2.0,
                "words": [{"text": "Hello", "start": 0.2, "end": 0.8}],
            }

    key = (str(settings.qwen_asr_python), settings.qwen_asr_model,
           settings.qwen_aligner_model)
    monkeypatch.setitem(transcribe_module._QWEN_BRIDGES, key, FakeBridge())

    raw = Qwen3ASRTranscriber(settings).transcribe(Path("audio.wav"))

    assert raw.language == "English"
    assert raw.duration_s == 2.0
    assert raw.segments[0].words[0].word == "Hello"


def test_qwen_transcriber_language_override(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = Settings.model_construct(transcription_language="")
    seen_languages: list[str] = []

    class FakeBridge(_QwenBridge):
        def __init__(self) -> None:
            pass

        def transcribe(self, audio_path: Path, language: str) -> dict[str, Any]:
            seen_languages.append(language)
            return {"language": "Hindi", "duration_s": 1.0, "words": []}

    key = (str(settings.qwen_asr_python), settings.qwen_asr_model,
           settings.qwen_aligner_model)
    monkeypatch.setitem(transcribe_module._QWEN_BRIDGES, key, FakeBridge())

    transcriber = Qwen3ASRTranscriber(settings)
    assert transcriber.config_fingerprint(language="hi") != transcriber.config_fingerprint()
    assert transcriber.provenance(language="hi")["configured_language"] == "hi"

    transcriber.transcribe(Path("audio.wav"), language="hi")
    assert seen_languages == ["hi"]
