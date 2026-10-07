"""OpenShorts integration API routes (Phase 9 Part A, ADR-021).

NO provider work happens in the request path: ``POST …/process`` only
validates, writes the durable ``external_job`` row and enqueues — the
worker does submit/poll/download/import. Responses carry no credentials
(there are none on these rows; the API key never leaves settings).
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, status

from ..config import Settings
from ..db.database import Database
from ..db.repos import ArtifactRepository, SourceVideoRepository
from ..external import (
    ExternalJobRepository,
    ExternalProviderDisabled,
    OpenShortsService,
    make_openshorts_client,
)
from ..jobs.queue import JobQueue
from ..media.ffmpeg import FFmpegService
from ..media.ingest import SourceIngestor
from ..storage.layout import StorageLayout
from .schemas import (
    ExternalJobResponse,
    OpenShortsProcessRequest,
    OpenShortsProcessResponse,
    OpenShortsStatusResponse,
)

_openshorts: OpenShortsService | None = None


def _os_service() -> OpenShortsService:
    if _openshorts is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="OpenShorts service not initialised")
    return _openshorts


def init_openshorts_service(
    db: Database,
    queue: JobQueue,
    settings: Settings,
    storage: StorageLayout,
) -> None:
    """Called once from the API lifespan after the queue is created.
    Wiring mirrors the worker so both processes drive the same rows."""
    global _openshorts
    media = FFmpegService.from_settings(settings)
    _openshorts = OpenShortsService(
        settings=settings,
        queue=queue,
        client=make_openshorts_client(settings),
        jobs=ExternalJobRepository(db),
        sources=SourceVideoRepository(db),
        ingestor=SourceIngestor(
            SourceVideoRepository(db), ArtifactRepository(db), storage,
            settings),
        media=media,
        storage=storage,
    )


# ---------------------------------------------------------------------------
# Provider status (UI card: Enabled / Connection status / Base URL / Test)
# ---------------------------------------------------------------------------

_os = APIRouter(prefix="/openshorts", tags=["openshorts"])


@_os.get("/status", response_model=OpenShortsStatusResponse)
def openshorts_status() -> OpenShortsStatusResponse:
    """Enabled flag + base URL (user-configured, not secret). No live
    probe here — the UI calls test-connection explicitly."""
    svc = _os_service()
    enabled = svc.settings.openshorts_enabled and svc.client is not None
    return OpenShortsStatusResponse(
        enabled=enabled,
        reachable=False,
        detail=svc.settings.openshorts_base_url or "",
    )


@_os.post("/test-connection", response_model=OpenShortsStatusResponse)
def openshorts_test_connection() -> OpenShortsStatusResponse:
    """Live health probe against the provider. Detail is sanitized; the
    API key never appears in any response."""
    svc = _os_service()
    result: dict[str, Any] = svc.test_connection()
    return OpenShortsStatusResponse.model_validate(result)


_os_jobs = APIRouter(prefix="/openshorts/jobs", tags=["openshorts"])


@_os_jobs.get("/{external_job_id}", response_model=ExternalJobResponse)
def get_external_job(external_job_id: str) -> ExternalJobResponse:
    svc = _os_service()
    row = svc.jobs.get(external_job_id)
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"external job {external_job_id} not found")
    return ExternalJobResponse.model_validate(row)


# ---------------------------------------------------------------------------
# Project-scoped submit + listing
# ---------------------------------------------------------------------------

_os_projects = APIRouter(prefix="/projects/{project_id}/openshorts",
                         tags=["openshorts"])


@_os_projects.post("/process", response_model=OpenShortsProcessResponse)
def openshorts_process(
    project_id: str, body: OpenShortsProcessRequest
) -> OpenShortsProcessResponse:
    """Submit a source for external processing.

    Idempotent by (source content hash, output_format): a repeat call
    replays the existing row (``created=false``); a FAILED row is rearmed
    (``retried=true``) — never a duplicate provider job."""
    svc = _os_service()
    try:
        result = svc.request_process(
            project_id, body.source_id, output_format=body.output_format)
    except ExternalProviderDisabled as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return OpenShortsProcessResponse.model_validate(result)


@_os_projects.get("/jobs", response_model=list[ExternalJobResponse])
def list_external_jobs(project_id: str) -> list[ExternalJobResponse]:
    svc = _os_service()
    return [ExternalJobResponse.model_validate(row)
            for row in svc.jobs.list_for_project(project_id)]


__all__ = ["_os", "_os_jobs", "_os_projects", "init_openshorts_service"]
