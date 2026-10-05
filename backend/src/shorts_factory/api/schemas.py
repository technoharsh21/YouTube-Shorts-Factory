"""Pydantic request/response schemas for the FastAPI layer."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class HealthResponse(BaseModel):
    ok: bool
    version: str
    schema_version: int
    storage_writable: bool
    ffmpeg_available: bool | None = None


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)


class ProjectResponse(BaseModel):
    id: str
    name: str
    status: str
    storage_path: str
    settings: dict[str, Any]
    created_at: datetime
    updated_at: datetime


class JobCreate(BaseModel):
    type: str = Field(min_length=1, max_length=100)
    input_data: dict[str, Any] = Field(default_factory=dict)
    project_id: str | None = None
    idempotency_key: str | None = None
    max_attempts: int = Field(default=3, ge=1, le=10)


class JobResponse(BaseModel):
    id: str
    project_id: str | None
    type: str
    status: str
    progress: float
    attempt: int
    max_attempts: int
    worker_id: str | None
    cancel_requested: bool
    error: str | None
    input: dict[str, Any]
    output: dict[str, Any]
    created_at: datetime
    updated_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class QueueStatusResponse(BaseModel):
    running_job_id: str | None
    queued_count: int


class SourceVideoRegister(BaseModel):
    project_id: str = Field(min_length=1)
    filename: str = Field(min_length=1, max_length=500)
    storage_path: str = Field(min_length=1)
    media_info: dict[str, Any] = Field(default_factory=dict)


class SourceVideoResponse(BaseModel):
    id: str
    project_id: str
    filename: str
    storage_path: str
    sha256: str | None
    duration_s: float | None
    size_bytes: int | None = None
    media_info: dict[str, Any]
    status: str
    created_at: datetime
    updated_at: datetime


class SourceImportRequest(BaseModel):
    project_id: str = Field(min_length=1)
    source_path: str = Field(min_length=1)


class StageStatusResponse(BaseModel):
    stage: str
    job_id: str | None = None
    status: str | None = None  # job status, or "not_started"
    progress: float = 0.0
    attempt: int = 0
    error: str | None = None
    output: dict[str, Any] = Field(default_factory=dict)


class ArtifactResponse(BaseModel):
    id: str
    kind: str
    storage_path: str
    checksum_sha256: str | None
    size_bytes: int | None
    meta: dict[str, Any]
    created_at: datetime


class AnalysisStatusResponse(BaseModel):
    source_id: str
    source_status: str
    stages: list[StageStatusResponse]
    artifacts: list[ArtifactResponse]


# ---------------------------------------------------------------------------
# Phase 3: candidate engine
# ---------------------------------------------------------------------------


class CandidateRunCreate(BaseModel):
    source_id: str = Field(min_length=1)
    requirements: dict[str, Any] = Field(default_factory=dict)


class CandidateRunResponse(BaseModel):
    id: str
    project_id: str
    source_id: str
    source_sha256: str
    requirements: dict[str, Any]
    requirements_fingerprint: str
    status: str
    counts: dict[str, Any]
    error: str | None
    created_at: str
    updated_at: str


class CandidateResponse(BaseModel):
    id: str
    run_id: str
    project_id: str
    source_id: str
    start_s: float
    end_s: float
    duration_s: float
    transcript_segment_ids: list[str]
    scene_ids: list[str]
    text: str
    status: str
    signals: dict[str, Any] | None
    ai_evaluation: dict[str, Any] | None
    final_score: float | None
    score_breakdown: dict[str, Any] | None
    rank: int | None
    rejection_reason: str | None
    created_at: str


class CandidateRunStartResponse(BaseModel):
    run: CandidateRunResponse
    job: JobResponse


class ShortCreate(BaseModel):
    """Request a short for a selected candidate. Requirements come from the
    originating candidate run (not caller-supplied) so the short stays
    traceable to the exact selection criteria."""

    candidate_id: str


class ShortResponse(BaseModel):
    id: str
    project_id: str
    source_id: str
    candidate_id: str
    run_id: str
    status: str
    error: str | None
    requirements: dict[str, Any]
    narration: dict[str, Any] | None
    narration_fingerprint: str | None
    tts_fingerprint: str | None
    audio_fingerprint: str | None
    render_fingerprint: str | None
    output_path: str | None
    meta: dict[str, Any] | None
    created_at: str
    updated_at: str


class ShortStartResponse(BaseModel):
    short: ShortResponse
    job: JobResponse
