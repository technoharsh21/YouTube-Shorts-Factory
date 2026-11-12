# AI Context

## Motion-aware transitions - 2026-10-26

`transitions/planner.py` treats VLM action intensity as untrusted numeric
evidence and deterministically maps it, local motion, shot purpose and source
gap to an allowlisted FFmpeg transition. Balanced mode caps effects at half of
boundaries and prevents adjacent transitions. Global creator-supplied alpha
WEBM/MOV assets may overlay matching action/soft/neutral boundaries after strict
upload validation. No model-provided filter string reaches FFmpeg. The feature
must never be used or described as Content ID/copyright-matching avoidance.

## Current generation editorial update — 2026-10-23

For the wizard's three styles, the active candidate evaluator and recap,
viral-hook/highlight and episodic-series narration prompts are v2. Old v1
files remain for provenance. Highlights favor opening dialogue and complete
reactions; recap focuses on one causal story at 175–205 WPM budget; each series
part gets context and a payoff without forced suspense. The series wizard's
discovery instruction is updated for both original dialogue and narration.
Both direct and routed recap generation plus the timing stage use the shared
175–205 WPM default; recap Piper length scale is now 0.95 (sentence pause 0.12s).
Do not infer actual viewer retention from prompt changes; compare published
results in YouTube Studio and review real renders for voice naturalness.
Verified 1047 backend tests (4 skipped), Ruff, strict mypy and frontend
typecheck/build; services restarted after confirming an idle queue.

## Current style choices — 2026-10-23

Only recap, highlights and series are offered by the project wizard. The old
production-pack endpoint/module/tests and four retired style cards are removed.
Shared batch processing and legacy preset support remain for existing workflows.

## Current preview follow-up — 2026-10-23

Step 2 has one shared cut editor and full-width video preview for every style.
Non-browser-compatible source files are converted on demand into a cached
480p H.264/AAC MP4; the player displays a preparation state while this runs.
All checks passed (1054 backend tests, 4 skipped, Ruff/mypy/web build).

## Current UX phase — 2026-10-23

Project creation now navigates to `/projects/{id}/create` (actual wizard,
resumable on refresh). Wizard stage navigator and context copy, upload error
visibility, accessible style cards, and advanced-settings disclosure
were improved without changing backend generation. Keep manual publishing
copy consistent with Autopilot. See PROJECT_STATUS.md / IMPLEMENTATION_NOTES.md.

## Current handoff — 2026-10-23

Manual publishing supersedes older automatic scheduling instructions below:
Autopilot review → approve/reject → download MP4 → publish outside app → mark
Published (optional YouTube URL). No YouTube OAuth, upload API, schedule poller,
or separate Offline AI computer/package workflow runs. Do not re-enable old
routers or workers. Historical DB tables are retained, not dropped. Baseline:
1053 passed, 4 skipped, Ruff/mypy/web build passed. API, worker and web were
restarted with the new code and are healthy.

## Current handoff — sequential audit fixes complete (2026-10-21)

Read `docs/AUDIT_FIX_PROGRESS.md` for the latest state; the earlier audit is
historical. All corrected quality gates pass: 1345 tests, 5 skips, Ruff clean,
strict mypy clean (156 source files), web build/type-check clean. Services have
been restarted. Creator chose scene-matched narration and authorized existing
project `1` / Rick and Morty S02E02 for review; its three historical renders were
inspected. Series context, atomic packs/shortages, speed-aware fingerprinted
captions, cut-safe recap shots, complete explicit overlays and empty-path handling
are now implemented. No new real-provider episode batch or publication was run.

## Latest handoff — 2026-10-21 generation audit

Creator wants English-dubbed cartoon/anime sources and all existing short types.
Main target 30–60s, default recap 50s; shorter teasers permitted. Keep current
Gemini. Hindi pack variants are optional. See
`docs/SHORTS_GENERATION_AUDIT_2026-10-21.md` before further improvements. Automated
suite: 1326 passed/5 skipped; web build/type-check passed, Ruff/mypy still fail.
Services were not restarted; existing transcripts need reanalysis for word timing.

## Product

YouTube Shorts Factory converts legally usable long-form videos into original commentary-driven Shorts.

## Pipeline

Long Video
→ Media Intelligence
→ Candidates
→ AI Selection
→ Narration
→ Piper
→ Renderer
→ Review
→ YouTube

## Modes

1. Full Local
2. OpenShorts-assisted

OpenShorts is optional.

