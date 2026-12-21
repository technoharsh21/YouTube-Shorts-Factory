"""TTS engine (Phase 4): Piper adapter + deterministic mock.

Security-critical rules (spec §28):
- Piper is invoked ONLY via an argument array (no shell, ever); model /
  executable paths come from configuration, never from AI output.
- Output is written atomically (``.part`` → rename), then checksummed and
  registered; a WAV that fails ffprobe inspection is deleted and treated as
  a failure (exit codes alone are never trusted).
- Reuse is fingerprint-based over text + voice/config so an identical
  request never re-synthesizes.
"""

from __future__ import annotations

import shutil
import subprocess
import threading
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from ..logging_setup import get_logger
from ..media.hashing import stable_fingerprint
from ..narration.model import NarrationScript, count_words
from ..narration.timing import estimate_duration_s

log = get_logger("tts.engine")


class TTSError(RuntimeError):
    """TTS synthesis or post-check failed."""


@dataclass(frozen=True)
class TTSConfig:
    """Synthesis configuration — part of the artifact fingerprint."""

    provider: str  # piper | chatterbox | edge_tts | mock
    executable: str = "piper"
    model: Path | None = None
    config: Path | None = None
    voice: str | None = None
    length_scale: float = 1.0
    sentence_silence: float = 0.2
    language: str = "en"
    pitch: str = "+0Hz"
    timeout_s: float = 600.0

    def fingerprint(self, text: str) -> str:
        payload: dict[str, Any] = {
            "text_sha256": sha256_text(text),
            "provider": self.provider,
            "provider_revision": 2 if self.provider == "chatterbox" else 1,
            "executable": self.executable,
            "model": str(self.model) if self.model else None,
            "config": str(self.config) if self.config else None,
            "length_scale": self.length_scale,
            "sentence_silence": self.sentence_silence,
            "language": self.language,
        }
        if self.voice:
            payload["voice"] = self.voice
        if self.pitch and self.pitch != "+0Hz":
            payload["pitch"] = self.pitch
        return stable_fingerprint(payload)


class TTSAdapter(Protocol):
    name: str

    def synthesize(self, text: str, out_path: Path, cfg: TTSConfig) -> None:
        """Write a valid 16-bit PCM mono WAV to ``out_path`` or raise."""
        ...


def sha256_text(text: str) -> str:
    import hashlib

    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def script_tts_fingerprint(cfg: TTSConfig, script: NarrationScript) -> str:
    """Include segment timing when it changes Piper's assembled waveform."""
    base = cfg.fingerprint(script.full_text)
    if cfg.provider not in {"piper", "chatterbox", "edge_tts"} or len(script.segments) <= 1:
        return base
    return stable_fingerprint({
        "base": base,
        "segmented_tts_version": 1,
        "segments": [[segment.text, segment.relative_start_s] for segment in script.segments],
    })


class PiperTTS:
    """Real Piper subprocess adapter (argv only — no shell)."""

    name = "piper"

    def synthesize(self, text: str, out_path: Path, cfg: TTSConfig) -> None:
        exe = shutil.which(cfg.executable)
        if exe is None:
            raise TTSError(
                f"piper executable not found: {cfg.executable!r} "
                "(set SSF_PIPER_EXECUTABLE or install piper)")
        if cfg.model is None or not cfg.model.is_file():
            raise TTSError(
                f"piper model not found: {cfg.model} (set SSF_PIPER_MODEL)")
        cfg_file = cfg.config
        if cfg_file is None:
            derived = cfg.model.with_suffix("").with_suffix(".onnx.json")
            cfg_file = derived if derived.is_file() else None

        # Piper reads lines from -i and writes the wav to -f. Use temp files
        # in the same dir so the atomic-rename contract stays with caller.
        text_in = out_path.with_suffix(out_path.suffix + ".txt")
        wav_part = out_path.with_suffix(out_path.suffix + ".part")
        args = [exe, "-m", str(cfg.model), "-i", str(text_in),
                "-f", str(wav_part),
                "--length-scale", str(cfg.length_scale),
                "--sentence-silence", str(cfg.sentence_silence)]
        if cfg_file is not None:
            args[3:3] = ["-c", str(cfg_file)]
        try:
            text_in.write_text(text, encoding="utf-8")
            proc = subprocess.run(  # noqa: S603 — argv list, no shell
                args, stdin=subprocess.DEVNULL, capture_output=True,
                timeout=cfg.timeout_s, check=False)
            if proc.returncode != 0:
                tail = proc.stderr.decode("utf-8", "replace")[-800:]
                raise TTSError(f"piper exited {proc.returncode}: {tail}")
            if not wav_part.is_file() or wav_part.stat().st_size == 0:
                raise TTSError("piper produced no output file")
            wav_part.replace(out_path)
        finally:
            text_in.unlink(missing_ok=True)
            wav_part.unlink(missing_ok=True)


