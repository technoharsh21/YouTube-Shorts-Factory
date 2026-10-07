"""AI Router with deterministic fallback chains (Phase 13).

The router selects the best available model for each AI task using:
1. Explicit task-specific configuration (if set)
2. Highest-priority compatible enabled model
3. Deterministic fallback chain

Key behaviors:
- Deterministic: same inputs → same selection
- Capability-gated: rejects providers that lack required capabilities
- Bounded retry within provider before fallback
- Explicit failure classification (TRANSIENT → retry/fallback, PERMANENT → fail)
- Provider health tracking with bounded failure counters
- Strict validation still applies after fallback
"""

from __future__ import annotations

import hashlib
import threading
import time
from dataclasses import dataclass, field

from ..logging_setup import get_logger
from .providers import LLMProvider
from .routing import (
    AICapability,
    AIFailureCategory,
    AITask,
    ModelProfile,
    ProviderHealth,
    RoutedModel,
    RoutingResult,
    is_transient_failure,
    task_required_capabilities,
)
from .vlm_providers import VLMProvider

log = get_logger("ai.router")

ROUTING_VERSION = "1"


# ----------------------------------------------------------------------
# Default Fallback Chains
# ----------------------------------------------------------------------


# Default fallback order for TEXT tasks (lowest priority first)
_TEXT_TASK_CHAIN: list[tuple[str, str, tuple[AICapability, ...]]] = [
    ("openai-compatible", "coder", (AICapability.TEXT, AICapability.STRUCTURED_JSON)),
    ("ollama", "", (AICapability.TEXT, AICapability.STRUCTURED_JSON)),
    ("gemini", "", (AICapability.TEXT, AICapability.STRUCTURED_JSON)),
]


# Default fallback order for VISION tasks
_VISION_TASK_CHAIN: list[tuple[str, str, tuple[AICapability, ...]]] = [
    ("openai-compatible-vlm", "", (AICapability.VISION, AICapability.STRUCTURED_JSON)),
    ("gemini-vlm", "", (AICapability.VISION, AICapability.STRUCTURED_JSON)),
]


# ----------------------------------------------------------------------
# Provider Health Tracker
# ----------------------------------------------------------------------


@dataclass
class _HealthState:
    """Per-provider health state (in-memory)."""

    health: ProviderHealth = ProviderHealth.UNKNOWN
    failure_count: int = 0
    consecutive_failures: int = 0
    last_failure: float = 0.0
    last_success: float = 0.0
    lock: threading.Lock = field(default_factory=threading.Lock)


class _HealthTracker:
    """Thread-safe in-memory provider health tracker.

    Uses bounded failure counters:
    - 3 transient failures within 5 min → degraded
    - 5 transient failures within 5 min → unavailable
    - Successful request → recover to healthy
    """

    def __init__(
        self,
        degraded_threshold: int = 3,
        unavailable_threshold: int = 5,
        window_s: float = 300.0,
    ) -> None:
        self._states: dict[str, _HealthState] = {}
        self._lock = threading.Lock()
        self._degraded_threshold = degraded_threshold
        self._unavailable_threshold = unavailable_threshold
        self._window_s = window_s

    def record_success(self, provider: str) -> None:
        """Record a successful request for the provider."""
        with self._lock:
            state = self._get_or_create(provider)
            with state.lock:
                state.consecutive_failures = 0
                state.last_success = time.monotonic()
                if state.health in (ProviderHealth.DEGRADED, ProviderHealth.UNKNOWN):
                    state.health = ProviderHealth.HEALTHY

    def record_failure(self, provider: str, category: AIFailureCategory) -> None:
        """Record a failure for the provider."""
        if not is_transient_failure(category):
            return  # Permanent failures don't affect health

        now = time.monotonic()
        with self._lock:
            state = self._get_or_create(provider)
            with state.lock:
                state.consecutive_failures += 1
                state.last_failure = now

                if now - state.last_success > self._window_s:
                    state.failure_count = state.consecutive_failures
                else:
                    state.failure_count += 1

                if state.consecutive_failures >= self._unavailable_threshold:
                    state.health = ProviderHealth.UNAVAILABLE
                elif state.consecutive_failures >= self._degraded_threshold:
                    state.health = ProviderHealth.DEGRADED

    def get_health(self, provider: str) -> ProviderHealth:
        """Get current health state for a provider."""
        with self._lock:
            state = self._states.get(provider)
            if state is None:
                return ProviderHealth.UNKNOWN
            with state.lock:
                # Auto-recover if enough time passed since last failure
                if (
                    state.health in (ProviderHealth.DEGRADED, ProviderHealth.UNAVAILABLE)
                    and time.monotonic() - state.last_failure > self._window_s
                ):
                    state.health = ProviderHealth.HEALTHY
                return state.health

    def _get_or_create(self, provider: str) -> _HealthState:
        if provider not in self._states:
            self._states[provider] = _HealthState()
        return self._states[provider]

    def get_all_health(self) -> dict[str, ProviderHealth]:
        """Get health state for all tracked providers."""
        with self._lock:
            result: dict[str, ProviderHealth] = {}
            for p, state in self._states.items():
                with state.lock:
                    # Auto-recover if enough time passed since last failure
                    if (
                        state.health in (ProviderHealth.DEGRADED, ProviderHealth.UNAVAILABLE)
                        and time.monotonic() - state.last_failure > self._window_s
                    ):
                        state.health = ProviderHealth.HEALTHY
                    result[p] = state.health
            return result

    def reset(self) -> None:
        """Reset all health state (for testing)."""
        with self._lock:
            self._states.clear()


