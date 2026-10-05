# Phase 1 Report — Foundation + Persistent State

Date: 2026-10-05. Scope: foundation only; no Phase 2+ features.

## 1. Architecture decision

**Next.js (UI) + Python FastAPI (API process) + Python worker process.
NestJS rejected** — it would duplicate the backend tier; every reference repo
is Python-backed; the future pipeline (FFmpeg/ASR/TTS/providers) is
Python-first. Full rationale: `docs/adr/ADR-010-backend-runtime.md`.
Related: ADR-011 (SQLite-first), ADR-012 (own job queue).

## 2. Directory structure (monorepo, no empty layers)

```text
apps/web/                      Next.js 15 App Router shell (pnpm workspace)
  src/app/…                    layout + 6 placeholder routes
backend/
  pyproject.toml               hatchling; deps: fastapi uvicorn pydantic
                               pydantic-settings; dev: pytest httpx ruff mypy
  src/shorts_factory/
    config.py logging_setup.py models.py
    db/ database.py repos.py
    storage/ layout.py
    jobs/ queue.py runner.py
    api/ main.py routes.py schemas.py
    worker/ main.py
  tests/                       conftest + 6 test modules
docs/adr/                      ADR-010/011/012
prompts/                       registry dirs (empty, Phase 3)
.env.example, .gitignore, package.json, pnpm-workspace.yaml, README.md
storage/                       runtime data (gitignored)
.venv/                         repo-root Python venv (gitignored)
references/                    third-party, untouched
```

## 3. Technology selected

| Layer | Choice | Why |
|---|---|---|
| UI | Next.js 15 + React 19 + TS | spec; UI-only role |
| API | FastAPI + uvicorn | async, pydantic-native, matches references |
| Worker | asyncio + threads | CPU-light test handlers now; FFmpeg will be subprocesses |
| DB | SQLite (WAL, stdlib sqlite3) | local-first, zero-service, crash-safe (ADR-011) |
| Config | pydantic-settings | typed, `SSF_` env prefix, `SecretStr` |
| Tests | pytest + httpx TestClient | dev-only deps |
| Lint/types | ruff, mypy --strict, tsc | clean today |

## 4. Database schema (migration v1)

- `projects` (id hex32 PK, name 1–200, status active|archived,
  storage_path, settings_json, created/updated)
- `source_videos` (FK project CASCADE, filename, storage_path, sha256,
  duration_s, media_info_json, status registered|validated|failed)
- `jobs` (id PK, project_id FK SET NULL, type, **status CHECK in 6 states**,
  idempotency_key + partial UNIQUE index over active states, input_json,
  output_json, progress CHECK 0–1, attempt, max_attempts, worker_id,
  cancel_requested, error, created/updated/started/finished) + indexes on
  (status, created_at) and project
- `job_attempts` (FK CASCADE, UNIQUE(job_id, attempt), status RUNNING|
  COMPLETED|FAILED|CANCELLED|STALE, worker_id, error, timestamps)
- `artifacts` (kind, storage_path, checksum_sha256, size_bytes, FKs)
- `schema_version` + ordered embedded migrations in `db/database.py`

Deliberately absent: pipeline/candidate/short/YouTube tables (future phases).

## 5. Job queue design

Six states; transitions whitelisted in `models.JOB_TRANSITIONS`, enforced in
code + CHECK on values. Flow: `enqueue` → `claim` (oldest PENDING/RETRYING,
attempt+1, RUNNING row in job_attempts, started_at) → `complete`/`fail`.
`fail` requeues while attempts remain. `cancel`: PENDING flips immediately;
RUNNING sets persisted `cancel_requested`, cooperative handlers poll
`is_cancelled()` then `finalize_cancelled()`. **Startup recovery**: RUNNING →
attempt STALE + RETRYING / FAILED (exhausted) / CANCELLED (flag).
Idempotency: active-key conflict raises → HTTP 409; keys released on terminal
state. Worker loop: event wake + `worker_poll_interval_s` timeout (required
for cross-process enqueue — discovered during verification). Runner contract:
injected `PipelineRunner` must complete/fail jobs; Phase 1 ships `TestRunner`
(`test.echo`, `test.fail`, `test.sleep`).

## 6. Storage design

`StorageLayout(media_root, temp_dir)` — everything relative to configured
roots (no absolute constants). Project tree: `projects/<id>/{source,analysis,
ai_jobs,ai_results,scripts,narration,renders,metadata,logs,tmp}`, created
idempotently on project creation; ids validated against traversal
(`^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$`). No media in SQLite — paths only.
`is_writable()` probe feeds `/health`.

## 7. Config design

pydantic-settings `Settings`, prefix `SSF_`, optional `.env`, `extra=ignore`.
`ai_api_key: SecretStr | None` (masked in logs/repr). Validators: log level
whitelist, port range, concurrency 1–16, attempts 1–10, poll > 0. `.env.example`
documents every key, placeholders only. Tests pass explicit Settings
(`_env_file=None`) — no personal paths.

## 8. Tests performed

- Automated: **60 pytest tests** (config validation incl. env prefix & secrets;
  migrate/idempotent/clean-recreate/WAL/FK-enforcement; project & source &
  artifact repos; queue: enqueue/claim/complete/fail/retry-exhaust/cancel
  pending/invalid-transition/idempotency; async worker end-to-end echo/retry/
  cancel-running/unknown-type; stale recovery incl. exhausted budget; storage
  tree/traversal/writability; full API surface incl. 404/400/409/422).
  ruff ✓ mypy strict ✓ tsc ✓.
- Manual verification checklist (all passed 2026-10-05): API+worker+web
  started; project created via API; fs tree on disk; `test.echo` job
  COMPLETED with output; `test.fail` reached FAILED at attempt 2/2; sleep job
  cancelled via API → CANCELLED; **kill -9 worker mid-job** → stale RUNNING
  persisted → worker restart logged `requeued (attempt 1/3)` and completed on
  attempt 2; API restarted → all jobs/projects persisted; queue status clean.

## 9. Run commands

See `README.md` (setup, `ssf-api`, `ssf-worker`, `pnpm web`, tests/lint).

## 10. Known limitations / deferred

- Claim is safe for ONE worker; multi-worker needs `BEGIN IMMEDIATE` (Phase 2).
- Web UI not wired to API (intentional placeholder scope).
- `SSF_WORKER_MAX_CONCURRENCY` not yet honored (single job at a time).
- No SSE progress endpoint yet (subscriber hooks ready).
- No Alembic — embedded migrations suffice at one migration; revisit when
  schema churn starts.
- PostgreSQL migration path documented in ADR-011, not implemented (per spec).
- No pipeline stages/providers/YouTube/offline-AI (Phase 2+).

## 11. Files created/modified (this phase)

Created: `.gitignore`, `.env.example`, `README.md`, `package.json`,
`pnpm-workspace.yaml`, `backend/**` (13 src modules, 7 test modules),
`apps/web/**` (config + 7 route/layout files), `docs/adr/ADR-010..012`,
`prompts/**`, `PROJECT_ASSESSMENT.md`, `PHASE_1_REPORT.md`.
Updated: `PROJECT_STATUS.md`, `DECISIONS.md`, `CHANGELOG.md`,
`ARCHITECTURE.md`, `AI_CONTEXT.md`. `references/` untouched.

**Phase 1 complete. Phase 2 not started.**
