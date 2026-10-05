# Project Assessment — Phase 0

## Source of Truth

This document reflects only verified findings from repository inspection.
Claims without file/command evidence are marked [UNVERIFIED].

## 1. Current Repository State

### 1.1 What exists

Documentation-only repository. Zero application code. Zero tests.

**Project docs (all read):**
- `AGENTS.md` — agent instructions, development rules, content/legal boundaries
- `PROJECT_SPEC.md` — full product specification (685 lines), 31 sections
- `ARCHITECTURE.md` — target architecture diagram + monorepo layout
- `DEVELOPMENT_PLAN.md` — 18 phases (Phase 0–18)
- `REPOSITORY_REFERENCES.md` — 4 reference repos with study goals + reuse policy
- `PROJECT_STATUS.md` — Phase 0 in progress, detailed inspection notes
- `DECISIONS.md` — 9 ADRs (local-first, provider abstraction, offline AI, OpenShorts optional, FS media, persistent job queue, full provenance, versioned prompts, human publish approval)
- `IMPLEMENTATION_NOTES.md` — baseline and desired behaviors
- `KNOWN_ISSUES.md` — empty (no issues recorded)
- `AI_CONTEXT.md` — product pipeline, modes, offline AI, key stack, critical architecture
- `PROVENANCE.md` — minimum provenance fields specification
- `PROMPT_REGISTRY.md` — prompt versioning approach
- `QUALITY_MODEL.md` — multi-signal quality scoring approach
- `CHANGELOG.md` — initial specification entry only
- `QWEN_START_PROMPT.md` — agent startup instructions (Phase 0 task list)

**Extra file found at root:**
- `highlight_v1.txt` — prompt fragment (3 lines), purpose unclear, not referenced in any doc

**Reference repositories (3 of 4 downloaded, PurffleShorts absent):**
- `references/openshorts-main/` — 14,577 lines of Python + React dashboard
- `references/autoclip-main/` — 1,862 lines of Python + FastAPI + React
- `references/AI-Youtube-Shorts-Generator-main/` — 822 lines of Python

### 1.2 Git status

Not a git repository. No `.git` directory. PROJECT_STATUS.md notes this.

**Action required:** Initialize git before Phase 1.

### 1.3 What is missing

Everything. No:
- monorepo structure
- Next.js/NestJS/Python code
- database schema or connection
- job queue
- media processing pipeline
- UI shell
- API endpoints
- AI provider integration
- TTS/rendering pipeline
- YouTube integration
- tests

---

## 2. Environment

### 2.1 Hardware/OS

| Component | Finding |
|-----------|---------|
| OS | Ubuntu 24.04.5 LTS (x86_64) |
| CPU | 12 cores |
| RAM | 22 GiB total; ~4.6 GiB available (18 GiB used) |
| Disk | 468G NVMe; 273G free on root |
| GPU | **None** — no NVIDIA driver, no CUDA, no NVENC. CPU-only. |

### 2.2 Runtimes and Tools

| Tool | Version | Status |
|------|---------|--------|
| Node.js | v24.21.0 | available |
| npm | 11.19.0 | available |
| pnpm | 12.6.0 | available |
| Python | 3.12.3 | available |
| pip | 24.0 | available |
| FFmpeg | 6.1.1-3ubuntu5 | available; NVENC encoders compiled in |
| Docker | 29.8.2 | available |
| PostgreSQL server | 17 (cluster `17/main`, online, port 5432) | running |
| psql client | 18.6 | available |

### 2.3 Python Packages

| Package | Installed |
|---------|-----------|
| opencv-python-headless | 5.0.0.93 |
| pydantic | 2.13.4 |
| numpy | yes |
| faster-whisper | **NO** |
| scenedetect | **NO** |
| torch | **NO** |
| ultralytics | **NO** |
| mediapipe | **NO** |
| piper | **NO** |
| espeak-ng | **NO** |
| yt-dlp | **NO** |

### 2.4 PostgreSQL

PostgreSQL 17 cluster (`17/main`) online on port 5432, peer auth on unix socket. psql client is 18.6. `sudo -u postgres` requires a password (not available non-interactively); `psql -U postgres` fails peer auth for current user. No project database created or reachable yet.

### 2.5 NVENC/GPU note

FFmpeg has NVENC encoders compiled in but no GPU driver to use them. Phase 1+ must include GPU detection: if NVIDIA absent, fall back to libx264.

---

## 3. Reference Repository Findings

### 3.1 OpenShorts (`openshorts-main`)

