"""Caption service (Phase 6) — generate, validate, persist, reuse.

Single entry point :func:`ensure_captions`, fingerprint-keyed and
idempotent (same pattern as Phase 5's vision service):

* the artifact fingerprint covers the timing inputs, the grouping config,
  the style and the caption source — any change forces regeneration;
* regeneration NEVER overwrites a previous version: the filename embeds
  the fingerprint, so old documents stay on disk for provenance while
  ``shorts.meta_json`` points at the current one;
* the validated document is checked against the real render canvas
  BEFORE any file is handed to FFmpeg (Part 15).

Font policy (no silent system-font roulette): a configured ``font_dir``
must exist; otherwise the configured family is verified through
``fc-match`` (argv only) and a missing family is a hard, explained error.
"""

from __future__ import annotations

import logging
import math
import shutil
import subprocess
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..db.repos import ArtifactRepository
from ..media.hashing import sha256_file, stable_fingerprint
from ..media.transcript import TranscriptDocument
from ..narration.model import NarrationScript
from .ass import write_ass
from .grouping import group_timed_words
from .model import (
    CaptionDocument,
    CaptionError,
    CaptionGroupingConfig,
    CaptionSource,
    CaptionStyle,
)
from .srt import write_srt
from .timing import narration_words, narration_words_from_audio, transcript_words
from .validate import assert_caption_document_renderable

log = logging.getLogger("shorts_factory.subtitles")

KIND_ASS = "caption-ass"
KIND_SRT = "caption-srt"


def doc_path(ass_path: Path) -> Path:
    """Validated CaptionDocument JSON stored beside the ASS sidecar."""
    return ass_path.with_name(ass_path.name + ".doc.json")


@dataclass(frozen=True)
class CaptionArtifacts:
    document: CaptionDocument
    ass_path: Path
    srt_path: Path
    fingerprint: str
    reused: bool
    #: Font actually resolved for rendering (provenance; never a surprise).
    resolved_font: str


def caption_fingerprint(
    *,
    caption_source: CaptionSource,
    language: str,
    duration_s: float,
    timing_fingerprint: str,
    grouping: CaptionGroupingConfig,
    style: CaptionStyle,
    canvas_width: int,
    canvas_height: int,
    text_hook: str | None = None,
    hook_duration_s: float | None = None,
    series_badge: str | None = None,
    hook_x: int | None = None,
    hook_y: int | None = None,
    series_badge_x: int | None = None,
    series_badge_y: int | None = None,
    caption_y: int | None = None,
    playback_speed: float = 1.0,
) -> str:
    d: dict[str, object] = {
        "schema": 1,
        "caption_source": caption_source,
        "language": language,
        "duration_s": round(duration_s, 3),
        "timing_fingerprint": timing_fingerprint,
        "grouping": grouping.fingerprint(),
        "style": style.fingerprint(),
        "canvas": [canvas_width, canvas_height],
        "text_hook": text_hook or "",
        "series_badge": series_badge or "",
    }
    if caption_source == "source":
        d["source_word_timing_version"] = 2
    elif caption_source == "narration":
        d["narration_word_timing_version"] = 2
    if hook_duration_s is not None:
        d["hook_duration_s"] = round(hook_duration_s, 2)
    if hook_x is not None:
        d["hook_x"] = hook_x
    if hook_y is not None:
        d["hook_y"] = hook_y
    if series_badge_x is not None:
        d["series_badge_x"] = series_badge_x
    if series_badge_y is not None:
        d["series_badge_y"] = series_badge_y
    if caption_y is not None:
        d["caption_y"] = caption_y
    if playback_speed != 1.0:
        d["playback_speed"] = playback_speed
    return stable_fingerprint(d)


