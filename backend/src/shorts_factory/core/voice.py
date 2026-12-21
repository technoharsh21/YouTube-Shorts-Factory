"""Convert a reviewed Core moment's speech while retaining its sound bed."""

from __future__ import annotations

from pathlib import Path

from ..media.ffmpeg import FFmpegService
from ..render.core import CoreMoment

MODEL_NAME = "Caleb-Child-voce-dub-fan-animation.pth"
INDEX_NAME = "added_IVF47_Flat_nprobe_1_Caleb-Child-voce-dub-fan-animation_v2.index"


def convert_core_moment(
    media: FFmpegService, moment: CoreMoment, output: Path,
    model_dir: Path, python: Path,
) -> None:
    """Use separated vocals for RVC; leave instrumental/effects on their own track."""
    model, index = model_dir / MODEL_NAME, model_dir / INDEX_NAME
    if not model.is_file() or not index.is_file():
        raise ValueError("Caleb voice files are missing from managed Core voice storage")
    if not python.is_file():
        raise ValueError("Core RVC runtime missing; run scripts/setup-core-voice.sh")

    duration = moment.end_s - moment.start_s
    if not 0 < duration <= 15:
        raise ValueError("Core moment duration must be between 0 and 15 seconds")
    output.parent.mkdir(parents=True, exist_ok=True)
    original = output.parent / f"{output.stem}-original.wav"
    separated = output.parent / "separated"
    vocals = separated / "htdemucs" / original.stem / "vocals.wav"
    bed = separated / "htdemucs" / original.stem / "no_vocals.wav"
    converted = output.parent / f"{output.stem}-voice.wav"
    media.run(media.ffmpeg_path, [
        "-y", "-ss", str(moment.start_s), "-t", str(duration),
        "-i", str(moment.source), "-map", "0:a:0", "-vn", "-ar", "44100",
        str(original),
    ], timeout_s=120)
    media.run(str(python), [
        "-m", "demucs", "--two-stems", "vocals", "-d", "cpu", "-o",
        str(separated), str(original),
    ], timeout_s=900)
    if not vocals.is_file() or not bed.is_file():
        raise ValueError("speech separation did not produce both audio stems")
    media.run(str(python), [
        "-m", "rvc_python", "cli", "-i", str(vocals), "-o", str(converted),
        "-mp", str(model), "-ip", str(index), "-de", "cpu", "-me", "harvest", "-v", "v2",
    ], timeout_s=900)
    if not converted.is_file() or media.probe(converted).audio is None:
        raise ValueError("voice conversion did not produce audio")
    media.run(media.ffmpeg_path, [
        "-y", "-i", str(bed), "-i", str(converted),
        "-filter_complex", (
            f"[0:a]atrim=duration={duration},asetpts=PTS-STARTPTS[b];"
            f"[1:a]apad,atrim=duration={duration},asetpts=PTS-STARTPTS[v];"
            "[b][v]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.95[a]"
        ), "-map", "[a]", "-ac", "2", "-ar", "44100", str(output),
    ], timeout_s=120)
    info = media.probe(output)
    if info.audio is None or info.duration_s is None or abs(info.duration_s - duration) > 0.1:
        raise ValueError("converted Core audio duration does not match the source moment")


def _translate_for_dub(
    text: str,
    source_language: str,
    output_language: str,
    duration_s: float,
    settings: Any,
) -> str:
    """Translate/adapt a moment's dialogue into `output_language` to fit `duration_s`."""
    clean = " ".join(text.split()).strip()
    if not clean:
        return ""
    if source_language.casefold() == output_language.casefold():
        return clean
    from ..ai.providers import ProviderError, make_provider

    provider = make_provider(
        settings.ai_provider,
        model=settings.ai_model,
        base_url=settings.ai_base_url,
        api_key=settings.ai_api_key.get_secret_value() if settings.ai_api_key else None,
    )
    if provider is None:
        return clean
    out_lang_lower = output_language.lower()
    if out_lang_lower.startswith("gu"):
        words_per_sec = 1.75  # ~105 WPM calm podcast/explainer Gujarati
        tone_hint = (
            "natural, everyday spoken Gujarati (calm podcast/explainer style, like a real Gujarati "
            "speaker talking — NEVER stiff, bookish, or Google-Translate style; use natural spoken "
            "connectors like 'હોય ને', 'તો', 'એટલે', 'સમજો' and short breathable phrases)"
        )
    elif out_lang_lower.startswith("hi"):
        words_per_sec = 2.0  # ~120 WPM natural Hindi
        tone_hint = "natural spoken style"
    else:
        words_per_sec = 2.5
        tone_hint = "natural spoken style"
    max_words = max(4, int(duration_s * words_per_sec))
    system = (
        "You translate short video dialogue for voice dubbing. "
        "Return ONLY the translated spoken text, no quotes or commentary."
    )
    user = (
        f"Translate this line from '{source_language}' to '{output_language}' "
        f"in {tone_hint} (max ~{max_words} words so it fits calmly in {duration_s:.1f}s):\n"
        f"{clean}"
    )
    try:
        translated = provider.complete(system, user).strip().strip('"').strip("'")
        return translated or clean
    except (ProviderError, RuntimeError, OSError):
        return clean