**License:** MIT for all code outside `cloud/` directory.
`cloud/` directory has a **separate Commercial License** — prohibits SaaS/re-sale/hosted commercial use of that directory. DO NOT reuse anything from `cloud/`.

**Architecture (key files):**
- `app.py` (4,054 lines) — FastAPI app + React serve
- `main.py` (1,584 lines) — end-to-end pipeline
- `gemini_worker.py` (548 lines) — Gemini-only AI worker
- `clip_selection.py` (202 lines) — Gemini prompt templates + clip targeting
- `transcribe_backends.py` (380 lines) — faster-whisper backend
- `reframe_v2.py` (455 lines) — face/subject tracking + vertical crop
- `mcp_server.py` (476 lines) — MCP server implementation
- `saasshorts.py` (1,491 lines) — hosted-specific logic
- `editor.py` (506 lines) — edit builder + render
- `subtitles.py` (565 lines) — subtitle rendering
- `active_speaker.py` (290 lines) — speaker detection
- `camera_inset.py` (291 lines) — layout logic
- `hooks.py` (408 lines) — pipeline hooks
- `alembic/` + `db/` — SQLAlchemy migrations

**Stack:** FastAPI, SQLAlchemy, Alembic, React dashboard, Remotion render-service, PySceneDetect, faster-whisper, YOLO (ultralytics), MediaPipe, S3, yt-dlp, Gemini-only AI.

**Reusable concepts (MIT code):**
- Word-level timestamp snapping for clip boundaries (avoids cutting mid-word)
- Transcript windowing for long videos
- Camera smoothing algorithm (SmoothedCameraman)
- SpeakerTracker + face/subject tracking for smart reframe
- Scene detection integration with clip selection
- MCP server surface for CLI/agent access
- Batch/detailed clip count targeting
- Quality probing + aesthetic verification

**NOT reusable:**
- `cloud/` directory (Commercial License)
- Gemini-only AI (our spec requires abstraction)

### 3.2 AutoClip (`autoclip-main`)

**License:** MIT

**Architecture (closest to target architecture):**
- `jobs/queue.py` (169 lines) — in-process SQLite durable FIFO queue, requeue-on-startup, cancel flags, asyncio worker
- `jobs/events.py` — SSE event broker
- `providers/base.py` (311 lines) — `LLMProvider` ABC with Ollama/OpenAI/Gemini/Anthropic
- `pipeline/runner.py` (451 lines) — stage-based `PipelineRunner`, per-stage disk artifacts → resumable
- `pipeline/highlights.py` (285 lines) — overlapping window scoring + IoU dedupe
- `pipeline/reframe/` — faces, speaker, smoothing, croppath, scenes
- `pipeline/transcribe.py` — faster-whisper integration
- `db/store.py` (393 lines) — SQLite ORM via SQLAlchemy
- `db/models.py` — Job, Clip, Source, Transcript, Export models
- `api/` — FastAPI routes for jobs, clips, sources
- `frontend/` — Vite React
- `config.py` (253 lines) — pydantic-settings

**Stack:** FastAPI, Uvicorn, SQLAlchemy/SQLite, SSE, asyncio, pydantic, keyring (secrets), yt-dlp, faster-whisper, MediaPipe, OpenCV, pysubs2 (captions), Ollama/OpenAI/Gemini/Anthropic.

**Python constraint:** `>=3.11,<3.13` (due to MediaPipe). Our Python 3.12.3 fits.

**Reusable concepts (MIT code):**
- **Job queue design** — SQLite-backed, asyncio worker, requeue interrupted on startup, cancel flag, SSE event publishing. This is the best reference for our job queue architecture.
- **Provider ABC** — clean interface (`LLMProvider` ABC + word-index-based candidates). Word indices > timestamps (avoids arithmetic errors).
- **PipelineRunner** — stage-based with disk artifacts. Each stage is idempotent/checkpointed. Resumes from last completed stage.
- **Windowed highlight detection** — 8-min windows, 60s overlap, IoU dedupe at 0.4. Produces word indices, resolves to timestamps.
- **Pydantic validation** — `ClipCandidate` with field validators, coerce types, retry-with-error loop.
- **Config via pydantic-settings** — `.env` + typed settings class.
- **secrets via keyring** — API keys stored in OS keyring, not env files.

**NOT reusable (implement independently):**
- MediaPipe-based face/speaker tracking (OK as architectural reference, not code copy)

### 3.3 AI YouTube Shorts Generator (`AI-Youtube-Shorts-Generator-main`)

**License:** MIT (Copyright 2026 Anil Chandra Naidu Matcha)