class ChatterboxTTS:
    """Local multilingual TTS with a cached model and speaker reference."""

    name = "chatterbox"
    _model: Any = None
    _model_device: str | None = None
    _reference_audio: str | None = None
    _lock = threading.Lock()

    def synthesize(self, text: str, out_path: Path, cfg: TTSConfig) -> None:
        import numpy as np

        from ..compute import gpu_slot, resolve_device
        from ..config import get_settings

        reference = cfg.model
        if reference is None or not reference.is_file():
            raise TTSError(f"Chatterbox reference audio not found: {reference}")
        language = cfg.language.split("-", 1)[0].lower()
        if language not in {"en", "hi"}:
            raise TTSError(f"Rohan Updated does not support language {cfg.language!r}")

        target_device = resolve_device(get_settings().compute_mode)

        with self._lock, gpu_slot(target_device):
            try:
                if self._model is None or self._model_device != target_device:
                    from chatterbox.mtl_tts import (  # type: ignore[import-untyped]
                        ChatterboxMultilingualTTS,
                    )

                    self.__class__._model = ChatterboxMultilingualTTS.from_pretrained(
                        device=target_device
                    )
                    self.__class__._model_device = target_device
                    self.__class__._reference_audio = None
                model: Any = self._model
                reference_path = str(reference.resolve())
                if self._reference_audio != reference_path:
                    model.prepare_conditionals(reference_path)
                    self.__class__._reference_audio = reference_path
                audio = model.generate(text, language_id=language)
                samples = np.asarray(audio, dtype=np.float32).reshape(-1)
                if samples.size == 0 or not np.isfinite(samples).all():
                    raise TTSError("Chatterbox produced invalid audio samples")
                pcm = (np.clip(samples, -1.0, 1.0) * 32767).astype("<i2")
                out_path.parent.mkdir(parents=True, exist_ok=True)
                part = out_path.with_suffix(out_path.suffix + ".part")
                try:
                    with wave.open(str(part), "wb") as output:
                        output.setnchannels(1)
                        output.setsampwidth(2)
                        output.setframerate(model.sr)
                        output.writeframes(pcm.tobytes())
                    part.replace(out_path)
                finally:
                    part.unlink(missing_ok=True)
            except TTSError:
                raise
            except Exception as exc:  # noqa: BLE001 — model failures are surfaced
                raise TTSError(f"Chatterbox synthesis failed: {exc}") from exc


