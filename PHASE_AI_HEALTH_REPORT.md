# Phase: Fix AI Provider Health Status — Report

**Date:** 2026-10-09
**Commit:** the commit with subject starting "Phase AI Provider Health:"
(self-reference — a commit cannot contain its own final hash; find it via
`git log --grep "Phase AI Provider Health"`).

## Problem

Dashboard showed `qwen / coder / Unknown` forever: health came from a
per-process in-memory tracker (`ai/router.py` `_HealthTracker`) that only
records AI calls made in the *current* process. AI jobs run in the worker,
so the API process's tracker is legitimately empty — and the dashboard had
no way to ever learn the truth. There was also no way to *ask* whether the
gateway is reachable.

## Root cause

No connectivity-verification path existed. Configuration presence
(`SSF_AI_*` set) was the only signal, and presence ≠ reachability.

## Design (per requirements)

1. **Config vs connectivity stay separate.** The provider/model row comes
   from settings; the health verdict comes only from a stored check result.
2. **`Unknown` only with no valid result.** Absence of a stored row =
   `unknown`. Nothing else produces `unknown`.
3. **Real lightweight check.** `POST /ai/health-check` runs one tiny
   completion ("reply with {\"ok\": true}") through the SAME
   `make_provider()` factory and SAME auth config the pipeline uses
   (`ai/healthcheck.py`). OpenAI-compatible provider → real HTTPS request
   to the configured gateway with its Bearer key.
4. **States.** `Checking…` is client-side while the POST is in flight;
   server returns `healthy` or `unhealthy` — never a simulated pass.
5. **Latest check time + safe error.** `checked_at` + `latency_ms`
   persisted per provider; failure summary is the sanitized
   `ProviderError` message, bounded to 180 chars, with a belt-and-braces
   suppression guard (`Bearer `, `Authorization`, `api_key`, `sk-` markers
   ⇒ details replaced with "provider reported an error (details
   suppressed)"). Keys are never stored or echoed.
6. **Manual action + no duplicate checks.** Dashboard "Check health"
   button (disabled while in flight); backend keeps a per-provider
   in-flight set under a lock and answers `409` to concurrent duplicates.
   Unconfigured provider name → also `409`.
7. **Config read is never health.** No code path maps "settings present"
   to `healthy`; only a completed request sets `healthy`.
8. **Worker/API process split respected.** Results persist in the shared
   SQLite table `ai_health_check` (migration 14), not process memory —
   every process reads the same truth; the check itself is an explicit
   backend operation the dashboard triggers.
9. **Tests** (11 in `backend/tests/test_ai_healthcheck.py`): unknown
   initial state, successful check (all three endpoints agree), gateway
   auth passthrough (key reaches factory, never any response), missing
   configuration, incomplete config, connection failure, authentication
   (HTTP 401) failure, credential-suppression, timeout, duplicate-check
   409.
10. **Pipeline preserved.** Qwen + Piper + FFmpeg untouched; no Gemini
    runtime provider; dashboard layout unchanged — same card, one button
    added.

## Files changed

| File | Change |
|---|---|
| `backend/src/shorts_factory/db/database.py` | Migration 14: `ai_health_check` table (provider PK, status CHECK healthy/unhealthy, latency_ms, error, checked_at); `LATEST_SCHEMA_VERSION = 14` |
| `backend/src/shorts_factory/db/repos.py` | `AiHealthCheckRepository`: `record` (upsert), `latest`, `latest_map`, `clear` |
| `backend/src/shorts_factory/ai/healthcheck.py` | NEW: real probe via `make_provider` + daemon thread, 20 s budget, in-flight guard, `_summarize` credential guard, `health_rows()` shared view |
| `backend/src/shorts_factory/api/ai_routes.py` | `POST /ai/health-check`; `/ai/health` + `/ai/providers` health now read the shared store (`unknown` without a check); `HealthStatus` gains `error`/`checked_at`/`latency_ms`; 409 on busy/unconfigured |
| `backend/src/shorts_factory/api/product_routes.py` | Dashboard `ai_health` built from `health_rows()` (same source as `/ai/health`) |
| `backend/src/shorts_factory/api/main.py` | `init_ai_routes(settings, db)` (routes need the shared store) |
| `apps/web/src/app/page.tsx` | `ProviderHealthCard`: badge (Unknown/Healthy/Unhealthy/Checking…), last-check line (`fmtAgo` + latency), safe error line, "Check health" button with in-flight disable + 409/error surfacing |
| `apps/web/src/components/ui.tsx` | Badge tones: `CHECKING` → running, `UNHEALTHY` → err |
| `backend/tests/test_ai_healthcheck.py` | NEW: 11 tests (see req 9) |
| `backend/tests/test_phase14_e2e.py` | Dashboard health assertion extended (error/checked_at/latency_ms keys) |
| `backend/tests/test_phase5_db_v5.py`, `test_phase9_db_v7.py` | Schema-version assertions 13 → 14 |

## Verification results (fresh, 2026-10-09)

- **pytest:** `1139 passed, 5 skipped` (full suite, 137 s) — includes the
  11 new health-check tests and both migration-version tests on v14.
- **ruff:** `ruff check src tests` → All checks passed!
- **mypy:** `mypy src --strict` → no issues in 138 source files.
- **tsc:** `pnpm web:typecheck` → clean. **Build:** `pnpm web:build` →
  exit 0.
- **Live (real Qwen gateway, API restarted on the new code):**
  - Before any check: `GET /dashboard` →
    `[{provider: qwen, model: coder, health: unknown, error: null,
    checked_at: null, latency_ms: null}]` — honest `Unknown`, provider
    listed (no "No AI providers configured" lie).
  - `POST /ai/health-check {"provider":"qwen"}` → `healthy`,
    latency 1332 ms, `checked_at` set. Real HTTPS request through
    `OpenAICompatibleProvider` against the configured gateway.
  - Dashboard in browser: card shows **qwen / coder / Healthy / Last
    check 3m ago · 1332 ms**. Clicked **Check health** → badge cycles
    Checking… → result row updates to "Last check just now · 1289 ms"
    (second genuine gateway round-trip). Console: favicon 404 only.
- **No hardcoding:** `healthy` is only ever produced by a completed
  provider completion; every failure path above (refused, 401, timeout,
  incomplete config, suppressed-secret) was exercised by tests with
  fakes at the transport boundary.
