"""Phase 13: AI provider routing API routes.

Routes:
  GET  /ai/providers      — list configured AI providers
  GET  /ai/models        — list available models
  GET  /ai/health        — last CONNECTIVITY check per provider (or unknown)
  POST /ai/health-check  — run a real connectivity check now
  GET  /ai/config        — routing configuration (no secrets)

Connectivity is a separate fact from configuration: health comes from the
shared ``ai_health_check`` store (a real request through the same provider
factory + auth the pipeline uses), never from "a key exists". No valid
check on record = ``unknown``.

These endpoints NEVER expose API keys, tokens, or authorization headers.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field

from ..ai.healthcheck import (
    HealthCheckBusyError,
    ProviderNotConfiguredError,
    health_rows,
    run_provider_health_check,
)
from ..ai.routing import (
    AICapability,
    AITask,
)
from ..config import Settings
from ..db.database import Database
from ..db.repos import AiHealthCheckRepository

_ai = APIRouter(prefix="/ai", tags=["ai"])

_settings: Settings | None = None
_db: Database | None = None


def init_ai_routes(settings: Settings, db: Database | None = None) -> None:
    global _settings, _db
    _settings = settings
    _db = db


def _require_db() -> Database:
    if _db is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE,
                            "database not ready")
    return _db


# ---------------------------------------------------------------------------
# Response Models
# ---------------------------------------------------------------------------


class ProviderInfo(BaseModel):
    """Non-sensitive information about a configured provider."""

    name: str
    type: str = ""  # "llm" | "vlm" | ""
    model: str = ""
    capabilities: list[str] = Field(default_factory=list)
    enabled: bool = True
    health: str = "unknown"
    priority: int = 10
    task_overrides: dict[str, str] = Field(default_factory=dict)


class ModelInfo(BaseModel):
    """Non-sensitive information about a model."""

    provider: str
    model: str
    type: str = ""  # "llm" | "vlm" | ""
    capabilities: list[str] = Field(default_factory=list)
    priority: int = 10
    enabled: bool = True
    cost_input: float | None = None
    cost_output: float | None = None


class HealthStatus(BaseModel):
    """Provider CONNECTIVITY status (from the last real check)."""

    provider: str
    health: str
    is_healthy: bool = False
    is_degraded: bool = False
    is_unavailable: bool = False
    error: str | None = None
    checked_at: str | None = None
    latency_ms: int | None = None


class HealthCheckRequest(BaseModel):
    """Ask for an immediate connectivity check of one configured provider."""

    provider: str


class RoutingConfig(BaseModel):
    """AI routing configuration (no secrets)."""

    fallback_enabled: bool = True
    max_retries: int = 2
    retry_backoff_base: float = 1.0
    routing_version: str = "1"
    task_overrides: dict[str, dict[str, str]] = Field(default_factory=dict)
    default_llm_provider: str = ""
    default_llm_model: str = ""
    default_vlm_provider: str = ""
    default_vlm_model: str = ""


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@_ai.get(
    "/providers",
    response_model=list[ProviderInfo],
    summary="List configured AI providers",
)
def list_ai_providers() -> list[ProviderInfo]:
    """List all configured AI providers with their capabilities.

    API keys and secrets are NEVER returned.
    """
    assert _settings is not None

    providers: list[ProviderInfo] = []
    # Connectivity = last real check (shared store); never the mere fact
    # that a provider is configured.
    checked = {r["provider"]: r for r in health_rows(_db, _settings)} \
        if _db is not None else {}

    # LLM provider
    if _settings.ai_provider and _settings.ai_provider not in ("none", ""):
        caps = [c.value for c in (AICapability.TEXT, AICapability.STRUCTURED_JSON)]
        prov = ProviderInfo(
            name=_settings.ai_provider,
            type="llm",
            model=_settings.ai_model,
            capabilities=caps,
            enabled=True,
            health=str(checked.get(_settings.ai_provider, {})
                       .get("health", "unknown")),
            priority=10,
        )
        providers.append(prov)

    # VLM provider
    if _settings.vlm_enabled and _settings.vlm_provider:
        caps = [c.value for c in (
            AICapability.VISION,
            AICapability.TEXT,
            AICapability.STRUCTURED_JSON,
        )]
        prov = ProviderInfo(
            name=f"vlm-{_settings.vlm_provider}",
            type="vlm",
            model=_settings.vlm_model,
            capabilities=caps,
            enabled=True,
            health=str(checked.get(_settings.vlm_provider, {})
                       .get("health", "unknown")),
            priority=10,
        )
        providers.append(prov)

    return providers


@_ai.get(
    "/models",
    response_model=list[ModelInfo],
    summary="List available models",
)
def list_models() -> list[ModelInfo]:
    """List all available models from configured providers.

    API keys and secrets are NEVER returned.
    """
    assert _settings is not None

    models: list[ModelInfo] = []

    # LLM models
    if _settings.ai_provider and _settings.ai_provider not in ("none", ""):
        models.append(ModelInfo(
            provider=_settings.ai_provider,
            model=_settings.ai_model,
            type="llm",
            capabilities=[c.value for c in (
                AICapability.TEXT,
                AICapability.STRUCTURED_JSON,
            )],
            priority=10,
            enabled=True,
        ))

    # VLM models
    if _settings.vlm_enabled and _settings.vlm_provider:
        models.append(ModelInfo(
            provider=f"vlm-{_settings.vlm_provider}",
            model=_settings.vlm_model,
            type="vlm",
            capabilities=[c.value for c in (
                AICapability.VISION,
                AICapability.TEXT,
                AICapability.STRUCTURED_JSON,
            )],
            priority=10,
            enabled=True,
        ))

    return models


@_ai.get(
    "/health",
    response_model=list[HealthStatus],
    summary="Provider health status",
)
def get_provider_health() -> list[HealthStatus]:
    """Return the LAST connectivity verdict for configured providers.

    Health states (connectivity, proven by a real request — not by a key
    existing in config):
    - healthy: last check reached the gateway and got a completion
    - unhealthy: last check failed (``error`` carries a safe summary)
    - unknown: no valid check has ever completed for this provider
    """
    assert _settings is not None

    statuses = [_to_status(r) for r in health_rows(_require_db(), _settings)]
    if _settings.vlm_enabled and _settings.vlm_provider:
        statuses.append(HealthStatus(provider=f"vlm-{_settings.vlm_provider}",
                                     health="unknown"))
    return statuses


def _to_status(row: dict[str, Any]) -> HealthStatus:
    health = str(row["health"])
    return HealthStatus(
        provider=str(row["provider"]),
        health=health,
        is_healthy=health == "healthy",
        error=row.get("error"),
        checked_at=row.get("checked_at"),
        latency_ms=row.get("latency_ms"),
    )


@_ai.post(
    "/health-check",
    response_model=HealthStatus,
    summary="Run a provider connectivity check now",
)
def run_health_check(body: HealthCheckRequest) -> HealthStatus:
    """Execute a real, lightweight completion against the configured gateway.

    Uses the same provider factory + auth as the pipeline. 409 when the
    name is not the configured provider or a check is already in flight
    (duplicate checks are refused, not queued).
    """
    assert _settings is not None
    db = _require_db()
    try:
        outcome = run_provider_health_check(_settings, db, body.provider)
    except ProviderNotConfiguredError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
    except HealthCheckBusyError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
    stored = AiHealthCheckRepository(db).latest(outcome.provider)
    assert stored is not None  # run_provider_health_check just wrote it
    return _to_status({**stored, "health": stored["status"]})


@_ai.get(
    "/config",
    response_model=RoutingConfig,
    summary="AI routing configuration",
)
def get_routing_config() -> RoutingConfig:
    """Return AI routing configuration (no secrets).

    This endpoint does NOT expose API keys, tokens, or authorization data.
    """
    assert _settings is not None

    task_overrides: dict[str, dict[str, str]] = {}
    if _settings.ai_evaluation_provider:
        task_overrides[AITask.TEXT_EVALUATION.value] = {
            "provider": _settings.ai_evaluation_provider,
            "model": _settings.ai_evaluation_model,
        }
    if _settings.ai_narration_provider:
        task_overrides[AITask.NARRATION_GENERATION.value] = {
            "provider": _settings.ai_narration_provider,
            "model": _settings.ai_narration_model,
        }
    if _settings.ai_vision_provider:
        task_overrides[AITask.VISION_SEMANTIC_ANALYSIS.value] = {
            "provider": _settings.ai_vision_provider,
            "model": _settings.ai_vision_model,
        }
    if _settings.ai_requirement_provider:
        task_overrides[AITask.REQUIREMENT_MATCHING.value] = {
            "provider": _settings.ai_requirement_provider,
            "model": _settings.ai_requirement_model,
        }

    return RoutingConfig(
        fallback_enabled=_settings.ai_fallback_enabled,
        max_retries=_settings.ai_max_retries,
        retry_backoff_base=_settings.ai_retry_backoff_base,
        routing_version="1",
        task_overrides=task_overrides,
        default_llm_provider=_settings.ai_provider,
        default_llm_model=_settings.ai_model,
        default_vlm_provider=_settings.vlm_provider if _settings.vlm_enabled else "",
        default_vlm_model=_settings.vlm_model,
    )


@_ai.get(
    "/tasks",
    response_model=dict[str, list[str]],
    summary="Available AI tasks and their required capabilities",
)
def list_tasks() -> dict[str, list[str]]:
    """Return available AI tasks and their required capabilities.

    Used by clients to understand which tasks are supported and what
    capabilities they require from providers.
    """
    from ..ai.routing import task_required_capabilities

    return {
        task.value: [cap.value for cap in task_required_capabilities(task)]
        for task in AITask
    }
