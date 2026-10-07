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
from .schedule import (
    SCHEDULE_TRANSITIONS,
    ScheduleRepository,
    ScheduleState,
    normalize_timezone,
    schedule_fingerprint,
    serialize_schedule,
    to_utc_iso,
    validate_transition,
)
from .service import (
    OAuthStateRepository,
    ScheduleConflictError,
    UploadNotAllowed,
    UploadPreconditionError,
    YouTubeUploadService,
)

#: Job types owned by :class:`UploadRunner` (worker dispatch table).
#: ``schedule_upload`` runs when a schedule's upload window opens;
#: ``schedule_verify`` checks YouTube for the publication flip — both are
#: enqueued ONLY by the worker's own schedule poller (no external cron).
YOUTUBE_JOB_TYPES: tuple[str, ...] = (
    "youtube.upload",
    "youtube.thumbnail",
    "youtube.schedule_upload",
    "youtube.schedule_verify",
)

__all__ = [
    "RETRYABLE_KINDS",
    "SCHEDULE_TRANSITIONS",
    "ScheduleConflictError",
    "ScheduleRepository",
    "ScheduleState",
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
    "normalize_timezone",
    "sanitize_error_message",
    "schedule_fingerprint",
    "serialize_schedule",
    "to_utc_iso",
    "upload_fingerprint",
    "validate_transition",
]