class EdgeTTS:
    """Microsoft Edge neural TTS adapter (supports Gujarati and other Indic voices)."""

    name = "edge_tts"

    def synthesize(self, text: str, out_path: Path, cfg: TTSConfig) -> None:
        ffmpeg_exe = shutil.which("ffmpeg")
        if ffmpeg_exe is None:
            raise TTSError("ffmpeg executable not found (required for edge_tts WAV conversion)")
        try:
            import edge_tts  # type: ignore[import-untyped]
        except ImportError as exc:
            raise TTSError("edge-tts package is not installed") from exc

        voice_name = (cfg.voice or "").strip() or "gu-IN-NiranjanNeural"
        speed = (1.0 / cfg.length_scale) if cfg.length_scale > 0 else 1.0
        speed = max(0.5, min(2.0, speed))
        rate_pct = round((speed - 1.0) * 100)
        rate_str = f"{rate_pct:+d}%"

        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        mp3_part = out_path.with_suffix(out_path.suffix + ".part.mp3")
        wav_part = out_path.with_suffix(out_path.suffix + ".part")
        try:
            pitch_str = (cfg.pitch or "+0Hz").strip() or "+0Hz"
            edge_tts.Communicate(
                text, voice=voice_name, rate=rate_str, pitch=pitch_str
            ).save_sync(str(mp3_part))
            if not mp3_part.is_file() or mp3_part.stat().st_size == 0:
                raise TTSError("edge-tts produced no audio output")
            proc = subprocess.run(
                [
                    ffmpeg_exe,
                    "-y",
                    "-i",
                    str(mp3_part),
                    "-acodec",
                    "pcm_s16le",
                    "-ac",
                    "1",
                    "-ar",
                    "24000",
                    "-f",
                    "wav",
                    str(wav_part),
                ],
                capture_output=True,
                timeout=cfg.timeout_s,
                check=False,
            )
            if proc.returncode != 0 or not wav_part.is_file():
                tail = (proc.stderr or b"").decode("utf-8", "replace")[-400:]
                raise TTSError(f"ffmpeg failed converting edge-tts output: {tail}")
            wav_part.replace(out_path)
        except TTSError:
            raise
        except Exception as exc:  # noqa: BLE001 — network/service failures are surfaced
            raise TTSError(f"edge-tts synthesis failed: {exc}") from exc
        finally:
            mp3_part.unlink(missing_ok=True)
            wav_part.unlink(missing_ok=True)


class MockTTS:
    """Deterministic silent-WAV adapter for environments without Piper.

    Clearly labelled mock: audio is silence of the estimated speech
    duration. Never presented as real synthesis (spec §26 honesty rule).
    """

    name = "mock"
    SAMPLE_RATE = 22050

    def synthesize(self, text: str, out_path: Path, cfg: TTSConfig) -> None:
        # Duration estimate at 150 wpm / length_scale, from the same word
        # counting the timing model uses.
        words = count_words(text)
        duration_s = max(0.1, estimate_duration_s(
            words, 150.0 / max(cfg.length_scale, 0.1)))
        frames = int(duration_s * self.SAMPLE_RATE)
        part = out_path.with_suffix(out_path.suffix + ".part")
        try:
            with wave.open(str(part), "wb") as wav:
                wav.setnchannels(1)
                wav.setsampwidth(2)
                wav.setframerate(self.SAMPLE_RATE)
                wav.writeframes(b"\x00\x00" * frames)
            part.replace(out_path)
        finally:
            part.unlink(missing_ok=True)


def make_tts(provider: str) -> TTSAdapter:
    key = provider.strip().lower()
    if key == "piper":
        return PiperTTS()
    if key == "chatterbox":
        return ChatterboxTTS()
    if key in {"edge_tts", "edge-tts"}:
        return EdgeTTS()
    if key == "mock":
        return MockTTS()
    raise TTSError(f"unknown tts provider: {provider!r} (expected piper|chatterbox|edge_tts|mock)")