**Architecture:**
- `main.py` (73 lines) — CLI entry point
- `shorts_generator/pipeline.py` — API vs local mode dispatch
- `shorts_generator/highlights.py` (306 lines) — **most valuable file**; content-type detection, chunked transcript analysis, virality prompt with 8 ranked criteria, score-based dedupe with 50% overlap suppression, retry loop
- `shorts_generator/transcriber.py` — MuAPI-only transcription
- `shorts_generator/clipper.py` — clip cutting + vertical crop
- `shorts_generator/local/llm.py` — OpenAI/Gemini dispatch
- `shorts_generator/local/transcriber.py` — faster-whisper + SRT caching
- `shorts_generator/local/clipper.py` — FFmpeg subclip + OpenCV face-aware crop
- `shorts_generator/config.py` — pydantic settings

**Stack:** MuAPI (primary), faster-whisper (local), OpenAI/Gemini (local), FFmpeg, OpenCV.

**Reusable concepts (MIT code):**
- **Virality criteria prompt** — 8 ranked signals (hook moments, emotional peaks, opinion bombs, revelation moments, conflict/tension, quotable one-liners, story peaks, practical value). Reuse as prompt registry content with attribution.
- **Content-type + density detection** — classify transcript before scoring.
- **Chunked analysis for long videos** — 20-min chunks, 60s overlap, offset-corrected results.
- **JSON sanitization** — coerce types, skip invalid entries, retry with explicit prompt hint.
- **50% overlap dedupe** — simpler than AutoClip's IoU approach; good enough.
- **LLM function swap** — `llm_fn: Callable[[str], str]` argument makes same pipeline work with any provider.
- **SRT transcript caching** — faster-whisper output cached as SRT file, reused if source unchanged.

**NOT reusable:**
- MuAPI dependency (paid API, our spec uses Qwen/Gemini/Ollama)
- Portions derived from ViralVadoo (need independent implementation for that logic)

### 3.4 PurffleShorts (`purffle-shorts`)

**Not downloaded.** Not available for study.

---

## 4. Licensing Findings

| Repo | License | Key restrictions |
|------|---------|-----------------|
| OpenShorts | MIT (outside `cloud/`) + Commercial License (`cloud/`) | `cloud/` cannot be used commercially without separate agreement. No watermark removal/restriction bypass. |
| AutoClip | MIT | No restrictions identified. Full reuse of architecture and code patterns. |
| AI-YSG | MIT (Copyright 2026 Anil Chandra Naidu Matcha) | No restrictions. Full reuse. Note: parts derived from ViralVadoo; implement independently if uncertain. |
| PurffleShorts | Unknown | Cannot study. |

**Overall:** MIT is clean for all usable repos. OpenShorts `cloud/` is off-limits. When reusing virality prompt logic from AI-YSG, note the ViralVadoo attribution — implement that part independently if there is any doubt.

**No AGPL, no copyleft, no incompatible licenses found.**

---

## 5. Architectural Risks

### 5.1 GPU Absence

No NVIDIA GPU. No CUDA. All video processing is CPU-only.

**Risk:** Rendering (FFmpeg + face detection) will be slow on CPU. Whisper large models will be slow. Face tracking (MediaPipe/YOLO) will be slow without GPU acceleration.

**Mitigation:**
- Use CPU-optimized Whisper model (tiny/base/small) for Phase 1
- FFmpeg libx264 is CPU-based; acceptable for development
- Phase 10+ (smart reframing) may need GPU or OpenCV CPU fallback
- Document GPU upgrade path for Phase 15+

### 5.2 PostgreSQL Setup

PostgreSQL 17 server is installed and running but:
- No database created for the project
- Peer auth blocks the current user; `sudo` needs a password in this session
- No connection string defined

**Mitigation:** Phase 1 should use SQLite as primary and PostgreSQL as optional, OR configure PostgreSQL with `trust` or `md5` auth for the web-lp-044 user.

### 5.3 Python Dependencies

Many critical dependencies not installed:
- `faster-whisper` — needed for Phase 3 transcription
- `scenedetect` — needed for Phase 3 scene detection
- `piper` — needed for Phase 8 TTS
- `espeak-ng` — needed by piper
- `ultralytics` / `mediapipe` — needed for Phase 10+ tracking

**Mitigation:** Phase 1 should install the minimum set needed (faster-whisper + scenedetect first). Piper may need separate installation path.

### 5.4 Not a Git Repository

No version control. No ability to branch, commit, or track changes.

