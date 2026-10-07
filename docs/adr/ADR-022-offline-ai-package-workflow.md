# ADR-022: Offline AI Computer Workflow

**Status:** accepted
**Date:** 2026-10-07
**Supersedes:** ADR-021 (external job queue — shares queue infrastructure, no new queue)

---

## Context

Phase 10 introduces a fully offline AI evaluation workflow for users who cannot or will not expose their source media to a network-connected AI provider. The system operates across **two physically separate computers** with **no network connection** between them:

- **Computer A** (GPU/Media workstation): hosts the full pipeline, source video, and database
- **Computer B** (AI/LLM workstation): runs the standalone `ssf-ai-worker` CLI with local LLM credentials

This pattern is mandatory when source media must never leave the local network.

### Threat Model

- **Source exfiltration**: source video must never be written to removable media
- **Credential leakage**: API keys, OAuth tokens, and YouTube credentials must never be written to removable media
- **Cross-contamination**: a result generated for Computer A's source must not be importable into Computer B's source (or vice versa)
- **Supply-chain attack**: malicious packages must not be able to exploit path traversal, symlinks, or archive bombs on import

---

## Decision

Implement a deterministic, signed ZIP package workflow. No new queue. Reuse the existing `ai.export` / `ai.import` job types on the existing `JobQueue`.

### Package Types

#### `ai_job` — Computer A → Computer B

Never contains source video. Contains:
- `manifest.json` — source fingerprint, job metadata, prompt version
- `request.json` — job type, candidate count
- `requirements.json` — pipeline short requirements
- `source.json` — source metadata (id, sha256, filename) — **no video data**
- `transcript.json` — pre-computed transcript
- `scenes.json` — pre-detected scenes
- `candidates.json` — candidate list with text + timing
- `frames/` — extracted frame images for vision-capable providers (optional, capped at 50 frames × 1920px × 2 MB each = 100 MB max)

#### `ai_result` — Computer B → Computer A

Contains:
- `manifest.json` — validated source fingerprint, provider info
- `result.json` — job type, processing metadata
- `evaluations.json` — per-candidate evaluation scores and recommendations
- `selected_moments.json` — extracted scene moments
- `narration_scripts.json` — generated narration scripts (narrate jobs only)
- `provenance.json` — processing timestamp, model, app version — **no credentials**

### Source Fingerprint

A SHA-256-based fingerprint binds results to their source:

```
fingerprint = SHA256(
  source_sha256 |
  run_id       |
  project_id   |
  prompt_id    |
  prompt_version |
  job_type
)
```

Import validates fingerprint match. A result for Computer A's source is rejected on Computer B.

### Security Defenses (18 total)

1. Validate ZIP structure before extracting
2. Reject absolute paths inside archive
3. Reject `../` path traversal
4. Reject symlinks (Unix mode check)
5. Reject duplicate file paths
6. Reject executable file extensions (`.exe`, `.sh`, `.bat`, `.ps1`, `.dll`, `.so`, `.dylib`, `.app`)
7. Reject script MIME types (`application/x-sh`, `application/x-shellscript`, etc.)
8. Reject ZIP bombs (nested archive depth > 3, total uncompressed ratio > 10×, zip bomb signatures)
9. Reject paths outside root after extraction (defense-in-depth)
10. Per-file SHA-256 verification in `verify_zip_contents`
11. Manifest source fingerprint binding
12. Prompt version verification on import
13. Capability declarations (`TEXT_ONLY`, `VISION`, `NARRATION`, `STRUCTURED_JSON`)
14. Result for wrong job type rejected
15. Result for wrong source rejected (fingerprint mismatch)
16. Duplicate candidate evaluation detection
17. Required evaluation fields enforced (`candidate_id`, `reasoning`, `recommendation`)
18. Transactional import: validate fully before mutating state

### State Machine

```
created → exported → processing → result_ready → imported
                  ↘ failed ↙
```

- `created`: offline_job row inserted, awaiting worker
- `exported`: package written, worker complete
- `processing`: (result package status) Computer B is working
- `result_ready`: result package written
- `imported`: result applied to candidate rows
- `failed`: any step failed with reason

