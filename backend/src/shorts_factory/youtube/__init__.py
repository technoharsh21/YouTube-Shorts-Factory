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

from .auto_scheduler import (
    CatchupUploadAction,
    DailyCatchupReport,
    PublishingSlotConfig,
    ScheduledPublishSlot,
    YouTubeAutoScheduler,
    allocate_publishing_plan,
    calculate_slot_times,
    interleave_shorts_by_type_or_lang,
)

from .metadata_builder import (
    build_youtube_upload_metadata,
    clean_series_title,
    generate_youtube_description,
    generate_youtube_tags,
    get_short_category_label,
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
    "CatchupUploadAction",
    "DailyCatchupReport",
    "PublishingSlotConfig",
    "RETRYABLE_KINDS",
    "SCHEDULE_TRANSITIONS",
    "ScheduleConflictError",
    "ScheduleRepository",
    "ScheduleState",
    "ScheduledPublishSlot",
    "UploadDeps",
    "UploadMetadata",
    "UploadNotAllowed",
    "UploadPreconditionError",
    "UploadRunner",
    "YOUTUBE_JOB_TYPES",
    "YouTubeApiError",
    "YouTubeAutoScheduler",
    "YouTubeUploadService",
    "allocate_publishing_plan",
    "build_youtube_upload_metadata",
    "calculate_slot_times",
    "clean_series_title",
    "generate_youtube_description",
    "generate_youtube_tags",
    "get_short_category_label",
    "interleave_shorts_by_type_or_lang",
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