**Risk:** No rollback, no history, no collaboration.

**Mitigation:** Phase 1 must initialize git and create initial commit.

---

## 6. Proposed Final Architecture

Based on spec + reference analysis, architecture is sound. Refinements:

### 6.1 Job Queue Architecture

**Adopt AutoClip's SQLite-as-queue pattern** as starting point for Phase 1:

```
┌─────────────────────────────────────────────────┐
│  JobQueue (asyncio worker, one at a time)       │
│  - jobs stored in SQLite (SQLAlchemy)             │
│  - requeue interrupted on startup                 │
│  - cancel via flag in DB                          │
│  - SSE event broker                              │
└─────────────────────────────────────────────────┘
         │
         ▼
┌─────────────────────────────────────────────────┐
│  PipelineRunner (stage-based)                     │
│  - each stage writes to disk                     │
│  - resume from last completed stage               │
│  - per-stage weights for progress                │
└─────────────────────────────────────────────────┘
```

**States:** PENDING → RUNNING → COMPLETED / FAILED / CANCELLED / RETRYING

**Migrate to PostgreSQL** for production multi-worker scaling (Phase 15+). SQLite is sufficient for Phase 1–14 single-worker.

### 6.2 AI Provider Architecture

**Adopt AutoClip's `LLMProvider` ABC pattern:**

```python
class LLMProvider(ABC):
    async def detect_highlights(windows: list[TranscriptWindow]) -> list[ClipCandidate]: ...
```

**Providers to implement:**
1. Qwen/Webelight (primary)
2. Gemini
3. Ollama (local)
4. OpenAI-compatible

**Key insight from AI-YSG:** Use word indices (not timestamps) in the interface. Timing looked up from measured word timestamps — models are bad at arithmetic.

### 6.3 Prompt Registry

**Structure:**
```
prompts/
  moment-selection/
    v001.md  ← initial virality prompt (inspired by AI-YSG, adapted)
    v002.md  ← as improved
  narration/
    v001.md
  metadata/
    v001.md
```

**Versioning:** Each AI request stores `{prompt_name, prompt_version, provider, model}` in provenance.

### 6.4 Quality Scoring

**Adopt AI-YSG's multi-signal approach + AutoClip's IoU dedupe:**

```
final_score =
  hook_strength     (weight: configurable)
  + visual_interest  (weight: configurable)
  + audio_clarity    (weight: configurable)
  + context_completeness
  + novelty
  + narration_fit
  + duration_fit
  - duplicate_penalty (IoU-based overlap)
```

Three separate concepts always tracked: AI confidence, deterministic signals, final ranking.

### 6.5 Storage Architecture

```
/storage/
  projects/
    {project_id}/
      source/
        {video_id}/
          video.mp4
          sha256.txt
      analysis/
        {video_id}/
          transcript.json
          scenes.json
          candidates.json
      shorts/
        {short_id}/
          versions/
          current/
          render.mp4
          provenance.json
  jobs/
    {job_id}/
      stage artifacts...
  temp/
  output/
```

SQLite for: projects, jobs, candidates, shorts metadata, users/settings.
Filesystem for: video, audio, frames, renders.

### 6.6 Provenance Chain

```
Source Video → SHA-256 → Scene(s) → Transcript Segments → Candidate
  → AI Job (prompt version, provider, model)
  → Script (version) → TTS (voice, WAV) → Render (version, FFmpeg)
  → Review Decision → YouTube Publication
```

---

## 7. What's Already Defined vs. What Needs Decisions

### Already Defined (do not change)
- Monorepo structure (`apps/web`, `apps/api`, `workers/video-worker`, `packages/shared`, `python/`)
- Provider interface (`analyzeCandidates`, `generateNarration`, `generateMetadata`)
- Job states (PENDING/RUNNING/COMPLETED/FAILED/CANCELLED/RETRYING)
- Piper voice: `en_US-ryan-high`
- Render: 1080x1920, blurred 9:16, centered 16:9
- Virality criteria (8 signals from AI-YSG)
- Word-index approach for clip boundaries
- Content-type + density pre-classification

### Needs Decisions in Phase 1
1. **Database:** SQLite-first vs PostgreSQL-first? (recommend SQLite for Phase 1 simplicity)
2. **Next.js vs plain React:** NestJS API layer implies Next.js API routes redundant. Recommend: Next.js app (fullstack) or Next.js frontend + FastAPI backend. Our spec says both — resolve.
3. **Single-worker vs multi-worker:** Phase 1 single-worker (AutoClip-style) is sufficient.
4. **YouTube OAuth:** Which library? `google-auth-library` (Node) vs `googleapys` (Python)?
5. **TTS path:** Piper requires espeak-ng + Piper model download. Piper-tts Python package vs Node wrapper?

