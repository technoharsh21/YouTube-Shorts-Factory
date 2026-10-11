# Development Plan

Work strictly in phases. Stop after each phase and wait for the next instruction.

> **Executed numbering differs from this original plan.** Work shipped under
> its own phase numbers (0, 1, 2, 3, 4, 4A, 5, 6, 7) that group several plan
> phases together. Mapping: plan Phase 2 + 3 (media intelligence) → executed
> **Phase 2**; plan Phases 4–6 (candidate dashboard, provider layer, AI
> selection/validation) → executed **Phase 3**; plan Phases 7–9 (narration,
> Piper, renderer) → executed **Phase 4** (+ **4A** real-LLM validation); plan
> Phase 10 (smart reframing) → executed **Phase 5**; captions/thumbnails
> (inserted, no plan phase number) → executed **Phase 6**; plan Phase 11
> (review + versioning) → executed **Phase 7**. Executed **Phase 8** = plan
> Phase 14 (YouTube) — DONE as Phase 8; the numbers between are re-sequenced by
> the project owner. Details in `CHANGELOG.md` and the `PHASE_*_REPORT.md`
> files. Continuing the executed numbering: **Phase 9** = OpenShorts +
> scheduling (ADR-021), **Phase 10** = offline AI workflow (plan Phase 12,
> ADR-022), **Phase 11** = batch multi-Short generation (plan Phase 15
> partial), **Phase 12** = VLM semantic understanding (inserted), **Phase 13**
> = AI routing/fallback (inserted), **Phase 14** = full product UI +
> dashboard + renderer architecture (ADR-023; the plan's renderer-redesign and
> dashboard/UI work, executed together). Remaining plan phases: 15 (queue
> hardening remainder), 16 CLI/MCP, 17 analytics, 18 production hardening.

## Phase 0 — Repository Inspection
Inspect current project/environment and reference repositories.
Create PROJECT_ASSESSMENT.md.
Initialize/verify persistent memory files.
Do not rewrite working code.

## Phase 1 — Foundation + Persistent State
- monorepo foundation
- project model
- filesystem storage
- PostgreSQL metadata if required
- configuration
- API
- UI shell
- project CRUD
- persistent project documentation
- job model/state foundation
- provenance model foundation
- prompt registry foundation

## Phase 2 — Source Video ✅ DONE (executed as "Phase 2", 2026-10-05, see PHASE_2_REPORT.md)
- import/upload ✅ (path import; upload UI deferred)
- preview ⏸ (not in executed scope)
- media information ✅ (ffprobe → MediaInfo on the source)
- SHA-256 hash ✅
- validation ✅ (ffprobe-based, never trusts extension)
- duplicate detection ✅ (by content hash, 409 on duplicate)

## Phase 3 — Media Intelligence (partially done, ahead of schedule in "Phase 2")
- FFmpeg ✅ (executed in our Phase 2 — FFmpegService, argument arrays only)
- faster-whisper ✅ (CPU int8, Transcriber protocol)
- PySceneDetect ✅ (ContentDetector, schema v1)
- transcript ✅ (normalized TranscriptDocument v1)
- scenes ✅ (SceneListDocument v1)
- representative frames ⏳ (frame extraction exists for thumbnails/vision
  sampling; no general representative-frame browser UI)
- candidate engine ✅ (executed as Phase 3, see PHASE_3_REPORT.md)
- extensible visual/audio intelligence ✅ (Phase 5 vision module; audio
  intelligence beyond transcript/duration not built)

## Phase 4 — Candidate Dashboard ✅ mostly (executed as Phase 3/4 UI)
- candidate list ✅ (project page table, ranking + reasons)
- transcript ✅ (shown per candidate window)
- timestamps ✅
- frames ⏳ (no per-candidate frame strip; thumbnails are per-Short)
- filtering ⏳ (top-N from requirements only, no interactive filters)
- candidate quality signals ✅ (score breakdown, signal evidence,
  `visual_interest` when vision on)

## Phase 5 — AI Provider Layer ✅ DONE (executed as Phase 3)
- provider interface ✅ (`LLMProvider` protocol + factory)
- Qwen/Webelight ✅ (openai-compatible)
- Gemini ✅ · Ollama ✅ · OpenAI-compatible ✅
- provider configuration ✅ (`SSF_AI_*`, keys `SecretStr`, never logged)

## Phase 6 — AI Selection + Validation ✅ DONE (executed as Phase 3)
- user requirements ✅ (typed `CandidateRequirements`)
- candidate analysis ✅ (evaluator-only AI: judges candidate IDs)
- ranking ✅ · deterministic deduplication ✅ (temporal IoU)
- schema validation ✅ · retry/failure handling ✅ (bounded, errors carried)
- quality model ✅ (QUALITY_MODEL.md)

## Phase 7 — Narration ✅ DONE (executed as Phase 4/4A; script editor in Phase 7)
- hook / commentary / ending ✅ (roles hook/context/commentary/payoff/ending)
- timing ✅ (deterministic word-count WPM timing)
- script editor ✅ (executed as Phase 7 `edit-script`)
- prompt versioning ✅ (`moment-narration/generate` v1)
- provenance ✅ (provider/model/prompt recorded)

