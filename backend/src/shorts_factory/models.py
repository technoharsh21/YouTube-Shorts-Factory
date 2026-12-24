"""Domain models and enums shared by repositories, API, and worker."""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


class JobStatus(Enum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    RETRYING = "RETRYING"


class JobAttemptStatus(Enum):
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    STALE = "STALE"


#: Explicit, validated job state machine. Every transition not listed here is
#: rejected by the repository layer (and by the DB CHECK constraints).
JOB_TRANSITIONS: dict[JobStatus, set[JobStatus]] = {
    JobStatus.PENDING: {JobStatus.RUNNING, JobStatus.CANCELLED},
    JobStatus.RUNNING: {
        JobStatus.COMPLETED,
        JobStatus.FAILED,
        JobStatus.RETRYING,
        JobStatus.CANCELLED,
    },
    JobStatus.RETRYING: {JobStatus.RUNNING, JobStatus.CANCELLED},
    JobStatus.COMPLETED: set(),
    JobStatus.FAILED: {JobStatus.RETRYING},  # manual retry only, while attempts remain
    JobStatus.CANCELLED: set(),
}


def validate_job_transition(current: JobStatus, target: JobStatus) -> None:
    if target not in JOB_TRANSITIONS[current]:
        raise InvalidJobTransition(
            f"job state transition not allowed: {current.value} -> {target.value}"
        )


class InvalidJobTransition(ValueError):
    pass


class User(BaseModel):
    id: str
    username: str
    display_name: str = ""
    is_admin: bool = False
    created_at: datetime
    updated_at: datetime


class Project(BaseModel):
    id: str
    user_id: str | None = None
    name: str = Field(min_length=1, max_length=200)
    status: str = "active"
    storage_path: str
    settings: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime
    updated_at: datetime


class SourceVideo(BaseModel):
    id: str
    project_id: str
    filename: str
    storage_path: str
    sha256: str | None = None
    duration_s: float | None = None
    size_bytes: int | None = None
    media_info: dict[str, Any] = Field(default_factory=dict)
    #: Transcript-source choice (subtitle track vs audio transcription).
    #: {} = not chosen yet. See subtitles/detect.py.
    subtitle_selection: dict[str, Any] = Field(default_factory=dict)
    status: str = "registered"
    created_at: datetime
    updated_at: datetime


class Job(BaseModel):
    id: str
    project_id: str | None = None
    source_id: str | None = None
    type: str
    status: JobStatus = JobStatus.PENDING
    idempotency_key: str | None = None
    input: dict[str, Any] = Field(default_factory=dict)
    output: dict[str, Any] = Field(default_factory=dict)
    progress: float = Field(default=0.0, ge=0.0, le=1.0)
    attempt: int = 0
    max_attempts: int = 3
    worker_id: str | None = None
    cancel_requested: bool = False
    error: str | None = None
    created_at: datetime
    updated_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None


class JobAttempt(BaseModel):
    id: int
    job_id: str
    attempt: int
    worker_id: str | None = None
    status: JobAttemptStatus
    error: str | None = None
    started_at: datetime
    finished_at: datetime | None = None


class Artifact(BaseModel):
    id: str
    project_id: str | None = None
    job_id: str | None = None
    source_id: str | None = None
    kind: str
    storage_path: str
    checksum_sha256: str | None = None
    size_bytes: int | None = None
    meta: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime
