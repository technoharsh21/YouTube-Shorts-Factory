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

## Implementation status (Phase 2, 2026-10-05)

Implemented per ADR-010/011/012/013/014:

- `apps/web` — Next.js (App Router, TypeScript) UI. `/projects` (list/create)
  and `/projects/[id]` (source import, media info, Start Analysis, live
  stage-status table) are wired to the API; Dashboard/Jobs/Shorts/Settings
  remain placeholders.
- `backend/` — Python 3.12 package `shorts_factory` with two processes:
  - `ssf-api`: FastAPI on 127.0.0.1:8750 — health (incl. `ffmpeg_available`),
    projects, source import/inspect (`/sources/import`, `/sources/{id}`,
    `/sources/{id}/analyze`, `/sources/{id}/analysis`), job
    enqueue/list/get/cancel, queue status. The API process never executes jobs.
  - `ssf-worker`: persistent-queue executor running a `CompositeRunner`:
    `test.*` handlers (Phase 1 semantics proofs) plus the five real analysis
    stages via `StageRunner` (blocking work in `asyncio.to_thread`).
- `backend/src/shorts_factory/` modules: `config`, `logging_setup`,
  `storage/layout`, `db/database` (migrations to schema v2: source size,
  sha256 index, `jobs.source_id`, `artifacts.source_id`/`meta_json`),
  `db/repos`, `models`, `jobs/queue`, `jobs/runner`, `api/`, `worker/`,
  plus Phase 2's `media/` and `pipeline/`:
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
- Storage: media files on filesystem under `SSF_MEDIA_ROOT/projects/<id>/`
  (source/, analysis/{audio/, media-info.json, <id>.transcript.json,
  <id>.scenes.json}, ai_jobs, ai_results,
  scripts, narration, renders, metadata, logs, tmp). SQLite stores only
  metadata + artifact references.

Not yet built (later phases): AI moment selection/scoring, candidate engine,
representative frames, AI providers, TTS, renderer, subtitles/thumbnails,
YouTube integration, offline-AI transfer, analytics.
