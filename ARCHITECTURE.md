# Architecture

## Motion-aware transition subsystem (2026-10-26)

`transitions/planner.py` sits between validated `DirectorPlan` parsing and
`ShotRenderSpec` execution. It consumes typed evidence and returns immutable,
allowlisted decisions. `transition_assets` (schema v17) stores global overlay
metadata while bytes live under `storage/media/transitions/`. The API owns
upload validation/lifecycle; `render/vertical.py` owns FFmpeg input indexing,
boundary timing and compositing. Missing custom bytes never invalidate the
built-in transition fallback.

## Active publication boundary (2026-10-23)

The API exposes `/autopilot/review-queue`, `/autopilot/reviewed`, review
decisions, and manual `POST /autopilot/reviewed/{short_id}/publish`. Status
transitions are serialized in SQLite and never enqueue jobs. The worker has no
YouTube upload runner or schedule poller and the YouTube routers are not mounted.
The Offline AI router, CLI, runner, and UI were removed. Existing historical
SQLite tables and stored media remain untouched for non-destructive migration.
Older diagrams below include retired components and are historical.

## Generation reliability boundaries (2026-10-21)

- `Database.transaction()` shares a context-local SQLite connection across
  repositories/queue for atomic production-pack creation. It uses BEGIN IMMEDIATE
  and rejects nested transactions; ordinary calls retain per-operation connections.
- Production-pack counts are ceilings with structured shortages; selection never
  refills from suppressed/used scenes. Teasers persist separate speech-boundary
  candidates rather than relying on config bounds to shorten longer moments.
- Requirements JSON carries validated SeriesContext (shared identity, order and
  adjacent excerpts). Visible overlays do not determine narrative continuity.
- Caption documents/ASS/SRT follow the effective playback clock, and their file
  paths retain fingerprints so changed timing cannot overwrite an older artifact.
- Direct/routed narration share `match-scene-v1`; hook responses carry explicit
  AI/heuristic provenance. Optional visual indexing honors its enabled setting.

## Target architecture

```text
Next.js Web UI
      ↓
FastAPI API (Python)
      ↓
Project / Job Orchestrator
      ↓
Persistent Job Queue
      ↓
Workers
 ┌────┼────────────┬──────────────┐
 ↓    ↓            ↓              ↓
Media Analysis   AI Jobs       TTS/Render   YouTube
 ↓
Media Intelligence
 ├─ Transcript
 ├─ Scene
 ├─ Vision
 └─ Audio
 ↓
Candidate Engine
 ↓
AI Provider
 ├─ Qwen
 ├─ Gemini
 ├─ Ollama
 └─ OpenAI-compatible
 ↓
Validation
 ↓
Quality Model
 ↓
Review
 ↓
Publish
```

## Monorepo

```text
youtube-shorts-factory/
  apps/
    web/
    api/

  workers/
    video-worker/

  packages/
    shared/
    types/
    config/

  python/
    analysis/
    ai/
    tts/
    rendering/
    workers/

  prompts/
    moment-selection/
    narration/
    metadata/

  storage/
  docker/
  scripts/
  docs/

  AGENTS.md
  PROJECT_SPEC.md
  ARCHITECTURE.md
  DEVELOPMENT_PLAN.md
  REPOSITORY_REFERENCES.md
  PROJECT_STATUS.md
  DECISIONS.md
  IMPLEMENTATION_NOTES.md
  CHANGELOG.md
  KNOWN_ISSUES.md
  AI_CONTEXT.md
  PROVENANCE.md
  PROMPT_REGISTRY.md
  QUALITY_MODEL.md
```

## Core architectural principles

1. Local-first.
2. Provider abstraction.
3. Persistent job state.
4. Resumable/idempotent processing.
5. Filesystem-first media storage.
6. PostgreSQL for application metadata/state where needed.
7. Deterministic code for validation, deduplication, state transitions and rendering.
8. AI for reasoning and creative decisions.
9. Compact offline AI job packages.
10. Explicit human approval before publishing.
11. Full provenance for every Short.
12. Versioned prompts and generated assets.
13. OpenShorts is optional.