---

## 8. Phase 1 Implementation Plan

Based on DEVELOPMENT_PLAN.md Phase 1 + architecture refinement above.

### 8.1 Foundation

1. **Initialize git** — `git init`, initial commit of existing docs
2. **Create monorepo structure** — `apps/`, `workers/`, `packages/`, `python/`, `prompts/`, `storage/`
3. **Install Phase 1 Python deps** — `pip install faster-whisper scenedetect pydantic pydantic-settings sqlalchemy aiosqlite`
4. **Install Phase 1 Node deps** — Next.js, React, pnpm workspaces

### 8.2 Core Models

5. **Project model** — `packages/types/src/models.ts` + `python/models.py`
   - Project: id, name, created_at, updated_at, settings
   - Source: id, project_id, path, sha256, duration, metadata

6. **Job model** — `packages/types/src/job.ts` + `python/jobs.py`
   - Job: id, type, status, project_id, input_refs, output_refs, progress, attempt, worker_id, timestamps, error, idempotency_key
   - States: PENDING, RUNNING, COMPLETED, FAILED, CANCELLED, RETRYING

7. **Database layer** — SQLite-first using SQLAlchemy + Alembic
   - `jobs/` table, `projects/` table, `sources/` table
   - Async support via aiosqlite

### 8.3 Job Queue

8. **JobQueue class** — asyncio worker, requeue-on-startup, cancel flags, SSE events
   - Based on AutoClip's `jobs/queue.py` (MIT — reference implementation)
   - Single job at a time for Phase 1

9. **PipelineRunner** — stage-based, disk artifacts, resumable
   - Based on AutoClip's `pipeline/runner.py` (MIT — reference implementation)
   - Stages: ANALYZE → CANDIDATES → AI_SELECT → SCRIPT → TTS → RENDER → REVIEW

### 8.4 API + UI Shell

10. **Next.js app** — minimal shell with project CRUD pages
11. **API routes** — project create/read/update/delete, job enqueue, job status
12. **Basic UI** — project list, project detail, job progress display
13. **SSE** — real-time job progress streaming

### 8.5 Prompt Registry

14. **Directory structure** — `prompts/moment-selection/v001.md`
15. **Initial virality prompt** — based on AI-YSG's 8-criteria approach, adapted for our requirements
16. **Prompt loader** — reads versioned prompts, validates existence

### 8.6 Configuration

17. **`.env.example`** — all required env vars with placeholders
18. **Config class** — pydantic-settings, reads `.env`

### 8.7 Documentation

19. **Update DECISIONS.md** — record Phase 1 decisions (DB choice, UI framework, etc.)
20. **Update PROJECT_STATUS.md** — Phase 0 complete, Phase 1 in progress

---

## 9. Architectural Risks Summary

| Risk | Severity | Mitigation |
|------|----------|------------|
| No GPU → slow CPU processing | High | Use small Whisper model; document upgrade path |
| No git → no version control | High | Initialize git in Phase 1 step 1 |
| PostgreSQL peer auth blocks DB access | Medium | Use SQLite for Phase 1; configure PostgreSQL for Phase 15+ |
| Missing Python deps (whisper, scenedetect) | Medium | Install in Phase 1 step 3 |
| Phase 1 scope creep | Medium | Stick to 20 sub-tasks; do not add features |
| OpenShorts cloud/ misreuse | Low | Already identified; DO NOT touch cloud/ directory |
| Virality prompt IP concern | Low | Implement independently; use AI-YSG as structure reference only |

---

## 10. Dependency Risks

| Dependency | Risk | Status |
|-----------|------|--------|
| faster-whisper | model download + CPU performance | Phase 1 install; OK |
| scenedetect | stable, pure Python | Phase 1 install; OK |
| piper + espeak-ng | complex install | Phase 8; investigate install script |
| pnpm workspaces | npm/pnpm conflict | Use pnpm only |
| Next.js + NestJS overlap | architectural confusion | Resolve in Phase 1 decision |

---

## 11. Files Created/Modified This Session

### Created
- `PROJECT_ASSESSMENT.md` — this document

### Modified
- `PROJECT_STATUS.md` — Phase 0 completed (to be updated after this document is written)

### No application code created (as instructed)

---

*Assessment generated: Phase 0 — Repository Inspection*
*Next: await instruction to begin Phase 1*
