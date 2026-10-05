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

## Current implementation (Phase 3, 2026-10-05)

Monorepo: `apps/web` (Projects UI wired to API incl. Phase 3 candidate
table; other routes placeholder) + `backend` (Python). Entry points:
`ssf-api` (FastAPI :8750), `ssf-worker` (CompositeRunner: test handlers +
five analysis stages + five candidate stages).
State: SQLite (WAL, schema v3) with migrations; persistent job queue with
6-state machine, retries, cancellation, idempotency, stale-recovery (ADR-012).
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
Config: `SSF_`-prefixed env vars (incl. `SSF_WHISPER_*`, ffmpeg paths,
scene threshold, `SSF_AI_*`, candidate duration/IoU), `.env.example`
documents all.
Tests: 186 pytest (1 skipped: SSF_E2E-gated real run), ruff + mypy strict
+ tsc clean. Real e2e on CPU: 32 s 4-scene multi-moment clip, all 10 stages
COMPLETED, mock provider, 11.3 s analysis + 0.2 s candidate pipeline; crash
kill mid-transcribe recovered (attempt 2); re-analysis reused artifacts in
0.1 s.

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
