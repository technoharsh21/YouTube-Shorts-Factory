# Product Completion Audit V2

**Date:** 2026-10-08
**Branch:** `main`
**Audit commit:** `3921b31` (Phase Core E2E)
**HEAD commit:** `5ad3d61` (+ CORS middleware, .gitignore fix — audited for completeness)

---

## 1. Executive Summary

**Verdict:** The Core Local Short Factory is genuinely complete and verified. The full local flow (import → analyze → candidates → real AI evaluation → original narration → Piper TTS → captions → thumbnail → 9:16 render → validation → review → approve → download MP4) produces a real, playable, validated 1080×1920 MP4 from a real long-form source. This is not aspirational — it was driven end-to-end in Phase Core and confirmed with a real Qwen AI gateway, real Whisper, real PySceneDetect, real Piper, and real FFmpeg.

**What is missing or broken for a complete product:**

Two genuine bugs, several untested code paths, one new mypy regression, one scoring weights gap, no AI metadata generation, no YouTube-real verification, no VLM wired into production, no project management (rename/delete/duplicate/search), no storage cleanup controls, and no offline workflow tests. None of these block the immediate use case of making one Short.

**Recommended next phase:** Stabilize and Harden — fix the two bugs, resolve mypy regression, add missing tests, wire scoring weights, expose requirements config in UI. This produces a reliable product without adding new features.

---

## 2. Current State

| Item | Detail |
|---|---|
| **Git commit** | `3921b31` (Phase Core) → `5ad3d61` (HEAD: CORS + .gitignore) |
| **Git status** | Clean (nothing to commit) |
| **Tests** | **888 passed, 5 skipped, 4 warnings** in ~69s |
| **Lint** | ruff: clean (all checks passed) |
| **Typecheck** | **2 mypy errors** in `media/transcribe.py` (regression: mypy 2.4.0 reclassified `import-not-found` → `import-untyped`; `# type: ignore[import-not-found]` no longer matches) |
| **Frontend build** | Clean (`pnpm build` + `tsc --noEmit` exit 0) |
| **Storage** | 193 MB in `storage/media/` across 3 projects (test artifacts) |
| **Runtime** | 61 MB (Piper voice model) |

---

## 3. Product Completion Verdict

### Core local Short Factory: ✅ COMPLETE (verified)

The end-to-end flow is verified at commit `3921b31` with a real 16-second, 1080×1920, h264/aac, 30fps MP4 produced from a real source video using real AI narration. No mocks in production.

### Batch: ✅ FIXED (was broken since Phase 11; fixed in Phase Core)

Phase Core fixed all five batch synchronization bugs:
- `_window_config(req)` now narrows windows to run requirements (was ignoring them, producing 60s windows regardless)
- Word budget check added to narration validation loop (was absent)
- Caption grouper now binary-searches for safe-width lines (was overflowing safe area)
- `_sync_batch_item()` wired in `ShortRunner.run()` finally hook (was never called)
- `_update_batch_status()` strict terminal-count check (was setting `partial` for fully-completed batches)

Phase 14 E2E proved batch creation → selection → 3 shorts → renders. Batch is now functional.

### Previous audit gaps: comparison

| Gap | Status | Evidence |
|---|---|---|
| Batch progress/cancel/retry tracking | **FIXED** | Phase Core: `_sync_batch_item()` wired, batch transitions table updated, `retry-failed` endpoint exists |
| Offline AI result import/reranking | IMPLEMENTED, NOT TESTED | `offline/` module tracked in git; 0 unit/integration tests; API routes exist; OfflineRunner registered |
| VLM production trigger | **NOT WIRED** | `vlm_routes.py` has 3 GET-only routes; no POST trigger; no UI action; `backend/src/shorts_factory/pipeline/` contains zero VLM references |
| AI metadata generation (title/description/tags) | **MISSING** | No code generates YouTube title/description/tags; upload uses AI hook as fallback; `prompts/metadata/` is empty |
| Project rename/delete/duplicate/search | **STILL BROKEN** | Only create/list/get on projects; no PATCH/DELETE; no rename UI; no search |
| Storage management | **STILL BROKEN** | No cleanup, no retention, no disk usage UI; 193 MB accumulates |
| Requirements UI | **STILL BROKEN** | Batch creation page accepts JSON blob only; project workspace sends `{count: 5}` only; no min/max/tone/topic/tone UI |
| Source preview | **NOT RELEVANT** | FFmpeg probe metadata shown; native `<video>` not needed for core flow |
| Source range change | **NOT IMPLEMENTED** | No UI to adjust candidate window timestamps; candidates table is read-only |
| Scoring weights ignored | **STILL BROKEN** | `_scoring_weights(s: Settings)` ignores its `s` argument entirely; returns hardcoded defaults; no UI to configure weights |
| Manual failed-job retry | PARTIALLY FIXED | `retry-failed` endpoint exists at `/batches/{id}/retry-failed`; no per-job retry; jobs page shows cancel only |
| Queue claim race | **STILL BROKEN** | `claim()` does SELECT then UPDATE with no `WHERE status IN ('PENDING','RETRYING')` in UPDATE; no rowcount check; two workers can claim same job |
| OpenShorts UI | NOT TESTED | API routes + Settings card exist; no dedicated OpenShorts job page; not exercised in tests |
| YouTube real-service verification | **NOT VERIFIED** | Only fake client tested; real OAuth flow never exercised with real credentials; no smoke test for real upload |
| NVENC hardware verification | **NOT VERIFIED** | No GPU on this host; NVENC policy exists but never produces real GPU output |
| Stale workflow TODOs | ✅ FIXED | Zero TODO/FIXME/aspirational markers in `backend/src/` or `apps/web/src/` |
| Preview usage | OK | `GET /shorts/{id}/preview` exists; used by short detail page; non-authoritative |
| Stale README | ✅ FIXED | README updated with Phase Core status, run commands, real-E2E section, limitations |
| Offline security issues | IMPLEMENTED (18 defenses) | 18 security defenses documented in Phase 10 report; ZIP validation, traversal rejection, symlink rejection, archive bomb detection, etc. |
| Production readiness | OK | 888 tests, CORS wired (5ad3d61), mypy regression (see below) |
| Resource management | OK | Stale job recovery at startup; job attempt history; cancel propagation |
| API/CLI/MCP completeness | CLI present, MCP missing | `ssf-api`, `ssf-worker`, `ssf-ai-worker` (CLI); no MCP server |

---

## 4. Bugs Found

### Bug 1 — Scoring weights always return defaults (REGRESSION)

**File:** `backend/src/shorts_factory/pipeline/candidates.py:232`

```python
def _scoring_weights(s: Settings) -> scoring.ScoringWeights:
    return scoring.ScoringWeights()  # s is IGNORED
```

`ShortRequirements` has no `scoring_weights` field. The `_scoring_weights()` function accepts a `Settings` argument but ignores it, returning hardcoded defaults. A user cannot configure scoring weights at all — not through the UI, not through the API. This predates Phase Core.

**Severity:** P1 (affects candidate ranking quality for all users)

**Fix path:** Add `ScoringWeights` field to `ShortRequirements`, wire through to `_scoring_weights(req.scoring_weights or ScoringWeights())`.

### Bug 2 — Queue claim race condition (PRE-EXISTING)

**File:** `backend/src/shorts_factory/jobs/queue.py:385–405`

```python
def claim(self, worker_id: str) -> Job | None:
    with self._db.connect() as conn:
        row = conn.execute(
            "SELECT * FROM jobs WHERE status IN ('PENDING','RETRYING')"
            " ORDER BY created_at ASC LIMIT 1"
        ).fetchone()   # ← another worker can UPDATE between here...
    job_id = row["id"]
    # ...
    with self._db.connect() as conn:
        conn.execute(
            "UPDATE jobs SET status='RUNNING', worker_id=?, attempt=?, ... WHERE id=?",
            (worker_id, new_attempt, now, now, job_id),  # ← ...and here (no WHERE status guard)
        )
```

No `WHERE status IN ('PENDING','RETRYING')` in the UPDATE. No rowcount check. Two workers can claim the same job on a slow transaction or concurrent poll.

**Severity:** P1 (multi-worker deployments lose jobs)

**Fix path:** Add status guard to UPDATE + rowcount assertion.

### Bug 3 — mypy regression (NEW)

**File:** `backend/src/shorts_factory/media/transcribe.py:104`

```python
from faster_whisper import WhisperModel  # type: ignore[import-not-found]
```

mypy 2.4.0 reclassified this from `import-not-found` to `import-untyped`. The `# type: ignore[...]` no longer matches. Result: **2 mypy errors** where Phase Core E2E report claimed clean.

**Severity:** P2 (mypy --strict should be clean)

### Bug 4 — Batch list page can send unbounded count

