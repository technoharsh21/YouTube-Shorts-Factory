# Project Status

## Current Phase
Phase 3 — Candidate Engine + Moment Selection (COMPLETE)

## Current Task
None. Phase 3 finished and verified 2026-10-05. Phase 4 NOT started —
awaiting explicit instruction (per Phase 3 boundary: STOP after Phase 3).

## Status
PHASE 3 COMPLETE. Deterministic candidate engine (semantic windows,
overlapping chunks, boundary resolution, signals, IoU dedup,
renormalizing scoring, honest ranking), AI evaluator layer (provider
abstraction, validated structured outputs, versioned prompts), five-stage
candidate queue pipeline, DB schema v3, candidate API + UI table, and 186
tests are in place and verified. Details: `PHASE_3_REPORT.md`.

## Completed Phases
- Phase 0 — Repository Inspection
- Phase 1 — Foundation + Persistent State
- Phase 2 — Source Ingestion + Media Intelligence
- Phase 3 — Candidate Engine + Moment Selection

## Phase 3 Summary

### Architecture decision (docs/adr/)
- ADR-015: deterministic candidate pipeline (`generate → deduplicate →
  evaluate → score → rank`, key `candidate:{run_id}:{stage}`). LLM is
  confined to `evaluate` and judges candidate IDs — it never supplies
  timestamps; invalid AI references fail validation.

### Built
- `candidates/` package: `requirements` (typed `ShortRequirements`),
  `model` (typed `Candidate`, status enum, no silent drops), `windows`
  (deterministic semantic windows + scene snapping, no blind N-s splits),
  `chunking` (overlap + absolute segment IDs), `boundary` (ID/word-index
  resolution, clamped, invalid refs raise), `signals` (deterministic
  evidence, None = unmeasurable; minimal prefilter), `dedup` (IoU 0.6 /
  containment 0.85, strongest survives, reason stored, no LLM), `scoring`
  (`weighted_mean(available) − duplicate_penalty`, renormalized,
  breakdown stored), `ranking` (top-N, losers kept, shortage reported).
- `ai/` package: `providers` (none/mock/ollama/openai-compatible
  (Qwen/Webelight)/gemini; keys `SecretStr`, never logged), `evaluation`
  (LLM → JSON → Pydantic → business validation → persistence, bounded
  retries carrying validation errors), `registry` (versioned markdown
  prompts packaged at `ai/prompts/`), `schemas`. `visual_interest`
  recorded null — never faked.
- `pipeline/candidates.py`: five chained jobs + `CandidateRunner` +
  `enqueue_candidate_run` (idempotent join via
  `requirements_fingerprint`).
- DB migration v3: `candidate_runs`, `candidates` (CHECK: dropped
  candidates require a reason), `ai_jobs` + indexes.
- API: `POST /candidate-runs/` (409 until analysis done), run status /
  candidates / provenance reads, `GET /sources/{id}/candidate-runs`.
- UI: candidate results table on project detail.
- 74 new backend tests (186 total, 1 SSF_E2E-gated). Full Phase 1+2 suite
  green. ruff + mypy strict (43 files) + tsc clean.

### Verified end-to-end (2026-10-05, real media, mock provider)
32 s 4-scene multi-moment clip: all 10 stages COMPLETED (analysis 11.3 s,
candidate pipeline 0.2 s); run reported 1 candidate + shortage 4 honestly
(`reported_shortage=true`); AI provenance row (mock/mock-model,
moment-selection/evaluate v1, 1 attempt, 2477 chars). Restart survival:
jobs/candidates intact; re-analysis reused artifacts in 0.1 s (vs 11.3 s).
Crash test: real `ssf-worker` SIGKILLed mid-transcribe, restarted worker
recovered the stage (attempt 2) and completed a cross-process candidate
run. Test media lives in /tmp, not committed.

### Known limitations (intentional)
- `visual_interest` always null — no visual AI analysis in Phase 3.
- Continuous-speech short sources can yield one window ≤ max duration;
  algorithm never splits mid-segment, shortage reported (multi-window
  paths covered by unit fixtures).
- Single-worker sequential execution; claim race with 2+ workers
  (BEGIN IMMEDIATE later).
- No SSE progress streaming; UI polls every 2 s.

## Environment
Ubuntu 24.04.5, 12 cores, 22GiB RAM, NO GPU, Node v24.21.0, pnpm 12.6.0,
Python 3.12.3, FFmpeg 6.1.1, av 14.2.0, faster-whisper 1.2.1,
PySceneDetect 0.7.1.

## Next Phase
Phase 4 (narration / TTS / rendering per DEVELOPMENT_PLAN).
Do not start without explicit instruction.
