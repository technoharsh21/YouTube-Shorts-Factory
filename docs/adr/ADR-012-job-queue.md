# ADR-012 — In-house persistent job queue on SQLite

Date: 2026-10-05
Status: Accepted

## Context

ADR-006 requires persistent jobs with retries, cancellation, idempotency and
crash recovery. AutoClip (MIT) ships a comparable queue over SQLite+SQLAlchemy
and was studied as an architectural reference; no code copied.

## Options considered

1. **Celery + Redis/Broker**: heavyweight, adds infrastructure a local-first
   tool should not require. Rejected.
2. **DBOS / Temporal-like**: strong guarantees, new runtime dependency and
   vocabulary; overkill for the current linear pipeline. Deferred consideration.
3. **Own queue over the jobs table** — chosen: ~one module, full control of
   the state machine, exactly the guarantees needed, zero new services.

## Design

- Six states: PENDING, RUNNING, COMPLETED, FAILED, CANCELLED, RETRYING;
  transitions validated in code (`models.JOB_TRANSITIONS`) *and* by SQLite
  CHECK constraints on the column value (transition legality is code-side).
- `claim(worker_id)` atomically selects the oldest PENDING/RETRYING job, marks
  RUNNING, increments attempt, writes a `job_attempts` RUNNING row, sets
  `started_at`.
- `complete`/`fail` finish the attempt row; `fail` requeues to RETRYING while
  `attempt < max_attempts`, else FAILED.
- Startup recovery: any RUNNING row left by an unclean shutdown is marked
  STALE (attempt kept for provenance) then RETRYING (budget remains) or
  FAILED (exhausted); a cancel_requested RUNNING row becomes CANCELLED.
- Cancellation: `cancel()` flips PENDING immediately; for RUNNING it sets a
  persisted `cancel_requested` flag the handler polls
  (`queue.is_cancelled`), then `finalize_cancelled()` records CANCELLED.
- Idempotency: partial unique index on `idempotency_key` over active states —
  a finished job frees the key, an active one conflicts (HTTP 409).
- Worker loop: event wake-up + `worker_poll_interval_s` timeout (the timeout
  is required for cross-process enqueue; proven during Phase 1 verification).

## Consequences

- Queue survives process kills (verified: kill -9 mid-job, restart, requeue,
  second attempt ran).
- Multi-worker claim race remains single-process-safe only; see Phase 2 note
  about `BEGIN IMMEDIATE`.
- No external broker to install/run for end users.
