"""Render an ordered set of source moments in the Core compilation style."""

from __future__ import annotations

import math
import tempfile
from dataclasses import dataclass
from pathlib import Path

from ..core.style import CoreStyle
from ..media.ffmpeg import FFmpegService


@dataclass(frozen=True)
class CoreMoment:
    source: Path
    start_s: float
    end_s: float
    audio: Path | None = None


def render_core(
    media: FFmpegService,
    moments: list[CoreMoment],
    label: str,
    output: Path,
    cue_path: Path | None = None,
    style: CoreStyle | None = None,
    logo_path: Path | None = None,
    bgm_path: Path | None = None,
) -> None:
    """Render moments with a supplied sound (or synthesized buzz) over black separators.

    Paths must be resolved from trusted source records by the caller. The label
    is supplied through a file rather than interpolated into the filter graph.
    """
    if not moments:
        raise ValueError("a compilation needs at least one moment")
    if not label.strip() or len(label) > 100 or "\n" in label or "\r" in label:
        raise ValueError("label must be a single line of 1–100 characters")
    style = style or CoreStyle()
    width, height = map(int, style.resolution.split("x"))
    if style.logo_enabled and (logo_path is None or not logo_path.is_file()):
        raise ValueError("enable the channel logo only after uploading it in Branding")
    audio_inputs = {i: len(moments) + n for n, i in enumerate(
        i for i, moment in enumerate(moments) if moment.audio is not None
    )}
    cue_index = len(moments) + len(audio_inputs)
    logo_index = cue_index + (1 if cue_path is not None else 0)
    has_bgm = bgm_path is not None and style.bgm_volume > 0.0
    bgm_index = logo_index + (1 if style.logo_enabled else 0)
    args: list[str] = ["-y"]
    graphs: list[str] = []
    concat: list[str] = []
    with tempfile.TemporaryDirectory(prefix="ssf-core-") as tmp:
        label_file = Path(tmp) / "label.txt"
        label_file.write_text(label, encoding="utf-8")
        title_text = " ".join(style.title_text.splitlines()).strip()
        has_title = bool(style.title_enabled and title_text)
        title_file = Path(tmp) / "title.txt"
        if has_title:
            title_file.write_text(title_text[:100], encoding="utf-8")
        if cue_path is not None:
            cue_info = media.probe(cue_path)
            if cue_info.audio is None or not cue_info.duration_s or cue_info.duration_s < 0.6:
                raise ValueError("transition sound must contain at least 0.6 seconds of audio")
        for i, moment in enumerate(moments):
            if (not math.isfinite(moment.start_s) or not math.isfinite(moment.end_s)
                    or moment.start_s < 0 or moment.end_s <= moment.start_s):
                raise ValueError("invalid moment boundaries")
            info = media.probe(moment.source)
            if not info.video or not info.audio or info.duration_s is None:
                raise ValueError("each source must contain video and audio with a known duration")
            if moment.end_s > info.duration_s + 0.01:
                raise ValueError("moment extends beyond the source")
            duration = moment.end_s - moment.start_s
            args.extend(["-ss", str(moment.start_s), "-t", str(duration), "-i", str(moment.source)])
            if style.layout == "window_60":
                win_height = int(height * 0.6) // 2 * 2
                graphs.extend([
                    f"[{i}:v]setpts=PTS-STARTPTS,fps=25,split=2[bg{i}][fg{i}]",
                    f"[bg{i}]scale={width}:{height}:force_original_aspect_ratio=increase,"
                    f"crop={width}:{height},gblur=sigma=20[blur{i}]",
                    f"[fg{i}]scale={width}:{win_height}:force_original_aspect_ratio=increase,"
                    f"crop={width}:{win_height}[window{i}]",
                    f"[blur{i}][window{i}]overlay=0:(H-h)/2,setsar=1[base{i}]",
                ])
            elif style.layout == "full_bleed":
                graphs.append(
                    f"[{i}:v]setpts=PTS-STARTPTS,fps=25,"
                    f"scale={width}:{height}:force_original_aspect_ratio=increase,"
                    f"crop={width}:{height},setsar=1[base{i}]"
                )
            elif style.layout == "centered_blur":
                graphs.extend([
                    f"[{i}:v]setpts=PTS-STARTPTS,fps=25,split=2[bg{i}][fg{i}]",
                    f"[bg{i}]scale={width}:{height}:force_original_aspect_ratio=increase,"
                    f"crop={width}:{height},gblur=sigma=20[blur{i}]",
                    f"[fg{i}]scale={width}:{height}:force_original_aspect_ratio=decrease:"
                    f"force_divisible_by=2[window{i}]",
                    f"[blur{i}][window{i}]overlay=(W-w)/2:(H-h)/2,setsar=1[base{i}]",
                ])
            else:
                graphs.append(
                    f"[{i}:v]setpts=PTS-STARTPTS,fps=25,"
                    f"scale={width}:{height}:force_original_aspect_ratio=decrease:"
                    "force_divisible_by=2,"
                    f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:black,setsar=1[base{i}]"
                )
            graphs.append(
                f"[base{i}]"
                f"drawtext=textfile='{label_file}':expansion=none:fontcolor=white:"
                f"fontsize={int(style.label_size * width / 720)}:borderw={max(2, int(3 * width / 720))}:bordercolor=black:"
                rf"x=max(0\,min(w-text_w\,w*{style.label_x / 100:.4f}-text_w/2)):"
                rf"y=max(0\,min(h-text_h\,h*{style.label_y / 100:.4f}-text_h/2))"
                f"[text{i}]"
            )
            cur_v = f"text{i}"
            if has_title:
                graphs.append(
                    f"[{cur_v}]"
                    f"drawtext=textfile='{title_file}':expansion=none:fontcolor=white:"
                    f"fontsize={int(style.title_size * width / 720)}:borderw={max(2, int(3 * width / 720))}:bordercolor=black:"
                    rf"x=max(0\,min(w-text_w\,w*{style.title_x / 100:.4f}-text_w/2)):"
                    rf"y=max(0\,min(h-text_h\,h*{style.title_y / 100:.4f}-text_h/2))"
                    f"[title{i}]"
                )
                cur_v = f"title{i}"
            if style.logo_enabled:
                graphs.append(
                    rf"[{cur_v}][wm{i}]overlay=x=min(W-w\,W*{style.logo_x / 100:.4f}):"
                    rf"y=min(H-h\,H*{style.logo_y / 100:.4f}):"
                    f"shortest=1:format=auto,format=yuv420p[v{i}]"
                )
            else:
                graphs.append(f"[{cur_v}]format=yuv420p[v{i}]")
            # Converted audio is already trimmed to this moment by the Core worker.
            audio_source = audio_inputs.get(i, i)
            graphs.append(
                f"[{audio_source}:a]asetpts=PTS-STARTPTS,aresample=44100,"
                f"aformat=sample_fmts=fltp:channel_layouts=stereo,apad,atrim=duration={duration},"
                f"loudnorm=I=-16:TP=-1.5:LRA=11[a{i}]"
            )
            graphs.append(
                f"color=c=black:s={width}x{height}:r=25:d=0.6,format=yuv420p[bv{i}]"
            )
            if cue_path is None:
                graphs.append(
                    "aevalsrc=exprs='0.25*sin(2*PI*45*t)+0.25*sin(2*PI*135*t)"
                    "+0.18*sin(2*PI*270*t)+0.12*sin(2*PI*540*t)':s=44100:d=0.6,"
                    "afade=t=in:st=0:d=0.01,afade=t=out:st=0.47:d=0.13,"
                    f"aformat=sample_fmts=fltp:channel_layouts=stereo[ba{i}]"
                )
            concat.append(f"[v{i}][a{i}][bv{i}][ba{i}]")
        for moment in moments:
            if moment.audio is not None:
                if media.probe(moment.audio).audio is None:
                    raise ValueError("converted Core audio is missing")
                args.extend(["-i", str(moment.audio)])
        if cue_path is not None:
            args.extend(["-i", str(cue_path)])
            graphs.append(
                f"[{cue_index}:a]atrim=duration=0.6,asetpts=PTS-STARTPTS,"
                "aresample=44100,aformat=sample_fmts=fltp:channel_layouts=stereo,"
                f"asplit={len(moments)}"
                + "".join(f"[ba{i}]" for i in range(len(moments)))
            )
        if style.logo_enabled:
            args.extend(["-loop", "1", "-i", str(logo_path)])
            graphs.append(
                f"[{logo_index}:v]scale={int(width * style.logo_width / 100)}:-2,"
                f"format=rgba,colorchannelmixer=aa={style.logo_opacity:.2f},"
                f"split={len(moments)}"
                + "".join(f"[wm{i}]" for i in range(len(moments)))
            )
        if has_bgm:
            assert bgm_path is not None
            if media.probe(bgm_path).audio is None:
                raise ValueError("background music file must contain an audio stream")
            total_duration = sum(m.end_s - m.start_s + 0.6 for m in moments)
            args.extend(["-stream_loop", "-1", "-t", f"{total_duration:.3f}", "-i", str(bgm_path)])
            graphs.append("".join(concat) + f"concat=n={len(moments) * 2}:v=1:a=1[v][main_a]")
            graphs.append(
                f"[{bgm_index}:a]asetpts=PTS-STARTPTS,aresample=44100,"
                f"aformat=sample_fmts=fltp:channel_layouts=stereo,"
                f"volume={style.bgm_volume:.4f}[bgm_a]"
            )
            graphs.append("[main_a][bgm_a]amix=inputs=2:duration=first:normalize=0[a]")
        else:
            graphs.append("".join(concat) + f"concat=n={len(moments) * 2}:v=1:a=1[v][a]")
        args.extend([
            "-filter_complex", ";".join(graphs), "-map", "[v]", "-map", "[a]",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-movflags", "+faststart",
            str(output),
        ])
        media.run(media.ffmpeg_path, args, timeout_s=3600)
