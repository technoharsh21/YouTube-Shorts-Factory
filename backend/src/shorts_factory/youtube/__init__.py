"""YouTube metadata and domain helpers (manual publication)."""

from __future__ import annotations

from .errors import (
    RETRYABLE_KINDS,
    ErrorKind,
    YouTubeApiError,
    sanitize_error_message,
)
from .metadata_builder import (
    build_youtube_upload_metadata,
    clean_series_title,
    generate_youtube_description,
    generate_youtube_tags,
    get_short_category_label,
)
from .model import PrivacyStatus, UploadMetadata, upload_fingerprint

__all__ = [
    "ErrorKind",
    "PrivacyStatus",
    "RETRYABLE_KINDS",
    "UploadMetadata",
    "YouTubeApiError",
    "build_youtube_upload_metadata",
    "clean_series_title",
    "generate_youtube_description",
    "generate_youtube_tags",
    "get_short_category_label",
    "sanitize_error_message",
    "upload_fingerprint",
]
