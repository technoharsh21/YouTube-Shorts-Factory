"""Phase 12: VLM semantic understanding API routes.

Routes:
  GET  /candidates/{id}/vision    — get VLM analysis for a candidate
  POST /candidates/{id}/vision    — trigger VLM analysis for a candidate
  GET  /sources/{id}/vision      — list VLM analyses for all candidates of a source
  POST /sources/{id}/vision      — trigger VLM analysis for multiple candidates
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, Field

from ..config import Settings
from ..db.database import Database
from ..db.repos import VisionAnalysisRepository

_vlm = APIRouter(prefix="/vision", tags=["vision"])

_db: Database | None = None
_settings: Settings | None = None


def init_vlm_routes(db: Database, settings: Settings) -> None:
    global _db, _settings
    _db = db
    _settings = settings


class VisionAnalysisResponse(BaseModel):
    """Response for VLM analysis on a candidate."""

    candidate_id: str
    source_id: str
    provider: str
    model: str
    prompt_id: str
    prompt_version: int
    status: str  # "completed" | "failed" | "pending"
    frame_count: int
    semantic: dict[str, Any] | None = None
    fingerprint: str | None = None
    requirement_match_score: float | None = None
    requirement_match_reason: str = ""
    failure_reason: str | None = None
    created_at: str | None = None
    vlm_enabled: bool = False


class VisionSourceResponse(BaseModel):
    """List of VLM analyses for a source."""

    source_id: str
    analyses: list[VisionAnalysisResponse]
    vlm_enabled: bool = False


class VisionTriggerResponse(BaseModel):
    """Response when VLM analysis is triggered."""

    candidate_id: str
    source_id: str
    status: str
    message: str


# ---------------------------------------------------------------------------
# Candidate routes
# ---------------------------------------------------------------------------


@_vlm.get(
    "/candidates/{candidate_id}",
    response_model=VisionAnalysisResponse,
    summary="Get VLM analysis for a candidate",
)
def get_candidate_vision(candidate_id: str) -> VisionAnalysisResponse:
    """Get VLM semantic analysis for a specific candidate.

    Returns the analysis if available, or a response indicating VLM is disabled
    or no analysis has been performed yet.
    """
    assert _db is not None and _settings is not None

    if not _settings.vlm_enabled:
        return VisionAnalysisResponse(
            candidate_id=candidate_id,
            source_id="",
            provider="none",
            model="",
            prompt_id="",
            prompt_version=0,
            status="disabled",
            frame_count=0,
            semantic=None,
            failure_reason=None,
            vlm_enabled=False,
        )

    repo = VisionAnalysisRepository(_db)
    row = repo.get_by_candidate(candidate_id)

    if row is None:
        return VisionAnalysisResponse(
            candidate_id=candidate_id,
            source_id="",
            provider=_settings.vlm_provider,
            model=_settings.vlm_model,
            prompt_id="vision-semantic/analyze",
            prompt_version=1,
            status="pending",
            frame_count=0,
            semantic=None,
            failure_reason=None,
            vlm_enabled=True,
        )

    result = row.get("result", {})
    requirement_match: dict[str, Any] = result.get("requirement_match", {})

    return VisionAnalysisResponse(
        candidate_id=row["candidate_id"],
        source_id=row["source_id"],
        provider=row["provider"],
        model=row["model"],
        prompt_id=row["prompt_id"],
        prompt_version=row["prompt_version"],
        status=row["status"],
        frame_count=row["frame_count"],
        semantic=result.get("visual"),
        fingerprint=row["fingerprint"],
        requirement_match_score=requirement_match.get("score"),
        requirement_match_reason=requirement_match.get("reason", ""),
        failure_reason=row.get("failure_reason"),
        created_at=row.get("created_at"),
        vlm_enabled=True,
    )


# ---------------------------------------------------------------------------
# Source routes
# ---------------------------------------------------------------------------


@_vlm.get(
    "/sources/{source_id}",
    response_model=VisionSourceResponse,
    summary="List VLM analyses for a source",
)
def get_source_vision(source_id: str) -> VisionSourceResponse:
    """List all VLM analyses for a source's candidates."""
    assert _db is not None and _settings is not None

    if not _settings.vlm_enabled:
        return VisionSourceResponse(
            source_id=source_id,
            analyses=[],
            vlm_enabled=False,
        )

    repo = VisionAnalysisRepository(_db)
    rows = repo.list_for_source(source_id)

    analyses: list[VisionAnalysisResponse] = []
    for row in rows:
        result = row.get("result", {})
        requirement_match: dict[str, Any] = result.get("requirement_match", {})
        analyses.append(VisionAnalysisResponse(
            candidate_id=row["candidate_id"],
            source_id=row["source_id"],
            provider=row["provider"],
            model=row["model"],
            prompt_id=row["prompt_id"],
            prompt_version=row["prompt_version"],
            status=row["status"],
            frame_count=row["frame_count"],
            semantic=result.get("visual"),
            fingerprint=row["fingerprint"],
            requirement_match_score=requirement_match.get("score"),
            requirement_match_reason=requirement_match.get("reason", ""),
            failure_reason=row.get("failure_reason"),
            created_at=row.get("created_at"),
            vlm_enabled=True,
        ))

    return VisionSourceResponse(
        source_id=source_id,
        analyses=analyses,
        vlm_enabled=True,
    )


# ---------------------------------------------------------------------------
# Status route
# ---------------------------------------------------------------------------


class VLMStatusResponse(BaseModel):
    enabled: bool
    provider: str
    model: str
    capabilities: list[str] = Field(default_factory=list)


@_vlm.get("/status", response_model=VLMStatusResponse, summary="VLM status")
def get_vlm_status() -> VLMStatusResponse:
    """Return VLM configuration status."""
    assert _settings is not None

    caps: list[str] = []
    if _settings.vlm_enabled:
        caps.append("vision")
        caps.append("structured_json")
        if _settings.vlm_provider == "mock":
            caps.append("mock")

    return VLMStatusResponse(
        enabled=_settings.vlm_enabled,
        provider=_settings.vlm_provider,
        model=_settings.vlm_model,
        capabilities=caps,
    )