**File:** `apps/web/src/app/batches/page.tsx`

`min=1` on `<input type="number">`. A user can type any integer. Server validates `ge=1, le=50` but the UI gives no hint at the upper bound until the server rejects it.

**Severity:** P2 (cosmetic UX)

---

## 5. User Journey Audit

Step-by-step from "How do I make my first Short?":

| Step | Can user do this? | Evidence |
|---|---|---|
| 1. Create project | ✅ Yes | `POST /projects/` + Projects page |
| 2. Import video | ✅ Yes | Path input + Import button + SHA256 dedup |
| 3. Understand what is happening | ✅ Yes | Live polling, stage table with status/progress/errors |
| 4. Analyze | ✅ Yes | Real whisper + PySceneDetect |
| 5. Configure candidate requirements | ⚠️ Partial | Only `{count: 5}` from project workspace; JSON blob on batch page; no min/max/tone/topic UI |
| 6. Generate candidates | ✅ Yes | `POST /candidate-runs/` |
| 7. Understand candidate scores | ⚠️ Partial | Score shown (0.778 etc); breakdown table exists in candidates page; reasoning column |
| 8. Select a candidate | ✅ Yes | "Render short" per candidate, or batch |
| 9. Create a Short | ✅ Yes | Batch creation + progress bar |
| 10. Monitor progress | ✅ Yes | Per-batch progress bar with completed/failed counts |
| 11. Understand failures | ✅ Yes | Per-short error in batch detail; failed count highlighted red |
| 12. Review the Short | ✅ Yes | Review workspace with `<video>`, checklist, approve/reject |
| 13. Approve it | ✅ Yes | Server-enforced gate; 11-item checklist |
| 14. Preview it | ✅ Yes | `<video>` on short detail page |
| 15. Download the MP4 | ✅ Yes | "Download MP4" link with `Content-Disposition: attachment` |
| 16. Open the MP4 | ✅ Yes | "Open Video" link |

**Missing UX features:**
- Project rename/delete/duplicate (nonexistent)
- Source video preview (not needed for core flow)
- Candidate window timestamp editing (not needed for core flow)
- Scoring weights configuration (broken — defaults always used)
- AI metadata (title/description/tags) generation (nonexistent)
- Storage cleanup (nonexistent)

---

## 6. Pipeline Audit

| Stage | Status | Notes |
|---|---|---|
| Source import | ✅ VERIFIED | SHA256 dedup, path confinement, probe |
| Transcript | ✅ VERIFIED | Real faster-whisper |
| Scene detection | ✅ VERIFIED | Real PySceneDetect |
| Candidate generation | ✅ VERIFIED | Semantic windows, deduplication |
| Scoring | ⚠️ PARTIAL | Weights always defaults (Bug 1) |
| AI evaluation | ✅ VERIFIED | Real Qwen gateway, 2 candidates scored |
| Narration generation | ✅ VERIFIED | Real AI, original commentary, word budget enforced |
| TTS | ✅ VERIFIED | Real Piper |
| Captions | ✅ VERIFIED | ASS + SRT, binary-search wrap, safe-area clamping |
| Thumbnail | ✅ VERIFIED | JPEG extracted, validated SOI magic |
| Render 9:16 | ✅ VERIFIED | 1080×1920, h264/aac, 30fps |
| Validation | ✅ VERIFIED | ffprobe checks codec/dims/fps/duration |
| Review/approval | ✅ VERIFIED | Server-enforced state machine |
| MP4 download | ✅ VERIFIED | Content-Disposition attachment |
| VLM semantic understanding | ❌ NOT WIRED | Phase 12 module exists; no pipeline trigger; GET-only routes |
| AI metadata | ❌ MISSING | No title/description/hashtags generation |

---

## 7. Batch Audit

**Status: ✅ FIXED AND WORKING**

Phase Core fixed all 5 bugs. The Phase 14 E2E (`test_phase14_e2e.py`) proved batch creation → selection → 3 shorts → real FFmpeg renders. Phase Core E2E proved batch sync wired.

**Remaining gap:** `retry-failed` is exposed on batch detail page but no per-job retry exists. Jobs page only shows cancel. Users cannot retry an individual failed short without recreating the entire batch.

**Batch is usable** for the intended use case (generate N Shorts, inspect results, approve).

---

## 8. VLM Audit

**Status: ❌ NOT WIRED INTO PRODUCTION**

