# Architecture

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

## Implementation status (through Phase 6, 2026-10-09)

Implemented per ADR-010/011/012/013/014/015/016/017/018:

- `apps/web` — Next.js (App Router, TypeScript) UI. `/projects` (list/create)
  and `/projects/[id]` (source import, media info, Start Analysis, live
  stage-status table) are wired to the API; Dashboard/Jobs/Shorts/Settings
  remain placeholders.
- `backend/` — Python 3.12 package `shorts_factory` with two processes:
  - `ssf-api`: FastAPI on 127.0.0.1:8750 — health (incl. `ffmpeg_available`),
    projects, source import/inspect (`/sources/import`, `/sources/{id}`,
    `/sources/{id}/analyze`, `/sources/{id}/analysis`,
    `/sources/{id}/candidate-runs`), candidate runs
    (`POST /candidate-runs/` with idempotent join + completed-analysis gate,
    `GET /candidate-runs/{id}`, `/{id}/candidates`, `/{id}/provenance`), job
    enqueue/list/get/cancel, queue status. The API process never executes jobs.
  - `ssf-worker`: persistent-queue executor running a `CompositeRunner`:
    `test.*` handlers (Phase 1 semantics proofs), the five real analysis
    stages via `StageRunner`, and the five candidate stages via
    `CandidateRunner` (blocking work in `asyncio.to_thread` for both).
    Startup recovery requeues jobs left RUNNING by a crash.
- `backend/src/shorts_factory/` modules: `config`, `logging_setup`,
  `storage/layout`, `db/database` (migrations to schema v3: source size,
  sha256 index, `jobs.source_id`, `artifacts.source_id`/`meta_json`;
  v3 adds `candidate_runs`, `candidates`, `ai_jobs`),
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
    faster-whisper backend (lazy import, CPU int8 default), normalized
    pydantic `TranscriptDocument` v1 with provenance (model/device/compute/
    language/probability) + source hash.
  - `media/scenes` — `SceneDetector` protocol, PySceneDetect
    `ContentDetector` (configurable threshold/min-scene-len, deterministic,
    no AI), `SceneListDocument` v1.
  - `pipeline/stages` — five chained jobs (ADR-013):
    `source.validate → source.metadata → audio.extract → transcribe →
    scene.detect`, idempotency key `pipeline:{source_id}:{stage}`, artifact
    reuse guarded by SHA-256 re-verification + config fingerprint (corrupt
    artifacts rebuilt), stage-weighted progress.
  - `candidates/` (Phase 3, ADR-015) — `requirements` (typed user requests,
    extensible content_type slugs), `model` (typed `Candidate` +
    `CandidateSignals`, validated status enum, never dropped without a
    reason), `windows` (deterministic semantic window generation on segment
    boundaries w/ overlap + scene snapping — no blind N-second splits),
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
  - `audio/` (Phase 4) — `mix` (FFmpeg amix of source bed + narration
    WAV with configurable volumes, `MixConfig` fingerprinted; honest
    silent path when neither input exists).
  - `render/` (Phase 4, Phase 5) — vertical 9:16 renderer: blurred-enlarged
    background + sharp centered 16:9 foreground, H.264 CRF/preset/fps
    configurable (reference 1080x1920@30 CRF18 slow), AAC, `+faststart`,
    argv-list FFmpeg only; `RenderConfig.fingerprint()` feeds the render
    fingerprint. Phase 5 smart framing (`render_framing=smart`): validated
    `ReframingPlan` → subject-tracking crop window; crop x/y expressions are
    built by the renderer's own piecewise-linear string builder from
    validated integer keyframes (plan carries geometry, never commands);
    `plan=None` composes the exact Phase 4 graph.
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

Not yet built (Phase 7+): YouTube OAuth, YouTube upload, scheduling,
OpenShorts integration, analytics, final Short approval workflow. (Built
in Phase 4: narration, TTS, audio mix, 9:16 renderer, post-render
validation. Built in Phase 5: optional visual intelligence and subject-aware
smart reframing. Built in Phase 6: typed caption pipeline (ASS+SRT,
deterministic grouping, never-LLM timestamps, byte-identical when disabled),
professional ASS style, evidence-ranked thumbnail selection, caption-aware
renderer, two sidecar job types, API endpoints + UI columns.)
