"""Text-to-speech adapters (Phase 4)."""

from shorts_factory.tts.engine import (
    MockTTS,
    PiperTTS,
    TTSAdapter,
    TTSConfig,
    TTSError,
    inspect_wav,
    make_tts,
    synthesize_script,
)

__all__ = [
    "MockTTS",
    "PiperTTS",
    "TTSError",
    "TTSAdapter",
    "TTSConfig",
    "inspect_wav",
    "make_tts",
    "synthesize_script",
]
