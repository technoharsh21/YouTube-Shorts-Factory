"""FastAPI route handlers."""

from __future__ import annotations

import json

from fastapi import APIRouter, HTTPException, status
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from ..candidates.requirements import ShortRequirements
from ..config import Settings
from ..db.database import Database
from ..db.repos import (
    AiJobRepository,
    ArtifactRepository,
    CandidateRepository,
    CandidateRunRepository,
    ProjectRepository,
    SourceVideoRepository,
)
from ..jobs.queue import JobQueue
from ..logging_setup import get_logger
from ..media.ingest import (
    DuplicateSourceError,
    SourceImportError,
    SourceIngestor,
    SourceNotFoundError,
    UnsupportedFormatError,
)
from ..models import SourceVideo
from ..pipeline import (
    CANDIDATE_STAGE_ORDER,
    STAGE_ORDER,
    enqueue_analysis,
    enqueue_candidate_run,
)
from ..storage.layout import StorageLayout
from .schemas import (
    AnalysisStatusResponse,
    ArtifactResponse,
    CandidateResponse,
    CandidateRunCreate,
    CandidateRunResponse,
    CandidateRunStartResponse,
    HealthResponse,
    JobCreate,
    JobResponse,
    ProjectCreate,
    ProjectResponse,
    QueueStatusResponse,
    SourceImportRequest,
    SourceVideoRegister,
    SourceVideoResponse,
    StageStatusResponse,
)

log = get_logger("api")
_router = APIRouter()

# Module-level state (set by lifespan in main.py)
_db: Database | None = None
_queue: JobQueue | None = None
_storage: StorageLayout | None = None
_settings: Settings | None = None
_ffmpeg_available: bool | None = None


def set_state(
    db: Database,
    queue: JobQueue,
    storage: StorageLayout,
    settings: Settings | None = None,
    ffmpeg_available: bool | None = None,
) -> None:
    global _db, _queue, _storage, _settings, _ffmpeg_available
    _db = db
    _queue = queue
    _storage = storage
    _settings = settings
    _ffmpeg_available = ffmpeg_available


def _source_response(src: SourceVideo) -> SourceVideoResponse:
    return SourceVideoResponse(
        id=src.id, project_id=src.project_id, filename=src.filename,
        storage_path=src.storage_path, sha256=src.sha256,
        duration_s=src.duration_s, size_bytes=src.size_bytes,
        media_info=src.media_info, status=src.status,
        created_at=src.created_at, updated_at=src.updated_at,
    )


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
        ffmpeg_available=_ffmpeg_available,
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
        return _source_response(src)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc


@_sources.get("/project/{project_id}", response_model=list[SourceVideoResponse])
def list_sources(project_id: str) -> list[SourceVideoResponse]:
    assert _db is not None
    repo = SourceVideoRepository(_db)
    return [_source_response(s) for s in repo.list_for_project(project_id)]


@_sources.post("/import", response_model=SourceVideoResponse,
               status_code=status.HTTP_201_CREATED)
def import_source(body: SourceImportRequest) -> SourceVideoResponse:
    """Import a source video from a local path: hash, dedupe, immutable copy."""
    assert _db is not None and _storage is not None and _settings is not None
    ingestor = SourceIngestor(
        SourceVideoRepository(_db), ArtifactRepository(_db), _storage, _settings
    )
    try:
        result = ingestor.import_source(body.project_id, body.source_path)
    except SourceNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                            detail=str(exc)) from exc
    except DuplicateSourceError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                            detail=str(exc)) from exc
    except UnsupportedFormatError as exc:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail=str(exc)) from exc
    except SourceImportError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail=str(exc)) from exc
    return _source_response(result.source)


@_sources.get("/{source_id}", response_model=SourceVideoResponse)
def get_source(source_id: str) -> SourceVideoResponse:
    assert _db is not None
    src = SourceVideoRepository(_db).get(source_id)
    if src is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                            detail="source not found")
    return _source_response(src)


@_sources.post("/{source_id}/analyze", response_model=JobResponse,
               status_code=status.HTTP_202_ACCEPTED)