### Queue Integration

No new queue. `ai.export` and `ai.import` are registered as job types on the existing `JobQueue`. `CompositeRunner` dispatches them to `OfflineRunner`. Both are single-attempt jobs (crash recovery via queue's stale-job mechanism).

### Database Schema (v8)

```sql
CREATE TABLE offline_job (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL,
  run_id TEXT NOT NULL,
  source_sha256 TEXT NOT NULL,
  job_type TEXT NOT NULL,  -- 'evaluate' | 'narrate'
  prompt_id TEXT NOT NULL,
  prompt_version INTEGER NOT NULL,
  provider TEXT NOT NULL DEFAULT 'none',
  model TEXT NOT NULL DEFAULT '',
  candidate_ids_json TEXT NOT NULL DEFAULT '[]',
  request_summary_json TEXT NOT NULL DEFAULT '{}',
  status TEXT NOT NULL DEFAULT 'created',
  package_path TEXT NOT NULL DEFAULT '',
  package_sha256 TEXT NOT NULL DEFAULT '',
  failure_reason TEXT NOT NULL DEFAULT '',
  error_kind TEXT NOT NULL DEFAULT '',
  result_json TEXT NOT NULL DEFAULT '{}',
  provenance_json TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  fingerprint TEXT UNIQUE NOT NULL
);
```

The `fingerprint` UNIQUE constraint prevents duplicate exports for the same source/prompt combination. All JSON columns are sanitized with `json.dumps(json.loads(...))` — no credentials ever stored.

### Idempotency

- **Export**: returns existing non-terminal job if fingerprint matches (safe to retry)
- **Import**: returns success immediately if status is `imported` (safe to retry)

---

## Consequences

### Positive
- Source media never leaves Computer A
- API keys and OAuth tokens never on removable media
- Cross-computer contamination prevented by fingerprint binding
- Uses existing queue — no new infrastructure
- Standalone `ssf-ai-worker` runs without DB on Computer B
- 18 security defenses prevent supply-chain attacks via packages

### Negative
- User must manually transfer ZIP files between computers
- Package size limited (100 MB max for frames)
- Prompt version must match between computers

### Neutral
- New schema v8 (`offline_job` table)
- New job types `ai.export` / `ai.import` on existing queue
- `OfflineRunner` registered in `CompositeRunner`

---

## Files

- `src/shorts_factory/offline/package.py` — ZIP creation, validation, extraction
- `src/shorts_factory/offline/model.py` — database schema, repository
- `src/shorts_factory/offline/service.py` — export, import, inspection logic
- `src/shorts_factory/offline/runner.py` — `ai.export` / `ai.import` job handlers
- `src/shorts_factory/offline/cli.py` — standalone `ssf-ai-worker` for Computer B
- `src/shorts_factory/offline/__init__.py` — public re-exports
- `src/shorts_factory/api/offline_routes.py` — REST API for export/import/inspect
- `src/shorts_factory/db/database.py` — migration v8
- `src/shorts_factory/api/schemas.py` — Pydantic request/response schemas
- `src/shorts_factory/worker/main.py` — `OfflineRunner` wired into `CompositeRunner`
- `backend/pyproject.toml` — `ssf-ai-worker` console script

## CLI Commands (Computer B)

```bash
ssf-ai-worker inspect <package.zip>   # Validate ZIP + manifest only
ssf-ai-worker validate <package.zip>  # Full validation + capability check
ssf-ai-worker process <package.zip>   # Evaluate + narrate → ai_result package
ssf-ai-worker status <job_id>         # Check processing status
```

Exit codes: 0=OK, 1=usage, 2=validation failed, 3=processing failed, 4=prompt unavailable, 5=capability error, 6=package error

## API Endpoints (Computer A)

```
POST /projects/{id}/offline/export     — create + enqueue ai.export job
POST /projects/{id}/offline/import    — enqueue ai.import job
GET  /projects/{id}/offline/jobs      — list offline jobs
GET  /projects/{id}/offline/jobs/{id} — get job status
GET  /offline/packages/inspect        — inspect manifest without importing
```
