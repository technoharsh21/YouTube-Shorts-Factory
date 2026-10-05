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

## Implementation status (Phase 1, 2026-10-05)

Implemented per ADR-010/011/012:

- `apps/web` — Next.js (App Router, TypeScript) UI shell with placeholder
  routes: Dashboard `/`, `/projects`, `/projects/[id]`, `/jobs`, `/shorts`,
  `/settings`. No API wiring yet.
- `backend/` — Python 3.12 package `shorts_factory` with two processes:
  - `ssf-api`: FastAPI on 127.0.0.1:8750 — health, projects, source-video
    registration, job enqueue/list/get/cancel, queue status. The API process
    never executes jobs.
  - `ssf-worker`: persistent-queue executor; Phase 1 handlers are the
    `test.*` trio that prove queue semantics.
- `backend/src/shorts_factory/` modules: `config` (pydantic-settings, `SSF_`
  prefix, `SecretStr`), `logging_setup` (JSON + context adapter),
  `storage/layout` (deterministic per-project tree, traversal-safe ids),
  `db/database` (migrations, WAL SQLite), `db/repos`, `models` (validated job
  state machine), `jobs/queue` (claim/complete/fail/cancel/recover),
  `jobs/runner` (handler contract), `api/`, `worker/`.
- Storage: media files on filesystem under `SSF_MEDIA_ROOT/projects/<id>/`
  (source, analysis, ai_jobs, ai_results, scripts, narration, renders,
  metadata, logs, tmp). SQLite stores only metadata.

Not yet built (later phases): real pipeline stages, AI providers, TTS,
renderer, YouTube integration, offline-AI transfer, DB wiring in the web UI.