## Offline AI

GPU computer keeps original video and performs video processing.

AI computer receives compact job packages containing requirements, transcript, scenes, candidates and representative frames.

AI computer returns selected moments/scripts/timing/metadata.

Transfer is via USB/HDD/SSD.

## Key stack

- Next.js (UI shell only — ADR-010)
- React
- TypeScript
- Python 3.12 (FastAPI API + worker; NestJS rejected in ADR-010)
- FFmpeg
- faster-whisper (Phase 2)
- PySceneDetect (Phase 2)
- Piper (Phase 4, `piper-tts` pip package, CPU)
- OpenCV headless (Phase 5, `opencv-python-headless`, CPU, lazy import,
  bundled Haar cascades — nothing downloaded)
- Qwen/Gemini/Ollama
- SQLite now (ADR-011), PostgreSQL later if multi-user/cloud

## Current implementation (Phase 9, 2026-10-07)

Phase 9 (see `PHASE_9_REPORT.md`, ADR-021) adds two independent capabilities.
**OpenShorts integration** (`external/` module): optional external/self-hosted
clip processing behind the `OpenShortsClient` Protocol (`HttpOpenShortsClient`
stdlib-urllib + `FakeOpenShortsClient`); contracts inspected from
`references/openshorts-main/app.py` (`/health`, `/api/process` with the
`acknowledged` content-rights gate, `/api/status/{job_id}`, `/videos/*` clip
downloads). Path-confined transport (only `/api/*` + provider-returned
`/videos/*`; absolute/traversal/percent-decoded-traversal/NUL rejected),
self-generated local filenames, output VALIDATED before import (MP4 `ftyp`
magic, codec allow-list, dims, duration, SHA-256) then registered via
`SourceIngestor` (content dedupe). Watermarks/attribution preserved
byte-identical; `needs_confirmation` never auto-forced; API key `SecretStr`,
never logged/returned. `external_job` table (fingerprint UNIQUE) + the ONE
durable queue (`external.process` job type, poll-in-handler, bounded retries)
— no second queue; duplicates reuse the row + provider job id.
**YouTube scheduling** (`youtube_schedule` table): publication state machine
(`scheduled → processing → awaiting_publish → published`; `retry_wait`,
`cancelled`, `failed`) separate from the upload lifecycle; upload `private` +
`status.publishAt`, YouTube flips public, we VERIFY via `videos.list`
(verify-only; `not_due_yet` does not burn attempts). Version pinning: UNIQUE
fingerprint (short_id, version_number, checksum, metadata, UTC time, privacy) +
partial unique index (one active schedule per exact version); execution
re-checks completed+approved+version+checksum server-side. Cancel updates local
+ YouTube (privacy→private, publishAt omitted), never deletes. Worker polling
only (no external cron). Client sends wall-clock parts + IANA zone; the server
alone computes UTC. UI: review-page publication status (Not uploaded/Uploaded/
Scheduled/Published/Failed) + state-gated actions + scheduling dialog
(local + UTC + browser-local preview, server authoritative); Settings OpenShorts
card (Enabled/Base URL/Test Connection; key never exposed). Schema **v7**
(additive). 78 new tests → **704 passed, 2 skipped**; ruff + mypy strict
(95 files) + tsc clean. One production fix: fast provider (completed before
`processing` observed) no longer causes an illegal `submitted → importing`
transition.

## Previous implementation (Phase 8, 2026-10-07)

