# Phase 3 Report — Candidate Engine + Moment Selection

**Date**: 2026-10-05
**Status**: Complete
**Verifiers**: pytest 186 ✓ (1 skipped) | ruff clean ✓ | mypy strict 43 files ✓ | tsc ✓ | real e2e ✓ | crash-recovery ✓

---

## What was built

### Candidate core (`backend/src/shorts_factory/candidates/`)

- `requirements.py`: `ShortRequirements` — typed schema for user content
  requests. Fields: `count`, `min/max_duration_s`, `content_type` (lowercase
  slug, extensible), `language`, `subject`, `topic`, `custom_instruction`,
  `narration_preference`, `tone`, `exclude`. Validators: rejects
  `min >= max`, `content_type` slug format, `count` bounds.
  `config_fingerprint()` for idempotent-run detection.
- `model.py`: `Candidate` (pydantic, 30+ fields) + `CandidateSignals`. Status
  enum: `proposed | duplicate | evaluated | scored | ranked | selected |
  rejected`. Hard invariant: never drop a candidate without `rejection_reason`.
- `windows.py`: deterministic semantic window generation from transcript
  segments. Algorithm: walk segments in time order; grow window until adding
  next would exceed `max_duration_s` AND `min_duration_s` already met. Every
  boundary on a real segment boundary. Oversized single-segment windows
  flagged (`segment_exceeds_max=true`). Overlap restarts from
  `window_end - overlap_s`. Short tail merged or dropped. Scene snapping:
  if scene boundary within `scene_snap_s` of window edge, edge snaps to it.
  Context padding extends display context only — never changes candidate
  boundaries.
- `chunking.py`: `chunk_transcript()` — splits long transcripts for AI
  consumption. Defaults: 40 segments/chunk (~80 s of speech), 5-segment
  overlap (~12 s). Merges chunks where overlap covers >50% of previous.
  Every chunk carries absolute segment IDs + timestamps, never arithmetic.
- `boundary.py`: `resolve_candidate()` — resolves candidate model from
  segment IDs or word indexes. Clamps to source duration. Raises
  `BoundaryResolutionError` for invalid segment IDs (never invents timestamps).
- `signals.py`: deterministic signal extraction from transcript + scene
  data. Fields: `duration_fit`, `transcript_density`, `dialogue_density`,
  `scene_count`, `scene_boundary_alignment`, `context_completeness`,
  `audio_available`, `word_count`, `speech_rate_wpm`, `overlap_ratio`.
  `prefilter()` — minimal deterministic filter: drops zero-duration-fit,
  zero-word-count windows. All None-by-default (evidence, not truth).
- `dedup.py`: `deduplicate_candidates()` — deterministic IoU + containment
  dedup (no LLM). `temporal_iou(a, b)` = intersection/union. `containment(a,
  b)` = smaller/larger. Thresholds: `iou=0.6`, `containment=0.85`.
  Keeps strongest (highest `final_score`; ties broken by earlier start).
  Sets `status=duplicate` + machine-readable `rejection_reason`.
- `scoring.py`: `score_candidate()` — `final_score = weighted_mean(available
  signals) - duplicate_penalty`. Missing signals drop their weight, remaining
  weights renormalise. Score breakdown records exactly which signals were
  missing. Weights configurable via `ScoringWeights`. `config_fingerprint()`
  for provenance.
- `ranking.py`: `rank_candidates()` — sort by `final_score desc`, select top
  `count`. Shortage honestly reported (no fabrication). Losers retained for
  inspection. `reported_shortage` flag.

### AI layer (`backend/src/shorts_factory/ai/`)

- `providers.py`: `LLMProvider` protocol. `make_provider()` factory.
  Providers: `MockProvider` (deterministic SHA-256 hash scores,
  `visual_interest=None`, evidence notes "MOCK PROVIDER"), `OllamaProvider`
  (local `/api/chat`), `OpenAICompatibleProvider` (Webelight/Qwen-compatible),
  `GeminiProvider` (Google Generative Language API, JSON mode). `none` returns
  `None` (honest gap, no fabrication). API keys: `SecretStr`, never logged.
- `evaluation.py`: `evaluate_batch()` — structured AI pipeline: prompt render →
  `provider.complete()` → JSON extract → Pydantic validation → business
  validation (every `candidate_id` present) → normalization → persistence.
  `EvalOutcome`: `evaluations`, `failures`, `attempts`, `metadata` (prompt_id,
  prompt_version, visual_understanding="unavailable — transcript-only",
  prompt_chars_sent). Bounded retries (max_retries default 2), carries
  validation errors forward, persists partial/failed jobs.
- `registry.py`: `PromptRegistry` + `PromptSpec`. Loads prompts from
  `backend/src/shorts_factory/ai/prompts/`. `render()` raises `PromptError`
  for unrendered `<<token>>` markers. Frontmatter: `id`, `version`, `purpose`,
  `input_schema`, `output_schema`. `EVALUATE_PROMPT_PATH` =
  `moment-selection/evaluate-v1.md`.
