# Known Issues

## Hindi transcription and captions

- Hindi ASR accuracy and rendered glyph shaping have not been evaluated against
  a real Hindi speech sample in the 2026-11-03 review. Whisper model size,
  language detection, audio quality and installed Devanagari fonts affect results.
- Caption grouping splits overlong words by Unicode code point; unusually long
  Devanagari words may be broken inside a character cluster. This needs a
  grapheme-aware layout solution and real rendering verification.

## Generation audit follow-ups — corrected (2026-10-21)

The original audit findings are historical. Corrections and evidence are in
`docs/AUDIT_FIX_PROGRESS.md`: routing, strict/atomic pack creation, VLM persistence,
real template thumbnails, speed-aware captions and cache isolation, series context,
timeline exclusions, overlay deletion and optional paths. Current baseline:
**1345 passed, 5 skipped**; Ruff/mypy/web build/type checks pass. Existing renders
retain their old scripts/overlays until regenerated. Subjective voice evaluation
and broader per-format real-episode benchmarking remain separate quality work.

## FFmpeg 6.1.1 (this host): drawbox x/y expressions with `t` evaluate at init only

- description: `drawbox=x='100+200*t'` renders a STATIC box (expression
  evaluated once at init; verified — moving expression produced zero
  intended pixels, static x produced the full box).
- impact: synthetic test media (and any future feature) cannot animate a
  drawbox on this build; silently static output would masquerade as motion.
- workaround: use `overlay` of an animated source — its x/y expressions are
  evaluated per frame (verified); Phase 5 scenario media uses
  `testsrc2`-patch overlays with `eof_action=pass` (`repeat` + `-shortest`
  swallows concat segments).
- status: resolved-by-workaround (documented in `tests/phase5_scenarios.py`
  and `PHASE_5_REPORT.md`).
- discovered: 2026-10-06.

## PySceneDetect ContentDetector under-scores gray→black cuts

- description: gray(0x404040)→black cuts score ~5–12 at default threshold
  27 (undetected); gray→white scores well above. Low luma delta, not a bug —
  a detector property.
- impact: genuinely dark scene cuts can be missed at default
  `SSF_SCENE_THRESHOLD`; candidate boundaries may span them.
- workaround: none applied (threshold is user-configurable; lowering it
  over-segments bright content). Synthetic scene-cut test media uses a
  gray→white cut so the DEFAULT threshold path is exercised.
- status: open-by-design, documented 2026-10-06.

## candidate_runs CHECK constraint rejects `status="visualizing"` (Phase 5 latent)

- description: the `visualize` candidate handler calls
  `CandidateRunRepository.set_status(run_id, "visualizing")`, but the
  `candidate_runs` CHECK constraint (migration v4) lists only
  `('pending','running','completed','failed','cancelled')`. The write
  silently raises an IntegrityError which the handler swallows — the
  candidate run row stays at `running` for the duration of vision work.
- impact: no functional loss (the handler itself succeeds and chains the
  next stage correctly); the run-level status just doesn't reflect the
  intermediate `visualizing` phase. The phase-6 E2E script discovered this
  by hitting the same constraint when inserting a candidate row directly.
- workaround (Phase 6): none applied — deferred to the next migration window.
- **resolved (Phase 7, 2026-10-29): migration v5** rebuilds `candidate_runs`
  with the widened status CHECK (`visualizing` added between `evaluating` and
  `scoring`), so `CandidateRunRepository.set_status(run_id, "visualizing")` now
  persists. Fresh DBs land on v5; existing v4 DBs migrate with their
  `candidate_runs` rows and child `candidates` preserved (verified —
  `tests/test_phase5_db_v5.py`: fresh→v5 accepts `visualizing`, a bogus status
  still raises `IntegrityError`, v4→v5 preserves rows + indexes).
- discovered date: 2026-10-09 (Phase 6 E2E authoring).
- status: RESOLVED in schema v5 (Phase 7).

## E2E scenario harness: OFF/ON DB split means visual-peak requires a mirrored artifact

- description: `phase6_scenarios.py` runs OFF renders in `test_off.db` and
  ON renders in `test_on.db` (separate DBs for a clean SHA baseline). The
  vision analysis is recorded in `test_off.db` by `run_vision_analysis`;
  without an explicit `deps_on.artifacts.record(...)` mirror, the ON-side
  `_h_thumbnail` handler cannot see the analysis and always falls to
  `narration-hook`.
- impact: test harness only — the real pipeline uses a single DB, so the
  real handler always sees the analysis naturally. The E2E script explicitly
  mirrors the artifact into the ON-side DB (added Phase 6) so the
  visual-peak path is exercised.
- workaround: `deps_on.artifacts.record(kind="vision-analysis", ...)` in the
  scenario loop before calling `_h_thumbnail`.
