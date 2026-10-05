# Changelog

## Phase 3 — Candidate Engine + Moment Selection (2026-10-05)

Added:
- ADR-015 (deterministic candidate pipeline, AI confined to `evaluate`
  stage and judges candidates by ID — never supplies timestamps) in
  `docs/adr/`
- `backend/src/shorts_factory/candidates/`: `requirements` (typed
  `ShortRequirements`, extensible content_type slugs, min≥max rejected),
  `model` (typed `Candidate` + signals, status enum, never dropped without
  a reason), `windows` (deterministic semantic windows on transcript-segment
  boundaries with configurable target/min/max/overlap + scene snapping —
  no blind N-second splits), `chunking` (overlapping transcript chunks
  with absolute segment IDs), `boundary` (segment-ID/word-index resolution,
  clamped, invalid refs raise), `signals` (raw deterministic evidence,
  None for unmeasurable; minimal prefilter), `dedup` (temporal IoU 0.6 /
  containment 0.85, strongest survives, reason stored, no LLM), `scoring`
  (`weighted_mean(available) − duplicate_penalty`, missing signals'
  weights renormalised never fabricated, breakdown stored), `ranking`
  (top-N, losers retained, shortage reported honestly)
- `backend/src/shorts_factory/ai/`: `providers` (`LLMProvider` protocol +
  factory: none/mock/ollama/openai-compatible (Qwen/Webelight)/gemini;
  keys `SecretStr`, never logged), `evaluation` (LLM → JSON extract →
  Pydantic → business validation → normalization → persistence; bounded
  retries carry validation errors), `registry` (versioned markdown prompts
  with frontmatter, packaged at `ai/prompts/` — deviation from top-level
  `prompts/`, documented in PROMPT_REGISTRY.md), `schemas` (validated AI
  output; `visual_interest` recorded null, never faked)
- `pipeline/candidates.py`: five chained queue jobs
  (`generate → deduplicate → evaluate → score → rank`) keyed
  `candidate:{run_id}:{stage}`; `CandidateRunner`; `enqueue_candidate_run`
  with idempotent join (`requirements_fingerprint`)
- DB migration v3: `candidate_runs` (9-state machine), `candidates`
  (CHECK: duplicate/rejected require `rejection_reason`), `ai_jobs`
  (provider/model/prompt version/attempts/chars per call) + indexes
- API: `POST /candidate-runs/` (409 until analysis complete; idempotent
  join), `GET /candidate-runs/{id}` + `/candidates` + `/provenance`,
  `GET /sources/{id}/candidate-runs`
- Projects UI: candidate-results table on project detail (rank, score,
  range, status, rejection reason)
- 74 new backend tests (186 total, 1 SSF_E2E-gated). Full Phase 1+2 suite
  green. ruff + mypy strict (43 files) + tsc clean
- Real local e2e: 32 s 4-scene multi-moment clip — 10 stages COMPLETED
  (11.3 s analysis + 0.2 s candidate pipeline, mock provider); crash test:
  worker SIGKILLed mid-transcribe, restarted worker recovered the stage
  (attempt 2) and completed a cross-process candidate run — see
  `PHASE_3_REPORT.md`

## Phase 2 verification fix — transcript timestamp invariants (2026-10-05)

Fixed:
- Real-e2e transcript contained a segment ending at 8.00 s on a 5.952 s audio
  (faster-whisper final-segment overshoot; verified not a media or
  normalization bug via ffprobe of container/video/audio streams + WAV).
- Transcript schema v2: persisted timestamps must stay within
  `source_duration_s`; overshoots clamp with the adjustment count recorded
  in `timestamps_clamped`; segments starting past audio end are dropped;
  ordering violations still raise. 3 regression tests (suite now 112).

## Phase 2 — Source Ingestion + Media Intelligence (2026-10-05)

Added:
- ADR-013 (five-stage chained pipeline, idempotency-keyed stages, artifact
  reuse via SHA-256 + config fingerprint), ADR-014 (CPU-only media stack:
  faster-whisper int8, PySceneDetect, `av>=12,<15` pin) in `docs/adr/`
