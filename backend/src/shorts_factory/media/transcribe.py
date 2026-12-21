"""Transcription service.

CPU-only friendly: device and compute type are configuration, the Whisper
model is swappable (``SSF_WHISPER_MODEL``). faster-whisper is imported
lazily so unit tests and the API process never pay the import cost.

Tests inject a fake implementation of :class:`Transcriber` — nothing here
requires a GPU or a specific model at test time.
"""

from __future__ import annotations

import atexit
import json
import re
import subprocess
import threading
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

    def config_fingerprint(self, language: str | None = None) -> str:
        """Fingerprint over everything that changes the result
        (model, compute type, language, word timestamps)."""
        ...

    def transcribe(self, audio_path: Path, language: str | None = None) -> RawTranscription:
        """Run ASR on a 16 kHz mono WAV. May raise TranscriptionError."""
        ...

    def provenance(self, language: str | None = None) -> dict[str, Any]:
        """Model/device/compute metadata persisted with the transcript."""
        ...


class _QwenBridge:
    """Keep one Qwen model loaded in its dependency-isolated Python process."""

    def __init__(self, python: Path, model: str, aligner: str, device: str = "cpu") -> None:
        self._python = python
        self._model = model
        self._aligner = aligner
        self._device = device
        self._process: subprocess.Popen[str] | None = None
        self._lock = threading.RLock()
        atexit.register(self.close)

    def _start(self) -> subprocess.Popen[str]:
        if not self._python.is_file():
            raise TranscriptionError(
                f"Qwen Python runtime not found at {self._python}; install the isolated runtime"
            )
        script = Path(__file__).with_name("qwen_asr_bridge.py")
        self._process = subprocess.Popen(
            [str(self._python), str(script), self._model, self._aligner, self._device],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            bufsize=1,
        )
        return self._process

    def transcribe(self, audio_path: Path, language: str) -> dict[str, Any]:
        with self._lock:
            process = self._process
            if process is None or process.poll() is not None:
                process = self._start()
            assert process.stdin is not None and process.stdout is not None
            try:
                process.stdin.write(json.dumps({
                    "audio": str(audio_path),
                    "language": _qwen_language(language),
                }) + "\n")
                process.stdin.flush()
                line = process.stdout.readline()
                if not line:
                    raise TranscriptionError("Qwen runtime exited without returning a result")
                result = json.loads(line)
            except (OSError, json.JSONDecodeError) as exc:
                self.close()
                raise TranscriptionError(f"Qwen runtime communication failed: {exc}") from exc
            if "error" in result:
                raise TranscriptionError(str(result["error"]))
            if not isinstance(result, dict):
                raise TranscriptionError("Qwen runtime returned an invalid response")
            return result

    def close(self) -> None:
        with self._lock:
            process, self._process = self._process, None
            if process is not None and process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()


_QWEN_BRIDGES: dict[tuple[str, str, str], _QwenBridge] = {}
_QWEN_BRIDGES_LOCK = threading.Lock()


def _qwen_language(language: str) -> str | None:
    if not language:
        return None
    names = {
        "ar": "Arabic", "de": "German", "en": "English", "es": "Spanish",
        "fa": "Persian", "fil": "Filipino", "fr": "French", "gu": "Gujarati", "hi": "Hindi",
        "id": "Indonesian", "it": "Italian", "ja": "Japanese", "ko": "Korean",
        "ms": "Malay", "nl": "Dutch", "pl": "Polish", "pt": "Portuguese",
        "ru": "Russian", "th": "Thai", "tr": "Turkish", "vi": "Vietnamese",
        "zh": "Chinese", "yue": "Cantonese",
    }
    return names.get(language.lower(), language)