- `prompts/moment-selection/evaluate-v1.md`: v1 evaluation prompt. Hard rules:
  evaluate every candidate (never drop), never invent timestamps, distinguish
  evidence/inference/uncertainty, visual_interest must be null unless visual
  data provided. Structured JSON output with per-candidate scores.
- `schemas.py`: `EvaluationSchema` — Pydantic schema for AI output
  validation. `recommendation` enum: `worth_test | weak | skip`.

### Pipeline (`backend/src/shorts_factory/pipeline/candidates.py`)

`CANDIDATE_STAGE_ORDER = ("generate", "deduplicate", "evaluate", "score",
"rank")`. Idempotency: `candidate:{run_id}:{stage}`. `enqueue_candidate_run()`
— creates run record, enqueues generate job, chains rest via `_chain()`.
Returns existing generate job on duplicate (ValueError → 409 in API).
`CandidateRunner(PipelineRunner)` — awaits handler in `asyncio.to_thread`,
catches `JobCancelledError` → `finalize_cancelled`, Exception → `queue.fail`.
Handler map: `generate → generate_candidates()`, `deduplicate →
deduplicate_candidates()`, `evaluate → evaluate_candidates()`,
`score → score_candidates()`, `rank → rank_candidates()`.

### Persistence (`backend/src/shorts_factory/db/`)

- Migration v3: adds `candidate_runs`, `candidates`, `ai_jobs` tables.
  `candidate_runs`: id, project_id, source_id, sha256, requirements_json,
  requirements_fingerprint, status (9-state machine), counts_json, error,
  timestamps. `candidates`: 30+ columns; CHECK constraint enforces
  `rejection_reason` when status is `duplicate` or `rejected`. `ai_jobs`:
  provider, model, prompt_id, prompt_version, candidate_ids_json, status
  (succeeded/partial/failed), attempts, prompt_chars, error, timestamps.
  Indexes: `ix_candidates_run`, `ix_candidates_source`,
  `ix_candidate_runs_source`, `ix_candidate_runs_project`.
- `repos.py`: `CandidateRunRepository`, `CandidateRepository`,
  `AiJobRepository`. Repository pattern, all timestamps UTC ISO.

### API (`backend/src/shorts_factory/api/routes.py`)

- `POST /candidate-runs/` — create + enqueue. Requires completed analysis
  (409 if stages pending). Idempotent join: same fingerprint + unfinished run
  → returns existing. Validates `ShortRequirements` (422 with JSON-safe
  error). Enqueues via `enqueue_candidate_run()`.
- `GET /candidate-runs/{id}` — run status + counts.
- `GET /candidate-runs/{id}/candidates` — all candidates sorted ranked-first,
  losers included.
- `GET /candidate-runs/{id}/provenance` — AI job records.
- `GET /sources/{id}/candidate-runs` — runs for a source.

### Worker (`backend/src/shorts_factory/worker/main.py`)

`CompositeRunner` dispatches: `test.*` → `TestRunner`, analysis stages →
`StageRunner`, candidate stages → `CandidateRunner`. Startup stale-job
recovery: RUNNING jobs requeued with incremented attempt + warning log
"job {id} requeued (attempt {n}/max, was RUNNING at shutdown)".

### Tests (`backend/tests/test_candidates.py`)

18 test classes, 186 tests total (1 skipped, the E2E gated on SSF_E2E=1).

| Class | Coverage |
|---|---|
| `TestRequirements` | min≥max → ValidationError, content_type slug |
| `TestWindows` | growth/advance/oversized/merge, overlap, scene snap, empty, single |
| `TestChunking` | chunk boundaries, absolute refs, short tails, full pipeline |
| `TestBoundary` | segment ID resolution, invalid refs → BoundaryResolutionError, duration clamp, document rejects oversize |
| `TestSignals` | all signal fields, zero-overlap edge case |
| `TestPrefilter` | duration_fit=0, zero word_count |
| `TestDedup` | IoU, containment, strongest survives, rejection reason format |
| `TestScoring` | renormalization, missing signals, breakdown |
| `TestRanking` | order, shortage report, losers retained |
| `TestAIProviderFactory` | all providers, `none` → None, unknown → ProviderError |
| `TestMockProvider` | deterministic scores, visual_interest null, "MOCK" evidence |
| `TestPromptRegistry` | render, leftover token → PromptError, escape |
| `TestCandidateRepo` | schema v3, run CRUD, insert/update/list, rejection reason invariant |
| `TestPipeline` | stage order, idempotent enqueue, active dup |
| `TestE2E` | real ingest + candidate enqueue (SSF_E2E=1) |
| `TestPhase1Regression` | import smoke, config defaults |