- Library code (`backend/src/shorts_factory/vlm/`) fully implemented
- 68 tests in `test_vlm.py` covering matching, prompts, semantic evidence
- API routes: 3 GET-only (`/vision/candidates/{id}`, `/vision/runs/{id}`, `/vision/status`)
- **No POST trigger** for VLM analysis in the production flow
- **No UI action** to request VLM analysis
- **No pipeline handler** in `backend/src/shorts_factory/pipeline/` referencing VLM
- VLM is not mentioned in `worker/main.py` or any pipeline runner

VLM semantic understanding exists as library code only. It does not affect candidate ranking in the default flow. `SSF_VLM_ENABLED` is checked in routes but never reached from the production pipeline.

**Verdict:** Deferred. Not needed for core local Short generation.

---

## 9. AI Metadata Audit

**Status: ❌ MISSING**

No code generates YouTube title, description, hashtags, or tags. The upload flow uses:
1. User-provided title (from `ytTitle` input field)
2. AI narration hook as fallback (`meta.get("script", {}).get("hook")`)
3. Static empty description

`prompts/metadata/` directory is empty (only `prompts/README.md` tracked in git). `PROMPT_REGISTRY.md` documents the `metadata/` family as "empty by design."

**Verdict:** Should come after Batch is stable. AI metadata requires a stable short output to generate titles from. Batch → AI Metadata is the natural dependency chain.

---

## 10. Offline AI Audit

**Status: ✅ IMPLEMENTED, ❌ NOT TESTED**

- Module tracked in git: 5 files (`cli.py`, `model.py`, `package.py`, `runner.py`, `service.py`)
- API routes tracked: `offline_routes.py`
- UI page tracked: `apps/web/src/app/offline/page.tsx` (663 lines)
- `ssf-ai-worker` CLI registered in `pyproject.toml`
- 18 security defenses documented in Phase 10 report
- **0 unit/integration tests** covering the offline module (`-k "offline or zip or package"` → no tests collected)
- `offline_service.py` has no test file

**Verdict:** Offline AI is implemented but untested. For the immediate product (local Short generation on one machine), this is not blocking. Deferred to after local Short factory is fully stable.

---

## 11. OpenShorts Audit

**Status: ✅ IMPLEMENTED, ⚠️ PARTIALLY TESTED**

- `external/` module: full HTTP client + fake + output validation
- API routes: health, test-connection, process, status, jobs
- Settings card in UI (Enabled / Base URL / Test Connection; API key never shown)
- Path-confined transport, SHA256 validation, magic-byte validation
- 9 E2E tests in `test_phase9_e2e.py` covering the flow

**Remaining gap:** No dedicated OpenShorts jobs page in the UI (API-driven only). Real service never exercised with real credentials.

**Verdict:** Optional per design. Not blocking for core local flow.

---

## 12. YouTube Audit

**Status: ⚠️ IMPLEMENTED, ❌ NOT VERIFIED AGAINST REAL YOUTUBE**

| Component | Status |
|---|---|
| OAuth flow | ✅ Code exists, Fernet token encryption |
| Resumable upload | ✅ Implemented with crash recovery |
| Idempotency | ✅ `idempotency_key=youtube:{short_id}:video` |
| Thumbnail upload | ✅ Implemented (phone-verified channels only) |
| Scheduling | ✅ `publishAt` + `private` + verification polling |
| Cancellation | ✅ Updates local state + YouTube |
| Token storage | ⚠️ Key file alongside DB (KNOWN_ISSUES documented) |
| Real-service smoke test | ❌ DISABLED (requires real credentials) |
| `SSF_YT_CLIENT=fake` | ✅ Fake exercises full upload state machine |

**Verdict:** Real YouTube upload is implemented but never verified end-to-end with real credentials. Fake mode exercises the full state machine. This is acceptable for Phase Core — real YouTube upload requires user OAuth which needs user involvement.

---

## 13. Project Management Audit

**Status: ❌ INCOMPLETE**

| Operation | API | UI | Status |
|---|---|---|---|
| Create project | ✅ `POST /projects/` | ✅ Projects page | OK |
| List projects | ✅ `GET /projects/` | ✅ Projects page | OK |
| Get project | ✅ `GET /projects/{id}` | ✅ Project detail | OK |
| Rename project | ❌ | ❌ | **BROKEN** |
| Delete project | ❌ | ❌ | **BROKEN** |
| Duplicate project | ❌ | ❌ | **BROKEN** |
| Search projects | ❌ | ❌ | **BROKEN** |

