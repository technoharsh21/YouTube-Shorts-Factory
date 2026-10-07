# Phase 10 Report — Offline AI Computer Workflow

**Date:** 2026-10-07
**Status:** COMPLETE
**Previous:** Phase 9 (704 passed, 2 skipped)
**Baseline:** ruff clean, mypy strict 102 files, tsc clean

---

## What Was Built

Air-gapped two-computer workflow for AI evaluation without exposing source media to a network-connected LLM provider.

### Architecture

- **Computer A** (GPU/Media workstation): full pipeline, source video, SQLite DB
- **Computer B** (LLM workstation): `ssf-ai-worker` CLI, local AI credentials, no DB

**Data flow:**
```
Computer A                          Computer B
─────────────                       ───────────
POST /offline/export
  → ai.export job
    → create_ai_job_package()
      (ZIP: manifest, transcript,
       scenes, candidates, frames)
  → exported state
    → user copies ZIP to removable media
                                    ssf-ai-worker process <ai_job.zip>
                                      → evaluate_batch()
                                      → generate_narration()
                                      → create_ai_result_package()
                                        (ZIP: evaluations, narrations)
                                    user copies result ZIP to removable media
POST /offline/import
  → ai.import job
    → import_offline_result()
      (validate fingerprint, prompt version,
       capabilities, schema, source binding)
    → _apply_evaluations()
      (writes ai_evaluation into candidate rows)
  → imported state
    → pipeline continues (TTS → render → review)
```

### Core Modules

| File | Purpose |
|------|---------|
| `offline/package.py` | `PackageManifest`, `create_ai_job_package`, `create_ai_result_package`, `validate_zip_safety`, `extract_package` |
| `offline/model.py` | Schema v8 `offline_job` table, `OfflineJobRepository`, fingerprint |
| `offline/service.py` | `export_offline_job`, `import_offline_result`, `inspect_package` |
| `offline/runner.py` | `ai.export`/`ai.import` handlers on Computer A |
| `offline/cli.py` | `ssf-ai-worker` standalone CLI for Computer B |
| `api/offline_routes.py` | REST API: export/import/inspect |
| `db/database.py` | Migration v8: `offline_job` table |
| `api/schemas.py` | Pydantic request/response schemas |
| `worker/main.py` | `OfflineRunner` wired into `CompositeRunner` |

### Security (18 Defences)

1. ZIP structure validation before extraction
2. Reject absolute paths
3. Reject `../` traversal
4. Reject symlinks (Unix mode `S_IFLNK` check)
5. Reject duplicate file paths
6. Reject executable extensions (`.exe`, `.sh`, `.bat`, `.ps1`, `.dll`, `.so`, `.dylib`, `.app`)
7. Reject script MIME types (`application/x-sh`, etc.)
8. Reject archive bombs (depth > 3, ratio > 10×, zip bomb signatures)
9. Post-extraction root confinement (defence-in-depth)
10. Per-file SHA-256 verification in `verify_zip_contents`
11. Manifest source fingerprint binding
12. Prompt version verification on import
13. Capability declarations (`TEXT_ONLY`, `VISION`, `NARRATION`, `STRUCTURED_JSON`)
14. Result type validation (reject `ai_job` on import)
15. Source fingerprint mismatch rejection
16. Duplicate candidate evaluation detection
17. Required evaluation fields enforcement
18. Transactional import (validate fully before mutating state)

### Source Fingerprint

```
SHA256(source_sha256 | run_id | project_id | prompt_id | prompt_version | job_type)
```

A result generated for Computer A's source is cryptographically rejected on Computer B. The fingerprint is stored in `offline_job.fingerprint` with a UNIQUE constraint.

### State Machine

```
created → exported → processing → result_ready → imported
                  ↘ failed ↙
```

`processing`/`result_ready` are result-package states (Computer B writes these into the manifest's `PackageStatus`).

### Queue Integration

No new queue. `ai.export` and `ai.import` are registered as job types on the existing `JobQueue`. `CompositeRunner` dispatches them to `OfflineRunner`. Both are single-attempt jobs (crash recovery via queue's stale-job mechanism).

### CLI Commands (Computer B)

```bash
ssf-ai-worker inspect <package.zip>   # Validate ZIP + manifest only
ssf-ai-worker validate <package.zip>  # Full validation + capability check
ssf-ai-worker process <package.zip>   # Evaluate + narrate → ai_result package
ssf-ai-worker status <job_id>         # Check processing status
```

Exit codes: 0=OK, 1=usage, 2=validation failed, 3=processing failed, 4=prompt unavailable, 5=capability error, 6=package error

### API Endpoints

```
POST /projects/{id}/offline/export     — create + enqueue ai.export job
POST /projects/{id}/offline/import    — enqueue ai.import job
GET  /projects/{id}/offline/jobs      — list offline jobs
GET  /projects/{id}/offline/jobs/{id} — get job status
GET  /offline/packages/inspect        — inspect manifest without importing
```

### Key Design Decisions

1. **No source video in package**: Only metadata, transcript, scenes, candidates. Frame images optional, capped at 50×1920px×2MB=100MB total.
2. **No credentials in result**: Provenance contains processing timestamp, model, app version — never API keys or tokens.
3. **Idempotent**: Export checks fingerprint; import checks status=`imported`.
4. **Transactional import**: Full validation before any state mutation.
5. **Standalone CLI**: `ssf-ai-worker` runs on Computer B without the main DB, using the same `LLMProvider` abstraction.
6. **Schema v8 additive**: `offline_job` table added, no migrations of existing data.

### Known Limitations

- Manual ZIP file transfer between computers
- Frame image cap of 100 MB total
- Prompt version must match between computers
- No network sync between computers

---

## Verification

- **Tests**: 705 passed, 2 skipped (schema v7→v8 test added)
- **Ruff**: clean
- **Mypy strict**: 102 files, no issues
- **TSC**: clean
- **Schema test**: `test_v7_to_v8_preserves_rows` proves additive migration

---

## Files Changed

**New:**
- `src/shorts_factory/offline/__init__.py`
- `src/shorts_factory/offline/package.py`
- `src/shorts_factory/offline/model.py`
- `src/shorts_factory/offline/service.py`
- `src/shorts_factory/offline/runner.py`
- `src/shorts_factory/offline/cli.py`
- `src/shorts_factory/api/offline_routes.py`
- `docs/adr/ADR-022-offline-ai-package-workflow.md`
- `PHASE_10_REPORT.md`

**Modified:**
- `src/shorts_factory/db/database.py` — migration v8
- `src/shorts_factory/api/schemas.py` — request/response schemas
- `src/shorts_factory/api/main.py` — lifespan init
- `src/shorts_factory/api/routes.py` — router inclusion
- `src/shorts_factory/worker/main.py` — OfflineRunner wiring
- `backend/pyproject.toml` — `ssf-ai-worker` console script
- `tests/test_phase5_db_v5.py` — LATEST_SCHEMA_VERSION 8
- `tests/test_phase9_db_v7.py` — LATEST_SCHEMA_VERSION 8, v7→v8 test
- `PROJECT_STATUS.md`, `CHANGELOG.md`, `DECISIONS.md`, `ARCHITECTURE.md`, `DEVELOPMENT_PLAN.md` — Phase 10 documentation
