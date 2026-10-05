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

## Current implementation (Phase 1, 2026-10-05)

Monorepo: `apps/web` (Next.js placeholders) + `backend` (Python).
Entry points: `ssf-api` (FastAPI :8750), `ssf-worker` (queue executor).
State: SQLite (WAL) with migrations; persistent job queue with 6-state
machine, retries, cancellation, idempotency, stale-recovery (ADR-012).
Config: `SSF_`-prefixed env vars, `.env.example` documents all.
Dev commands: see `README.md`. Tests: `backend/tests` (pytest).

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