## Interfaces

```typescript
interface AIProvider {
  analyzeCandidates(input: CandidateAnalysisInput): Promise<CandidateAnalysisResult>;
  generateNarration(input: NarrationInput): Promise<NarrationResult>;
  generateMetadata(input: MetadataInput): Promise<MetadataResult>;
}

interface ClipProvider {
  generateShort(input: ClipGenerationInput): Promise<GeneratedClip>;
}

interface JobRunner {
  run(job: Job): Promise<JobResult>;
}
```

## Job architecture

Each job has:
- id
- type
- status
- project_id
- input references
- output references
- progress
- attempt count
- worker ID
- timestamps
- error
- idempotency key

## Provenance architecture

Each Short references:
- source
- candidate
- AI job
- prompt
- script
- TTS
- render
- versions

This creates a traceable chain:

Source → Candidate → AI Decision → Script → TTS → Render → Review → Publish

## Implementation status (through Phase 14, 2026-10-07)

Implemented per ADR-010/011/012/013/014/015/016/017/018/019/020:

- `apps/web` — Next.js (App Router, TypeScript) UI. `/projects` (list/create)
  and `/projects/[id]` (source import, media info, Start Analysis, live
  stage-status table, candidate table + Render short) are wired to the API, as
  are `/shorts` (status polling, Captions + Thumbnail + Review + Version
  columns) and `/shorts/[id]` — the Phase 7 review dashboard: native
  `<video controls>` preview served from `/shorts/{id}/media/video`,
  APPROVED / READY FOR PUBLISH / NOT APPROVED badge from `/publishable`,
  script/captions/thumbnail/provenance view, 11-item checklist (8 critical
  gate approval), structured notes + rating, reviewer and pipeline actions,
  version history with per-version publishability. Dashboard/Jobs/Settings
  remain placeholders.
- `backend/` — Python 3.12 package `shorts_factory` with two processes:
  - `ssf-api`: FastAPI on 127.0.0.1:8750 — health (incl. `ffmpeg_available`),
    projects, source import/inspect (`/sources/import`, `/sources/{id}`,
    `/sources/{id}/analyze`, `/sources/{id}/analysis`,
    `/sources/{id}/candidate-runs`), candidate runs
    (`POST /candidate-runs/` with idempotent join + completed-analysis gate,
    `GET /candidate-runs/{id}`, `/{id}/candidates`, `/{id}/provenance`), shorts
    (`POST /shorts/`, list/detail/artifacts/provenance, `/{id}/captions`
    GET+POST, `/{id}/thumbnail` GET+POST), review + versioning
    (`/{id}/review` GET, `/review/start|approve|reject|request-changes|notes`,
    `/versions`, `/regenerate`, `/edit-script`, `/publishable`,
    `/media/video|thumbnail` — root-confined `FileResponse`, 404 on traversal),
    job enqueue/list/get/cancel, queue status. The API process never executes
    jobs; approval state is persisted server-side (client never self-declares
    approval).
  - `ssf-worker`: persistent-queue executor running a `CompositeRunner`:
    `test.*` handlers (Phase 1 semantics proofs), the five real analysis
    stages via `StageRunner`, and the five candidate stages via
    `CandidateRunner` (blocking work in `asyncio.to_thread` for both).
    Startup recovery requeues jobs left RUNNING by a crash.