def _synthesize_segmented(
    adapter: TTSAdapter,
    script: NarrationScript,
    out_path: Path,
    cfg: TTSConfig,
) -> None:
    """Synthesize segments and composite with scheduled inter-segment silence."""
    temp_files: list[Path] = []
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    part = out_path.with_suffix(out_path.suffix + ".part")
    try:
        seg_data: list[tuple[float, bytes, int, int, int]] = []
        expected_format: tuple[int, int] | None = None
        for i, seg in enumerate(script.segments):
            if not seg.text.strip():
                continue
            tmp_seg = out_path.with_name(f"{out_path.stem}_seg{i}.part.wav")
            temp_files.append(tmp_seg)
            adapter.synthesize(seg.text, tmp_seg, cfg)
            with wave.open(str(tmp_seg), "rb") as w:
                sr = w.getframerate()
                ch = w.getnchannels()
                if w.getsampwidth() != 2 or sr <= 0 or ch <= 0:
                    raise TTSError("invalid segmented TTS audio format")
                if expected_format is not None and (sr, ch) != expected_format:
                    raise TTSError("inconsistent segmented TTS audio format")
                expected_format = (sr, ch)
                frames = w.readframes(w.getnframes())
                n_frames = w.getnframes()
            seg_data.append((seg.relative_start_s, frames, n_frames, sr, ch))

        if not seg_data:
            adapter.synthesize(script.full_text, out_path, cfg)
            return

        base_sr = seg_data[0][3]
        base_ch = seg_data[0][4]
        base_sw = 2
        silence_unit = b"\x00" * base_sw * base_ch
        out_frames = bytearray()
        total_samples = 0

        for start_s, frames, n_frames, _sr, _ch in seg_data:
            target_start_sample = int(start_s * base_sr)
            if total_samples > 0:
                if target_start_sample > total_samples:
                    # Natural conversational breath pause (up to 0.30s)
                    silence_samples = min(target_start_sample - total_samples, int(0.30 * base_sr))
                else:
                    silence_samples = int(0.10 * base_sr)
                out_frames.extend(silence_unit * silence_samples)
                total_samples += silence_samples

            out_frames.extend(frames)
            total_samples += n_frames

        with wave.open(str(part), "wb") as out_w:
            out_w.setnchannels(base_ch)
            out_w.setsampwidth(base_sw)
            out_w.setframerate(base_sr)
            out_w.writeframes(bytes(out_frames))
        part.replace(out_path)
    finally:
        part.unlink(missing_ok=True)
        for tf in temp_files:
            tf.unlink(missing_ok=True)


def synthesize_script(
    adapter: TTSAdapter,
    script: NarrationScript,
    out_path: Path,
    cfg: TTSConfig,
) -> tuple[str, bool]:
    """Synthesize (or reuse) the WAV for ``script``.

    Returns ``(fingerprint, produced_now)``. Reuse decisions live in the
    pipeline stage (which can see the artifact registry); this function
    only does synthesis + atomic write + post-synthesis inspection.
    """
    if script.narration_disabled or not script.full_text.strip():
        raise TTSError("cannot synthesize an empty/disabled narration script")
    fp = script_tts_fingerprint(cfg, script)
    if len(script.segments) > 1 and adapter.name in {"piper", "chatterbox", "edge_tts"}:
        _synthesize_segmented(adapter, script, out_path, cfg)
    else:
        adapter.synthesize(script.full_text, out_path, cfg)
    inspect_wav(out_path)
    return fp, True



def inspect_wav(path: Path) -> float:
    """Post-synthesis inspection: valid PCM WAV with positive duration.

    We deliberately do NOT trust the synthesizer's exit code alone: the
    file itself must parse as a WAV and have duration > 0. Returns the
    duration in seconds.
    """
    try:
        with wave.open(str(path), "rb") as wav:
            rate = wav.getframerate()
            frames = wav.getnframes()
            width = wav.getsampwidth()
            chans = wav.getnchannels()
    except (wave.Error, EOFError) as exc:
        path.unlink(missing_ok=True)
        raise TTSError(f"TTS output is not a valid WAV: {path.name}: {exc}") from exc
    duration = frames / rate if rate else 0.0
    if duration <= 0 or width != 2 or chans < 1:
        path.unlink(missing_ok=True)
        raise TTSError(
            f"TTS output invalid: duration={duration:.3f}s width={width} "
            f"channels={chans}")
    return round(duration, 3)
