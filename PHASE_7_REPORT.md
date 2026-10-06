# Phase 7 Report — Review, Approval & Short Editing Workflow

**Date:** 2026-10-29
**Branch:** main
**Commit:** `Phase 7: review approval and versioning`

## What was built

### Domain model (`backend/src/shorts_factory/review/`)

`model.py` — frozen, `extra="forbid"` pydantic models:
- `ReviewStatus` = `ready_for_review | reviewing | needs_changes | approved | rejected`
- `ShortReview`: full record (status, reviewer, timestamps, reason, requested_changes,
  notes, checklist, approved_at, rating)
- `ReviewChecklist`: 11 boolean fields (8 critical → gate approval)
- `ReviewNote`: typed category + required text
- `REVIEW_TRANSITIONS` explicit table; `apply_transition()` raises `ReviewError` on
  illegal moves (same discipline as `SHORT_TRANSITIONS`)
- `is_terminal` property

`service.py` — stateless functions using injected `MetaWriter`:
- `start_review`, `approve` (all critical checks required), `reject` (reason
  required), `request_changes` (requested_changes required), `update_notes`
- `is_publishable(short, all_candidate_shorts)` — single authoritative gate:
  completed + newest version + approved + MP4 exists = True

### Schema v5 (`db/database.py`)

Widens `candidate_runs.status` CHECK (adds `visualizing` between `evaluating` and
`scoring`) via table rebuild + INSERT … SELECT + rename. Fresh DBs land on v5;
existing v4 DBs migrate with `candidate_runs` rows and child `candidates` preserved.
Indexes recreated. `LATEST_SCHEMA_VERSION = 5`.

### Pipeline wiring (`pipeline/shorts.py`)

- `_h_validate` stamps `initial_review()` when reaching `completed` — only when no
  review record exists (retry-safe)
- `enqueue_short_from(queue, short, stage)` — start at a specific stage
- `regenerate_short(queue, shorts, short, requested_changes)` — new version,
  feedback into `requirements.custom_instruction`, narrate from scratch
- `build_edited_script(short, texts)` + `edit_script(...)` — pre-seed narration,
  start at `time` (narrate skipped), beats/roles preserved, word counts recomputed

### Repository (`db/repos.py`)

- `list_for_candidate(candidate_id)` — all rows for a candidate, oldest→newest
- `create_version(parent, *, requirements=None, narration=None,
  narration_fingerprint=None)` — sibling row with `meta.version = {version_number,
  parent_short_id, lineage: parent.lineage + [parent.id]}`

### API (`api/routes.py`, `api/schemas.py`)

Typed request/response models (no `Any` in public signatures):
- `GET /shorts/{id}/review` → 200 / 404
- `POST /shorts/{id}/review/start|approve|reject|request-changes|notes`
  → 200 / 409 (illegal state / not completed) / 422 (missing required field)
- `GET /shorts/{id}/versions` → `[ShortResponse]`
- `POST /shorts/{id}/regenerate` → 202
- `POST /shorts/{id}/edit-script` → 202
- `GET /shorts/{id}/publishable` → `{publishable, reasons}`
- `GET /shorts/{id}/media/video|thumbnail` → FileResponse (root-confined)
- `POST /shorts/{id}/thumbnail` → 202 (sidecar re-trigger)
- `ShortResponse` extended with `review` + `version` sub-objects

### Review UI (`apps/web/src/app/shorts/[id]/`)

- 46-line server component + 935-line client component
- `<video controls>` preview at `/media/video`
- APPROVED / READY FOR PUBLISH / NOT APPROVED badge from `/publishable`
- Source moment, script (editable), captions, thumbnail, provenance
- 11-item checklist (8 gate approval), structured notes, optional rating
- Actions: Start Review, Approve, Reject, Request Changes, Save Notes,
  Edit Script, Regenerate, Re-render, Regenerate Captions, Regenerate Thumbnail
- Version history with lineage + per-version publishability
- Shorts list gains Review + Version columns
- All action results refresh the short, versions list, and publishability gate

### Tests

| File | Tests | Result |
|------|-------|--------|
| `test_phase5_db_v5.py` | 5 | ✓ |
| `test_phase7_review_units.py` | 66 | ✓ |
| `test_phase7_api.py` | 33 | ✓ |
| `test_phase7_pipeline.py` | 11 | ✓ |
| `phase7_scenarios.py` | 34 steps | ✓ REAL |

115 new tests; full suite **517 passed, 1 skipped** (baseline before Phase 7:
402 passed, 1 skipped — no skip regressions, no failures).

### E2E scenarios

Three scenarios, each on isolated fresh SQLite DB:
- `approve_flow` — 18/18 steps, 653 ms wall
- `reject_flow` — 7/7 steps
- `edit_script_flow` — 9/9 steps, 1620 ms wall (real FFmpeg renders)

All REAL (real FFmpeg + real SQLite, MOCK AI/TTS honestly labelled).
Artifacts on disk: 7 real MP4s (3 ingested synthetic source clips + 4 rendered Shorts) and 8 real WAVs (4 TTS + 4 mixed narration).

### Quality checks

- ruff: clean (src + tests)
- mypy --strict: clean (77 files)
- tsc --noEmit: clean (`apps/web`)
- No MP4/WAV/SRT/ASS/JPEG/DB/`.venv`/`node_modules`/secrets staged

### Documentation

- ADR-019 created (`docs/adr/`)
- DECISIONS.md updated (ADR-019 entry)
- CHANGELOG.md updated
- KNOWN_ISSUES.md: visualizing issue marked RESOLVED (schema v5)
- AI_CONTEXT.md: Phase 7 implementation paragraph + schema-v5/test counts
- PROJECT_STATUS.md: Phase 7 summary, status, completed-phase entry, next phase
- ARCHITECTURE.md: `review/` module, Phase 7 pipeline wiring, UI/API inventory,
  schema v5, "Not yet built (Phase 8+)"
- PROVENANCE.md: review-decision + version lineage chain, honesty notes
- QUALITY_MODEL.md: "Review quality gate" (human authoritative, checklist
  gates, computed publishability)
- DEVELOPMENT_PLAN.md: executed-vs-plan phase mapping, plan Phases 4–11 marked
  with what actually shipped, Phase 14 approval gate noted as already built
- PHASE_7_REPORT.md: this file

## Key design decisions (see ADR-019)

1. **Review lives in `meta_json.review`** — not a new `ShortStatus`. `completed`
   stays terminal; the Phase 6 thumbnail sidecar and reuse guards depend on it.
2. **`ready_for_publish` is never stored** — one `is_publishable()` function,
   computed, is the only answer.
3. **Versioning = one new `shorts` row per version** — `meta.version` carries
   lineage. The queue's idempotency key is `short:{id}:{stage}`; for a
   `completed` short those keys are already COMPLETED, so a new row is the only
   clean way to re-run.
4. **Regenerate reuses the existing AI path** — feedback goes into
   `requirements.custom_instruction`; no new provider, prompt, or pipeline stage.
5. **Edit script skips narrate** — pre-seeded narration starts at `time`,
   downstream-only recompute.
6. **Approval is server-authoritative** — the API persists the review record;
   the client only provides structured checklist + notes.

## Deferred

Phases 8–14 (per DEVELOPMENT_PLAN.md):
8. YouTube OAuth + upload
9. OpenShorts integration
10. Offline AI computer
11. Batch optimization
12. VLM semantics
13. New AI models
14. Renderer redesign
