"""AI layer: provider abstraction + validated evaluation + routing (Phase 13).

Nothing in this package may produce timestamps. The model receives
candidate IDs + transcript text and must answer with per-candidate
scores/reasoning; output is schema-validated, business-validated, and
retried (bounded) with the validation error before being trusted.

Phase 13 adds explicit model routing with deterministic fallback chains,
typed failure classification, and optional provider health tracking.
"""

from .router import (
    AIRouter,
    classify_error,
    compute_request_fingerprint,
    estimate_cost,
    get_health_tracker,
    sanitize_error,
)
from .routing import (
    AICapability,
    AIExecutionRecord,
    AIFailureCategory,
    AITask,
    ModelProfile,
    ProviderHealth,
    RoutedModel,
    RoutingResult,
    build_model_profiles_from_config,
    is_transient_failure,
    task_required_capabilities,
    task_requires_vision,
)

__all__ = [
    # Routing types
    "AITask",
    "AICapability",
    "AIFailureCategory",
    "AIExecutionRecord",
    "ModelProfile",
    "ProviderHealth",
    "RoutedModel",
    "RoutingResult",
    # Routing functions
    "build_model_profiles_from_config",
    "classify_error",
    "compute_request_fingerprint",
    "estimate_cost",
    "get_health_tracker",
    "is_transient_failure",
    "sanitize_error",
    "task_required_capabilities",
    "task_requires_vision",
    # Router
    "AIRouter",
]