# Global health tracker instance
_health_tracker = _HealthTracker()


def get_health_tracker() -> _HealthTracker:
    """Get the global health tracker instance."""
    return _health_tracker


# ----------------------------------------------------------------------
# Error Classification
# ----------------------------------------------------------------------


def classify_error(exc: Exception) -> AIFailureCategory:
    """Classify a provider exception into a failure category."""
    msg = str(exc).lower()

    # Authentication errors
    if any(k in msg for k in ("401", "403", "unauthorized", "forbidden", "invalid api key")):
        return AIFailureCategory.AUTHENTICATION_ERROR

    # Rate limiting
    if any(k in msg for k in ("429", "rate limit", "too many requests", "quota")):
        return AIFailureCategory.RATE_LIMITED

    # Model not found
    model_not_found = ("404", "model not found", "model not available", "model does not exist")
    if any(k in msg for k in model_not_found):
        return AIFailureCategory.MODEL_NOT_FOUND

    # Timeout
    if isinstance(exc, TimeoutError) or any(
        k in msg for k in ("timeout", "timed out", "timed-out")
    ):
        return AIFailureCategory.TIMEOUT

    # Network errors
    if isinstance(exc, (OSError, ConnectionError)) or any(k in msg for k in (
        "connection", "network", "refused", "unreachable", "dns"
    )):
        return AIFailureCategory.NETWORK_ERROR

    # Capability unsupported
    if any(k in msg for k in ("does not support", "not supported", "unsupported capability")):
        return AIFailureCategory.CAPABILITY_UNSUPPORTED

    # Invalid response (malformed JSON, wrong shape)
    if any(k in msg for k in ("not json", "unexpected response", "response is not", "malformed")):
        return AIFailureCategory.INVALID_RESPONSE

    # Validation error (Pydantic, business validation)
    if "validation" in msg or "pydantic" in msg:
        return AIFailureCategory.VALIDATION_ERROR

    # Model unavailable
    if any(k in msg for k in ("unavailable", "overloaded", "service unavailable")):
        return AIFailureCategory.MODEL_UNAVAILABLE

    # HTTP errors (5xx)
    if "http 5" in msg or "http error" in msg:
        return AIFailureCategory.TRANSIENT_PROVIDER_ERROR

    return AIFailureCategory.UNKNOWN


def sanitize_error(error: str) -> str:
    """Remove potential secrets from error messages."""
    import re

    # Remove key=value style credentials
    key_pattern = r"(api[_-]?key|bearer|token)=[^\s,}]]+"
    sanitized = re.sub(key_pattern, r"\1=***REDACTED***", error, flags=re.IGNORECASE)
    # Remove bearer/sk- style tokens: "Bearer <token>", "sk-<hex/alnum>"
    sanitized = re.sub(
        r"(?i)\bbearer\s+[a-z0-9._~+/-]+={0,2}", "Bearer ***REDACTED***", sanitized)
    sanitized = re.sub(
        r"\bsk-[A-Za-z0-9_-]{8,}", "sk-***REDACTED***", sanitized)
    # Remove potential URLs with credentials
    sanitized = re.sub(r"https?://[^@]+@", "https://***REDACTED***@", sanitized)
    return sanitized


# ----------------------------------------------------------------------
# AIRouter
# ----------------------------------------------------------------------