- discovered date: 2026-10-09.
- status: documented, resolved in the E2E script.


## YouTube token storage: key file alongside DB
- description: Refresh tokens are Fernet-encrypted at rest. The encryption key
  lives in `<db_parent>/secrets/youtube.key` (mode 0600, gitignored) or the
  `SSF_YT_TOKEN_KEY` env var. The key file is on the same filesystem as the DB.
  An attacker with filesystem read access to both files can decrypt the tokens.
- impact: Protects against accidental DB-dump/backup reading (git commit, backup
  archive). Does NOT protect against filesystem compromise.
- workaround: Use filesystem permissions (mode 0600 on key file and DB directory,
  restrict to application user). Alternatively, mount key file from separate
  encrypted volume.
- status: documented limitation; no mitigation within Phase 8 scope.
- discovered: 2026-10-07.

## YouTube custom thumbnail: phone-verified channel required
- description: `thumbnails.set` requires phone-verified YouTube channel. Accounts
  without phone verification receive 403 Forbidden.
- impact: Thumbnail upload fails with `kind=thumbnail` error. Video upload succeeds.
  The failure is recorded and surfaced via `thumbnail_status` and API.
- workaround: Verify the channel via YouTube Studio → Settings. Retry thumbnail
  via `POST /youtube/uploads/{id}/retry-thumbnail`.
- status: documented; YouTube enforces this outside the application.
- discovered: 2026-10-07.

## YouTube scheduled publication is approximate (Phase 9)
- description: YouTube flips a private+`publishAt` video to public at the
  scheduled time, but processing latency means the actual flip can lag; there
  is no guaranteed exact second and no push notification from YouTube.
- impact: `published_at` is the time WE VERIFIED publication via
  `videos.list`, which can be later than the scheduled instant.
- workaround: The schedule poller starts the upload `SSF_YT_SCHEDULE_LEAD_S`
  (default 3600 s) before publish time; verification retries
  (`SSF_YT_SCHEDULE_VERIFY_MAX_ATTEMPTS` at `..._INTERVAL_S`) before marking
  `failed`. UI shows the verified time honestly.
- status: by design (verify-only model, ADR-021).
- discovered: 2026-10-07.

## OpenShorts result retention is short (Phase 9)
- description: Self-hosted OpenShorts deletes job results after its retention
  window (default 3600 s). A clip not downloaded in time returns 404.
- impact: An external job that completed long ago may fail import with a
  non-retryable provider rejection for missing files.
- workaround: The handler downloads promptly in the same job that observes
  `completed`; `external_job` bookkeeping keeps the failure honest and a
  re-request re-runs the provider job (new submit only after the old results
  are gone).
- status: documented; provider-side policy outside the application.
- discovered: 2026-10-07.

## OpenShorts `needs_confirmation` requires a human decision (Phase 9)
- description: The provider's quality gate can refuse processing and ask for
  confirmation. The application NEVER auto-forces the override.
- impact: Such sources stay `pending`/`failed` with a "confirmation" reason
  until a human re-submits deliberately.
- workaround: Surfaced in `failure_reason` and the API; re-submit is an
  explicit user action.
- status: by design (content-rights gate must stay human-gated).
- discovered: 2026-10-07.

## Batch feature was non-functional end-to-end until Phase 14 (RESOLVED)

- description: `batch.select` had never completed once since Phase 11 shipped.
  Three latent crashes: (1) `batch/pipeline.py` and `api/batch_routes.py`
  called `json.loads()` on `selection_config_json`/`provenance_json` that
  `BatchRepository._row_to_batch` already decoded to dicts → TypeError;
  (2) `BatchRepository.create_many` INSERT omitted `updated_at` →
  `IntegrityError: NOT NULL constraint failed: short_batch_item.updated_at`.
- impact: every batch request failed at runtime; unit tests never drove the
  handler + repository together, so CI stayed green.
- workaround: none existed.
- **resolved (Phase 14, 2026-10-07)**: consumers read the decoded dicts
  directly; INSERT includes `updated_at`. Proven by the first true batch E2E
  (`tests/test_phase14_e2e.py`): batch creation → selection → 3 shorts →
  renders on real FFmpeg media.
- discovered: 2026-10-07 (Phase 14 E2E authoring).
- status: RESOLVED (Phase 14).

## Render stage overwrote the caption stage's meta key (RESOLVED)

- description: the render handler merged `{"captions": "burned", ...}` FLAT
  into `shorts.meta_json`, destroying the caption stage's artifact dict under
  the same key. Consequences: a second render of a burned short crashed on
  `"burned".get("ass_path")`; `GET /shorts/{id}/captions` 500ed
  (`dict("burned")` → ValueError); `GET /shorts/{id}/preview` 500ed; the
  Shorts UI caption badge degraded to "0 caps".