def analyze_source(source_id: str) -> JobResponse:
    """Start (or join) the analysis pipeline for an imported source."""
    assert _db is not None and _queue is not None
    src = SourceVideoRepository(_db).get(source_id)
    if src is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                            detail="source not found")
    job = enqueue_analysis(_queue, source_id, src.project_id)
    return JobResponse(
        id=job.id, project_id=job.project_id, type=job.type,
        status=job.status.value, progress=job.progress,
        attempt=job.attempt, max_attempts=job.max_attempts,
        worker_id=job.worker_id, cancel_requested=job.cancel_requested,
        error=job.error, input=job.input, output=job.output,
        created_at=job.created_at, updated_at=job.updated_at,
        started_at=job.started_at, finished_at=job.finished_at,
    )


@_sources.get("/{source_id}/analysis", response_model=AnalysisStatusResponse)
def analysis_status(source_id: str) -> AnalysisStatusResponse:
    """Per-stage pipeline status plus artifact metadata for a source."""
    assert _db is not None and _queue is not None
    repo = SourceVideoRepository(_db)
    src = repo.get(source_id)
    if src is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                            detail="source not found")
    jobs = _queue.latest_jobs_for_source(source_id, list(STAGE_ORDER))
    stages = []
    for stage in STAGE_ORDER:
        job = jobs.get(stage)
        if job is None:
            stages.append(StageStatusResponse(stage=stage, status="not_started"))
        else:
            stages.append(StageStatusResponse(
                stage=stage, job_id=job.id, status=job.status.value,
                progress=job.progress, attempt=job.attempt,
                error=job.error, output=job.output,
            ))
    artifacts = [
        ArtifactResponse(
            id=a.id, kind=a.kind, storage_path=a.storage_path,
            checksum_sha256=a.checksum_sha256, size_bytes=a.size_bytes,
            meta=a.meta, created_at=a.created_at,
        )
        for a in ArtifactRepository(_db).list_for_source(source_id)
    ]
    return AnalysisStatusResponse(
        source_id=source_id, source_status=src.status,
        stages=stages, artifacts=artifacts,
    )


@_sources.get("/{source_id}/candidate-runs",
              response_model=list[CandidateRunResponse])
def list_source_candidate_runs(source_id: str) -> list[CandidateRunResponse]:
    """Candidate runs for a source, newest first (includes losers/runs)."""
    assert _db is not None
    if SourceVideoRepository(_db).get(source_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                            detail="source not found")
    return [_run_response(r)
            for r in CandidateRunRepository(_db).list_for_source(source_id)]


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


# ---------------------------------------------------------------------------
# Candidate runs (Phase 3)
# ---------------------------------------------------------------------------

_runs = APIRouter(prefix="/candidate-runs", tags=["candidates"])


def _run_response(run: dict) -> CandidateRunResponse:
    return CandidateRunResponse(
        id=run["id"], project_id=run["project_id"],
        source_id=run["source_id"], source_sha256=run["source_sha256"],
        requirements=run["requirements"],
        requirements_fingerprint=run["requirements_fingerprint"],
        status=run["status"], counts=run["counts"], error=run["error"],
        created_at=run["created_at"], updated_at=run["updated_at"],
    )


def _job_response(job) -> JobResponse:
    return JobResponse(
        id=job.id, project_id=job.project_id, type=job.type,
        status=job.status.value, progress=job.progress,
        attempt=job.attempt, max_attempts=job.max_attempts,
        worker_id=job.worker_id, cancel_requested=job.cancel_requested,
        error=job.error, input=job.input, output=job.output,
        created_at=job.created_at, updated_at=job.updated_at,
        started_at=job.started_at, finished_at=job.finished_at,
    )


def _candidate_response(c) -> CandidateResponse:
    return CandidateResponse(
        id=c.candidate_id, run_id=c.run_id, project_id=c.project_id,
        source_id=c.source_id, start_s=c.start_s, end_s=c.end_s,
        duration_s=c.duration_s,
        transcript_segment_ids=c.transcript_segment_ids,
        scene_ids=c.scene_ids, text=c.text, status=c.status,
        signals=c.signals.model_dump() if c.signals else None,
        ai_evaluation=c.ai_evaluation, final_score=c.final_score,
        score_breakdown=c.score_breakdown, rank=c.rank,
        rejection_reason=c.rejection_reason,
        created_at=c.created_at.isoformat(),
    )