@dataclass
class _ProviderRegistry:
    """Registry of available providers and their profiles."""

    llm_providers: dict[str, LLMProvider] = field(default_factory=dict)
    vlm_providers: dict[str, VLMProvider] = field(default_factory=dict)
    profiles: dict[str, ModelProfile] = field(default_factory=dict)
    task_overrides: dict[AITask, tuple[str, str]] = field(default_factory=dict)
    fallback_enabled: bool = True
    max_retries: int = 2
    retry_backoff_base: float = 1.0
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    lock: threading.Lock = field(default_factory=threading.Lock)


class AIRouter:
    """Deterministic AI model router with fallback chains.

    Usage:
        router = AIRouter(configured_providers, profiles)
        result = router.route(AITask.TEXT_EVALUATION, required_caps)
        provider = result.selected
        # Use provider for AI call
        # On failure: router.classify_error(exc) -> category
        # If transient: router.should_fallback(provider) -> bool
    """

    def __init__(
        self,
        llm_providers: dict[str, LLMProvider] | None = None,
        vlm_providers: dict[str, VLMProvider] | None = None,
        profiles: dict[str, ModelProfile] | None = None,
        task_overrides: dict[AITask, tuple[str, str]] | None = None,
        fallback_enabled: bool = True,
        max_retries: int = 2,
        retry_backoff_base: float = 1.0,
    ) -> None:
        self._registry = _ProviderRegistry(
            llm_providers=llm_providers or {},
            vlm_providers=vlm_providers or {},
            profiles=profiles or {},
            task_overrides=task_overrides or {},
            fallback_enabled=fallback_enabled,
            max_retries=max_retries,
            retry_backoff_base=retry_backoff_base,
        )
        self._health = get_health_tracker()

    def register_llm_provider(self, name: str, provider: LLMProvider) -> None:
        """Register an LLM provider."""
        with self._registry.lock:
            self._registry.llm_providers[name] = provider

    def register_vlm_provider(self, name: str, provider: VLMProvider) -> None:
        """Register a VLM provider."""
        with self._registry.lock:
            self._registry.vlm_providers[name] = provider

    def register_profile(self, key: str, profile: ModelProfile) -> None:
        """Register a model profile."""
        with self._registry.lock:
            self._registry.profiles[key] = profile

    def set_task_override(self, task: AITask, provider: str, model: str) -> None:
        """Set explicit provider/model override for a task."""
        with self._registry.lock:
            self._registry.task_overrides[task] = (provider, model)

    def route(
        self,
        task: AITask,
        required_capabilities: tuple[AICapability, ...] | None = None,
    ) -> RoutingResult:
        """Route a task to the best available provider/model.

        Selection order:
        1. Explicit task override (if configured)
        2. Highest-priority compatible enabled model
        3. Fallback chain (if enabled)
        """
        with self._registry.lock:
            required = required_capabilities or task_required_capabilities(task)

            # 1. Check explicit override first
            if task in self._registry.task_overrides:
                prov, mod = self._registry.task_overrides[task]
                routed = self._build_routed_model(prov, mod, required)
                if routed is not None:
                    return RoutingResult(
                        task=task,
                        selected=routed,
                        fallback_chain=(),
                        routing_version=ROUTING_VERSION,
                    )

            # 2. Find compatible providers by priority
            candidates = self._find_compatible_providers(task, required)
            if not candidates:
                raise RuntimeError(
                    f"no provider available for task {task.value} "
                    f"with capabilities {[c.value for c in required]}"
                )

            # 3. Sort by priority (highest first), then deterministic tie-break
            candidates.sort(key=lambda x: (-x[2].priority, x[0], x[1]))

            # Build primary selection
            primary = self._build_routed_model(candidates[0][0], candidates[0][1], required)
            if primary is None:
                raise RuntimeError(f"failed to build routed model for {candidates[0]}")

            # 4. Build fallback chain (remaining providers)
            fallback_chain = []
            for prov, mod, _ in candidates[1:]:
                routed = self._build_routed_model(prov, mod, required)
                if routed is not None:
                    fallback_chain.append(routed)

            return RoutingResult(
                task=task,
                selected=primary,
                fallback_chain=tuple(fallback_chain),
                routing_version=ROUTING_VERSION,
            )

    def _find_compatible_providers(
        self,
        task: AITask,
        required: tuple[AICapability, ...],
    ) -> list[tuple[str, str, ModelProfile]]:
        """Find all providers compatible with the task's required capabilities."""
        results: list[tuple[str, str, ModelProfile]] = []
        requires_vision = AICapability.VISION in required

        # Check LLM providers
        for name, _provider in self._registry.llm_providers.items():
            if requires_vision:
                continue  # LLM provider can't satisfy vision tasks

            # Find the profile registered for this provider name.
            # Profiles are registered as "provider:model" keys (see
            # Settings.build_router); fall back to a plain provider match,
            # then to a default TEXT profile.
            profile = None
            for key, prof in self._registry.profiles.items():
                if not key.startswith("vlm:") and prof.provider == name:
                    profile = prof
                    break
            if profile is None:
                profile = ModelProfile(
                    provider=name,
                    model="",
                    capabilities=(AICapability.TEXT, AICapability.STRUCTURED_JSON),
                )

            if not profile.enabled:
                continue

            if not self._has_capabilities(profile, required):
                continue

            health = self._health.get_health(name)
            if health == ProviderHealth.UNAVAILABLE:
                continue

            results.append((name, profile.model or name, profile))

        # Check VLM providers
        for name, _provider in self._registry.vlm_providers.items():
            profile = self._registry.profiles.get(f"vlm:{name}") or ModelProfile(
                provider=name,
                model="",
                capabilities=(AICapability.VISION, AICapability.STRUCTURED_JSON),
            )

            if not self._has_capabilities(profile, required):
                continue

            health = self._health.get_health(name)
            if health == ProviderHealth.UNAVAILABLE:
                continue

            results.append((name, profile.model or name, profile))

        return results

    def _has_capabilities(self, profile: ModelProfile, required: tuple[AICapability, ...]) -> bool:
        """Check if a profile has all required capabilities."""
        return all(cap in profile.capabilities for cap in required)

    def _build_routed_model(
        self,
        provider: str,
        model: str,
        required: tuple[AICapability, ...],
    ) -> RoutedModel | None:
        """Build a RoutedModel from provider name."""
        profile_key = f"{provider}:{model}"
        profile = self._registry.profiles.get(profile_key)

        return RoutedModel(
            provider=provider,
            model=model,
            profile=profile,
            routing_reason=f"selected via routing v{ROUTING_VERSION}",
        )

    def record_success(self, provider: str) -> None:
        """Record a successful request for health tracking."""
        self._health.record_success(provider)

    def record_failure(self, provider: str, category: AIFailureCategory) -> None:
        """Record a failure for health tracking."""
        self._health.record_failure(provider, category)

    def classify_error(self, exc: Exception) -> AIFailureCategory:
        """Classify a provider exception."""
        return classify_error(exc)

    def should_retry(self, category: AIFailureCategory, attempt: int) -> bool:
        """Return True if we should retry within the current provider."""
        if not is_transient_failure(category):
            return False
        return attempt < self._registry.max_retries

    def should_fallback(self, category: AIFailureCategory) -> bool:
        """Return True if we should fallback to the next provider."""
        if not self._registry.fallback_enabled:
            return False
        return is_transient_failure(category)

    def get_health(self, provider: str) -> ProviderHealth:
        """Get health state for a provider."""
        return self._health.get_health(provider)

    def get_all_health(self) -> dict[str, ProviderHealth]:
        """Get health state for all providers."""
        return self._health.get_all_health()

    @property
    def max_retries(self) -> int:
        return self._registry.max_retries

    @property
    def fallback_enabled(self) -> bool:
        return self._registry.fallback_enabled


# ----------------------------------------------------------------------
# Execution Helpers
# ----------------------------------------------------------------------


def compute_request_fingerprint(
    task: AITask,
    provider: str,
    model: str,
    prompt_id: str,
    prompt_version: int,
    input_hashes: tuple[str, ...] = (),
) -> str:
    """Compute deterministic fingerprint for an AI execution request.

    Only semantically relevant inputs are included.
    """
    components = [
        task.value,
        provider,
        model,
        prompt_id,
        str(prompt_version),
    ] + list(input_hashes)
    data = "|".join(components).encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def estimate_cost(
    profile: ModelProfile | None,
    input_tokens: int | None,
    output_tokens: int | None,
) -> float | None:
    """Estimate cost based on profile cost data and token counts."""
    if profile is None:
        return None
    if profile.cost_input is None and profile.cost_output is None:
        return None

    cost = 0.0
    if input_tokens is not None and profile.cost_input is not None:
        cost += (input_tokens / 1_000_000) * profile.cost_input
    if output_tokens is not None and profile.cost_output is not None:
        cost += (output_tokens / 1_000_000) * profile.cost_output
    return round(cost, 6) if cost else None
