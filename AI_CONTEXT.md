# AI Context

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
- faster-whisper (later phase)
- PySceneDetect (later phase)
- Piper (later phase)
- Qwen/Gemini/Ollama
- SQLite now (ADR-011), PostgreSQL later if multi-user/cloud

## Current implementation (Phase 2, 2026-10-05)

Monorepo: `apps/web` (Projects UI wired to API; other routes placeholder) +
`backend` (Python). Entry points: `ssf-api` (FastAPI :8750), `ssf-worker`
(CompositeRunner: test handlers + five real analysis stages).
State: SQLite (WAL, schema v2) with migrations; persistent job queue with
6-state machine, retries, cancellation, idempotency, stale-recovery (ADR-012).
Media intelligence (Phase 2, see `PHASE_2_REPORT.md`): SHA-256 source ingest
with content dedupe → FFmpeg/ffprobe service (argument arrays only) →
16 kHz mono WAV extraction → faster-whisper CPU int8 transcription →
PySceneDetect scenes. Five chained jobs keyed
`pipeline:{source_id}:{stage}`; artifacts reused via checksum + config
fingerprint (ADR-013). CPU-only stack, `av>=12,<15` pinned (ADR-014).
Config: `SSF_`-prefixed env vars (incl. `SSF_WHISPER_*`, ffmpeg paths,
scene threshold), `.env.example` documents all.
Tests: 109 pytest (synthetic media fixtures, mocked ASR/scenes where needed),
ruff + mypy strict + tsc clean. Real e2e verified on CPU: 6 s clip,
5/5 stages, 3.1 s total.

## Critical architecture

- persistent job queue
- schema-validated AI responses
- prompt registry/versioning
- complete provenance
- quality model
- explicit publishing approval
- resumable/idempotent processing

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