Monorepo: `apps/web` (Projects UI wired to API incl. candidate table +
shorts rendering trigger/detail; Shorts page shows Captions and Thumbnail
columns; other routes placeholder) + `backend` (Python). Entry points:
`ssf-api` (FastAPI :8750), `ssf-worker` (CompositeRunner: test handlers +
five analysis stages + five candidate stages + six short stages + two
Phase 6 sidecar jobs).
State: SQLite (WAL, schema v6: `shorts` table ADR-016 + `candidate_runs`
status CHECK widened in v5) with migrations; persistent job queue with 6-state
machine, retries, cancellation, idempotency, stale-recovery (ADR-012). No
Phase 6 migration required; Phase 7's only schema change was v5 (the Phase 5
`visualizing` CHECK fix) — review + versioning live in `shorts.meta_json`.
Phase 8 adds v6: the additive `youtube_connection`, `youtube_oauth_state`,
`youtube_upload` tables (ADR-020).
Media intelligence (Phase 2, see `PHASE_2_REPORT.md`): SHA-256 source ingest
with content dedupe → FFmpeg/ffprobe service (argument arrays only) →
16 kHz mono WAV extraction → faster-whisper CPU int8 transcription →
PySceneDetect scenes. Five chained jobs keyed
`pipeline:{source_id}:{stage}`; artifacts reused via checksum + config
fingerprint (ADR-013). CPU-only stack, `av>=12,<15` pinned (ADR-014).
Candidate engine (Phase 3, see `PHASE_3_REPORT.md`, ADR-015): deterministic
semantic windows from transcript segments (+ scene snapping), chunked AI
context, temporal-IoU dedup, renormalizing weighted scoring, honest ranking
— five chained jobs keyed `candidate:{run_id}:{stage}`. AI is evaluator-only:
judges candidate IDs, never supplies timestamps; `visual_interest` recorded
null (no visual AI yet). Providers: none/mock/ollama/openai-compatible
(Qwen/Webelight)/gemini, keys SecretStr never logged; versioned markdown
prompts packaged under `ai/prompts/` (deviation: not a top-level `prompts/`
dir).
Shorts pipeline (Phase 4, see `PHASE_4_REPORT.md`, ADR-016): selected
candidate → six chained jobs keyed `short:{short_id}:{stage}`
(`narrate → time → tts → compose → render → validate`). Original narration
via `moment-narration/generate` v1 prompt (word budget from candidate
duration, output pydantic-validated as untrusted text, honest
`origin="disabled"` when `narration_preference=original_audio`);
deterministic word-count timing (configurable WPM, AI never picks
timestamps); TTS via piper CLI (argv arrays only) or mock/none; FFmpeg mix
of narration + low source bed; 9:16 render (blurred-enlarged bg + sharp
centered fg, reference 1080x1920@30 CRF18 slow, AAC, +faststart);
ffprobe post-render validation gates `completed`. Fingerprints
(`stable_fingerprint` over exact stage inputs) key artifact reuse —
idempotent stages, crash resume, cross-short TTS WAV sharing.
Config: `SSF_`-prefixed env vars (incl. `SSF_WHISPER_*`, ffmpeg paths,
scene threshold, `SSF_AI_*`, candidate duration/IoU, `SSF_NARRATION_*`,
`SSF_TTS_*`/`SSF_PIPER_*`, `SSF_SOURCE_AUDIO_VOLUME`/
`SSF_NARRATION_AUDIO_VOLUME`, `SSF_RENDER_*`, `SSF_VISION_*`,
`SSF_REFRAMING_*`, `SSF_RENDER_FRAMING`, `SSF_CAPTIONS_*`,
`SSF_THUMBNAILS_*`), `.env.example` documents all.
Tests: 517 pytest (1 skipped: SSF_E2E-gated real run), ruff + mypy strict
(77 files) + tsc clean. Phase 3 real e2e: 32 s clip, all 10 stages COMPLETED, crash
kill recovered. Phase 4 real e2e (2026-10-07): REAL piper
(en_US-lessac-medium) + MOCK AI provider, 6 s clip through all six short
stages in 7.36 s wall (tts 1.67 s, render 5.43 s), output ffprobe-verified
1080x1920 h264 + aac, CRF18/slow, faststart; cross-process crash recovery
(worker killed mid-compose, recovered + resumed without re-synthesizing)
and zero-new-file artifact reuse verified with real media. Phase 4A
(see `PHASE_4A_REAL_LLM_REPORT.md`): REAL LLM narrator (openai-compatible
gateway via `SSF_AI_*` env; provider now streams SSE with delta
aggregation + explicit User-Agent — the gateway's non-stream path 500s and
its CDN blocks the default urllib UA) produced attempt-1 narration on a real
candidate (5 segments/109 words, tone/instruction/exclusions honored, claims
evidence-grounded); full chain ffprobe-validated; invalid model → bounded 3
attempts + sanitized failure, no artifacts; re-request all `reused: true`.
Suite 260 (6 streaming-provider tests). Vision + smart reframing (Phase 5,
see `PHASE_5_REPORT.md`, ADR-017): optional `vision/` module — OFF by default
(`SSF_VISION_ENABLED=false`, `SSF_VISION_DETECTOR=none`,
`SSF_RENDER_FRAMING=centered` → pipeline bit-identical to Phase 4, sha-proven).
Detectors CPU-only, download-free: `basic` = deterministic frame-differencing
motion; `haar` = OpenCV bundled cascades, face/person PRESENCE only — no
recognition, no embeddings, no biometric data. Scene-aware IoU tracking
(reset at cuts — post-cut first sample honestly zero-motion).
`visual_interest` computed from evidence or null (weight renormalises;
Phase 3 semantics intact). `ReframingPlan` is typed geometry only (normalized
centers, integer pixel crop coords, scene ids, fingerprint) — the renderer
re-validates it and builds crop x/y expressions with its own piecewise-linear
builder inside its own argv array (never commands/paths from AI, no
`shell=True`); invalid/missing plan → exact centered fallback. Fingerprint-
keyed `vision-analysis`/`reframing-plan` artifacts; optional
evaluate→visualize→score candidate stage. Synthetic 6-scenario REAL e2e:
5/6 plans, 5/6 smart≠centered (sha), no-subject byte-identical fallback,
reuse zero-new-files. Suite 321 (1 skipped), mypy strict 62 files.
Subtitles + thumbnails (Phase 6, see `PHASE_6_REPORT.md`, ADR-018): two
sidecar job types (`caption`, `thumbnail`) — no new `ShortStatus`, no DB
migration. `caption` runs between `time` and `tts` (never regenerates TTS);
`thumbnail` runs after `validate` (never regenerates video). A thumbnail
failure fails the job, never the short. Caption sources: `narration` (Phase 4
deterministic WPM word timings), `source` (word-level `words[]` preferred;
proportional segment fallback), `none` — never LLM-invented timestamps.
`CaptionDocument`/`CaptionStyle` are frozen pydantic models; ASS/SRT are
written from those models only — callers never pass raw format text.
`validate_caption_document` is defense-in-depth (sorted, no overlap, bounds,
word timings inside window, safe-area). `SSF_CAPTIONS_ENABLED=false`
(default): caption job skips+chains, render graph is exact Phase 5, render
fingerprint excludes caption config → byte-identical (proven by
`TestCaptionsOffPhase5Compat`). Thumbnails use evidence-ranked selection
visual-peak (Phase 5 tracked-subject area) → narration-hook → midpoint. The
default `designed` style locally composes that hero frame plus two nearby
render frames and bounded copy from explicit editorial hook fields or the
validated narration hook. Pillow renders Unicode text and separate color emoji
with configurable fontconfig families; `frame`
retains the original single-frame JPEG. No generative image model invents
pixels or title copy. API: `GET/POST /shorts/{id}/captions`,
`GET /shorts/{id}/thumbnail`; `/shorts/{id}/media/thumbnail?download=1`
returns a path-confined JPEG attachment. Shorts page shows Captions + Thumbnail columns.
Real 10-scenario synthetic E2E (real vision+plan+ffmpeg): 9/10 visual-peak,
1/10 narration-hook (no-subject); SHA differs for all 10; avg caption render
overhead ~40 ms. Suite 402 (1 skipped), mypy strict 74 files.
Review + approval + versioning (Phase 7, see `PHASE_7_REPORT.md`, ADR-019):
new `review/` module — frozen `ShortReview`/`ReviewChecklist`/`ReviewNote`
models, explicit `REVIEW_TRANSITIONS` table (`ready_for_review → reviewing →
approved | rejected | needs_changes`; `approved`/`rejected` terminal per
version; `ReviewError` on illegal moves), server-side gates (approve needs all
8 critical checks, reject needs a reason, request-changes needs the requested
edits). Review lives in `shorts.meta_json.review` — NO new `ShortStatus`,
`completed` stays terminal; `_h_validate` stamps `ready_for_review` only when no
record exists yet (retry-safe). `ready_for_publish` is never stored:
`review.service.is_publishable(short, versions)` (completed AND newest version
for the `candidate_id` AND approved AND MP4 exists) is the single authoritative
gate that the API, the UI badge and future YouTube code all read. Versioning =
one new `shorts` row per version (`ShortRepository.create_version`,
`meta.version` = version_number/parent_short_id/lineage;
`list_for_candidate` = history) — history is never mutated, and a new row is
the only way to re-run because the queue key `short:{id}:{stage}` is already
completed for a finished short. `regenerate_short` folds reviewer feedback into
`requirements.custom_instruction` (existing AI path — no new provider/prompt);
`build_edited_script` + `edit_script` pre-seed the edited narration and enqueue
at `time`, so narrate is skipped and invalidation is downstream-only
(`enqueue_short_from`). API: review GET/start/approve/reject/request-changes/
notes, versions, regenerate, edit-script, publishable, media video+thumbnail
(root-confined, 404 on traversal), thumbnail re-trigger; `ShortResponse` carries
typed `review` + `version`. UI `/shorts/[id]`: native `<video>` preview,
APPROVED / READY FOR PUBLISH / NOT APPROVED badge, checklist + notes + rating,
Approve/Reject/Request Changes/Edit Script/Regenerate/Re-render/Regenerate
Captions/Regenerate Thumbnail, version history. Schema v5 widens the
`candidate_runs` status CHECK (Phase 5 `visualizing` bug → RESOLVED). Suite 517
(1 skipped), mypy strict 77 files; real E2E `tests/phase7_scenarios.py` (REAL
ffmpeg + real migrations, MOCK AI/TTS): approve 18/18, reject 7/7, edit-script
9/9 steps.
Test/provider labels always honest (REAL/MOCK/SKIPPED).

