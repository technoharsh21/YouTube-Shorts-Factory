from __future__ import annotations

import wave
from pathlib import Path

import pytest

from shorts_factory.api import product_routes
from shorts_factory.config import Settings
from shorts_factory.generation import GenerationConfig, available_voices


@pytest.fixture
def voice_settings(tmp_path: Path) -> Settings:
    voices_dir = tmp_path / "piper-voices"
    voices_dir.mkdir()
    piper_voice = voices_dir / "en_US-ryan-high.onnx"
    piper_voice.touch()
    piper_voice.with_suffix(".onnx.json").write_text('{"language": "en_US"}')
    reference = tmp_path / "rohan-updated.wav"
    reference.touch()
    return Settings(
        piper_voices_dir=voices_dir,
        piper_model=piper_voice,
        chatterbox_reference_audio=reference,
    )


@pytest.mark.parametrize("language", ["en", "hi"])
def test_rohan_updated_is_default_for_supported_languages(
    voice_settings: Settings, language: str
) -> None:
    resolved = GenerationConfig(output_language=language).apply_to(voice_settings)

    assert resolved.tts_provider == "chatterbox"
    assert resolved.chatterbox_reference_audio == voice_settings.chatterbox_reference_audio


def test_rohan_updated_is_listed_and_existing_piper_voice_remains_selectable(
    voice_settings: Settings,
) -> None:
    voices = available_voices(voice_settings)
    rohan = next(voice for voice in voices if voice.id == "rohan-updated")
    piper = next(voice for voice in voices if voice.id == "en_US-ryan-high")

    assert rohan.provider == "chatterbox"
    assert rohan.supported_languages == ["en", "hi"]
    assert rohan.is_default
    assert piper.provider == "piper"
    assert not piper.is_default


def test_explicit_piper_voice_overrides_rohan_default(voice_settings: Settings) -> None:
    resolved = GenerationConfig(
        output_language="en", narration_voice="en_US-ryan-high"
    ).apply_to(voice_settings)

    assert resolved.tts_provider == "piper"
    assert resolved.piper_model == voice_settings.piper_model


def test_generation_options_select_rohan_updated_by_default(
    voice_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(product_routes, "_settings", voice_settings)
    monkeypatch.setattr(product_routes, "_db", None)

    options = product_routes.generation_config_options()

    assert options["defaults"]["narration_voice"] == "rohan-updated"
    assert {language["code"] for language in options["languages"]} == {"en", "gu", "hi"}


@pytest.mark.parametrize("language", ["en", "hi"])
def test_voice_preview_routes_rohan_updated_to_chatterbox(
    voice_settings: Settings, monkeypatch: pytest.MonkeyPatch, language: str
) -> None:
    monkeypatch.setattr(product_routes, "_settings", voice_settings)
    captured = {}

    class FakeAdapter:
        def synthesize(self, text: str, output: Path, config) -> None:
            captured.update(text=text, config=config)
            with wave.open(str(output), "wb") as wav:
                wav.setnchannels(1)
                wav.setsampwidth(2)
                wav.setframerate(24000)
                wav.writeframes(b"\0\0" * 240)

    def fake_make_tts(provider: str) -> FakeAdapter:
        captured["provider"] = provider
        return FakeAdapter()

    monkeypatch.setattr("shorts_factory.tts.engine.make_tts", fake_make_tts)
    response = product_routes.preview_render_voice(
        product_routes.VoicePreviewRequest(
            text="Hello from Rohan Updated", voice_id="rohan-updated", language=language
        )
    )

    assert response.media_type == "audio/wav"
    assert captured["provider"] == "chatterbox"
    assert captured["config"].language == language
    assert captured["config"].model == voice_settings.chatterbox_reference_audio


def test_gujarati_voice_routes_to_edge_tts(
    voice_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(product_routes, "_settings", voice_settings)
    captured = {}

    class FakeAdapter:
        def synthesize(self, text: str, output: Path, config) -> None:
            captured.update(text=text, config=config)
            with wave.open(str(output), "wb") as wav:
                wav.setnchannels(1)
                wav.setsampwidth(2)
                wav.setframerate(24000)
                wav.writeframes(b"\0\0" * 240)

    def fake_make_tts(provider: str) -> FakeAdapter:
        captured["provider"] = provider
        return FakeAdapter()

    monkeypatch.setattr("shorts_factory.tts.engine.make_tts", fake_make_tts)
    response = product_routes.preview_render_voice(
        product_routes.VoicePreviewRequest(
            text="નમસ્તે", language="gu"
        )
    )

    assert response.media_type == "audio/wav"
    assert captured["provider"] == "edge_tts"
    assert captured["config"].language == "gu"
    assert captured["config"].voice in {"gu-IN-DhwaniNeural", "gu-IN-NiranjanNeural"}