- impact: any captions-enabled short became un-renderable and its captions
  endpoint broken after the first successful burn. Discovered by the Phase 14
  preview benchmark, not by tests — the flow never revisited these endpoints
  post-render before Phase 14.
- **resolved (Phase 14, 2026-10-07)**: burn marker moved to its own key
  (`captions_burned`); the three readers (re-render, captions endpoint,
  preview) guard legacy string values defensively (pre-existing rows keep
  working; nothing migrated). `test_phase6_pipeline.py` updated to assert the
  caption dict SURVIVES render.
- discovered: 2026-10-07 (Phase 14 performance bench).
- status: RESOLVED (Phase 14).

## Safe zones degenerate on small render canvases (RESOLVED)

- description: `safe_zones_for` compared 1080x1920-authored caption margins
  (top 144 / bottom 480) against the raw canvas height, so a small test
  canvas (270x480) demanded bottom=480 on a 480px frame → "safe zones leave
  no usable area".
- impact: only sub-reference canvases (tests, low-res experiments); the
  production 1080x1920 path was never affected.
- **resolved (Phase 14, 2026-10-07)**: margins scale proportionally
  (`* height // 1920`); 1080x1920 results byte-identical.
- discovered: 2026-10-07.
- status: RESOLVED (Phase 14).

## NVENC encoder path untested on this host (Phase 14)

- description: policy resolution (`cpu`/`nvenc`/`auto`, fallback notes) is
  covered with a fake ffmpeg-probe unit test, but this machine has no NVENC
  hardware/capable build — real GPU-encoded OUTPUT has never been produced.
- impact: first NVENC render on real hardware is unproven territory; encoder
  parity (quality/bitstream) between cpu and nvenc is assumed, not measured.
- workaround: keep `render_encoder=cpu` default; `auto`/`nvenc` operators
  accept first-contact risk; the actual encoder is always recorded in provenance.
- status: open, documented 2026-10-07.

## /dashboard latency measured in-process only (Phase 14)

- description: measured latency (median ~7 ms seeded) comes from TestClient
  in-process; network + browser rendering overhead not measured.
- impact: real-world dashboard responsiveness should be similar on loopback
  but is not externally verified.
- status: open, documented 2026-10-07.

## Offline import does not verify manifest SHA-256 entries against computed hashes (defense-10 gap)

- description: `import_offline_result` calls `verify_zip_contents(zip_path,
  file_entries)` where `file_entries` come from `validate_zip_safety` — i.e.
  derived from the ZIP's own infolist, not from `manifest.json`'s `files[]`
  SHA-256 list. The computed hashes are therefore never compared against the
  manifest-declared ones. A tampered ZIP (content modified AND manifest
  rewritten) would pass the checksum layer of the import.
- impact: defense-in-depth only. Today's flow produces ZIPs with the local
  `create_ai_result_package` helper (which fills SHA-256 correctly), and the
  import still validates package type, job binding, source fingerprint,
  required files, schema, candidate membership, prompt version and
  capabilities — a tampered file fails those. No exploitable path in the
  current A→B→A workflow.
- workaround: none applied. A naive manifest-vs-computed comparison hits the
  `manifest.json` self-reference bootstrap problem: the stored SHA-256 of
  `manifest.json` in `files[]` is written before the manifest's final bytes
  exist (`create_ai_result_package` rewrites it), so it can never match the
  on-disk entry. Correct fix requires bootstrapping (exclude `manifest.json`
  from the self-check, or hash the final manifest and expose it out-of-band).
- status: open, documented (Stabilize & Harden phase, deliberately not fixed
  — out of the six-item scope).
- discovered: 2026-10-08 (offline test authoring, `tests/test_offline_workflow.py`).

## `batch.list_for_batch()` has no ORDER BY — item order is arbitrary

- description: `BatchItemRepository.list_for_batch` selects items without
  `ORDER BY`, so SQLite returns them in arbitrary (rowid/plan-dependent)
  order. Any consumer assuming positional order gets flaky behavior; tests
  hit this first (assumed `items[0]` had the bound short).
- impact: tests only so far — UI/API consumers key by item id, not position.
  Future positional consumers would be flaky.
- workaround: tests select items by role (`next(it for it in items if
  it["short_id"] is not None)`) instead of index.
- status: open, documented (Stabilize & Harden phase). Candidate for a
  one-line `ORDER BY created_at, id` in a future phase.
- discovered: 2026-10-08 (retry test flakiness investigation).
For every discovered issue record:
- description
- impact
- workaround
- status
- discovered date

Do not silently delete unresolved issues.
