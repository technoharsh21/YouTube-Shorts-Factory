"""Transcription service.

CPU-only friendly: device and compute type are configuration, the Whisper
model is swappable (``SSF_WHISPER_MODEL``). faster-whisper is imported
lazily so unit tests and the API process never pay the import cost.

Tests inject a fake implementation of :class:`Transcriber` — nothing here
requires a GPU or a specific model at test time.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

from ..config import Settings
from ..logging_setup import get_logger
from .hashing import stable_fingerprint
from .transcript import TranscriptDocument, TranscriptSegment, TranscriptWord

log = get_logger("media.transcribe")


class TranscriptionError(RuntimeError):
    pass


@dataclass(frozen=True)
class RawWord:
    start: float
    end: float
    word: str


@dataclass(frozen=True)
class RawSegment:
    start: float
    end: float
    text: str
    words: list[RawWord] = field(default_factory=list)


@dataclass(frozen=True)
class RawTranscription:
    language: str
    language_probability: float | None
    duration_s: float | None
    segments: list[RawSegment]


class Transcriber(Protocol):
    """Injection point for ASR backends (real or fake)."""

    def config_fingerprint(self) -> str:
        """Fingerprint over everything that changes the result
        (model, compute type, language, word timestamps)."""
        ...

    def transcribe(self, audio_path: Path) -> RawTranscription:
        """Run ASR on a 16 kHz mono WAV. May raise TranscriptionError."""
        ...

    def provenance(self) -> dict[str, Any]:
        """Model/device/compute metadata persisted with the transcript."""
        ...


class FasterWhisperTranscriber:
    """faster-whisper backend. Lazy model load; CPU int8 by default."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._model: Any = None  # loaded on first use, reused per process

    def _config(self) -> dict[str, Any]:
        s = self._settings
        return {
            "backend": "faster-whisper",
            "model": s.whisper_model,
            "device": s.whisper_device,
            "compute_type": s.whisper_compute_type,
            "language": s.whisper_language or "auto",
            "word_timestamps": s.whisper_word_timestamps,
        }

    def config_fingerprint(self) -> str:
        return stable_fingerprint(self._config())

    def provenance(self) -> dict[str, Any]:
        s = self._settings
        return {
            "model": s.whisper_model,
            "device": s.whisper_device,
            "compute_type": s.whisper_compute_type,
            "word_timestamps": s.whisper_word_timestamps,
            "configured_language": s.whisper_language,
        }

    def _load_model(self) -> Any:
        if self._model is None:
            try:
                from faster_whisper import WhisperModel  # type: ignore[import-untyped]
            except ImportError as exc:  # pragma: no cover
                raise TranscriptionError("faster-whisper is not installed") from exc
            s = self._settings
            log.info(
                "loading whisper model",
                extra={"context": {"model": s.whisper_model,
                                   "device": s.whisper_device,
                                   "compute_type": s.whisper_compute_type}},
            )
            try:
                self._model = WhisperModel(
                    s.whisper_model,
                    device=s.whisper_device,
                    compute_type=s.whisper_compute_type,
                    download_root=str(s.whisper_model_dir) if s.whisper_model_dir else None,
                )
            except Exception as exc:  # noqa: BLE001
                raise TranscriptionError(f"whisper model load failed: {exc}") from exc
        return self._model

    def transcribe(self, audio_path: Path) -> RawTranscription:
        model = self._load_model()
        s = self._settings
        try:
            segments_iter, info = model.transcribe(
                str(audio_path),
                language=s.whisper_language or None,
                word_timestamps=s.whisper_word_timestamps,
                vad_filter=True,
            )
            raw_segments: list[RawSegment] = []
            for seg in segments_iter:
                words = [
                    RawWord(start=w.start, end=w.end, word=w.word)
                    for w in (getattr(seg, "words", None) or [])
                ]
                raw_segments.append(
                    RawSegment(
                        start=float(seg.start),
                        end=float(seg.end),
                        text=seg.text.strip(),
                        words=words,
                    )
                )
        except TranscriptionError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise TranscriptionError(f"transcription failed: {exc}") from exc
        prob = getattr(info, "language_probability", None)
        duration = getattr(info, "duration", None)
        return RawTranscription(
            language=str(getattr(info, "language", "") or ""),
            language_probability=float(prob) if prob is not None else None,
            duration_s=float(duration) if duration is not None else None,
            segments=raw_segments,
        )


def build_transcript_document(
    raw: RawTranscription,
    *,
    source_sha256: str,
    provenance: dict[str, Any],
    created_at: datetime | None = None,
) -> TranscriptDocument:
    """Convert a raw backend result into our normalized, validated schema.

    Raises ValueError (via pydantic) if the result violates the schema —
    transcript content is never invented or repaired here.
    """
    segments = [
        TranscriptSegment(
            id=f"seg_{i:05d}",
            start=seg.start,
            end=seg.end,
            text=seg.text,
            words=(
                [TranscriptWord(start=w.start, end=w.end, word=w.word) for w in seg.words]
                or None
            ),
        )
        for i, seg in enumerate(raw.segments)
    ]
    return TranscriptDocument(
        source_sha256=source_sha256,
        language=raw.language,
        language_probability=raw.language_probability,
        source_duration_s=raw.duration_s,
        model=str(provenance.get("model", "")),
        device=str(provenance.get("device", "")),
        compute_type=str(provenance.get("compute_type", "")),
        word_timestamps=bool(provenance.get("word_timestamps", False)),
        configured_language=str(provenance.get("configured_language", "")),
        created_at=created_at or datetime.now(UTC),
        segments=segments,
    )
