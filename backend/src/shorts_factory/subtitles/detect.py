"""Subtitle track detection + selection for source videos.

Before analysis (and before Short generation) the user chooses HOW the
source's speech is turned into a transcript:

* one of the source's subtitle tracks (embedded stream or external sidecar
  file) — instant and free, no whisper run;
* audio transcription via faster-whisper (the fallback, and the only option
  when the source has no subtitles at all).

Tracks are detected from the persisted probe ``media_info`` (embedded
streams) plus sidecar files that sit next to the stored video (``name.eng.srt``
style naming is understood). Only TEXT codecs are selectable — bitmap
subtitles (PGS/DVB) cannot be converted to timed text for the transcript.

The user's choice is persisted on the source row
(``source_videos.subtitle_selection_json``) so every later run — analysis,
regenerate, batch — re-uses the exact same transcript source (provenance,
not a re-decision).
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel

if TYPE_CHECKING:
    from ..models import SourceVideo

#: Text-based subtitle codecs the SRT conversion pipeline can read.
TEXT_SUBTITLE_CODECS = {
    "subrip", "srt", "ass", "ssa", "mov_text", "webvtt", "text",
    "dvb_teletext",
}

SIDECAR_SUFFIXES = {".srt", ".vtt", ".ass", ".ssa"}

#: Common 3-letter language tags → display names (label niceties only).
_LANG_NAMES = {
    "en": "English", "eng": "English", "hi": "Hindi", "hin": "Hindi",
    "es": "Spanish", "spa": "Spanish", "fr": "French", "fra": "French",
    "fre": "French", "de": "German", "deu": "German", "ger": "German",
    "pt": "Portuguese", "por": "Portuguese", "ja": "Japanese",
    "jpn": "Japanese", "ko": "Korean", "kor": "Korean", "zh": "Chinese",
    "chi": "Chinese", "zho": "Chinese", "ar": "Arabic", "ara": "Arabic",
    "ru": "Russian", "rus": "Russian", "id": "Indonesian", "ind": "Indonesian",
}

#: ``movie.eng.srt`` / ``movie-eng.srt`` / ``movie.en.srt`` → "eng"/"en"
_SIDECAR_LANG_RE = re.compile(r"[._-]([A-Za-z]{2,3})[._-][^.]*$")


class SubtitleTrack(BaseModel):
    """One selectable subtitle source (public shape; no server secrets)."""

    id: str  # "emb:<stream_index>" or "ext:<filename>"
    origin: Literal["embedded", "external"]
    stream_index: int | None = None
    filename: str | None = None
    codec: str
    language: str | None = None
    language_label: str | None = None
    title: str | None = None
    is_default: bool = False
    is_forced: bool = False
    #: False for bitmap codecs (PGS/DVB subtitles) — listed for honesty,
    #: but not usable as a transcript source.
    extractable: bool = True
    label: str = ""


class SubtitleSelection(BaseModel):
    """What the user chose (persisted verbatim on the source row)."""

    method: Literal["subtitle_track", "transcription"]
    track: SubtitleTrack | None = None
    #: Optional language override for ``method="transcription"`` (ISO code or name;
    #: None = global setting / auto-detect).
    language: str | None = None
    #: True when the system picked the only available track automatically.
    auto: bool = False
    selected_at: str = ""


def _label(codec: str, language: str | None, title: str | None,
           origin: str, filename: str | None) -> str:
    lang = _LANG_NAMES.get((language or "").lower(),
                           language.upper() if language else "Unknown language")
    what = title or filename or f"{codec.upper()} track"
    return f"{lang} — {what} ({'embedded' if origin == 'embedded' else 'external file'})"


def _lang_label(language: str | None) -> str | None:
    if not language:
        return None
    return _LANG_NAMES.get(language.lower(), language.upper())


def detect_subtitles_for_file(
    filepath: Path | str,
    media_info: dict[str, Any] | None = None,
) -> list[SubtitleTrack]:
    """Embedded streams (from probed media_info) + external sidecar files next to filepath."""
    tracks: list[SubtitleTrack] = []
    path = Path(filepath)
    subs = (media_info or {}).get("subtitles") or []
    for s in subs:
        codec = str(s.get("codec") or "unknown").lower()
        lang = s.get("language")
        idx = s.get("stream_index")
        t = SubtitleTrack(
            id=f"emb:{idx}",
            origin="embedded",
            stream_index=idx,
            codec=codec,
            language=lang,
            language_label=_lang_label(lang),
            title=s.get("title"),
            is_default=bool(s.get("is_default")),
            is_forced=bool(s.get("is_forced")),
            extractable=codec in TEXT_SUBTITLE_CODECS,
        )
        t.label = _label(codec, lang, s.get("title"), "embedded", None)
        tracks.append(t)

    if path.parent.is_dir():
        for sibling in sorted(path.parent.iterdir()):
            if sibling.suffix.lower() not in SIDECAR_SUFFIXES or not sibling.is_file():
                continue
            if not sibling.name.startswith(path.stem):
                continue  # sidecars belong to THIS source
            stem_rest = sibling.name[len(path.stem):]
            m = _SIDECAR_LANG_RE.search(stem_rest)
            lang = m.group(1).lower() if m else None
            codec = sibling.suffix.lower().lstrip(".")
            t = SubtitleTrack(
                id=f"ext:{sibling.name}",
                origin="external",
                filename=sibling.name,
                codec=codec,
                language=lang,
                language_label=_lang_label(lang),
                extractable=True,  # sidecars are text formats by extension
            )
            t.label = _label(codec, lang, None, "external", sibling.name)
            tracks.append(t)
    return tracks


def detect_subtitle_tracks(source: SourceVideo) -> list[SubtitleTrack]:
    """Embedded streams (from the stored probe) + external sidecar files."""
    return detect_subtitles_for_file(
        source.storage_path or "",
        media_info=source.media_info,
    )


def match_subtitle_track(
    tracks: list[SubtitleTrack],
    preference: str = "english",
) -> SubtitleTrack | None:
    """Find the best extractable SubtitleTrack matching user preference.

    Supported preferences:
    - 'whisper_asr' / 'transcription' / 'none' / 'audio' -> None (forces Whisper ASR)
    - 'first_available' / 'auto' / 'any' -> returns first extractable track
    - 'english' / 'en' / 'eng' -> matches English text track
    - 'hindi' / 'hi' / 'hin' -> matches Hindi text track
    - Specific track ID (e.g. 'emb:2' or 'ext:ep1.en.srt')
    - Any language name or ISO code.
    """
    pref = (preference or "").strip().lower()
    if pref in {"whisper_asr", "audio_asr", "transcription", "none", "audio", "whisper"}:
        return None

    usable = extractable_tracks(tracks)
    if not usable:
        return None

    if pref in {"first_available", "auto", "any", "first"}:
        return usable[0]

    # Specific track ID match
    for t in usable:
        if t.id.lower() == pref:
            return t

    # Language code aliases
    lang_alias_map: dict[str, set[str]] = {
        "english": {"en", "eng", "english"},
        "en": {"en", "eng", "english"},
        "eng": {"en", "eng", "english"},
        "hindi": {"hi", "hin", "hindi"},
        "hi": {"hi", "hin", "hindi"},
        "hin": {"hi", "hin", "hindi"},
        "japanese": {"ja", "jpn", "japanese"},
        "ja": {"ja", "jpn", "japanese"},
        "jpn": {"ja", "jpn", "japanese"},
        "spanish": {"es", "spa", "spanish"},
        "french": {"fr", "fra", "fre", "french"},
        "german": {"de", "deu", "ger", "german"},
    }

    target_tokens = lang_alias_map.get(pref, {pref})

    # 1. Exact or alias match on track language code or language_label
    for t in usable:
        t_lang = (t.language or "").lower()
        t_label = (t.language_label or "").lower()
        t_title = (t.title or "").lower()
        if t_lang in target_tokens or t_label in target_tokens:
            return t
        if any(token in t_title for token in target_tokens if len(token) > 2):
            return t

    return None


def extractable_tracks(tracks: list[SubtitleTrack]) -> list[SubtitleTrack]:
    return [t for t in tracks if t.extractable]


def choice_status(tracks: list[SubtitleTrack]) -> str:
    """``no_subtitles`` | ``single`` | ``multiple`` — drives the UI + gate."""
    n = len(extractable_tracks(tracks))
    return "no_subtitles" if n == 0 else ("single" if n == 1 else "multiple")


def find_track(tracks: list[SubtitleTrack], track_id: str) -> SubtitleTrack | None:
    return next((t for t in tracks if t.id == track_id), None)


def selection_from_json(raw: dict[str, Any] | None) -> SubtitleSelection | None:
    """Parse the stored selection (None when unset / legacy rows)."""
    if not raw:
        return None
    try:
        return SubtitleSelection.model_validate(raw)
    except Exception:  # noqa: BLE001 — corrupt selection = no selection
        return None


def auto_selection(tracks: list[SubtitleTrack]) -> SubtitleSelection | None:
    """The sensible default when exactly one usable track exists."""
    usable = extractable_tracks(tracks)
    if len(usable) != 1:
        return None
    return SubtitleSelection(method="subtitle_track", track=usable[0],
                             auto=True)
