# Phase Report — Honest Signals & Green Gates

Date: 2026-10-09. Scope: P0 findings **H1** and **H2** of
`FULL_PRODUCT_AUDIT_REPORT.md` — nothing else. No refactors, no features;
runtime behavior and existing APIs preserved (the Dashboard response
*shape* is unchanged; only its population rule changed).

**Commit:** the commit with subject starting "Phase Honest Signals:"
(self-reference — a commit cannot contain its own final hash; find it via
`git log --grep "Phase Honest Signals"`).

---

## 1. H1 — Dashboard falsely reported "No AI providers configured"

**Root cause.** `GET /dashboard` built `ai_health` from
`get_health_tracker().get_all_health()`, which iterates the tracker's
`_states` map — populated only when a provider is actually *called in
the current process*. AI jobs run in the **worker** process; the **API**
process never calls a provider, so its map is empty and the Dashboard
showed the empty state ("No AI providers configured") while Qwen was
configured and actively narrating Shorts. `PROJECT_STATUS`/audit §4 H1.

**Fix** (`backend/src/shorts_factory/api/product_routes.py`, `dashboard()`):
`ai_health` is now built from the **configured** providers — the same
`Settings` source `/ai/providers` uses — with health read from the
tracker per provider. A configured-but-unprobed provider appears with
`health: "unknown"` (never absent). VLM provider included only when
`vlm_enabled`, matching `/ai/providers` semantics. Response model and
JSON shape unchanged.

**Regression test:** `test_dashboard_ai_health_configured_not_probed`
(`backend/tests/test_phase14_e2e.py`) — configures `ai_provider=qwen`
with a reset tracker, asserts `/ai/providers` lists it, `/ai/health`
says `unknown`, and `/dashboard.ai_health` equals
`[{provider: qwen, model: qwen-test, health: unknown, error: null}]`.

**Live verification (fixed code, real env):**

- `GET /ai/providers` → `[{name: qwen, model: coder, enabled: true, health: "unknown"}]`
- `GET /dashboard` → `ai_health: [{"provider": "qwen", "model": "coder",
  "health": "unknown", "error": null}]` (and real counts, 7 projects)
- Browser load of `http://localhost:3000/` — the "AI provider health"
  card renders the **qwen / coder / unknown** card; the "No AI providers
  configured" empty state no longer appears (screenshot:
  `/tmp/dashboard-h1-verified.png`; only console error was the known
  L1 favicon 404).

## 2. H2 — Red lint/type gates

**Starting state:** `ruff check src tests` → 21 errors;
`mypy src --strict` → 3 errors (audit measured at `84ff2e5`).

**Fixes:**

| Item | Where | Fix |
|---|---|---|
| 12 auto-fixable `I001`/`UP037`/`UP032` | routes, narration, stages, detect, 2 tests | `ruff check --fix` |
| `B008` `File()` in defaults | `api/product_routes.py` voice upload | module-level `_VOICE_MODEL_FILE = File(...)` / `_VOICE_CONFIG_FILE = File(default=None)` singletons (audit's suggested fix; FastAPI behavior identical) |
| `F821` / mypy `name-defined` `SubtitleSelection` | `api/routes.py:471` helper `_subtitle_choice` | proper `if TYPE_CHECKING:` import — the name was referenced in a return annotation but only imported lazily inside the function body (masked at runtime by `from __future__ import annotations`) |
| mypy `type-arg` + `no-any-return` | `generation.py` `_voice_sidecar_doc` | annotated `-> dict[str, Any]` (was bare `dict`) and `isinstance(doc, dict)` guard so `json.loads`' `Any` can't leak |
| `F811` fixture-arg shadowing ×4 | `tests/test_generation_config.py` | scoped `# noqa: F811 — fixtures` (intentional pytest fixture pattern, same as the existing `# noqa: F401` import) |
| `E741` ambiguous `l` ×2 | `tests/test_generation_config.py` | renamed to `lang` |

**End state:** `ruff check src tests` → **All checks passed!**;
`mypy src --strict` → **Success: no issues found in 137 source files**.

## 3. CI guard

New `.github/workflows/ci.yml`:

- `backend-static`: uv + Python 3.12 → `ruff check src tests` →
  `mypy src --strict`. Either failing fails the workflow — a red gate
  can no longer coexist with a green "clean" claim.
- `web`: pnpm install → `pnpm web:typecheck` → `pnpm web:build`.
- Backend pytest deliberately excluded: the suite needs host-installed
  Piper voices + FFmpeg binaries that GitHub runners don't provide; a CI
  pytest job would false-fail. Rationale documented in the workflow
  header. (The workflow is committed but only executes once pushed to
  GitHub — locally, the exact commands were run and pass.)

## 4. Test & verification results (fresh runs, 2026-10-09)

| Check | Result |
|---|---|
| `pytest -q` (full backend suite, incl. new H1 test) | **1,128 passed, 5 skipped** — 133.66 s |
| `ruff check src tests` | clean, exit 0 |
| `mypy src --strict` | clean, 137 files, exit 0 |
| `tsc --noEmit` | clean, exit 0 |
| `next build` | exit 0, all routes compiled |
| Live `GET /dashboard` (API restarted on fixed code) | `ai_health` lists qwen/coder/`unknown`; counts real |
| Live Dashboard page (browser) | qwen card visible; no false empty state |
| `/ai/providers`, `/ai/health` | unchanged behavior (regression check) |

## 5. Files changed

- `backend/src/shorts_factory/api/product_routes.py` — H1 ai_health
  source + B008 File() singletons
- `backend/src/shorts_factory/api/routes.py` — TYPE_CHECKING
  `SubtitleSelection`, import sort
- `backend/src/shorts_factory/generation.py` — `_voice_sidecar_doc`
  typing, UP037
- `backend/src/shorts_factory/narration/generate.py`,
  `pipeline/stages.py`, `subtitles/detect.py` — formatting-only lint fixes
- `backend/tests/test_generation_config.py`,
  `test_subtitle_selection.py` — lint fixes (no behavior change)
- `backend/tests/test_phase14_e2e.py` — new H1 regression test
- `.github/workflows/ci.yml` — new static-gate CI
- `PROJECT_STATUS.md` — accurate counts + this phase's record
- `FULL_PRODUCT_AUDIT_REPORT.md` — committed as the phase's input record

## 6. Not touched (by design)

Audit M1–M6, L1–L3 and every other finding; pipeline/render/worker code
paths; response schemas; existing APIs.
