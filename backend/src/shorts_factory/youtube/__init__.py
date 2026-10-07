"""YouTube OAuth + upload domain package (Phase 8, ADR-020).

Public surface used by the API, the worker, and tests. Token material
never leaves this package except through the keystore's encrypted blob.
"""

from __future__ import annotations

from .errors import (
    RETRYABLE_KINDS,
    ErrorKind,
    YouTubeApiError,
    sanitize_error_message,
)
from .model import UploadMetadata, upload_fingerprint
from .runner import UploadDeps, UploadRunner
from .service import (
    OAuthStateRepository,
    UploadNotAllowed,
    UploadPreconditionError,
    YouTubeUploadService,
)

#: Job types owned by :class:`UploadRunner` (worker dispatch table).
YOUTUBE_JOB_TYPES: tuple[str, ...] = ("youtube.upload", "youtube.thumbnail")

__all__ = [
    "RETRYABLE_KINDS",
    "UploadDeps",
    "UploadMetadata",
    "UploadNotAllowed",
    "UploadPreconditionError",
    "UploadRunner",
    "YOUTUBE_JOB_TYPES",
    "YouTubeApiError",
    "YouTubeUploadService",
    "ErrorKind",
    "OAuthStateRepository",
    "sanitize_error_message",
    "upload_fingerprint",
]
