"""Review / approval / versioning domain (Phase 7, ADR-019).

The review state machine is separate from pipeline status: a Short reaching
``completed`` is a pipeline fact; human approval is an independent,
server-authoritative fact in ``shorts.meta_json.review``. ``ready_for_publish``
is never stored — :func:`is_publishable` computes it.
"""

from .model import (
    ACTION_TARGET,
    CRITICAL_CHECKS,
    NOTE_CATEGORIES,
    REVIEW_ACTIONS,
    REVIEW_STATUSES,
    REVIEW_TRANSITIONS,
    NoteCategory,
    ReviewAction,
    ReviewChecklist,
    ReviewError,
    ReviewNote,
    ReviewStatus,
    ShortReview,
    apply_transition,
    initial_review,
)
from .service import (
    MetaWriter,
    get_review,
    is_publishable,
    request_changes,
    require_review,
    start_review,
    update_notes,
)

__all__ = [
    "ACTION_TARGET",
    "CRITICAL_CHECKS",
    "NOTE_CATEGORIES",
    "REVIEW_ACTIONS",
    "REVIEW_STATUSES",
    "REVIEW_TRANSITIONS",
    "MetaWriter",
    "NoteCategory",
    "ReviewAction",
    "ReviewChecklist",
    "ReviewError",
    "ReviewNote",
    "ReviewStatus",
    "ShortReview",
    "apply_transition",
    "get_review",
    "initial_review",
    "is_publishable",
    "request_changes",
    "require_review",
    "start_review",
    "update_notes",
]