## Phase 8 — Piper ✅ DONE (executed as Phase 4; voice configurable)
- Ryan high ⏳ (default voice `en_US-lessac-medium`; any piper voice file)
- configurable voices ✅ · speed ✅ (`length_scale`)
- narration WAV ✅ · TTS provenance ✅ (engine/voice/params fingerprint)

## Phase 9 — Renderer ✅ DONE (executed as Phase 4)
- 1080x1920 ✅ · blurred background ✅ · centered 16:9 ✅
- audio mixing ✅ · H.264/AAC ✅ (+faststart) · renderer provenance ✅

## Phase 10 — Smart Reframing ✅ DONE (executed as Phase 5, optional/off by default)
- face tracking ✅ (bundled Haar presence — presence only, no recognition)
- subject tracking ✅ (person detector + IoU tracks)
- dynamic crop ✅ · shot-aware crop ✅ (scene-keyed keyframes)

## Phase 11 — Review + Versioning ✅ DONE (executed as Phase 7, 2026-10-29, see PHASE_7_REPORT.md / ADR-019)
- preview ✅ (native `<video>` from root-confined `/media/video`)
- score breakdown ✅ (candidate provenance + signals on the review page)
- why this Short ✅ (source moment, score breakdown, provenance)
- approve/reject ✅ (typed state machine, checklist gates, server-authoritative)
- edit/regenerate ✅ (edit-script starts at `time`; regenerate folds feedback
  into `requirements.custom_instruction`)
- versions ✅ (one `shorts` row per version, `meta.version` lineage,
  `is_publishable()` computed)

## Phase 12 — Offline AI ✅ DONE (executed as Phase 10, 2026-10-07, see PHASE_10_REPORT.md / ADR-022)
- export AI job ✅ (ai_job ZIP, no source video, manifest + checksums)
- removable-media workflow ✅ (two-computer air-gapped, ssf-ai-worker standalone)
- import AI result ✅ (ai_result ZIP, 18 security defences, source fingerprint binding)
- offline validation ✅ (prompt version check, capability declarations, idempotent)

## Phase 13 — OpenShorts Provider ✅ DONE (executed as Phase 9, 2026-10-07, see PHASE_9_REPORT.md / ADR-021)
- optional provider ✅ (`SSF_OPENSHORTS_ENABLED=false` default; typed Protocol + fake)
- self-hosted/legitimate clean output ✅ (public HTTP surface only, contracts
  verified against `references/openshorts-main`; validate-before-import;
  watermarks/attribution preserved byte-identical)
- no watermark-removal functionality ✅ (no strip/edit/re-encode path exists)

## Phase 14 — YouTube ✅ DONE (OAuth/metadata/upload/retry executed as Phase 8; schedule executed as Phase 9)
- OAuth ✅ (Phase 8)
- metadata ✅ (Phase 8)
- upload ✅ (Phase 8, resumable + crash recovery)
- schedule ✅ (Phase 9: private+publishAt, verified publication, version
  pinning, cancel updates YouTube too, worker polling — no external cron)
- retry ✅ (Phase 8 upload retry + Phase 9 schedule retry_wait/re-arm)
- approval gate ✅ ALREADY BUILT (Phase 7) — upload code must call
  `review.service.is_publishable()` and must not re-derive or bypass it.

## Phase 15 — Batch + Queue Hardening
- full multi-Short pipeline
- worker concurrency
- retries
- stale job recovery
- cancellation
- resumability
- storage cleanup

## Phase 16 — CLI/MCP
- CLI
- MCP server

## Phase 17 — Analytics
- upload metrics
- performance history
- filtering by source/selection features
- no unsupported causal claims

## Phase 18 — Production Hardening
- security
- cleanup
- performance
- packaging
- documentation
- recovery testing
- reproducibility testing

## Phase 19 — Autonomous Folder-to-Channel Autopilot Pipeline
- **Phase 1: Multi-Type Recipe Generator & Autonomous Scanner** ✅ DONE
  - Numerical natural sorting (`Ep 1`, `Ep 2`, `Ep 10`)
  - Multi-format short recipe creation (Hindi Recaps, English Recaps, Action Moments, Comedy Clips, Punchlines)
  - Sequential single-episode batch orchestrator
- **Phase 2: Daily Target Scheduler & Offline Catch-Up Engine** ✅ DONE
  - `PublishingSlotConfig` (3 Shorts/day, 09:30, 14:30, 19:30, timezone, organic jitter)
  - Multi-bucket language and type interleaving
  - YouTube `status.publishAt` cloud scheduling
  - Offline server startup catch-up recovery loop
- **Phase 3: Autopilot API Endpoints & Ingestion Integration** ✅ DONE
  - `POST /autopilot/scan`
  - `POST /autopilot/start`
  - `GET /autopilot/status`
  - `POST /autopilot/catchup`
  - `GET /autopilot/calendar`
- **Phase 4: Autopilot Web UI Dashboard** ✅ DONE
  - Folder selector and scan summary
  - Channel recipe customizer (intro/outro skips, multi-type checkboxes with counters)
  - Smart publishing controls (3 Shorts/day target, peak slots, timezone, playlist)
  - Real-time pipeline monitor and interactive publishing calendar
  - Manual daily catch-up check action button



