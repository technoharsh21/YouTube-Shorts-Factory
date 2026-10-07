"""External processing-provider package (Phase 9 Part A, ADR-021).

An OPTIONAL source of finished clips — the local pipeline remains fully
functional with the provider disabled. The durable job queue stays the
ONLY queue: provider work runs as ``external.openshorts.process`` jobs.
"""

from __future__ import annotations

from .client import (
    ClipInfo,
    ExternalStatus,
    HealthResult,
    HttpOpenShortsClient,
    OpenShortsClient,
    OpenShortsError,
    SubmitResult,
    make_openshorts_client,
)
from .model import (
    EXTERNAL_JOB_TRANSITIONS,
    TERMINAL_EXTERNAL_STATUSES,
    ExternalJobRepository,
    serialize_external_job,
)
from .runner import ExternalDeps, ExternalRunner
from .service import ExternalProviderDisabled, OpenShortsService

#: Job types owned by :class:`ExternalRunner` (worker dispatch table).
EXTERNAL_JOB_TYPES: tuple[str, ...] = ("external.openshorts.process",)

__all__ = [
    "ClipInfo",
    "EXTERNAL_JOB_TRANSITIONS",
    "EXTERNAL_JOB_TYPES",
    "ExternalDeps",
    "ExternalJobRepository",
    "ExternalProviderDisabled",
    "ExternalRunner",
    "ExternalStatus",
    "HealthResult",
    "HttpOpenShortsClient",
    "OpenShortsClient",
    "OpenShortsError",
    "OpenShortsService",
    "SubmitResult",
    "TERMINAL_EXTERNAL_STATUSES",
    "make_openshorts_client",
    "serialize_external_job",
]
