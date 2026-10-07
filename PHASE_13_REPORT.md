# Phase 13: AI Model Routing, Fallback & Provider Optimization

**Status: Complete**

Production-grade AI layer: explicit model capabilities, deterministic task-based routing, ordered fallback chains, typed failure classification, provider health tracking, sanitized telemetry, and configuration-driven AI policy. The pipeline never hard-depends on one provider — transient failures move to the next model in a deterministic chain, permanent failures fail fast without wasteful retries.

## What was built

### Core routing module (`backend/src/shorts_factory/ai/`)

| File | Purpose |
|------|---------|
| `routing.py` | Core types: `AITask` (4 task types), `AICapability` (TEXT, STRUCTURED_JSON, VISION, STREAMING), `ModelProfile` (frozen dataclass: provider, model, capabilities, priority, enabled), `AIFailureCategory` (transient vs permanent), `ProviderHealth` (HEALTHY/DEGRADED/UNAVAILABLE/UNKNOWN), `AIExecutionRecord`, `RoutedModel`, `RoutingResult`, `task_required_capabilities()`, `is_transient_failure()`. |
| `router.py` | `AIRouter` — deterministic router. Selection order: 1) explicit task override, 2) highest-priority compatible enabled profile, 3) deterministic fallback chain. `_HealthTracker` (thread-safe, bounded failure counters, window-based auto-recovery), `classify_error()` (exception → typed category), `sanitize_error()` (redacts api_key/bearer/sk- tokens and credential URLs), `compute_request_fingerprint()`, `estimate_cost()`. |
| `routed_evaluation.py` | `evaluate_batch_routed()` — candidate evaluation through the router with retry + fallback-chain traversal. Preserves all validation semantics of `evaluation.py` (unknown-id rejection, missing-id retry feedback). Produces `RoutedEvalOutcome` with full provenance + `AIExecutionRecord`. |
| `routed_narration.py` | `generate_narration_routed()` — narration generation through the router. Same validation semantics as `narration/generate.py` (candidate_id match, non-empty segments), normalization identical. |
| `vlm_providers.py` | Re-export shim breaking the circular import between `router` and `vlm.providers`. |

### Routed VLM analysis (`backend/src/shorts_factory/vlm/routed_service.py`)

`run_vlm_analysis_routed()` — vision tasks route through `AIRouter` with fallback across VLM providers. `VLMProviderError` (transient-capable) triggers fallback; `VLMError` (business-level) does not.

### API endpoints (`backend/src/shorts_factory/api/ai_routes.py`)

| Endpoint | Purpose |
|----------|---------|
| `GET /api/ai/providers` | Registered LLM/VLM providers with health state |
| `GET /api/ai/models` | Model profiles (capabilities, priority, enabled) |
| `GET /api/ai/health` | Provider health map |
| `GET /api/ai/config` | Active routing config (fallback, retries, per-task selections) |
| `GET /api/ai/tasks` | Task types with their required capabilities |

### Configuration (`backend/src/shorts_factory/config.py`)

New settings:
- `ai_fallback_enabled` (default `true`) — master switch; `false` = legacy direct-provider path, byte-identical to pre-Phase-13 behavior
- `ai_retry_backoff_base` (1.0–10.0)
- Per-task overrides: `ai_evaluation_provider/model`, `ai_narration_provider/model`, `ai_vision_provider/model`
- `Settings.build_router()` — assembles `AIRouter` from configured LLM + VLM providers and per-task overrides

### Pipeline integration

- `pipeline/candidates.py` (`handle_evaluate`): when `ai_fallback_enabled`, evaluates via `evaluate_batch_routed`; any router construction/execution failure degrades gracefully to the original `evaluate_batch` direct path.
- `pipeline/shorts.py` (`_h_narrate`): same pattern via `generate_narration_routed`.
- `api/main.py`: wires `init_ai_routes`.

## Routing semantics

- **Deterministic**: priority sort + stable tie-break on (provider, model). Same config → same selection every time. No randomization, no hidden state in selection.
- **Capability-gated**: a profile is only eligible if it declares every capability the task requires (`TEXT+STRUCTURED_JSON` for evaluation/narration/matching; `VISION+STRUCTURED_JSON` for VLM analysis).
- **Health-aware**: providers with `UNAVAILABLE` health are skipped during selection; DEGRADED remain usable (degrade, don't drop).
- **Transient vs permanent**: only transient failures (provider error, rate limit, timeout, network, model unavailable) trigger retry/fallback. Permanent failures (auth, model-not-found, capability-unsupported, validation) fail fast.
- **Retry policy**: `should_retry(category, attempt)` = transient AND `attempt < max_retries` (default 2). Backoff base configurable.
- **Offline-compatible**: with no providers registered, routing raises a typed error and the pipeline keeps candidates honestly UNEVALUATED — same contract as before Phase 13.

## Telemetry & provenance

Every routed execution records an `AIExecutionRecord`: execution id, task, provider/model, attempt count, fallback level, status, failure category, sanitized error, request fingerprint (hash of task+provider+model+prompt id/version). Evaluation/narration metadata carries `routing_version` and the provider/model actually used — selection provenance survives into stored results.

**Sanitization**: `sanitize_error()` redacts `api_key=…`/`token=…` pairs, `Bearer <jwt>` tokens, `sk-…` API keys, and `scheme://user:pass@` URLs before anything reaches logs or provenance.

## Bugs found & fixed during hardening

- `get_all_health()` deadlocked (acquired the tracker lock, then called `get_health()` which re-acquired it). Now iterates states inline.
- `_ProviderRegistry` missing the `lock` the register methods assumed.
- `_find_compatible_providers` built profile keys that never matched registration keys → profiles ignored, wrong model reported. Now matches by provider name.
- `enabled=False` profiles were still selectable. Now skipped.
- `classify_error` missed "timed out" phrasing. `sanitize_error` missed bare `sk-…` keys and `Bearer <token>` forms. Both fixed.

## Verification

- **Tests**: 49 new tests in `backend/tests/test_phase13_routing.py` — routing types, priority/override/capability selection, fallback-chain order, disabled/unavailable provider skipping, health state transitions + thread safety, error classification, sanitization, fingerprint determinism, integration flows. All pass.
- **Full non-API suite**: 705 passed, 2 skipped, 2 failed — both failures pre-existing and environment-caused (`fastapi` absent from system python; scene-detect needs ffmpeg). Unrelated to Phase 13.
- **Ruff**: clean on all Phase 13 files. **py_compile**: clean.

## Explicitly out of scope

No renderer changes, no analytics, no Phase 14 features. No DB migration — provenance stored in existing JSON metadata columns.