### Crash resilience test (`/tmp/ssf-phase3-e2e/crash_test.py`)

Real `ssf-worker` process: killed mid-transcribe (SIGKILL), restart recovered
stale job — transcribe attempt 2, all stages completed. Cross-process queue
proved durable.

---

## Real E2E results

**Test assets**:
- `/tmp/ssf-phase3-e2e/multi-moment.mp4` — 32.000000 s, 1318225 bytes,
  640×480, H.264+AAC, 4 hard scene cuts at 8/16/24 s + real speech
  (faster-whisper `base` int8) ×4 at 0.5/8.5/17.0/25.5 s with ~2 s gaps.
- `/tmp/ssf-phase3-e2e/crash-moment.mp4` — 24 s, 4 scenes, speech at
  0.5/9.0/17.5 s.

**E2E run** (`run_e2e.py`):

```
=== 1. INGEST
  source=... sha256=... 32s 1318225 bytes (0.01s)

=== 2. ARTIFACTS
  Transcript: 7 segments  lang=en p=0.9675067663192749
    [  0.34 →   5.90]  Hello there, this is a real test...
    [  5.90 →   8.40]  sober.
    [  8.40 →  14.00]  Hello there, this is a real test...
    [ 14.00 →  17.24]  sober.
    [ 17.24 →  22.48]  Hello there, this is a real test...
    [ 22.48 →  25.72]  sober.
    [ 25.72 →  31.48]  Hello there, this is a real test...

  Scenes: 4 detected (cuts at 8/16/24 s)

=== 3. ANALYSIS
  all 5 stages COMPLETED attempt 1  (11.3s)

=== 4. CANDIDATE PIPELINE
  generate  COMPLETED
  deduplicate   COMPLETED
  evaluate      COMPLETED
  score         COMPLETED
  rank          COMPLETED
  (0.2s total)

  run status=completed  counts={ranked:1, selected:1, shortage:4,
  reported_shortage:true}

  Candidates: 1 total  1 ranked  0 unranked
    #1 score=0.737  0.0-31.5s (31.5s) selected

  AI provenance:
    provider=mock  model=mock-model
    prompt=moment-selection/evaluate v1
    attempts=1  chars=2477  status=succeeded
    cids=[cand_..._0000]

=== 5. RESTART SURVIVAL
  candidate jobs visible after restart:
    all COMPLETED ✓
  ✓ transcript artifact reused (same sha256)
  re-analysis: 0.1s (first pass: 11.3s) ✓

=== 6. PERFORMANCE
  ingest:               0.01s
  analysis:            11.3s
  candidate pipeline:   0.2s
  total wall time:    11.6s
  AI calls:             1
  total prompt chars: 2477
  DB: shorts_factory.db 155648 bytes
```

**Crash test**:
```
worker #1 SIGKILLed mid-transcribe
worker #2 started — transcribe recovered (attempt=2) ✓
"job ... requeued (attempt 1/2, was RUNNING at shutdown)"
```

**Why 1 candidate from a 32 s source**: faster-whisper returned 7
back-to-back segments (no gaps ≥ overlap tolerance), so the semantic window
builder grew one window across the whole clip (31.5 s ≤ max 55 s) — correct
per the documented algorithm, which never splits mid-segment. The requested
`count=5` shortage is reported honestly
(`reported_shortage=true`), never filled with fabricated windows. Multi-window
generation, overlap, and scene-snapping paths are covered by
`TestWindows`/`TestChunking` with hand-built segment fixtures.

---

## Architecture notes

- **LLM never invents timestamps** — window boundaries from transcript
  segments; AI only evaluates pre-built candidates by ID.
- **Provider abstraction** — `none` (honest gap) / `mock` / `ollama` /
  `openai-compatible` (Webelight/Qwen) / `gemini`. API keys via `SecretStr`,
  never logged.
- **Structured AI pipeline** — LLM → JSON extract → Pydantic validation →
  business validation → normalization → persistence. Validation errors
  forwarded into retries.
- **Versioned prompts** — `moment-selection/evaluate-v1.md`, frontmatter
  records id/version. Prompt version stored in every `ai_jobs` row.
- **Losers inspectable** — dedup/rejected candidates retained with
  `rejection_reason`. Shortage honestly reported.
- **visual_interest unavailable** — transcript-only evaluation; field is
  always null (never fabricated).

---

## Known limitations (intentional)

- `visual_interest` always null — no visual AI analysis in Phase 3.
- Scene detection on synthetic test content may return zero scenes
  (correct for static clips; real content performs as expected).
- Single-worker sequential execution; claim race with 2+ workers
  (BEGIN IMMEDIATE deferred).
- No SSE progress streaming; UI polls every 2 s.
- Phase 4 (narration/TTS/rendering/upload) explicitly deferred.
