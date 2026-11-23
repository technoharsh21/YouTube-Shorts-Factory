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
