# Development Plan

Work strictly in phases. Stop after each phase and wait for the next instruction.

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
- representative frames ⏳ (next)
- candidate engine ⏳ (next — NOT started, per STOP-after-Phase-2 boundary)
- extensible visual/audio intelligence ⏳

## Phase 4 — Candidate Dashboard
- candidate list
- transcript
- timestamps
- frames
- filtering
- candidate quality signals

## Phase 5 — AI Provider Layer
- provider interface
- Qwen/Webelight
- Gemini
- Ollama
- OpenAI-compatible
- provider configuration

## Phase 6 — AI Selection + Validation
- user requirements
- candidate analysis
- ranking
- deterministic deduplication
- schema validation
- retry/failure handling
- quality model

## Phase 7 — Narration
- hook
- commentary
- ending
- timing
- script editor
- prompt versioning
- provenance

## Phase 8 — Piper
- Ryan high
- configurable voices
- speed
- narration WAV
- TTS provenance

## Phase 9 — Renderer
- 1080x1920
- blurred background
- centered 16:9
- audio mixing
- H.264/AAC
- renderer version/provenance

## Phase 10 — Smart Reframing
- face tracking
- subject tracking
- dynamic crop
- shot-aware crop

## Phase 11 — Review + Versioning
- preview
- score breakdown
- why this Short
- approve/reject
- edit/regenerate
- versions

## Phase 12 — Offline AI
- export AI job
- manifest/checksums
- import AI result
- removable-media workflow
- offline validation

## Phase 13 — OpenShorts Provider
- optional provider
- self-hosted/legitimate clean output
- no watermark-removal functionality

## Phase 14 — YouTube
- OAuth
- metadata
- upload
- schedule
- retry
- approval gate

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
