# ADR-011 — SQLite-first persistent state for Phase 1

Date: 2026-10-05
Status: Accepted (revisit before multi-user/cloud features)

## Context

Phase 1 needs durable state for projects, source videos, jobs, attempts and
artifacts with crash recovery. ARCHITECTURE.md named PostgreSQL + Prisma.
Constraints: local-first single-user tool; Phase 1 instructions explicitly
forbid introducing a PostgreSQL dependency; the machine's PostgreSQL 17
instance is running but pg_hba peer-auth currently blocks TCP connections
(Phase 0 finding); job claiming needs atomic, durable state.

## Options considered

1. **PostgreSQL now**: adds an external service requirement to a local-first
   tool, blocked by current host auth config, forbidden by Phase 1 rules.
2. **SQLite (stdlib `sqlite3`, WAL mode)** — chosen: zero-setup durable ACID
   store; WAL gives concurrent API-reader + worker-writer; `BEGIN IMMEDIATE`-
   style claim updates are atomic; the per-connection helper centralizes
   pragmas and transaction semantics.
3. **Embedded KV/JSON files**: no real querying, no transactional job claiming.
   Rejected.

## Decision

SQLite for Phase 1, accessed only through repository classes
(`db/repos.py`, `jobs/queue.py`) with ordered, versioned migrations
(`db/database.py`). Raw SQL is confined to those modules.

## Consequences

- Crash-safe job state with zero infrastructure; DB recreatable from clean
  environment (tested).
- Single-writer scaling limit is fine for one local worker; multi-worker claim
  atomicity would need `BEGIN IMMEDIATE` (note for Phase 2+).
- Prisma is dropped from the plan (TypeScript ORM for a Python backend made no
  sense anyway); a later Postgres migration touches only the repository layer.
- SQLite is not used for media — files stay on the filesystem per ADR-005.