def resolve_font(style: CaptionStyle) -> str:
    """Verify the configured font is actually available. argv only."""
    if style.font_dir is not None:
        d = Path(style.font_dir)
        if not d.is_dir():
            raise CaptionError(
                f"caption font_dir {style.font_dir!r} does not exist — "
                "refusing to fall back to an arbitrary system font")
        return f"{style.font} (dir {style.font_dir})"
    fc = shutil.which("fc-match")
    if fc is None:
        # No fontconfig to ask; libass resolves by family name itself. The
        # configured family is still what gets written into the ASS style.
        return f"{style.font} (fontconfig unavailable)"
    try:
        proc = subprocess.run(  # noqa: S603 — argv list, no shell
            [fc, "--format", "%{family}", style.font],
            capture_output=True, text=True, timeout=10, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise CaptionError(f"font check failed: {exc}") from exc
    resolved = (proc.stdout or "").split(":")[0].strip().lower()
    if resolved != style.font.strip().lower():
        raise CaptionError(
            f"caption font {style.font!r} is not installed (fontconfig "
            f"resolves to {resolved!r}). Install it or set a caption font "
            "directory (SSF_CAPTION_FONT_DIR); the pipeline will not "
            "silently substitute a different typeface.")
    return style.font


def ensure_captions(
    *,
    artifact_repo: ArtifactRepository,
    renders_dir: Path,
    source_id: str,
    project_id: str,
    short_id: str,
    candidate_id: str,
    caption_source: CaptionSource,
    language: str,
    duration_s: float,
    timing_fingerprint: str,
    grouping: CaptionGroupingConfig,
    style: CaptionStyle,
    canvas_width: int,
    canvas_height: int,
    script: NarrationScript | None = None,
    transcript: TranscriptDocument | None = None,
    candidate_start_s: float = 0.0,
    job_id: str | None = None,
    tts_audio_path: Path | None = None,
    text_hook: str | None = None,
    hook_duration_s: float = 2.5,
    series_badge: str | None = None,
    hook_x: int | None = None,
    hook_y: int | None = None,
    series_badge_x: int | None = None,
    series_badge_y: int | None = None,
    caption_y: int | None = None,
    playback_speed: float = 1.0,
) -> CaptionArtifacts:
    """Produce (or reuse) validated ASS + SRT sidecars for one short."""
    if not math.isfinite(playback_speed) or playback_speed <= 0:
        raise CaptionError("playback_speed must be positive and finite")
    output_duration_s = duration_s / playback_speed
    hook_duration_s = min(hook_duration_s, output_duration_s)
    if caption_source == "none":
        raise CaptionError("caption_source=none generates no captions")
    fp = caption_fingerprint(
        caption_source=caption_source, language=language,
        duration_s=duration_s, timing_fingerprint=timing_fingerprint,
        grouping=grouping, style=style,
        canvas_width=canvas_width, canvas_height=canvas_height,
        text_hook=text_hook, hook_duration_s=hook_duration_s,
        series_badge=series_badge,
        hook_x=hook_x, hook_y=hook_y,
        series_badge_x=series_badge_x, series_badge_y=series_badge_y,
        caption_y=caption_y, playback_speed=playback_speed)

    # Reuse: newest artifact whose fingerprint matches exactly, both files
    # still present. (Scan, not latest_for_source: a sibling short may own
    # the newest row with a different fingerprint.)
    for existing in reversed(
            artifact_repo.list_for_source(source_id, KIND_ASS)):
        if existing.meta.get("fingerprint") != fp:
            continue
        ass = existing.storage_path
        srt = existing.meta.get("srt_path")
        if ass and srt and Path(ass).is_file() and Path(srt).is_file():
            document = CaptionDocument.model_validate_json(
                doc_path(Path(ass)).read_text(encoding="utf-8"))
            log.info("captions reused", extra={"context": {
                "short": short_id, "path": ass}})
            return CaptionArtifacts(
                document=document, ass_path=Path(ass), srt_path=Path(srt),
                fingerprint=fp, reused=True,
                resolved_font=str(existing.meta.get("resolved_font")
                                  or style.font))

    if caption_source == "narration":
        if script is None:
            raise CaptionError("narration captions require the narration script")
        if tts_audio_path is not None and Path(tts_audio_path).is_file():
            words = narration_words_from_audio(
                str(tts_audio_path),
                script,
                language=language,
                max_duration_s=duration_s,
            )
        else:
            words = narration_words(script)
    else:
        if transcript is None:
            raise CaptionError("source captions require the source transcript")
        words = transcript_words(
            transcript, candidate_start_s=candidate_start_s,
            candidate_end_s=candidate_start_s + duration_s)

    if playback_speed != 1.0:
        words = [replace(w, start_s=w.start_s / playback_speed,
                         end_s=w.end_s / playback_speed) for w in words]

    if not words:
        if caption_source == "source":
            log.warning(
                "no timed words for source captions (short %s) — writing empty captions",
                short_id,
            )
            captions = []
        else:
            raise CaptionError(
                f"no timed words for caption source {caption_source!r} "
                f"(short {short_id}) — nothing to caption")
    else:
        captions = group_timed_words(
            words, grouping, source=caption_source, duration_s=output_duration_s)
    document = CaptionDocument(
        short_id=short_id,
        candidate_id=candidate_id,
        caption_source=caption_source,
        language=language,
        duration_s=round(output_duration_s, 3),
        timing_fingerprint=timing_fingerprint,
        grouping_fingerprint=grouping.fingerprint(),
        style_fingerprint=style.fingerprint(),
        captions=captions,
        word_timing_derived=any(
            w.origin.endswith("-word-split") for w in words),
        created_at=datetime.now(UTC),
    )
    assert_caption_document_renderable(
        document, grouping=grouping, style=style,
        canvas_width=canvas_width, canvas_height=canvas_height)

    resolved_font = resolve_font(style)
    renders_dir.mkdir(parents=True, exist_ok=True)
    stem = renders_dir / f"{short_id}.cap-{fp[:12]}"
    ass_path, srt_path = Path(f"{stem}.ass"), Path(f"{stem}.srt")
    if not ass_path.is_file():
        write_ass(document, style, str(ass_path),
                  canvas_width=canvas_width, canvas_height=canvas_height,
                  text_hook=text_hook, hook_duration_s=hook_duration_s,
                  series_badge=series_badge,
                  hook_x=hook_x, hook_y=hook_y,
                  series_badge_x=series_badge_x, series_badge_y=series_badge_y,
                  caption_y=caption_y)
        write_srt(document, str(srt_path))
        # Machine-readable document beside the sidecars: reuse and the API
        # read the validated model, not a re-parse of the ASS file.
        doc_path(ass_path).write_text(
            document.model_dump_json(), encoding="utf-8")

    for kind, path in ((KIND_ASS, ass_path), (KIND_SRT, srt_path)):
        artifact_repo.record(
            kind=kind,
            storage_path=str(path),
            project_id=project_id,
            job_id=job_id,
            source_id=source_id,
            checksum_sha256=sha256_file(path),
            size_bytes=path.stat().st_size,
            meta={
                "fingerprint": fp,
                "short_id": short_id,
                "candidate_id": candidate_id,
                "caption_source": caption_source,
                "resolved_font": resolved_font,
                "caption_count": len(document.captions),
                "word_timing_derived": document.word_timing_derived,
                "srt_path": str(srt_path) if kind == KIND_ASS else None,
                "grouping": grouping.fingerprint(),
                "style": style.fingerprint(),
            },
        )
    log.info("captions generated", extra={"context": {
        "short": short_id, "captions": len(document.captions),
        "fingerprint": fp[:12], "font": resolved_font}})
    return CaptionArtifacts(
        document=document, ass_path=ass_path, srt_path=srt_path,
        fingerprint=fp, reused=False, resolved_font=resolved_font)


def captions_meta(arts: CaptionArtifacts) -> dict[str, Any]:
    """Shape stored in shorts.meta_json under ``captions``."""
    return {
        "enabled": True,
        "source": arts.document.caption_source,
        "fingerprint": arts.fingerprint,
        "ass_path": str(arts.ass_path),
        "srt_path": str(arts.srt_path),
        "caption_count": len(arts.document.captions),
        "word_timing_derived": arts.document.word_timing_derived,
        "resolved_font": arts.resolved_font,
        "reused": arts.reused,
    }