## Critical architecture

- persistent job queue
- schema-validated AI responses
- prompt registry/versioning
- complete provenance
- quality model
- explicit publishing approval
- resumable/idempotent processing


YouTube OAuth + upload (Phase 8, ADR-020):
- Backend-driven auth-code flow; sha256-hashed single-use OAuth state (10-min TTL).
- Fernet-encrypted refresh tokens at rest (honest limitation documented).
- `is_publishable()` gate in `handle_upload()` — backend never trusts frontend approval.
- Google resumable upload protocol; URI + byte offset persisted; worker crash → resume.
- Upload fingerprint = sha256(short_id, version, checksum, title, desc, tags, privacy).
- Duplicate request → return existing `youtube_video_id`; exactly one per short version.
- Thumbnail (`thumbnails.set`) independent: video stays `uploaded` if thumbnail fails.
- `SSF_YT_CLIENT=fake` (default) for all tests; real client opt-in via env var.
## Before every coding session

Read:
1. AI_CONTEXT.md
2. PROJECT_STATUS.md
3. ARCHITECTURE.md
4. DECISIONS.md
5. DEVELOPMENT_PLAN.md
6. relevant source files

## After every meaningful session

Update persistent documentation.

If context may be compressed, save state before continuing.

Never rely only on conversation history.