@_runs.post("/", response_model=CandidateRunStartResponse,
            status_code=status.HTTP_202_ACCEPTED)
def start_candidate_run(body: CandidateRunCreate) -> CandidateRunStartResponse:
    """Create + enqueue a candidate run. Requires completed analysis."""
    assert _db is not None and _queue is not None
    src = SourceVideoRepository(_db).get(body.source_id)
    if src is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                            detail="source not found")
    # Business validation: all five analysis stages COMPLETED.
    jobs = _queue.latest_jobs_for_source(src.id, list(STAGE_ORDER))
    incomplete = [
        stage for stage in STAGE_ORDER
        if jobs.get(stage) is None
        or jobs[stage].status.value != "COMPLETED"
    ]
    if incomplete:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"analysis not complete; stages pending: "
                   f"{', '.join(incomplete)}")
    if not src.sha256:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                            detail="source has no content hash")

    try:
        req = ShortRequirements.model_validate(body.requirements)
    except ValidationError as exc:
        # JSON-safe error list (exc.errors() may embed exception objects).
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=json.loads(exc.json())) from exc

    runs = CandidateRunRepository(_db)
    # Idempotent join: an unfinished run with the same fingerprint continues.
    fingerprint = req.config_fingerprint()
    for existing_run in runs.list_for_source(src.id):
        if (existing_run["requirements_fingerprint"] == fingerprint
                and existing_run["status"] not in
                ("completed", "failed", "cancelled")):
            jobs_map = _queue.latest_jobs_for_source(src.id, list(CANDIDATE_STAGE_ORDER))
            active_job = next(
                (j for j in jobs_map.values()
                 if j.status.value in ("PENDING", "RUNNING", "RETRYING")),
                None)
            if active_job is not None:
                return CandidateRunStartResponse(
                    run=_run_response(existing_run),
                    job=_job_response(active_job))

    run = runs.create(
        project_id=src.project_id, source_id=src.id,
        source_sha256=src.sha256,
        requirements=req.model_dump(),
        requirements_fingerprint=fingerprint)
    job = enqueue_candidate_run(_queue, run["id"], src.project_id,
                                src.id, req)
    log.info("candidate run started", extra={"context": {
        "run_id": run["id"], "source_id": src.id}})
    return CandidateRunStartResponse(run=_run_response(run),
                                     job=_job_response(job))


@_runs.get("/{run_id}", response_model=CandidateRunResponse)
def get_candidate_run(run_id: str) -> CandidateRunResponse:
    assert _db is not None
    run = CandidateRunRepository(_db).get(run_id)
    if run is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                            detail="candidate run not found")
    return _run_response(run)


@_runs.get("/{run_id}/candidates", response_model=list[CandidateResponse])
def list_run_candidates(run_id: str,
                        limit: int = 200) -> list[CandidateResponse]:
    """All candidates incl. losers (dedup/rejected) — inspectable."""
    assert _db is not None
    run = CandidateRunRepository(_db).get(run_id)
    if run is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                            detail="candidate run not found")
    cands = CandidateRepository(_db).list_for_run(run_id)
    # Ranked first (by rank), then unranked by score/start.
    cands.sort(key=lambda c: (c.rank is None, c.rank or 0,
                              -(c.final_score or 0.0), c.start_s))
    return [_candidate_response(c) for c in cands[:limit]]


@_runs.get("/{run_id}/provenance", response_model=list[dict])
def run_provenance(run_id: str) -> list[dict]:
    """AI call provenance (provider/model/prompt version, incl. failures)."""
    assert _db is not None
    run = CandidateRunRepository(_db).get(run_id)
    if run is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                            detail="candidate run not found")
    return AiJobRepository(_db).list_for_run(run_id)


# Wire sub-routers into main
router = APIRouter()
router.include_router(_router)  # health
router.include_router(_projects)
router.include_router(_sources)
router.include_router(_jobs)
router.include_router(_runs)
