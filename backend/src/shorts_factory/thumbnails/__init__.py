"""Thumbnail package (Phase 6).

Thumbnails are EXTRACTED frames — never AI-generated imagery and never
AI-rendered text. The chosen frame comes from evidence already in the
database (Phase 5 vision tracks) or a documented deterministic fallback;
no component asks a model which frame "looks best".

Public surface:
  ensure_thumbnail          — select + extract + validate + persist
  select_thumbnail_timestamp — evidence-backed strategy chain
  extract_thumbnail         — single-frame FFmpeg extraction
"""

from .extract import ThumbnailError, extract_thumbnail, validate_thumbnail_file
from .selection import ThumbnailSelection, ThumbnailStrategy, select_thumbnail_timestamp
from .service import KIND_THUMBNAIL, ThumbnailArtifacts, ensure_thumbnail, thumbnail_meta

__all__ = [
    "KIND_THUMBNAIL",
    "ThumbnailArtifacts",
    "ThumbnailError",
    "ThumbnailSelection",
    "ThumbnailStrategy",
    "ensure_thumbnail",
    "extract_thumbnail",
    "select_thumbnail_timestamp",
    "thumbnail_meta",
    "validate_thumbnail_file",
]