- `backend/src/shorts_factory/` modules: `config`, `logging_setup`,
  `storage/layout`, `db/database` (migrations to schema **v6**: v3 source size,
  sha256 index, `jobs.source_id`, `artifacts.source_id`/`meta_json` and the
  `candidate_runs`/`candidates`/`ai_jobs` tables; v4 the `shorts` table; v5
  rebuilds `candidate_runs` to widen its status CHECK with `visualizing` —
  review and versioning need no table, they live in `shorts.meta_json`; v6
  adds the additive `youtube_connection` (singleton), `youtube_oauth_state`
  and `youtube_upload` tables, ADR-020),
  `db/repos`, `models`, `jobs/queue`, `jobs/runner`, `api/`, `worker/`,
  plus Phase 2's `media/` and `pipeline/`, and Phase 3's
  `candidates/` and `ai/`:
  - `media/ingest` — source import: traversal guard, full-file SHA-256,
    duplicate detection by content hash, immutable copy (never video bytes
    in SQLite), rollback on failure.
  - `media/ffmpeg` — `FFmpegService`: argument-array subprocesses only (no
    shell strings), configurable paths/timeouts, `is_available()` startup
    check, ffprobe JSON → `MediaInfo`, audio extraction to 16 kHz mono PCM
    WAV (atomic `.part` write). Extensions never trusted — ffprobe decides.
  - `media/transcribe` + `media/transcript` — `Transcriber` protocol,
    faster-whisper backend (lazy import, CPU int8 default), embedded container
    subtitle fast path (ffprobe detection + ffmpeg subtitle track extraction +
    SRT parser in <0.5s), normalized pydantic `TranscriptDocument` v1 with
    provenance (model/device/compute/language/probability) + source hash.
  - `media/scenes` — `SceneDetector` protocol, PySceneDetect
    `ContentDetector` (configurable threshold/min-scene-len, deterministic,
    no AI), `SceneListDocument` v1.
  - `pipeline/stages` — five chained jobs (ADR-013):
    `source.validate → source.metadata → audio.extract → transcribe →
    scene.detect`, idempotency key `pipeline:{source_id}:{stage}`, artifact
    reuse guarded by SHA-256 re-verification + config fingerprint (corrupt
    artifacts rebuilt), stage-weighted progress.
  - `candidates/` (Phase 3, ADR-015, ADR-027, ADR-028) — `requirements` (typed
    user requests, extensible content_type slugs), `model` (typed `Candidate` +
    `CandidateSignals`, validated status enum, never dropped without a
    reason), `windows` (deterministic semantic window generation on segment
    boundaries w/ overlap + scene snapping — no blind N-second splits),
    `recap` (`generate_episode_recap_candidate()` synthesizes full-episode
    transcripts into 60–120s whole-narrative macro candidates),
    `chunking` (overlapping transcript chunks with absolute segment IDs),
    `boundary` (segment-ID/word-index resolution, clamped, invalid refs
    rejected), `signals` (raw deterministic evidence + minimal prefilter),
    `dedup` (temporal IoU 0.6 / containment 0.85, strongest survives,
    reason stored), `scoring` (weighted mean over available signals,
    missing renormalised never fabricated, breakdown stored), `ranking`
    (top-N, losers kept, shortage reported).
  - `ai/` (Phase 3) — `providers` (`LLMProvider` protocol + factory:
    none/mock/ollama/openai-compatible (Qwen/Webelight)/gemini; keys are
    `SecretStr`, never logged), `evaluation` (LLM → JSON extract → Pydantic
    → business validation → normalization pipeline, bounded retries carrying
    validation errors), `registry` (versioned markdown prompts with
    frontmatter, packaged at `ai/prompts/`), `schemas` (validated AI output).
  - `narration/` (Phase 4, ADR-016) — `model` (frozen `NarrationScript` /
    `NarrationSegment`, `extra="forbid"`, word counts recomputed — AI
    output is untrusted), `generate` (payload with deterministic word
    budget from duration × max WPM, provider/model/prompt provenance,
    honest `origin="disabled"` empty script when narration is off),
    `timing` (deterministic segment timing from word counts at
    configurable WPM — gap tightening then rate ceiling, never AI-chosen
    timestamps; `TimingError` when narration cannot fit the window).
  - `tts/` (Phase 4) — `engine` (`TTSAdapter` protocol + factory:
    piper/mock/none. `PiperTTS` shells the `piper` CLI via argv list
    (never `shell=True`), atomic `.part`→rename, config-derived
    fingerprint over text hash + voice + params; `MockTTS` emits silent
    WAVs at the deterministic estimated duration).
  - `audio/` (Phase 4, Phase Reference Matched) — `mix` (FFmpeg amix and
    dynamic `sidechaincompress` ducking of source bed + narration WAV with
    configurable volumes, attack, release, and threshold; `MixConfig`
    fingerprinted; honest silent path when neither input exists).
  - `render/` (Phase 4, Phase 5, Phase 14, Phase Reference Matched) —
    vertical 9:16 renderer: `production_style` (`ProductionStyle` typed
    specification, `REFERENCE_STYLE_PROFILE`, safe zones), `layouts`
    (centered, smart, full_bleed, top_bottom, presentation, card), H.264
    CRF/preset/fps configurable (reference 1080x1920@30 CRF18 slow), AAC,
    `+faststart`, argv-list FFmpeg only; `RenderConfig.fingerprint()` feeds
    the render fingerprint. Phase 5 smart framing (`render_framing=smart`):
    validated `ReframingPlan` → subject-tracking crop window; crop x/y
    expressions are built by the renderer's own piecewise-linear string
    builder from validated integer keyframes (plan carries geometry, never
    commands); `plan=None` composes the exact Phase 4 graph. Presentation
    layout scales 16:9 content sharply into a center card against a smooth
    Gaussian-blurred background, preserving 144px top and 480px bottom safe
    zones.
  - `vision/` (Phase 5, ADR-017, optional — OFF by default, bit-identical
    to Phase 4 when off) — `sampling` (JPEG frames at configured fps,
    scene-boundary aware), `detectors` (`basic` = deterministic
    frame-differencing motion; `haar` = bundled OpenCV face/upper-body
    cascades, presence only — no recognition, no embeddings, no biometric
    data; lazy cv2 import per ADR-014), `tracking` (per-frame IoU + gap
    fill, reset at scene cuts), `signals` (evidence-backed
    `visual_interest` components, honest nulls), `reframing`
    (`ReframingConfig` EMA smoothing + center-velocity clamp,
    `plan_from_analysis`, `validate_plan`, crop-expression builder),
    `service` (fingerprint-keyed `run_vision_analysis` +
    `build_reframing_plan`, artifact kinds `vision-analysis` /
    `reframing-plan`).
  - `pipeline/candidates.py` (Phase 5) — optional `visualize` stage
    (evaluate→visualize→score, only when `vision_enabled`; deterministic-
    only runs still visualize when enabled); merges evidence-backed
    `visual_interest` into candidate signals with source attribution.
  - `pipeline/shorts.py` (Phase 4, ADR-016) — six chained jobs
    `narrate → time → tts → compose → render → validate`, key
    `short:{short_id}:{stage}`; strict sequential status machine;
    fingerprint-keyed artifact reuse (incl. cross-short TTS sharing);
    post-render ffprobe validation gate before `completed`.
    Phase 6 sidecar jobs (ADR-018): `caption` runs between `time` and
    `tts` when `captions_enabled=true` (never regenerates TTS);
    `thumbnail` runs after `validate` (never regenerates the video). A
    thumbnail failure fails the job, never the short. `SHORT_JOB_TYPES`
    extended; no `ShortStatus` change, no DB migration.
    Phase 7 (ADR-019): `_h_validate` stamps `initial_review()` on reaching
    `completed` (only when no record exists yet → retry-safe);
    `enqueue_short_from(queue, short, stage)` starts a chain at a given stage;
    `regenerate_short(...)` creates a new version row and folds reviewer
    feedback into `requirements.custom_instruction` (existing AI path — no new
    provider, prompt, or stage); `build_edited_script` + `edit_script`
    pre-seed the edited narration and start at `time`, so invalidation is
    downstream-only. Versioning = one new `shorts` row per version
    (`ShortRepository.create_version`, `meta.version` lineage) — required
    because the stage idempotency key `short:{short_id}:{stage}` is already
    COMPLETED for a finished short.
  - `subtitles/` (Phase 6, ADR-018) — `model` (frozen `CaptionWord`,
    `Caption`, `CaptionDocument`, `CaptionStyle`, `CaptionGroupingConfig`;
    typed timing-origin `Literal["narration","source-word","source-segment"]`),
    `timing` (derives caption words from narration or source transcript,
    never LLM-invented), `grouping` (deterministic: max-words/max-chars/
    min+max-duration/sentence-break preference — configurable), `srt`/`ass`
    (writers built entirely from validated models, no raw ASS/SRT text from
    callers; ASS timestamps in centiseconds; escape policy strips
    `{}`/backslash/control chars), `validate` (defense-in-depth: sorted,
    no overlap, start≥0, end≤duration, end>start, non-empty, safe-area,
    word timings inside window), `service` (`ensure_caption_document` —
    fingerprint-keyed, idempotent, never overwrites previous versions).
  - `review/` (Phase 7, ADR-019) — `model` (frozen `ShortReview` /
    `ReviewChecklist` / `ReviewNote`, `ReviewStatus`
    `ready_for_review | reviewing | needs_changes | approved | rejected`,
    explicit `REVIEW_TRANSITIONS` table + `apply_transition` raising
    `ReviewError` on illegal moves, `is_terminal`) and `service`
    (stateless `start_review` / `approve` (all critical checks required) /
    `reject` (reason required) / `request_changes` / `update_notes`, plus
    `is_publishable(short, all_candidate_shorts)` — the single authoritative
    gate: pipeline `completed` AND newest version for its `candidate_id` AND
    review `approved` AND output MP4 exists). Review lives in
    `shorts.meta_json.review` — no new `ShortStatus`, `completed` stays
    terminal; `ready_for_publish` is computed, never stored.
  - `thumbnails/` (Phase 6, ADR-018) — `selection` (evidence-ranked:
    `visual-peak` largest tracked-subject area from Phase 5 analysis →
    `narration-hook` midpoint of first segment → `midpoint`; never
    AI-chosen, every choice records evidence), `extract` (`extract_thumbnail`
    — single-frame JPEG via FFmpeg argv, Python-computed centre crop;
    `validate_thumbnail_file` — ffprobe dims + JPEG SOI magic + size cap),
    `service` (`ensure_thumbnail` — fingerprint-keyed, idempotent).