Users cannot clean up stale projects. This is a usability gap for users who generate many Shorts.

**Verdict:** P2. Blocking for heavy usage but not for first Short.

---

## 14. Storage Audit

**Status: ❌ NO MANAGEMENT CONTROLS**

| Aspect | Status |
|---|---|
| Storage location | `storage/media/` (193 MB across 3 projects) |
| Temp files | `runtime/` (61 MB — Piper voice model) |
| Cleanup on delete | ❌ No cascade delete; orphaned files remain |
| Retention policy | ❌ None |
| Disk usage UI | ❌ None |
| User-initiated cleanup | ❌ None |

**Verdict:** P2 for single-user local product. Not blocking for first Short. Would become P1 if users generate many Shorts over time.

---

## 15. Queue / Worker Audit

| Issue | Status | Severity |
|---|---|---|
| Queue claim race | **STILL BROKEN** (Bug 2) | P1 |
| Stale recovery at startup | ✅ Working | OK |
| Cancel propagation | ✅ Working | OK |
| Job attempt history | ✅ Working | OK |
| Long FFmpeg cancellation | ⚠️ FFmpeg SIGTERM only | P2 |
| Manual failed-job retry | ⚠️ Batch-level only | P2 |
| Multi-worker behavior | ❌ Untested (single worker assumed) | P1 |

---

## 16. GPU / Performance Audit

| Component | Current | Notes |
|---|---|---|
| Rendering | CPU x264 | ~73s total E2E (30s for short pipeline) |
| Whisper | CPU int8 | ~6s for 6s analysis |
| TTS (Piper) | CPU | ~seconds |
| NVENC | Not tested | No GPU on host; policy exists |
| Storage | 193 MB | Small, no concern |

**Dominant runtime:** AI candidate evaluation (36s for 2 windows with real Qwen gateway) — network latency, not local compute.

**Verdict:** Performance is acceptable. NVENC untested but falls back honestly. No optimization needed now.

---

## 17. Security Audit

| Area | Status | Notes |
|---|---|---|
| Secrets in code | ✅ None | All in `.env`, gitignored |
| Prompt injection | ✅ Bounded | Prompts are files, not user input interpolation |
| Path traversal | ✅ Prevented | `resolve()` checks, path confinement on all media endpoints |
| ZIP safety | ✅ 18 defenses | Phase 10 offline workflow |
| Token encryption | ✅ Fernet at rest | Known limitation: key file on same FS as DB |
| CORS | ✅ Fixed (5ad3d61) | `http://localhost:3000,http://127.0.0.1:3000` |
| Error sanitization | ✅ Working | Sanitized in jobs, routes |
| Arbitrary file access | ✅ Prevented | Path confinement on all file operations |

**One residual risk:** YouTube token encryption key file alongside DB (documented in KNOWN_ISSUES). Acceptable for local single-user product.

---

## 18. Documentation Audit

| Document | Status |
|---|---|
| README.md | ✅ Updated with Phase Core status |
| PROJECT_STATUS.md | ✅ Accurate |
| PHASE_CORE_LOCAL_E2E_REPORT.md | ✅ Accurate |
| CHANGELOG.md | ✅ Updated |
| KNOWN_ISSUES.md | ✅ Accurate, no silently deleted issues |
| AI_CONTEXT.md | ✅ Accurate |
| PROMPT_REGISTRY.md | ✅ Documents metadata family as empty |

**No stale TODO/FIXME/aspirational markers** in source code.

**One stale claim in README:** "VLM semantic understanding is implemented but not wired into the default flow" — still true.

---

## 19. Test Audit

| Suite | Count | Status |
|---|---|---|
| Backend total | 888 passed, 5 skipped | ✅ Verified |
| Phase Core E2E | 5 tests (3 gated real-AI) | ✅ |
| Failure modes | 9 tests | ✅ |
| Candidate window narrowing | 3 tests | ✅ |
| Word budget | 2 tests | ✅ |
| VLM | 68 tests | ✅ (library only — VLM not wired) |
| Phase 14 E2E | Real FFmpeg batch | ✅ |
| Phase 9 E2E | 9 tests | ✅ (OpenShorts + YouTube scheduling) |
| Offline | **0 tests** | ❌ MAJOR GAP |
| Batch per-job retry | **0 tests** | ❌ GAP |
| Multi-worker queue | **0 tests** | ❌ GAP |
| NVENC rendering | **0 tests** | ❌ GAP (hardware dependent) |

---

## 20. P0/P1/P2/P3/DEFER Matrix

