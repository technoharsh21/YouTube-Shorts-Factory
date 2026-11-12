"""Thumbnail package (Phase 6 and local designed-thumbnail extension).

Thumbnails remain source-backed: designed mode combines extracted frames and
bounded narration-hook text locally, while frame mode preserves the original
single-frame output. No generative image model invents pixels.

Public surface:
  ensure_thumbnail          — select + extract + validate + persist
  select_thumbnail_timestamp — evidence-backed strategy chain
  extract_thumbnail         — single-frame FFmpeg extraction
"""

from .design import (
    compose_designed_thumbnail,
    normalize_title,
    split_title_emojis,
    support_timestamps,
    title_from_script,
)
from .extract import ThumbnailError, extract_thumbnail, validate_thumbnail_file
from .selection import ThumbnailSelection, ThumbnailStrategy, select_thumbnail_timestamp
from .service import KIND_THUMBNAIL, ThumbnailArtifacts, ensure_thumbnail, thumbnail_meta

__all__ = [
    "KIND_THUMBNAIL",
    "ThumbnailArtifacts",
    "ThumbnailError",
    "ThumbnailSelection",
    "ThumbnailStrategy",
    "compose_designed_thumbnail",
    "ensure_thumbnail",
    "extract_thumbnail",
    "normalize_title",
    "select_thumbnail_timestamp",
    "split_title_emojis",
    "support_timestamps",
    "thumbnail_meta",
    "title_from_script",
    "validate_thumbnail_file",
]