- Storage: media files on filesystem under `SSF_MEDIA_ROOT/projects/<id>/`
  (source/, analysis/{audio/, media-info.json, <id>.transcript.json,
  <id>.scenes.json}, ai_jobs, ai_results,
  scripts, narration, renders, metadata, logs, tmp). Caption ASS/SRT and
  thumbnail JPEG are written to `renders/` alongside the MP4. SQLite stores
  only metadata + artifact references.

Not yet built: analytics, batch processing. (Built in Phase 10: offline AI computer
workflow (ADR-022) — air-gapped two-computer ZIP package workflow, 18 security
defences, source fingerprint binding, `ssf-ai-worker` standalone CLI.)
(Built in Phase 9: OpenShorts integration + YouTube scheduling (ADR-021) —
optional external processing behind a typed `OpenShortsClient` Protocol with
path-confined transport and validate-before-import (MP4 magic/codec/dims/
duration/checksum, root confinement, `SourceIngestor` registration, watermarks
preserved); `youtube_schedule` publication state machine (private+publishAt
upload → verify-only publication via `videos.list`, worker polling, no external
cron), version pinning via UNIQUE fingerprint, cancel updates local + YouTube
and never deletes; `external_job` table reuses the one durable queue; scheduling
dialog + publication-status UI + OpenShorts settings card; schema v7.
Built in Phase 4: narration, TTS, audio
mix, 9:16 renderer, post-render validation. Built in Phase 5: optional visual
intelligence and subject-aware smart reframing. Built in Phase 6: typed caption
pipeline (ASS+SRT, deterministic grouping, never-LLM timestamps, byte-identical
when disabled), professional ASS style, evidence-ranked thumbnail selection,
caption-aware renderer, two sidecar job types, API endpoints + UI columns.
Built in Phase 7: server-authoritative review state machine + typed checklist,
single computed `is_publishable()` gate, row-per-version lineage,
regenerate/edit-script editing loops, review dashboard with native `<video>`
preview, schema v5.
Built in Phase 8: YouTube OAuth + upload (ADR-020) — backend-driven auth-code
flow with single-use hashed OAuth state, Fernet-encrypted refresh tokens,
`is_publishable()` enforced server-side before every upload, resumable upload
with persisted session URI/offset (crash recovery), fingerprint idempotency
(one video ID per approved version), independent thumbnail upload,
`FakeYouTubeClient` behind the client Protocol for every automated test,
schema v6.)
Built in Phase 11: batch generation (ADR not raised) — `batch/` module,
diversity-aware greedy selection (temporal IoU, scene-reuse penalties,
content-type diversity), `batch.select`/`batch.short` job types on the one
durable queue, schema v9 (`short_batch` + `short_batch_item`, fingerprint
UNIQUE). Built in Phase 12: optional VLM semantic understanding (OFF by
default) — typed claim/evidence schemas (Observed/Inferred/Uncertain),
deterministic frame sampling, requirement matching, semantic scoring signals
+ batch diversity bonus, schema v10 `vision_analysis`. Built in Phase 13:
deterministic `AIRouter` (task override → capability-gated priority →
ordered fallback), provider health, typed failure categories, sanitized
telemetry, `ai_fallback_enabled=false` keeps the legacy path intact.
Built in Phase 14: typed render architecture (ADR-023) — frozen
`RenderProfile` + versioned presets (`default_shorts`/`captioned_shorts`/
`clean_shorts`), five typed layouts → deterministic filter graphs,
authoritative scaled safe zones, honest encoder policy (cpu/nvenc/auto with
recorded fallback + actual encoder in provenance), non-authoritative cached
preview endpoint; product API (`/dashboard`, `/render/profiles`,
`/settings/render` — secret fields structurally absent); full product
frontend (Next.js, 14 routes: dashboard, projects + workflow checklist,
batches, candidate semantics, shorts review workspace, jobs, youtube,
AI/models, offline AI, settings — controlled polling, loading/empty/error/
disabled states, no raw DB IDs, no frontend authorization).

