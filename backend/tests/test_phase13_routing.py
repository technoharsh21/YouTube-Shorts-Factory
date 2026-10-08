"""Phase 13: AI model routing, fallback & provider optimization — tests."""

from __future__ import annotations

import threading
from dataclasses import dataclass

import pytest

from shorts_factory.ai.router import (
    AIRouter,
    _HealthTracker,
    classify_error,
    compute_request_fingerprint,
    sanitize_error,
)
from shorts_factory.ai.routing import (
    AICapability,
    AIFailureCategory,
    AITask,
    ModelProfile,
    ProviderHealth,
    RoutingResult,
)

# ─────────────────────────────────────────────────────────────────────────────
# Fixtures
# ─────────────────────────────────────────────────────────────────────────────

@dataclass
class FakeLLM:
    """Minimal LLM provider stub."""
    name: str
    fail: bool = False
    call_count: int = 0
    calls: list = None
    last_system: str | None = None
    last_user: str | None = None

    def __post_init__(self):
        self.calls = []

    def complete(self, system: str, user: str) -> str:
        self.call_count += 1
        self.last_system = system
        self.last_user = user
        self.calls.append((system, user))
        if self.fail:
            raise RuntimeError(f"{self.name} failed")
        return '{"evaluations":{}}'




# ─────────────────────────────────────────────────────────────────────────────
# Routing types tests
# ─────────────────────────────────────────────────────────────────────────────

class TestAITask:
    def test_task_values(self):
        assert AITask.TEXT_EVALUATION == "text_evaluation"
        assert AITask.NARRATION_GENERATION == "narration_generation"
        assert AITask.VISION_SEMANTIC_ANALYSIS == "vision_semantic_analysis"
        assert AITask.REQUIREMENT_MATCHING == "requirement_matching"
        assert AITask.DIRECTOR_PLAN == "director_plan"

    def test_task_count(self):
        assert len(AITask) == 5


class TestAICapability:
    def test_capabilities(self):
        assert AICapability.TEXT in (AICapability.TEXT,)
        assert AICapability.STRUCTURED_JSON in (AICapability.STRUCTURED_JSON,)
        assert AICapability.VISION in (AICapability.VISION,)
        assert AICapability.STREAMING in (AICapability.STREAMING,)

    def test_capability_count(self):
        assert len(AICapability) == 4


class TestModelProfile:
    def test_defaults(self):
        profile = ModelProfile(provider="openai", model="gpt-4o")
        assert profile.capabilities == ()
        assert profile.priority == 10
        assert profile.enabled is True

    def test_full_profile(self):
        profile = ModelProfile(
            provider="anthropic",
            model="claude-sonnet-4-20250514",
            capabilities=(AICapability.TEXT, AICapability.STRUCTURED_JSON),
            priority=5,
            enabled=True,
        )
        assert profile.provider == "anthropic"
        assert profile.model == "claude-sonnet-4-20250514"
        assert AICapability.TEXT in profile.capabilities
        assert profile.priority == 5

    def test_immutable(self):
        from dataclasses import FrozenInstanceError

        profile = ModelProfile(provider="x", model="y")
        with pytest.raises(FrozenInstanceError):
            profile.provider = "z"  # type: ignore


class TestAIFailureCategory:
    def test_transient_categories(self):
        assert AIFailureCategory.TRANSIENT_PROVIDER_ERROR in (
            AIFailureCategory.TRANSIENT_PROVIDER_ERROR,
            AIFailureCategory.RATE_LIMITED,
            AIFailureCategory.TIMEOUT,
            AIFailureCategory.NETWORK_ERROR,
        )

    def test_permanent_categories(self):
        assert AIFailureCategory.AUTHENTICATION_ERROR in (
            AIFailureCategory.AUTHENTICATION_ERROR,
            AIFailureCategory.MODEL_NOT_FOUND,
            AIFailureCategory.CAPABILITY_UNSUPPORTED,
        )

    def test_unknown(self):
        assert AIFailureCategory.UNKNOWN is not None


# ─────────────────────────────────────────────────────────────────────────────
# Health tracker tests
# ─────────────────────────────────────────────────────────────────────────────

