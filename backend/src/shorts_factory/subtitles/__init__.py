"""Subtitle package (Phase 6).

Captions are DERIVED, never invented: timings come from the timed
narration script or the source transcript (word timestamps preferred,
segment split as the documented fallback). Nothing here asks an LLM for a
timestamp, and nothing here builds an FFmpeg command line — the writers
produce ASS/SRT text from validated models and the renderer owns the
``ass`` filter argument.

Public surface:
  ensure_captions  — generate + validate + persist (+ reuse) sidecars
  CaptionDocument, Caption, CaptionWord, CaptionStyle,
  CaptionGroupingConfig — schema types
  validate_caption_document — pre-render gate
"""

from .ass import ass_timestamp, render_ass, write_ass
from .grouping import group_timed_words, wrap_lines
from .model import (
    Caption,
    CaptionDocument,
    CaptionError,
    CaptionGroupingConfig,
    CaptionSource,
    CaptionStyle,
    CaptionTimingOrigin,
    CaptionWord,
    ass_color,
)
from .service import (
    KIND_ASS,
    KIND_SRT,
    CaptionArtifacts,
    caption_fingerprint,
    captions_meta,
    doc_path,
    ensure_captions,
    resolve_font,
)
from .srt import render_srt, write_srt
from .timing import narration_words, transcript_words
from .validate import (
    assert_caption_document_renderable,
    est_text_height_px,
    est_text_width_px,
    validate_caption_document,
)

__all__ = [
    "KIND_ASS",
    "KIND_SRT",
    "Caption",
    "CaptionArtifacts",
    "CaptionDocument",
    "CaptionError",
    "CaptionGroupingConfig",
    "CaptionSource",
    "CaptionStyle",
    "CaptionTimingOrigin",
    "CaptionWord",
    "ass_color",
    "ass_timestamp",
    "assert_caption_document_renderable",
    "caption_fingerprint",
    "captions_meta",
    "doc_path",
    "ensure_captions",
    "est_text_height_px",
    "est_text_width_px",
    "group_timed_words",
    "narration_words",
    "render_ass",
    "render_srt",
    "resolve_font",
    "transcript_words",
    "validate_caption_document",
    "wrap_lines",
    "write_ass",
    "write_srt",
]
