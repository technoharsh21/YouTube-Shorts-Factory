# Changelog

## Phase 4A — Real LLM Narration Validation (2026-10-05)

Changed:
- `OpenAICompatibleProvider` now requests streamed SSE
  (`"stream": true`, delta concatenation) — the validated gateway's
  non-streaming chat-completions path returns HTTP 500 upstream while
  streaming is reliable; wire-compatible with any OpenAI-style server
- Explicit `User-Agent` header on provider HTTP requests (CDNs reject the
  default Python-urllib UA: Cloudflare error 1010)

Verified (manual, real LLM — details `PHASE_4A_REAL_LLM_REPORT.md`):
- Provider smoke test through the existing abstraction (openai-compatible,
  model `coder`, gateway base URL from env — no hard-coded endpoints, no
  new providers, no mock fallback)
- Full production path on a 40 s piper-speech clip: real whisper analysis →
  mock-evaluator candidate (honest shortage) → REAL LLM narration (attempt
  1; 5 segments, 109 words ≤ 127 budget, witty tone, custom instruction and
  exclusions honored, no timestamps, claims grounded in transcript
  evidence) → deterministic timing (190 wpm ceiling path, reproducible) →
  REAL piper → mix → 1080x1920@30 h264/aac faststart render → ffprobe
  validated; per stage narrate 19.5 s / tts 4.6 s / render 49.9 s
- Re-request of the completed short: all six stages `reused: true`, zero
  new files; invalid-model test: bounded 3 attempts, sanitized 404 error,
  no artifacts, no secrets in logs/DB (byte-scanned)
- 6 new streaming-provider unit tests (aggregation, headers, malformed
  event, empty content, redacted HTTP errors) — suite 260 passed (1
  skipped); ruff + mypy strict + tsc clean

## Phase 4 — Narration, TTS and Rendering (2026-10-07)

Added:
- ADR-016 (shorts table: `candidate_id` RESTRICT FK keeps the source
  window immutable; strict sequential status machine
  `pending → narrating → timing → tts → composing → rendering →
  validating → completed`) in `docs/adr/`
- DB migration v4: `shorts` table (requirements, narration script +
  per-stage fingerprints, output path, meta) + indexes
- `narration/` package: frozen/`extra="forbid"` `NarrationScript` /
  `NarrationSegment` models (word counts recomputed — AI output is
  untrusted), `generate` (deterministic word budget from candidate
  duration × max WPM; provider/model/prompt provenance; honest
  `origin="disabled"` empty script when `narration_preference=
  original_audio`), `timing` (deterministic segment timing from word
  counts at configurable WPM — gap tightening then rate ceiling;
  `TimingError` when narration cannot fit the window)
- Prompt `moment-narration/generate` v1 (original commentary only, no
  timestamps, no quoting the source, `max_words` honored; roles
  hook/context/commentary/payoff/ending) — registered in
  `PROMPT_REGISTRY.md`
- `tts/` package: `TTSAdapter` protocol + piper/mock/none factory;
  `PiperTTS` shells the piper CLI via argv lists (never `shell=True`),
  atomic `.part`→rename, fingerprint over text hash + voice + params;
  `MockTTS` silent WAVs at estimated durations
- `audio/mix.py`: FFmpeg amix of narration + low-volume source bed,
  configurable volumes, `MixConfig` fingerprint, honest silent path
- `render/`: 9:16 vertical renderer — blurred-enlarged background +
  sharp centered 16:9 foreground, H.264 (reference 1080x1920@30 CRF18
  preset slow), AAC 192k, `+faststart`, `RenderConfig.fingerprint()`;
  post-render ffprobe validation (codec/dimensions/fps/duration/audio
  codec) gates the `completed` status
- `pipeline/shorts.py`: six chained jobs keyed `short:{short_id}:{stage}`
  with fingerprint-keyed artifact reuse (crash resume at the dead stage,
  cross-short TTS WAV sharing), one status step per handler
- API: `POST /shorts/` (202, idempotent re-request returns existing
  short/job), `GET /shorts/{id}`, `GET /shorts/?project_id=`,
  `GET /shorts/{id}/artifacts`, `GET /shorts/{id}/provenance`
- UI: "Render short" button per selected/ranked candidate; Shorts page
  lists shorts with live status polling
- 68 tests (254 total, 1 SSF_E2E-gated): 44 unit, 15 pipeline (chain,
  reuse guards, crash boundaries after narration/TTS/render, cross-short
  TTS sharing), 9 API
- `.env.example`: narration WPM/gap, `SSF_TTS_*`/`SSF_PIPER_*`, mix
  volumes, `SSF_RENDER_*` reference defaults
- Verified real e2e (2026-10-07): REAL piper 1.8.0
  (en_US-lessac-medium) + MOCK AI provider, 6 s clip → 1080x1920@30
  h264/aac CRF18/slow MP4 (~2,794 KB, faststart confirmed), full chain
  7.36 s wall (tts 1.67 s, render 5.43 s) on CPU-only hardware;
  cross-process crash recovery (worker killed mid-compose, restarted
  worker requeued + resumed in 0.14 s, TTS WAV not regenerated) and
  zero-new-file artifact reuse (third identical short reused
  tts+mix+render in 0.21 s) verified on real media; piper voice under
  `runtime/` (gitignored)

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