Built in Phase Reference-Matched Short Production Quality & Episode Recap:
- `production_style.py`: Immutable typed `ProductionStyle` with `reference_matched` preset defining safe zones, ASS subtitle aesthetics, dynamic ducking ratios, and layout discipline.
- Dynamic sidechain ducking in `audio/mix.py`: Real-time speech-to-source audio compression (`sidechaincompress`) ducking source audio when narration is present.
- Shorts-native ASS subtitles: High-density 1-3 word bursts, DejaVu Sans bold italic, 68pt scaling, black stroke, yellow accents, and 480px bottom safe zone.
- `candidates/recap.py`: Full-episode macro-candidate engine (`GenerationMethod = "episode_recap"`) aggregating 20-minute transcripts into 60-120s story arcs.
- Whole-timeline multi-shot montage: AI Director prompt and engine widened to select 8-25 shots spanning the entire episode duration, normalized against the target candidate duration.
- Isolated clean voiceover (`source_volume = 0.0`): Guaranteed zero ambient bleed for full-episode recap mode with optional render-time background music support.
- `render/profile.py`: `episode_recap` preset (`source_volume=0.0`, `narration_volume=1.0`, `layout=PRESENTATION`).

## Product read layer (Phase 14)

`api/product_routes.py` is a READ-ONLY companion to the domain routers: the
frontend reads product views (`/dashboard` counts + activity, `/settings/
render` effective config + safe zones, `/render/profiles`) and mutates only
through the existing authoritative endpoints (review, publish, schedule,
job retry/cancel). Nothing here stores state; authorization and workflow
transitions remain exclusively in the backend services. The settings/render
payload is constructed field-by-field — secret-named config is never
serialized (test-enforced).
