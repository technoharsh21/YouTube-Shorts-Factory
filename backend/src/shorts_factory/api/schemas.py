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
    media_info: dict[str, Any]
    status: str
    created_at: datetime
    updated_at: datetime