- `backend/src/shorts_factory/media/`: `ingest` (path-traversal guard,
  full-file SHA-256, duplicate detection by content, immutable copy with
  rollback — video bytes never stored in SQLite), `hashing` (`sha256_file`,
  `stable_fingerprint`), `ffmpeg` (`FFmpegService`: argument-array
  subprocesses only, `from_settings`/`is_available`/`probe`/`extract_audio`
  → 16 kHz mono PCM WAV with atomic `.part` writes; never trusts extensions),
  `transcribe` (`Transcriber` protocol, lazy faster-whisper, CPU int8),
  `transcript` (normalized schema v1, pydantic-validated before persistence),
  `scenes` (`SceneDetector` protocol, PySceneDetect ContentDetector,
  deterministic, schema v1)
- `pipeline/stages.py`: five resumable queue jobs
  (`source.validate → source.metadata → audio.extract → transcribe →
  scene.detect`) chained with idempotency key `pipeline:{source_id}:{stage}`;
  corrupt artifacts detected (checksum) and rebuilt; config-fingerprint
  reuse skips unchanged work; stage-weighted progress 0..1
- DB migration v2: `source_videos.size_bytes`, sha256 index, `jobs.source_id`,
  `artifacts.source_id` + `meta_json`
- API: `POST /sources/import` (404/409/415 errors), `GET /sources/{id}`,
  `POST /sources/{id}/analyze` (202, idempotent), `GET /sources/{id}/analysis`
  (per-stage status + artifacts), `/health` `ffmpeg_available`
- Projects UI wired: project list/create, source import, media info,
  Start Analysis, live stage status table (2s polling)
- 49 new backend tests (109 total) incl. synthetic-media fixtures; full
  Phase 1 suite re-run green
- Real local e2e test on 6 s CPU pipeline: 5/5 stages COMPLETED in 3.1 s
  (whisper base int8), correct transcript — see `PHASE_2_REPORT.md`

## Phase 1 — Foundation + Persistent State (2026-10-05)

Added:
- Monorepo: `apps/web` (Next.js UI shell) + `backend` (Python 3.12, FastAPI API + worker)
- ADR-010 (Python FastAPI backend, NestJS rejected), ADR-011 (SQLite-first), ADR-012 (own job queue) in `docs/adr/`
- Typed config (`SSF_` env prefix, `SecretStr` API keys, `.env.example` placeholders)
- Structured JSON logging with component/project/job context
- SQLite database with ordered migrations, WAL mode, foreign keys, CHECK-constrained job states
- Tables: `projects`, `source_videos`, `jobs`, `job_attempts`, `artifacts`, `schema_version`
- Persistent job queue: PENDING/RUNNING/COMPLETED/FAILED/CANCELLED/RETRYING state machine,
  claim/complete/fail, retries with attempt budget, cross-process cancellation, idempotency
  keys, stale-RUNNING recovery at worker startup, poll+event worker loop
- Worker entrypoint (`ssf-worker`) with cooperative test handlers (`test.echo`, `test.fail`, `test.sleep`)
- Filesystem storage layout: deterministic per-project directory tree, path-traversal-safe ids
- REST API (`ssf-api`, default 127.0.0.1:8750): health, projects CRUD-lite, source registration,
  job enqueue/list/get/cancel, queue status
- Next.js placeholder routes: Dashboard, Projects, Project detail, Jobs, Shorts, Settings
- 60 backend tests (config, db, storage, queue incl. crash recovery, API)
- Dev commands documented in `README.md`

## Initial specification

Added:
- local-first Shorts Factory
- full local mode
- OpenShorts-assisted mode
- offline AI computer
- persistent AI-agent memory
- job queue/recovery requirements
- full provenance
- prompt versioning
- AI response validation
- quality scoring model
- human approval gates
- source hashing
- reproducibility metadata
- storage cleanup
- reference repositories
