from __future__ import annotations

import sys
import types
import wave
from pathlib import Path

import numpy as np

from shorts_factory.tts.engine import ChatterboxTTS, TTSConfig


def test_chatterbox_reuses_model_and_reference_conditionals(
    tmp_path: Path, monkeypatch
) -> None:
    reference = tmp_path / "speaker.wav"
    reference.write_bytes(b"reference")
    fake_model = types.SimpleNamespace(
        sr=24000,
        prepared=0,
        calls=[],
    )

    def prepare_conditionals(path: str) -> None:
        assert path == str(reference)
        fake_model.prepared += 1

    def generate(text: str, *, language_id: str) -> np.ndarray:
        fake_model.calls.append((text, language_id))
        return np.array([[0.0, 0.25, -0.25]], dtype=np.float32)

    fake_model.prepare_conditionals = prepare_conditionals
    fake_model.generate = generate
    module = types.ModuleType("chatterbox.mtl_tts")
    module.ChatterboxMultilingualTTS = types.SimpleNamespace(
        from_pretrained=lambda *, device: fake_model
    )
    package = types.ModuleType("chatterbox")
    package.__path__ = []
    monkeypatch.setitem(sys.modules, "chatterbox", package)
    monkeypatch.setitem(sys.modules, "chatterbox.mtl_tts", module)
    monkeypatch.setattr(ChatterboxTTS, "_model", None)
    monkeypatch.setattr(ChatterboxTTS, "_reference_audio", None)

    adapter = ChatterboxTTS()
    config = TTSConfig(
        provider="chatterbox", model=reference, language="en", length_scale=0.5,
        timeout_s=60,
    )
    first = tmp_path / "first.wav"
    second = tmp_path / "second.wav"
    adapter.synthesize("Hello there.", first, config)
    adapter.synthesize("How are you?", second, config)

    with wave.open(str(first), "rb") as output:
        assert output.getframerate() == 24000
        assert output.getnchannels() == 1
        assert output.getsampwidth() == 2
        assert output.getnframes() == 3
    assert fake_model.prepared == 1
    assert fake_model.calls == [("Hello there.", "en"), ("How are you?", "en")]


def test_chatterbox_rejects_missing_reference(tmp_path: Path) -> None:
    adapter = ChatterboxTTS()
    config = TTSConfig(
        provider="chatterbox", model=tmp_path / "missing.wav", language="hi"
    )

    try:
        adapter.synthesize("नमस्ते", tmp_path / "out.wav", config)
    except Exception as exc:  # noqa: BLE001
        assert "reference" in str(exc).lower()
    else:
        raise AssertionError("missing reference must fail")