### P0 — Blocks the product

| # | Issue | Fix complexity | File |
|---|---|---|---|
| P0-1 | Queue claim race (two workers can claim same job) | Low | `jobs/queue.py:385` |
| P0-2 | Scoring weights always defaults (no user control) | Medium | `pipeline/candidates.py:232` |
| P0-3 | mypy regression (2 errors) | Trivial | `media/transcribe.py:104` |

### P1 — Major user value

| # | Issue | Fix complexity | File |
|---|---|---|---|
| P1-1 | Requirements UI absent (only JSON blob) | Medium | `apps/web/src/app/batches/page.tsx` |
| P1-2 | Project rename/delete/duplicate absent | Medium | API routes + UI |
| P1-3 | No AI metadata generation (title/description/tags) | High | Entire feature missing |

### P2 — Important but can wait

| # | Issue | Notes |
|---|---|---|
| P2-1 | Offline AI module untested (0 tests) | Security-critical path |
| P2-2 | Per-job retry absent (batch-level only) | Jobs page cancel only |
| P2-3 | Storage management absent | Disk usage grows unbounded |
| P2-4 | YouTube real-service never verified | Fake client only |
| P2-5 | NVENC rendering untested | No GPU on host |
| P2-6 | Multi-worker queue untested | Single-worker only |

### P3 — Nice to have

| # | Issue |
|---|---|
| P3-1 | Batch list page shows no upper count bound until server rejects |
| P3-2 | Candidate timestamp editing |
| P3-3 | Source video preview |
| P3-4 | Project search |

### DEFER

| Feature | Reason |
|---|---|
| VLM wired into production | Not needed for core Short generation |
| Real YouTube OAuth verification | Requires user credentials |
| Analytics/optimization | Post-stabilization |

---

## 21. Recommended NEXT Phase: Stabilize & Harden

### Why "Stabilize & Harden" and not "Batch"?

Batch is already fixed and functional. The next work should stabilize what exists before adding new features. The bugs found (scoring weights, queue race, mypy) are regressions or pre-existing issues that degrade product quality in active use.

### What to fix in this phase

1. **Fix queue claim race** — atomic UPDATE with status guard + rowcount check
2. **Fix scoring weights** — add `ScoringWeights` to `ShortRequirements`, wire through pipeline, expose in API
3. **Fix mypy regression** — update `# type: ignore` comment to `import-untyped`
4. **Add requirements config UI** — replace JSON blob with proper form (min/max duration, count, topic, tone, content type)
5. **Add offline workflow tests** — cover the 18 security defenses with unit tests; cover API export/import with integration tests
6. **Add per-job retry UI** — allow individual failed short retry from batch detail page

### What NOT to implement in this phase

- VLM production trigger (library code only, not needed for core flow)
- AI metadata generation (requires stable batch output first)
- Real YouTube OAuth verification
- Analytics
- Storage cleanup (lower priority for single-user local product)
- Project rename/delete (usability gap, not a product blocker)

### Definition of Done for this phase

- [ ] Queue claim is atomic (verified with concurrent worker test)
- [ ] Scoring weights configurable via API and visible in UI
- [ ] mypy --strict passes on 130 source files
- [ ] Requirements form replaces JSON blob on batch creation page
- [ ] Offline workflow has ≥20 unit tests covering security defenses
- [ ] Per-job retry button exists on batch detail page
- [ ] All 888 tests still pass
- [ ] No new TODO/FIXME introduced

---

## 22. Summary

| Item | Status |
|---|---|
| **Product** | Core local Short Factory: VERIFIED COMPLETE |
| **Tests** | 888 passed, 5 skipped |
| **Typecheck** | 2 mypy errors (regression) |
| **Lint** | Clean |
| **Frontend build** | Clean |
| **P0 bugs** | 3 (queue race, scoring weights, mypy) |
| **P1 gaps** | 3 (requirements UI, project mgmt, AI metadata) |
| **P2 gaps** | 4+ (offline tests, per-job retry, storage, YouTube real) |
| **Recommended next phase** | Stabilize & Harden |

**Recommended next phase is NOT:**
- Batch (already fixed)
- VLM wiring (not needed for core flow)
- AI metadata (requires stable batch first)
- YouTube real verification (requires user credentials)
- Analytics (post-stabilization)

The immediate priority is to fix the three P0 bugs, add requirements UI, and add offline workflow tests. This produces a reliable, usable local Short factory product before any new features are added.
