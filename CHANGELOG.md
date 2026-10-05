# Changelog

## Phase 1 — Foundation + Persistent State (2026-10-05)

Added:
- Monorepo: `apps/web` (Next.js UI shell) + `backend` (Python 3.12, FastAPI API + worker)
- ADR-010 (Python FastAPI backend, NestJS rejected), ADR-011 (SQLite-first), ADR-012 (own job queue) in `docs/adr/`
- Typed config (`SSF_` env prefix, `SecretStr` API keys, `.env.example` placeholders)
- Structured JSON logging with component/project/job context
- SQLite database with ordered migrations, WAL mode, foreign keys, CHECK-constrained job states
- Tables: `projects`, `source_videos`, `jobs`, `job_attempts`, `artifacts`, `schema_version`
- Persistent job queue: PENDING/RUNNING/COMPLETED/FAILED/CANCELLED/RETRYING state machine,
  claim/complete/fail, retries with attempt budget, cross-process cancellation, idempotency
  keys, stale-RUNNING recovery at worker startup, poll+event worker loop
- Worker entrypoint (`ssf-worker`) with cooperative test handlers (`test.echo`, `test.fail`, `test.sleep`)
- Filesystem storage layout: deterministic per-project directory tree, path-traversal-safe ids
- REST API (`ssf-api`, default 127.0.0.1:8750): health, projects CRUD-lite, source registration,
  job enqueue/list/get/cancel, queue status
- Next.js placeholder routes: Dashboard, Projects, Project detail, Jobs, Shorts, Settings
- 60 backend tests (config, db, storage, queue incl. crash recovery, API)
- Dev commands documented in `README.md`

## Initial specification

Added:
- local-first Shorts Factory
- full local mode
- OpenShorts-assisted mode
- offline AI computer
- persistent AI-agent memory
- job queue/recovery requirements
- full provenance
- prompt versioning
- AI response validation
- quality scoring model
- human approval gates
- source hashing
- reproducibility metadata
- storage cleanup
- reference repositories
