"""Analysis pipeline: five independently-executable persistent jobs.

    source.validate → source.metadata → audio.extract → transcribe → scene.detect

Each stage is its own queue job (own state, retries, progress, cancellation).
A stage that completes with ``"pipeline": true`` in its input enqueues the
next stage. Every stage is resumable: valid existing artifacts (verified by
SHA-256 + config fingerprint) are reused, never blindly redone; corrupt
artifacts (missing file or checksum mismatch) are invalidated and rebuilt.

Design documented in ADR-013.
"""

from .candidates import (
    CANDIDATE_JOB_TYPES,
    CANDIDATE_STAGE_ORDER,
    CandidateDeps,
    CandidateRunner,
    enqueue_candidate_run,
)
from .shorts import (
    SHORT_JOB_TYPES,
    SHORT_STAGE_ORDER,
    ShortDeps,
    ShortRunner,
    build_edited_script,
    edit_script,
    enqueue_short,
    enqueue_short_from,
    regenerate_short,
)
from .stages import (
    STAGE_ORDER,
    StageDeps,
    StageRunner,
    enqueue_analysis,
)

__all__ = [
    "STAGE_ORDER",
    "CANDIDATE_STAGE_ORDER",
    "CANDIDATE_JOB_TYPES",
    "SHORT_JOB_TYPES",
    "SHORT_STAGE_ORDER",
    "StageDeps",
    "StageRunner",
    "enqueue_analysis",
    "CandidateDeps",
    "CandidateRunner",
    "enqueue_candidate_run",
    "ShortDeps",
    "ShortRunner",
    "enqueue_short",
    "enqueue_short_from",
    "regenerate_short",
    "edit_script",
    "build_edited_script",
]
