"""FastAPI route handlers."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, status
from fastapi.responses import JSONResponse

from ..db.database import Database
from ..db.repos import ProjectRepository, SourceVideoRepository
from ..jobs.queue import JobQueue
from ..logging_setup import get_logger
from ..storage.layout import StorageLayout
from .schemas import (
    HealthResponse,
    JobCreate,
    JobResponse,
    ProjectCreate,
    ProjectResponse,
    QueueStatusResponse,
    SourceVideoRegister,
    SourceVideoResponse,
)

log = get_logger("api")
_router = APIRouter()

# Module-level state (set by lifespan in main.py)
_db: Database | None = None
_queue: JobQueue | None = None
_storage: StorageLayout | None = None


def set_state(db: Database, queue: JobQueue, storage: StorageLayout) -> None:
    global _db, _queue, _storage
    _db = db
    _queue = queue
    _storage = storage


# ---------------------------------------------------------------------------
# Health
# ---------------------------------------------------------------------------


@_router.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    assert _db is not None, "database not initialised"
    assert _storage is not None, "storage not initialised"
    return HealthResponse(
        ok=_db.is_healthy(),
        version="0.1.0",
        schema_version=_db.schema_version(),
        storage_writable=_storage.is_writable(),
    )


# ---------------------------------------------------------------------------
# Projects
# ---------------------------------------------------------------------------

_projects = APIRouter(prefix="/projects", tags=["projects"])


@_projects.post("/", response_model=ProjectResponse, status_code=status.HTTP_201_CREATED)
def create_project(body: ProjectCreate) -> ProjectResponse:
    assert _db is not None and _storage is not None
    repo = ProjectRepository(_db)
    try:
        created = repo.create(body.name, storage_path="")
        # Fill storage path after creation
        paths = _storage.create_project_layout(created.id)
        # Update storage_path in DB
        with _db.connect() as conn:
            conn.execute(
                "UPDATE projects SET storage_path=? WHERE id=?",
                (str(paths.root), created.id),
            )
        proj = repo.get(created.id)
        assert proj is not None
        return ProjectResponse(
            id=proj.id,
            name=proj.name,
            status=proj.status,
            storage_path=str(paths.root),
            settings=proj.settings,
            created_at=proj.created_at,
            updated_at=proj.updated_at,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc


@_projects.get("/", response_model=list[ProjectResponse])
def list_projects() -> list[ProjectResponse]:
    assert _db is not None
    repo = ProjectRepository(_db)
    return [
        ProjectResponse(
            id=p.id, name=p.name, status=p.status,
            storage_path=p.storage_path, settings=p.settings,
            created_at=p.created_at, updated_at=p.updated_at,
        )
        for p in repo.list()
    ]


@_projects.get("/{project_id}", response_model=ProjectResponse)
def get_project(project_id: str) -> ProjectResponse:
    assert _db is not None
    repo = ProjectRepository(_db)
    proj = repo.get(project_id)
    if proj is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="project not found")
    return ProjectResponse(
        id=proj.id, name=proj.name, status=proj.status,
        storage_path=proj.storage_path, settings=proj.settings,
        created_at=proj.created_at, updated_at=proj.updated_at,
    )


# ---------------------------------------------------------------------------
# Source Videos (registration only in Phase 1)
# ---------------------------------------------------------------------------

_sources = APIRouter(prefix="/sources", tags=["sources"])


@_sources.post("/register", response_model=SourceVideoResponse, status_code=status.HTTP_201_CREATED)
def register_source(body: SourceVideoRegister) -> SourceVideoResponse:
    assert _db is not None
    repo = SourceVideoRepository(_db)
    try:
        src = repo.register(body.project_id, body.filename, body.storage_path, body.media_info)
        return SourceVideoResponse(
            id=src.id, project_id=src.project_id, filename=src.filename,
            storage_path=src.storage_path, sha256=src.sha256,
            duration_s=src.duration_s, media_info=src.media_info,
            status=src.status, created_at=src.created_at, updated_at=src.updated_at,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc


@_sources.get("/project/{project_id}", response_model=list[SourceVideoResponse])
def list_sources(project_id: str) -> list[SourceVideoResponse]:
    assert _db is not None
    repo = SourceVideoRepository(_db)
    return [
        SourceVideoResponse(
            id=s.id, project_id=s.project_id, filename=s.filename,
            storage_path=s.storage_path, sha256=s.sha256,
            duration_s=s.duration_s, media_info=s.media_info,
            status=s.status, created_at=s.created_at, updated_at=s.updated_at,
        )
        for s in repo.list_for_project(project_id)
    ]


# ---------------------------------------------------------------------------
# Jobs
# ---------------------------------------------------------------------------

_jobs = APIRouter(prefix="/jobs", tags=["jobs"])


@_jobs.post("/", response_model=JobResponse, status_code=status.HTTP_201_CREATED)
def enqueue_job(body: JobCreate) -> JobResponse:
    assert _queue is not None
    try:
        job = _queue.enqueue(
            job_type=body.type,
            input_data=body.input_data,
            project_id=body.project_id,
            idempotency_key=body.idempotency_key,
            max_attempts=body.max_attempts,
        )
        return JobResponse(
            id=job.id, project_id=job.project_id, type=job.type,
            status=job.status.value, progress=job.progress,
            attempt=job.attempt, max_attempts=job.max_attempts,
            worker_id=job.worker_id, cancel_requested=job.cancel_requested,
            error=job.error, input=job.input, output=job.output,
            created_at=job.created_at, updated_at=job.updated_at,
            started_at=job.started_at, finished_at=job.finished_at,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        ) from exc


@_jobs.get("/", response_model=list[JobResponse])
def list_jobs(project_id: str | None = None, limit: int = 50) -> list[JobResponse]:
    assert _queue is not None
    jobs = _queue.list_jobs(project_id=project_id, limit=limit)
    return [
        JobResponse(
            id=j.id, project_id=j.project_id, type=j.type,
            status=j.status.value, progress=j.progress,
            attempt=j.attempt, max_attempts=j.max_attempts,
            worker_id=j.worker_id, cancel_requested=j.cancel_requested,
            error=j.error, input=j.input, output=j.output,
            created_at=j.created_at, updated_at=j.updated_at,
            started_at=j.started_at, finished_at=j.finished_at,
        )
        for j in jobs
    ]


@_jobs.get("/{job_id}", response_model=JobResponse)
def get_job(job_id: str) -> JobResponse:
    assert _queue is not None
    job = _queue.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="job not found")
    return JobResponse(
        id=job.id, project_id=job.project_id, type=job.type,
        status=job.status.value, progress=job.progress,
        attempt=job.attempt, max_attempts=job.max_attempts,
        worker_id=job.worker_id, cancel_requested=job.cancel_requested,
        error=job.error, input=job.input, output=job.output,
        created_at=job.created_at, updated_at=job.updated_at,
        started_at=job.started_at, finished_at=job.finished_at,
    )


@_jobs.post("/{job_id}/cancel")
def cancel_job(job_id: str) -> JSONResponse:
    assert _queue is not None
    cancelled = _queue.cancel(job_id)
    return JSONResponse({"cancelled": cancelled, "job_id": job_id})


@_jobs.get("/status/queue", response_model=QueueStatusResponse)
def queue_status() -> QueueStatusResponse:
    assert _queue is not None
    s = _queue.status()
    return QueueStatusResponse(running_job_id=s.running_job_id, queued_count=s.queued_count)


# Wire sub-routers into main
router = APIRouter()
router.include_router(_router)  # health
router.include_router(_projects)
router.include_router(_sources)
router.include_router(_jobs)