class Qwen3ASRTranscriber:
    """Qwen3-ASR and its word-level ForcedAligner using the isolated runtime."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def _device(self) -> str:
        from ..compute import resolve_device

        return resolve_device(getattr(self._settings, "compute_mode", "auto"))

    def _bridge(self) -> _QwenBridge:
        s = self._settings
        device = self._device()
        key = (str(s.qwen_asr_python), s.qwen_asr_model, s.qwen_aligner_model)
        with _QWEN_BRIDGES_LOCK:
            bridge = _QWEN_BRIDGES.get(key)
            if bridge is None or (hasattr(bridge, "_device") and bridge._device != device):
                if bridge is not None:
                    bridge.close()
                bridge = _QwenBridge(Path(key[0]), key[1], key[2], device=device)
                _QWEN_BRIDGES[key] = bridge
            return bridge

    def _effective_language(self, language: str | None = None) -> str:
        if language is not None and language.strip():
            return language.strip()
        return self._settings.transcription_language

    def _config(self, language: str | None = None) -> dict[str, Any]:
        device = self._device()
        eff_lang = self._effective_language(language)
        return {
            "backend": "qwen3-asr",
            "model": self._settings.qwen_asr_model,
            "aligner": self._settings.qwen_aligner_model,
            "device": device,
            "compute_type": "float16" if device == "cuda" else "bfloat16",
            "language": eff_lang or "auto",
            "word_timestamps": True,
        }

    def config_fingerprint(self, language: str | None = None) -> str:
        return stable_fingerprint(self._config(language))

    def provenance(self, language: str | None = None) -> dict[str, Any]:
        device = self._device()
        eff_lang = self._effective_language(language)
        return {
            "model": self._settings.qwen_asr_model,
            "device": device,
            "compute_type": "float16" if device == "cuda" else "bfloat16",
            "word_timestamps": True,
            "configured_language": eff_lang,
        }

    def transcribe(self, audio_path: Path, language: str | None = None) -> RawTranscription:
        from ..compute import gpu_slot

        device = self._device()
        eff_lang = self._effective_language(language)
        try:
            with gpu_slot(device):
                result = self._bridge().transcribe(audio_path, eff_lang)
            segments = [
                RawSegment(
                    start=float(word["start"]),
                    end=float(word["end"]),
                    text=str(word["text"]).strip(),
                    words=[RawWord(
                        start=float(word["start"]),
                        end=float(word["end"]),
                        word=str(word["text"]).strip(),
                    )],
                )
                for word in result.get("words", [])
                if str(word.get("text", "")).strip()
            ]
            return RawTranscription(
                language=str(result.get("language", "")),
                language_probability=None,
                duration_s=(float(result["duration_s"])
                            if result.get("duration_s") is not None else None),
                segments=segments,
            )
        except TranscriptionError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise TranscriptionError(f"Qwen3-ASR transcription failed: {exc}") from exc


class FasterWhisperTranscriber:
    """faster-whisper backend. Lazy model load; CPU int8 by default."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._model: Any = None  # loaded on first use, reused per process
        self._lock = threading.RLock()

    def _effective_language(self, language: str | None = None) -> str:
        if language is not None and language.strip():
            return language.strip()
        return (self._settings.whisper_language or self._settings.transcription_language).strip()

    def _effective_device(self) -> str:
        device = self._settings.whisper_device
        if device == "auto":
            from ..compute import resolve_device

            return resolve_device(getattr(self._settings, "compute_mode", "auto"))
        return device

    def _config(self, language: str | None = None) -> dict[str, Any]:
        s = self._settings
        eff_lang = self._effective_language(language)
        return {
            "backend": "faster-whisper",
            "model": s.whisper_model,
            "device": self._effective_device(),
            "compute_type": s.whisper_compute_type,
            "language": eff_lang or "auto",
            "word_timestamps": s.whisper_word_timestamps,
        }

    def config_fingerprint(self, language: str | None = None) -> str:
        return stable_fingerprint(self._config(language))

    def provenance(self, language: str | None = None) -> dict[str, Any]:
        s = self._settings
        eff_lang = self._effective_language(language)
        return {
            "backend": "faster-whisper",
            "model": s.whisper_model,
            "device": self._effective_device(),
            "compute_type": s.whisper_compute_type,
            "word_timestamps": s.whisper_word_timestamps,
            "configured_language": eff_lang,
        }

    def _load_model(self) -> Any:
        with self._lock:
            if self._model is None:
                try:
                    from faster_whisper import WhisperModel  # type: ignore[import-untyped]
                except ImportError as exc:  # pragma: no cover
                    raise TranscriptionError("faster-whisper is not installed") from exc
                s = self._settings
                device = self._effective_device()
                log.info(
                    "loading whisper model",
                    extra={"context": {"model": s.whisper_model,
                                       "device": device,
                                       "compute_type": s.whisper_compute_type}},
                )
                try:
                    self._model = WhisperModel(
                        s.whisper_model,
                        device=device,
                        compute_type=s.whisper_compute_type,
                        download_root=str(s.whisper_model_dir) if s.whisper_model_dir else None,
                    )
                except Exception as exc:  # noqa: BLE001
                    raise TranscriptionError(f"whisper model load failed: {exc}") from exc
            return self._model

    def transcribe(self, audio_path: Path, language: str | None = None) -> RawTranscription:
        from ..compute import gpu_slot

        model = self._load_model()
        s = self._settings
        device = self._effective_device()
        eff_lang = self._effective_language(language)
        try:
            with gpu_slot(device):
                segments_iter, info = model.transcribe(
                    str(audio_path),
                    language=eff_lang or None,
                    word_timestamps=s.whisper_word_timestamps,
                    vad_filter=True,
                )
                raw_segments: list[RawSegment] = []
                for seg in segments_iter:
                    words = [
                        RawWord(start=float(w.start), end=float(w.end), word=str(w.word))
                        for w in (getattr(seg, "words", None) or [])
                    ]
                    raw_segments.append(
                        RawSegment(
                            start=float(seg.start),
                            end=float(seg.end),
                            text=str(seg.text).strip(),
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


def make_transcriber(settings: Settings) -> Transcriber:
    backend = getattr(settings, "transcription_backend", "faster-whisper")
    if backend == "qwen3-asr":
        return Qwen3ASRTranscriber(settings)
    return FasterWhisperTranscriber(settings)


_SRT_TIME_RE = re.compile(
    r"(\d{1,2}):(\d{2}):(\d{2})[,.](\d{3})\s*-->\s*(\d{1,2}):(\d{2}):(\d{2})[,.](\d{3})"
)


def _parse_srt_ts(h: str, m: str, s: str, ms: str) -> float:
    return int(h) * 3600.0 + int(m) * 60.0 + int(s) + int(ms) / 1000.0


def parse_srt_to_raw_transcription(
    srt_text: str,
    language: str = "en",
    duration_s: float | None = None,
) -> RawTranscription:
    """Parse an SRT subtitle stream into RawTranscription."""
    blocks = re.split(r"\r?\n\s*\r?\n", srt_text.strip())
    raw_segments: list[RawSegment] = []
    max_end = 0.0

    for block in blocks:
        lines = [line.strip() for line in block.splitlines() if line.strip()]
        if len(lines) < 2:
            continue
        time_line_idx = -1
        for i, line in enumerate(lines):
            if "-->" in line:
                time_line_idx = i
                break
        if time_line_idx == -1:
            continue
        m = _SRT_TIME_RE.search(lines[time_line_idx])
        if not m:
            continue
        ss = _parse_srt_ts(m.group(1), m.group(2), m.group(3), m.group(4))
        se = _parse_srt_ts(m.group(5), m.group(6), m.group(7), m.group(8))
        if se <= ss:
            continue

        text_lines = lines[time_line_idx + 1 :]
        text = " ".join(text_lines).strip()
        # Clean HTML/ASS formatting tags
        text = re.sub(r"<[^>]+>", "", text)
        text = re.sub(r"\{[^}]+\}", "", text).strip()
        if not text:
            continue

        max_end = max(max_end, se)
        words_raw = text.split()
        words: list[RawWord] = []
        if words_raw:
            w_dur = (se - ss) / len(words_raw)
            for j, w in enumerate(words_raw):
                words.append(
                    RawWord(
                        start=round(ss + j * w_dur, 3),
                        end=round(ss + (j + 1) * w_dur, 3),
                        word=w,
                    )
                )

        raw_segments.append(
            RawSegment(
                start=round(ss, 3),
                end=round(se, 3),
                text=text,
                words=words,
            )
        )

    return RawTranscription(
        language=language,
        language_probability=1.0,
        duration_s=duration_s if duration_s is not None else max_end,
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

    Timestamp normalization (INV-1/INV-2 in ``transcript.py``): whisper can
    report a final-segment end that overshoots the audio (token-timestamp
    behavior, not a media bug). Overshooting timestamps are clamped to the
    duration of the audio actually transcribed (``raw.duration_s``) and the
    number of adjustments is persisted in ``timestamps_clamped``. Segment
    *text* is never edited. A segment whose start is already past the end of
    the audio is hallucinated timing: it is dropped (and counted). Ordering
    violations (end before start) are NEVER repaired — pydantic rejects the
    document. If the backend reported no duration, nothing is clamped and
    the None duration itself documents why the invariant is unenforceable.

    Raises ValueError (via pydantic) if the result violates the schema —
    transcript content is never invented or repaired here.
    """
    limit = raw.duration_s
    clamped = 0

    def _clamp(value: float) -> float:
        nonlocal clamped
        if limit is not None and value > limit:
            clamped += 1
            return limit
        return value

    segments: list[TranscriptSegment] = []
    for i, seg in enumerate(raw.segments):
        if seg.end < seg.start:
            # Never repair an ordering violation — surface it.
            TranscriptSegment(id=f"seg_{i:05d}", start=seg.start,
                              end=seg.end, text=seg.text)
        if limit is not None and seg.start >= limit:
            clamped += 1  # counted: dropped as timing past end of audio
            continue
        end = _clamp(seg.end)
        words = [
            TranscriptWord(start=_clamp(w.start), end=_clamp(w.end), word=w.word)
            for w in seg.words
        ] or None
        segments.append(
            TranscriptSegment(
                id=f"seg_{len(segments):05d}",
                start=seg.start,
                end=end,
                text=seg.text,
                words=words,
            )
        )
    return TranscriptDocument(
        source_sha256=source_sha256,
        language=raw.language,
        language_probability=raw.language_probability,
        source_duration_s=raw.duration_s,
        timestamps_clamped=clamped,
        model=str(provenance.get("model", "")),
        device=str(provenance.get("device", "")),
        compute_type=str(provenance.get("compute_type", "")),
        word_timestamps=bool(provenance.get("word_timestamps", False)),
        configured_language=str(provenance.get("configured_language", "")),
        created_at=created_at or datetime.now(UTC),
        segments=segments,
    )
