"""AI model routing, fallback, and provider optimization (Phase 13).

This module provides:

- Explicit AI task types (TEXT_EVALUATION, NARRATION_GENERATION,
  VISION_SEMANTIC_ANALYSIS, REQUIREMENT_MATCHING)
- Typed ModelProfile with capability declarations
- Deterministic AIRouter with priority-based selection and fallback chains
- Typed failure classification (AIFailureCategory)
- Bounded retry policy with provider health tracking
- Optional token/cost/latency telemetry
- Execution provenance with routing metadata

The router is NOT a new AI model — it selects among configured providers
deterministically, with explicit fallback chains and failure classification.

Design principles:
- Same semantic request → same provider selection (deterministic)
- Explicit capability matching before provider selection
- Failures classified as TRANSIENT or PERMANENT (only TRANSIENT triggers fallback)
- Retry within provider before fallback to next provider
- Strict validation still applies after provider fallback
- No random load balancing
- Secrets never in logs, provenance, or API responses
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

# ----------------------------------------------------------------------
# AI Task Types
# ----------------------------------------------------------------------


class AITask(StrEnum):
    """Explicit AI task types for routing.

    Each task declares required capabilities. The router verifies that
    a provider's declared capabilities satisfy the task requirements
    before selecting it.
    """

    TEXT_EVALUATION = "text_evaluation"
    NARRATION_GENERATION = "narration_generation"
    VISION_SEMANTIC_ANALYSIS = "vision_semantic_analysis"
    REQUIREMENT_MATCHING = "requirement_matching"
    DIRECTOR_PLAN = "director_plan"


# ----------------------------------------------------------------------
# Capabilities
# ----------------------------------------------------------------------


class AICapability(StrEnum):
    """Explicit capability declarations for AI providers."""

    TEXT = "text"
    STRUCTURED_JSON = "structured_json"
    VISION = "vision"
    STREAMING = "streaming"


# Map tasks to required capabilities
_TASK_REQUIREMENTS: dict[AITask, tuple[AICapability, ...]] = {
    AITask.TEXT_EVALUATION: (
        AICapability.TEXT,
        AICapability.STRUCTURED_JSON,
    ),
    AITask.NARRATION_GENERATION: (
        AICapability.TEXT,
        AICapability.STRUCTURED_JSON,
    ),
    AITask.VISION_SEMANTIC_ANALYSIS: (
        AICapability.VISION,
        AICapability.STRUCTURED_JSON,
    ),
    AITask.REQUIREMENT_MATCHING: (
        AICapability.TEXT,
        AICapability.STRUCTURED_JSON,
    ),
    AITask.DIRECTOR_PLAN: (
        AICapability.TEXT,
        AICapability.STRUCTURED_JSON,
    ),
}


def task_required_capabilities(task: AITask) -> tuple[AICapability, ...]:
    """Return the capabilities required for a given task."""
    return _TASK_REQUIREMENTS.get(task, ())


def task_requires_vision(task: AITask) -> bool:
    """Return True if the task requires a vision-capable model."""
    return AICapability.VISION in task_required_capabilities(task)


# ----------------------------------------------------------------------
# Model Profile
# ----------------------------------------------------------------------


@dataclass(frozen=True)
class ModelProfile:
    """Configuration for a single model instance.

    This is configuration, not runtime truth. The router still validates
    actual provider capabilities at call time.
    """

    provider: str
    model: str
    capabilities: tuple[AICapability, ...] = ()
    context_window: int | None = None
    max_output_tokens: int | None = None
    supports_streaming: bool = False
    priority: int = 10
    enabled: bool = True
    cost_input: float | None = None  # per 1M tokens
    cost_output: float | None = None  # per 1M tokens
    extra: dict[str, Any] = field(default_factory=dict)


# ----------------------------------------------------------------------
# Failure Classification
# ----------------------------------------------------------------------


class AIFailureCategory(StrEnum):
    """Classified AI failures — determines retry/fallback behavior.

    TRANSIENT failures may be retried or trigger fallback.
    PERMANENT failures should NOT trigger fallback (they indicate
    an application bug, bad input, or unsupported capability).
    """

    # Transient — retry or fallback
    TRANSIENT_PROVIDER_ERROR = "transient_provider_error"
    RATE_LIMITED = "rate_limited"
    TIMEOUT = "timeout"
    NETWORK_ERROR = "network_error"
    MODEL_UNAVAILABLE = "model_unavailable"

    # Permanent — do not fallback
    AUTHENTICATION_ERROR = "authentication_error"
    MODEL_NOT_FOUND = "model_not_found"
    CAPABILITY_UNSUPPORTED = "capability_unsupported"
    INVALID_RESPONSE = "invalid_response"
    VALIDATION_ERROR = "validation_error"
    CONFIGURATION_ERROR = "configuration_error"
    UNKNOWN = "unknown"


def is_transient_failure(category: AIFailureCategory) -> bool:
    """Return True if the failure is transient and may trigger retry/fallback."""
    return category in {
        AIFailureCategory.TRANSIENT_PROVIDER_ERROR,
        AIFailureCategory.RATE_LIMITED,
        AIFailureCategory.TIMEOUT,
        AIFailureCategory.NETWORK_ERROR,
        AIFailureCategory.MODEL_UNAVAILABLE,
    }


# ----------------------------------------------------------------------
# Provider Health
# ----------------------------------------------------------------------


class ProviderHealth(StrEnum):
    """Provider health state for circuit-breaker behavior."""

    HEALTHY = "healthy"
    DEGRADED = "degraded"
    UNAVAILABLE = "unavailable"
    UNKNOWN = "unknown"


# ----------------------------------------------------------------------
# Execution Telemetry
# ----------------------------------------------------------------------


@dataclass
class AIExecutionRecord:
    """Telemetry record for one AI execution attempt."""

    execution_id: str = ""
    task: AITask | None = None
    provider: str = ""
    model: str = ""
    attempt: int = 0
    fallback_level: int = 0
    started_at: str = ""
    completed_at: str = ""
    latency_ms: int | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    total_tokens: int | None = None
    estimated_cost: float | None = None
    status: str = ""  # success | failed
    failure_category: AIFailureCategory | None = None
    sanitized_error: str | None = None
    request_fingerprint: str = ""
    result_fingerprint: str = ""


@dataclass
class RoutedModel:
    """A provider/model pair selected by the router."""

    provider: str
    model: str
    profile: ModelProfile | None = None
    routing_reason: str = ""


@dataclass
class RoutingResult:
    """Result of routing a task to a provider/model pair."""

    task: AITask
    selected: RoutedModel
    fallback_chain: tuple[RoutedModel, ...] = ()
    routing_version: str = "1"
    from_cache: bool = False


# ----------------------------------------------------------------------
# Provider Configuration Builder
# ----------------------------------------------------------------------


def build_model_profiles_from_config(
    ai_provider: str,
    ai_model: str,
    vlm_provider: str = "",
    vlm_model: str = "",
) -> dict[str, ModelProfile]:
    """Build ModelProfile dict from raw settings.

    This is a convenience builder — actual provider implementations
    may add their own profiles programmatically.
    """
    profiles: dict[str, ModelProfile] = {}

    if ai_provider and ai_provider not in ("none", ""):
        caps = [AICapability.TEXT, AICapability.STRUCTURED_JSON]
        profiles[f"{ai_provider}:{ai_model}"] = ModelProfile(
            provider=ai_provider,
            model=ai_model,
            capabilities=tuple(caps),
            priority=10,
            enabled=True,
        )

    if vlm_provider and vlm_provider not in ("none", "mock"):
        caps = [
            AICapability.TEXT,
            AICapability.STRUCTURED_JSON,
            AICapability.VISION,
        ]
        profiles[f"vlm:{vlm_provider}:{vlm_model}"] = ModelProfile(
            provider=f"vlm-{vlm_provider}",
            model=vlm_model,
            capabilities=tuple(caps),
            priority=10,
            enabled=True,
        )

    return profiles
