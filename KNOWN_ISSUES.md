# Known Issues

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

For every discovered issue record:
- description
- impact
- workaround
- status
- discovered date

Do not silently delete unresolved issues.
