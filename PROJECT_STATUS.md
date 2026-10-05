# Project Status

## Current Phase
Phase 1 — Foundation + Persistent State (COMPLETE)

## Current Task
None. Phase 1 finished and verified 2026-10-05. Phase 2 (media intelligence)
NOT started — awaiting instruction.

## Status
PHASE 1 COMPLETE. Backend (FastAPI API + Python worker), SQLite persistent
state, persistent job queue, storage layout, Next.js UI shell, tests,
documentation and ADRs 010–012 are in place and verified.

## Completed Phases
- Phase 0 — Repository Inspection
- Phase 1 — Foundation + Persistent State

## Phase 1 Summary

### Architecture decisions (docs/adr/)
- ADR-010: Next.js UI + Python FastAPI (API + worker). NestJS rejected.
- ADR-011: SQLite (WAL, stdlib sqlite3) first; Postgres deferred.
- ADR-012: In-house persistent job queue (AutoClip studied as reference only).

### Built
- `backend/` Python 3.12 package `shorts_factory` (hatchling, editable install
  in repo-root `.venv`): entrypoints `ssf-api` (FastAPI, 127.0.0.1:8750) and
  `ssf-worker` (queue executor).
- Typed config (pydantic-settings, `SSF_` prefix, SecretStr), `.env.example`.
- JSON structured logging with component/project/job context.
- SQLite migrations (schema v1): projects, source_videos, jobs, job_attempts,
  artifacts (+schema_version). WAL, FKs, CHECK-constrained job states, partial
  unique index for idempotency keys.
- Job queue: PENDING/RUNNING/COMPLETED/FAILED/CANCELLED/RETRYING with
  validated transitions, claim/complete/fail, attempt rows, retry budget,
  cross-process cancellation (DB flag), startup stale recovery
  (STALE attempt + RETRYING/FAILED/CANCELLED), poll+event worker loop.
- Storage layout: deterministic per-project tree under `SSF_MEDIA_ROOT`,
  traversal-safe ids, writability probe.
- REST API: `/health`, `/projects`, `/sources`, `/jobs` (+cancel, +queue
  status). Validation at every boundary (422/400/404/409).
- `apps/web` Next.js 15 shell: Dashboard, Projects, Project detail, Jobs,
  Shorts, Settings (placeholders only).
- 60 backend tests (config/db/storage/queue/API incl. crash-recovery).
  ruff + mypy strict + tsc all clean.

### Verified end-to-end (2026-10-05)
web (6 routes 200) + API + worker running; created project + jobs;
test.echo completed w/ output; test.fail retried to exhaustion → FAILED;
test.sleep cancelled via API; kill -9 worker mid-job → restart → stale job
requeued attempt 2; DB survived API restart; project fs tree correct;
clean-env DB recreation tested.

### Known limitations (intentional, Phase 1 scope)
- Job claim is single-worker safe (SELECT-then-UPDATE race with 2+ workers;
  use `BEGIN IMMEDIATE` in Phase 2+).
- Web UI not wired to API yet (placeholders).
- `worker_max_concurrency` config exists but worker runs one job at a time.
- No SSE/progress streaming endpoint yet (subscriber hooks exist).
- No real pipeline stages (by design).

## Environment (unchanged from Phase 0)
Ubuntu 24.04.5, 12 cores, 22GiB RAM, NO GPU, Node v24.21.0, pnpm 12.6.0,
Python 3.12.3, FFmpeg 6.1.1, no CUDA/NVENC usable.

## Next Phase
Phase 2 — Media Intelligence (source ingest, hashing, ffprobe metadata,
transcription with faster-whisper, scene detection). Do not start without
explicit instruction.