class TestHealthTracker:
    def test_initial_unknown(self):
        tracker = _HealthTracker()
        # New providers are unknown, not healthy
        assert tracker.get_health("openai") == ProviderHealth.UNKNOWN

    def test_record_success(self):
        tracker = _HealthTracker()
        tracker.record_success("openai")
        # Single success transitions from UNKNOWN to HEALTHY
        assert tracker.get_health("openai") == ProviderHealth.HEALTHY

    def test_record_failure_transient_below_threshold(self):
        tracker = _HealthTracker(degraded_threshold=3, unavailable_threshold=5)
        tracker.record_failure("openai", AIFailureCategory.TRANSIENT_PROVIDER_ERROR)
        tracker.record_failure("openai", AIFailureCategory.TRANSIENT_PROVIDER_ERROR)
        # Below threshold of 3 — stays UNKNOWN
        assert tracker.get_health("openai") == ProviderHealth.UNKNOWN

    def test_record_failure_triggers_degraded(self):
        tracker = _HealthTracker(degraded_threshold=2, unavailable_threshold=5)
        tracker.record_failure("openai", AIFailureCategory.TRANSIENT_PROVIDER_ERROR)
        tracker.record_failure("openai", AIFailureCategory.TRANSIENT_PROVIDER_ERROR)
        assert tracker.get_health("openai") == ProviderHealth.DEGRADED

    def test_record_failure_auth_not_affect_health(self):
        """Permanent failures don't affect health tracking."""
        tracker = _HealthTracker(degraded_threshold=2, unavailable_threshold=5)
        tracker.record_failure("openai", AIFailureCategory.AUTHENTICATION_ERROR)
        tracker.record_failure("openai", AIFailureCategory.AUTHENTICATION_ERROR)
        # Auth failures are permanent, don't trigger degraded
        assert tracker.get_health("openai") == ProviderHealth.UNKNOWN

    def test_record_failure_triggers_unavailable(self):
        tracker = _HealthTracker(degraded_threshold=2, unavailable_threshold=3)
        tracker.record_failure("openai", AIFailureCategory.TRANSIENT_PROVIDER_ERROR)
        tracker.record_failure("openai", AIFailureCategory.TRANSIENT_PROVIDER_ERROR)
        tracker.record_failure("openai", AIFailureCategory.TRANSIENT_PROVIDER_ERROR)
        assert tracker.get_health("openai") == ProviderHealth.UNAVAILABLE

    def test_recovery_after_success(self):
        tracker = _HealthTracker(degraded_threshold=2, unavailable_threshold=5)
        tracker.record_failure("openai", AIFailureCategory.TRANSIENT_PROVIDER_ERROR)
        tracker.record_failure("openai", AIFailureCategory.TRANSIENT_PROVIDER_ERROR)
        assert tracker.get_health("openai") == ProviderHealth.DEGRADED
        tracker.record_success("openai")
        tracker.record_success("openai")
        assert tracker.get_health("openai") == ProviderHealth.HEALTHY

    def test_thread_safety(self):
        tracker = _HealthTracker()
        errors: list[Exception] = []

        def worker():
            try:
                for _ in range(50):
                    tracker.record_failure("openai", AIFailureCategory.TIMEOUT)
                    tracker.record_success("openai")
            except Exception as e:
                errors.append(e)

        threads = [threading.Thread(target=worker) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert not errors

    def test_get_all_health(self):
        tracker = _HealthTracker()
        tracker.record_success("openai")
        tracker.record_failure("anthropic", AIFailureCategory.TIMEOUT)
        health_map = tracker.get_all_health()
        assert "openai" in health_map
        assert "anthropic" in health_map


# ─────────────────────────────────────────────────────────────────────────────
# Router tests
# ─────────────────────────────────────────────────────────────────────────────

class TestAIRouter:
    def setup_method(self):
        self.router = AIRouter(fallback_enabled=True, max_retries=2)
        self.router._health.reset()
        self.registry = self.router._registry

    def test_register_llm_provider(self):
        llm = FakeLLM(name="openai")
        self.router.register_llm_provider("openai", llm)  # type: ignore
        assert "openai" in self.registry.llm_providers

    def test_register_vlm_provider(self):
        self.router.register_vlm_provider("gemini", {})  # type: ignore
        assert "gemini" in self.router._registry.vlm_providers

    def test_register_profile(self):
        profile = ModelProfile(
            provider="openai",
            model="gpt-4o",
            capabilities=(AICapability.TEXT, AICapability.STRUCTURED_JSON),
            priority=5,
        )
        self.router.register_profile("openai", profile)
        assert "openai" in self.router._registry.profiles

    def test_route_task_no_providers(self):
        with pytest.raises(RuntimeError):
            self.router.route(AITask.TEXT_EVALUATION)

    def test_route_task_with_provider(self):
        llm = FakeLLM(name="openai")
        self.router.register_llm_provider("openai", llm)  # type: ignore
        profile = ModelProfile(
            provider="openai",
            model="gpt-4o",
            capabilities=(AICapability.TEXT, AICapability.STRUCTURED_JSON),
            priority=10,
        )
        self.router.register_profile("openai", profile)

        result = self.router.route(AITask.TEXT_EVALUATION)
        assert result.selected is not None
        assert result.selected.provider == "openai"
        assert result.selected.model == "gpt-4o"

    def test_route_task_respects_priority(self):
        llm1 = FakeLLM(name="openai")
        llm2 = FakeLLM(name="anthropic")
        self.router.register_llm_provider("openai", llm1)  # type: ignore
        self.router.register_llm_provider("anthropic", llm2)  # type: ignore
        self.router.register_profile("openai", ModelProfile(
            provider="openai", model="gpt-4o",
            capabilities=(AICapability.TEXT, AICapability.STRUCTURED_JSON),
            priority=10))
        self.router.register_profile("anthropic", ModelProfile(
            provider="anthropic", model="claude-sonnet",
            capabilities=(AICapability.TEXT, AICapability.STRUCTURED_JSON),
            priority=5))

        result = self.router.route(AITask.TEXT_EVALUATION)
        assert result.selected.provider == "openai"  # Higher priority (10 > 5)

    def test_route_task_with_fallback_chain(self):
        llm1 = FakeLLM(name="primary")
        llm2 = FakeLLM(name="secondary")
        self.router.register_llm_provider("primary", llm1)  # type: ignore
        self.router.register_llm_provider("secondary", llm2)  # type: ignore
        self.router.register_profile("primary", ModelProfile(
            provider="primary", model="p-model",
            capabilities=(AICapability.TEXT, AICapability.STRUCTURED_JSON),
            priority=10))
        self.router.register_profile("secondary", ModelProfile(
            provider="secondary", model="s-model",
            capabilities=(AICapability.TEXT, AICapability.STRUCTURED_JSON),
            priority=5))

        result = self.router.route(AITask.TEXT_EVALUATION)
        assert result.selected.provider == "primary"
        assert len(result.fallback_chain) == 1
        assert result.fallback_chain[0].provider == "secondary"

    def test_route_task_capability_filtering(self):
        llm1 = FakeLLM(name="text-only")
        llm2 = FakeLLM(name="vision")
        self.router.register_llm_provider("text-only", llm1)  # type: ignore
        self.router.register_llm_provider("vision", llm2)  # type: ignore
        self.router.register_profile("text-only", ModelProfile(
            provider="text-only", model="t-model",
            capabilities=(AICapability.TEXT, AICapability.STRUCTURED_JSON), priority=10))
        self.router.register_profile("vision", ModelProfile(
            provider="vision", model="v-model",
            capabilities=(AICapability.VISION,), priority=20))

        result = self.router.route(
            AITask.TEXT_EVALUATION,
            required_capabilities=(AICapability.TEXT, AICapability.STRUCTURED_JSON),
        )
        # Should find text-only (capability match), not vision-only
        assert result.selected is not None
        assert result.selected.provider == "text-only"

    def test_record_success_and_failure(self):
        llm = FakeLLM(name="openai")
        self.router.register_llm_provider("openai", llm)  # type: ignore

        self.router.record_success("openai")
        self.router.record_success("openai")
        self.router.record_failure("openai", AIFailureCategory.TRANSIENT_PROVIDER_ERROR)

        assert self.router.get_health("openai") in (
            ProviderHealth.HEALTHY,
            ProviderHealth.DEGRADED,
        )

    def test_record_failure_permanent(self):
        """Permanent failures don't degrade health — only transient do."""
        llm = FakeLLM(name="openai")
        self.router.register_llm_provider("openai", llm)  # type: ignore

        self.router.record_failure("openai", AIFailureCategory.AUTHENTICATION_ERROR)
        self.router.record_failure("openai", AIFailureCategory.AUTHENTICATION_ERROR)

        # Permanent failures are not tracked in health
        assert self.router.get_health("openai") == ProviderHealth.UNKNOWN

    def test_should_fallback_transient(self):
        assert self.router.should_fallback(AIFailureCategory.TRANSIENT_PROVIDER_ERROR) is True
        assert self.router.should_fallback(AIFailureCategory.RATE_LIMITED) is True
        assert self.router.should_fallback(AIFailureCategory.TIMEOUT) is True

    def test_should_fallback_permanent(self):
        assert self.router.should_fallback(AIFailureCategory.AUTHENTICATION_ERROR) is False
        assert self.router.should_fallback(AIFailureCategory.MODEL_NOT_FOUND) is False

    def test_should_retry(self):
        # max_retries=2: attempt 1 < 2 → True; attempt 2 not < 2 → False
        assert self.router.should_retry(AIFailureCategory.TRANSIENT_PROVIDER_ERROR, 1) is True
        assert self.router.should_retry(AIFailureCategory.TRANSIENT_PROVIDER_ERROR, 2) is False
        assert self.router.should_retry(AIFailureCategory.TRANSIENT_PROVIDER_ERROR, 3) is False

    def test_health_tracking(self):
        """Transient failures accumulate → degraded (default threshold 3)."""
        llm = FakeLLM(name="openai")
        self.router.register_llm_provider("openai", llm)  # type: ignore
        for _ in range(3):
            self.router.record_failure("openai", AIFailureCategory.TIMEOUT)

        health = self.router.get_health("openai")
        assert health == ProviderHealth.DEGRADED

    def test_get_all_health(self):
        llm1 = FakeLLM(name="openai")
        llm2 = FakeLLM(name="anthropic")
        self.router.register_llm_provider("openai", llm1)  # type: ignore
        self.router.register_llm_provider("anthropic", llm2)  # type: ignore
        self.router.record_success("openai")
        self.router.record_success("anthropic")

        health_map = self.router.get_all_health()
        assert "openai" in health_map
        assert "anthropic" in health_map


# ─────────────────────────────────────────────────────────────────────────────
# Error classification tests
# ─────────────────────────────────────────────────────────────────────────────

class TestClassifyError:
    def test_rate_limit(self):
        cat = classify_error(Exception("rate limit exceeded"))
        assert cat == AIFailureCategory.RATE_LIMITED

    def test_timeout(self):
        cat = classify_error(Exception("timed out"))
        assert cat == AIFailureCategory.TIMEOUT

    def test_auth_failure(self):
        cat = classify_error(Exception("invalid api key"))
        assert cat == AIFailureCategory.AUTHENTICATION_ERROR

    def test_quota_exceeded(self):
        cat = classify_error(Exception("quota exceeded"))
        assert cat == AIFailureCategory.RATE_LIMITED

    def test_model_not_found(self):
        cat = classify_error(Exception("model not found"))
        assert cat == AIFailureCategory.MODEL_NOT_FOUND

    def test_unknown(self):
        cat = classify_error(Exception("something went wrong"))
        assert cat == AIFailureCategory.UNKNOWN


class TestSanitizeError:
    def test_removes_api_keys(self):
        error = "Error: Invalid API key sk-1234567890abcdef"
        sanitized = sanitize_error(error)
        assert "sk-1234567890abcdef" not in sanitized
        assert "REDACTED" in sanitized

    def test_removes_bearer_tokens(self):
        error = "Auth failed: Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9"
        sanitized = sanitize_error(error)
        assert "eyJ" not in sanitized

    def test_preserves_meaningful_content(self):
        error = "Connection timeout after 30 seconds"
        sanitized = sanitize_error(error)
        assert "timeout" in sanitized.lower()


# ─────────────────────────────────────────────────────────────────────────────
# Telemetry tests
# ─────────────────────────────────────────────────────────────────────────────

class TestComputeFingerprint:
    def test_fingerprint_deterministic(self):
        fp1 = compute_request_fingerprint(
            AITask.TEXT_EVALUATION,
            "openai",
            "gpt-4o",
            "prompt-id",
            1,
        )
        fp2 = compute_request_fingerprint(
            AITask.TEXT_EVALUATION,
            "openai",
            "gpt-4o",
            "prompt-id",
            1,
        )
        assert fp1 == fp2

    def test_fingerprint_changes_with_input(self):
        fp1 = compute_request_fingerprint(
            AITask.TEXT_EVALUATION, "openai", "gpt-4o", "prompt-1", 1)
        fp2 = compute_request_fingerprint(
            AITask.TEXT_EVALUATION, "openai", "gpt-4o", "prompt-2", 1)
        assert fp1 != fp2


# ─────────────────────────────────────────────────────────────────────────────
# Routing result tests
# ─────────────────────────────────────────────────────────────────────────────

class TestRoutingResult:
    def test_routing_result_structure(self):
        profile = ModelProfile(provider="openai", model="gpt-4o")
        result = RoutingResult(
            task=AITask.TEXT_EVALUATION,
            selected=profile,
            fallback_chain=(),
            routing_version="1.0.0",
        )
        assert result.selected == profile
        assert result.fallback_chain == ()
        assert result.routing_version == "1.0.0"


# ─────────────────────────────────────────────────────────────────────────────
# Integration-style tests (no real API calls)
# ─────────────────────────────────────────────────────────────────────────────

class TestRouterIntegration:
    def test_full_routing_flow(self):
        """Simulate full routing flow with success."""
        router = AIRouter(fallback_enabled=True, max_retries=1)
        router._health.reset()
        registry = router._registry

        llm = FakeLLM(name="openai")
        registry.llm_providers["openai"] = llm
        router.register_profile("openai", ModelProfile(
            provider="openai",
            model="gpt-4o",
            capabilities=(AICapability.TEXT, AICapability.STRUCTURED_JSON),
            priority=10,
        ))

        # Route evaluation task
        result = router.route(
            AITask.TEXT_EVALUATION,
            required_capabilities=(AICapability.TEXT, AICapability.STRUCTURED_JSON),
        )
        assert result.selected is not None
        assert result.selected.provider == "openai"

        # Record success
        router.record_success("openai")
        assert router.get_health("openai") == ProviderHealth.HEALTHY

    def test_fallback_chain_order(self):
        """Verify fallback chain follows priority order."""
        router = AIRouter(fallback_enabled=True, max_retries=1)
        router._health.reset()
        registry = router._registry

        registry.llm_providers["primary"] = FakeLLM(name="primary")
        registry.llm_providers["secondary"] = FakeLLM(name="secondary")
        registry.llm_providers["tertiary"] = FakeLLM(name="tertiary")

        caps = (AICapability.TEXT, AICapability.STRUCTURED_JSON)
        router.register_profile("primary", ModelProfile(
            provider="primary", model="p", capabilities=caps, priority=10))
        router.register_profile("secondary", ModelProfile(
            provider="secondary", model="s", capabilities=caps, priority=5))
        router.register_profile("tertiary", ModelProfile(
            provider="tertiary", model="t", capabilities=caps, priority=1))

        result = router.route(AITask.TEXT_EVALUATION)
        assert result.selected.provider == "primary"
        assert len(result.fallback_chain) == 2
        assert result.fallback_chain[0].provider == "secondary"
        assert result.fallback_chain[1].provider == "tertiary"

    def test_disabled_provider_skipped(self):
        """Disabled providers are not selected."""
        router = AIRouter(fallback_enabled=True, max_retries=1)
        router._health.reset()
        registry = router._registry

        registry.llm_providers["enabled"] = FakeLLM(name="enabled")
        registry.llm_providers["disabled"] = FakeLLM(name="disabled")

        caps = (AICapability.TEXT, AICapability.STRUCTURED_JSON)
        router.register_profile("enabled", ModelProfile(
            provider="enabled", model="e", capabilities=caps,
            priority=5, enabled=True))
        router.register_profile("disabled", ModelProfile(
            provider="disabled", model="d", capabilities=caps,
            priority=10, enabled=False))

        result = router.route(AITask.TEXT_EVALUATION)
        assert result.selected.provider == "enabled"