def _atempo_chain(speed: float) -> str:
    """Build an FFmpeg atempo filter chain supporting any speed >= 0.5."""
    parts: list[str] = []
    rem = max(1.0, speed)
    while rem > 2.0:
        parts.append("atempo=2.0")
        rem /= 2.0
    parts.append(f"atempo={rem:.4f}")
    return ",".join(parts)


def dub_core_moment(
    media: FFmpegService,
    moment: CoreMoment,
    output: Path,
    *,
    transcript_text: str,
    source_language: str,
    output_language: str,
    tts_voice: str,
    settings: Any,
) -> None:
    """Translate/synthesize moment dialogue in `output_language` + `tts_voice` over SFX bed."""
    from ..generation import available_voices, resolve_voice_model
    from ..tts.engine import TTSConfig, inspect_wav, make_tts

    duration = moment.end_s - moment.start_s
    if not 0 < duration <= 15:
        raise ValueError("Core moment duration must be between 0 and 15 seconds")

    output.parent.mkdir(parents=True, exist_ok=True)
    original = output.parent / f"{output.stem}-original.wav"
    media.run(media.ffmpeg_path, [
        "-y", "-ss", str(moment.start_s), "-t", str(duration),
        "-i", str(moment.source), "-map", "0:a:0", "-vn", "-ar", "44100",
        str(original),
    ], timeout_s=120)

    spoken = _translate_for_dub(
        transcript_text, source_language, output_language, duration, settings
    )
    if not spoken:
        media.run(media.ffmpeg_path, [
            "-y", "-i", str(original), "-ac", "2", "-ar", "44100", str(output),
        ], timeout_s=60)
        return

    # Separate SFX/music bed with demucs when available, else duck original audio.
    bed_path: Path | None = None
    bed_filter = "volume=0.18"
    rvc_python: Path | None = getattr(settings, "core_rvc_python", None)
    if rvc_python is not None and rvc_python.is_file():
        separated = output.parent / "separated"
        bed_candidate = separated / "htdemucs" / original.stem / "no_vocals.wav"
        try:
            media.run(str(rvc_python), [
                "-m", "demucs", "--two-stems", "vocals", "-d", "cpu", "-o",
                str(separated), str(original),
            ], timeout_s=900)
            if bed_candidate.is_file():
                bed_path = bed_candidate
                bed_filter = "volume=1.0"
        except Exception:  # noqa: BLE001 — fall back to ducked original bed
            bed_path = None

    chosen_id = tts_voice.strip()
    if not chosen_id:
        matching = [
            v for v in available_voices(settings)
            if v.language == output_language or output_language in (v.supported_languages or [])
        ]
        if matching:
            chosen_id = matching[0].id
    voice_info = resolve_voice_model(settings, chosen_id)
    is_gujarati = output_language.lower().startswith("gu")
    cfg = TTSConfig(
        provider=voice_info.provider,
        executable=str(getattr(settings, "piper_executable", "piper")),
        model=Path(voice_info.path) if voice_info.path else None,
        config=Path(voice_info.config_path) if getattr(voice_info, "config_path", None) else None,
        voice=voice_info.id if voice_info.provider == "edge_tts" else None,
        length_scale=1.0,
        language=output_language,
        pitch="-3Hz" if (voice_info.provider == "edge_tts" and is_gujarati) else "+0Hz",
    )
    raw_dub = output.parent / f"{output.stem}-dub.wav"
    make_tts(voice_info.provider).synthesize(spoken, raw_dub, cfg)
    dub_dur = inspect_wav(raw_dub)
    dub_filter = f"apad,atrim=duration={duration},asetpts=PTS-STARTPTS"
    if dub_dur > duration > 0:
        speed = min(1.35, dub_dur / duration)
        dub_filter = f"{_atempo_chain(speed)},apad,atrim=duration={duration},asetpts=PTS-STARTPTS"

    bed_input = bed_path or original
    media.run(media.ffmpeg_path, [
        "-y", "-i", str(bed_input), "-i", str(raw_dub),
        "-filter_complex", (
            f"[0:a]{bed_filter},atrim=duration={duration},asetpts=PTS-STARTPTS[b];"
            f"[1:a]{dub_filter}[v];"
            "[b][v]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.95[a]"
        ),
        "-map", "[a]", "-ac", "2", "-ar", "44100", str(output),
    ], timeout_s=120)