Full product UI + renderer architecture (Phase 14, ADR-023):
- `render/profile.py`: frozen `RenderProfile` + versioned presets
  (`default_shorts`/`captioned_shorts`/`clean_shorts`), `RENDER_PROFILE_VERSION`.
  No FFmpeg pass-through string anywhere — args stay application-generated.
- `SSF_RENDER_PROFILE` empty ⇒ legacy per-knob path, byte-identical fingerprints
  and cached artifacts. Named preset ⇒ identity (name+version+composition)
  enters the render fingerprint (preset change re-renders by design).
- `render/layouts.py` (5 typed layouts → deterministic graphs; centered ==
  Phase 4 graph), `render/safe_zones.py` (scaled YouTube chrome bands),
  `render/preview.py` + `GET /shorts/{id}/preview` (NON-authoritative,
  fingerprint-cached, never validated/publishable).
- `SSF_RENDER_ENCODER` = cpu|nvenc|auto; `resolve_encoder` never silently
  downgrades (auto records `gpu_fallback`; nvenc hard-raises without
  `h264_nvenc`). Actual encoder lands in short meta + provenance.
- Product API `api/product_routes.py`: `/dashboard`, `/render/profiles[/{name}]`,
  `/settings/render` — read-only, secret fields structurally absent.
- Frontend `apps/web` (Next.js, 14 routes): dashboard, projects + workflow
  checklist, batches(+detail), candidate run semantics (Observed/Inferred/
  Uncertain), shorts review workspace, jobs, youtube, AI/models, offline AI,
  settings. Controlled polling; loading/empty/error/disabled states; no raw
  DB IDs; NO frontend authorization (backend owns approval/publish/transitions).
- Stage-meta key discipline: render burn marker is `captions_burned` —
  overwriting the caption stage's `captions` dict broke re-renders/captions
  endpoint/preview (fixed; readers guard legacy values).
- First true full-product E2E: `tests/test_phase14_e2e.py` (real FFmpeg
  media+renders, mock AI/TTS/transcriber, fake YouTube; import→…→published).
  It exposed + fixed three latent Phase 11 batch bugs (json.loads on decoded
  dicts ×2, missing updated_at in item INSERT) and the safe-zone scaling bug.
