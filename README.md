# YouTube Shorts Factory

**YouTube Shorts Factory** is a local-first, end-to-end production studio for turning long-form videos into ready-to-publish vertical (9:16) YouTube Shorts.

Instead of manually scrubbing through hours of footage, writing scripts, recording voiceovers, timing captions, and formatting clips, YouTube Shorts Factory automates the entire pipeline on your own machine. You ingest a source video, and the system transcribes it, detects scene boundaries, extracts and scores highlight candidates, generates narration and local TTS voiceovers, renders vertical 1080×1920 videos with optional subtitles, transitions, watermarks, and thumbnails, and optionally schedules or uploads them directly to YouTube.

Everything runs locally using a **Next.js** web interface, a **FastAPI** backend, and a **SQLite-backed background worker** (`ssf-worker`), giving you full control over your media, models, and credentials—with optional cloud or local AI provider integrations (`Gemini`, `Ollama`, or any `OpenAI-compatible` endpoint).

---

## Table of Contents

- [Features](#features)
- [Prerequisites](#prerequisites)
- [Installation & Setup](#installation--setup)
- [Running the Application](#running-the-application)
- [Quick Start Workflow](#quick-start-workflow)
- [Web UI Routes](#web-ui-routes)
- [Backend API Surface](#backend-api-surface)
- [Configuration (Environment Variables)](#configuration-environment-variables)
- [Development & Quality Checks](#development--quality-checks)
- [Logs, Storage & Troubleshooting](#logs-storage--troubleshooting)

---

## Features

- **Source Ingestion & Analysis**: Probe source videos with FFmpeg/FFprobe, detect scenes via `PySceneDetect`, and transcribe audio with `faster-whisper` (default) or `Qwen3-ASR` (`qwen3-asr`).
- **Candidate Extraction & AI Evaluation**: Deterministic window/chunk/dedup candidate generation with optional AI scoring and evaluation (`none`, `mock`, `ollama`, `openai-compatible`, or `gemini`, including optional audio evaluation).
- **Narration & Text-to-Speech (TTS)**: Deterministic word-count narration timing with support for `chatterbox` (local voice cloning), `piper` (ONNX voices), `mock`, and optional RVC voice conversion (`scripts/setup-core-voice.sh`).
- **9:16 Vertical Rendering**: FFmpeg-based vertical rendering (`1080x1920` default) with configurable encoder/CRF/preset, audio mixing, motion-aware editorial transitions, branding/watermark positioning, and templates.
- **Visual Intelligence & Smart Reframing** *(opt-in)*: Motion/foreground and OpenCV Haar face detection with greedy IoU tracking and smoothed crop plans (`SSF_VISION_ENABLED`, `SSF_RENDER_FRAMING=smart`).
- **Subtitles & Thumbnails** *(opt-in)*: Deterministic ASS/SRT caption generation from narration or source transcripts, plus frame-extracted/designed thumbnail generation.
- **Autopilot & Core Batches**: Automated end-to-end workflows and batch processing.
- **YouTube Integration & Scheduling**: OAuth2 flow (with Fernet-encrypted refresh tokens at rest), resumable uploads, and publish scheduling (`fake` stub by default, `google` for live YouTube API).
- **Optional OpenShorts Provider**: Opt-in integration with a self-hosted or hosted OpenShorts HTTP service (`SSF_OPENSHORTS_ENABLED`).

---

## Prerequisites

- **Node.js** `>= 20` and **pnpm**
- **Python** `>= 3.12, < 3.13` and **uv** (recommended) or `pip`
- **FFmpeg** and **FFprobe** installed and available on `PATH` (or configured via `SSF_FFMPEG_PATH` / `SSF_FFPROBE_PATH`)
- **Linux shell utilities** (`bash`, `curl`, `lsof`, `fuser`) for the helper scripts in `scripts/`

---

## Installation & Setup

### 1. Clone and configure environment

```bash
cp .env.example .env
```

Edit `.env` to set your paths, AI provider credentials (if using `ollama`, `openai-compatible`, or `gemini`), and TTS/YouTube options. **Never commit `.env` or secret keys.**

### 2. Install Python backend dependencies

Create a Python 3.12 virtual environment at `.venv` in the repository root (used by `package.json` and `scripts/*.sh`):

```bash
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -e "backend[dev]"
```

*(PyTorch CPU wheels are configured in `backend/pyproject.toml` via the `pytorch-cpu` index.)*

### 3. Install Frontend dependencies

```bash
pnpm install
```

### 4. Voice & TTS Assets (Optional)

- **Chatterbox TTS** (default `SSF_TTS_PROVIDER=chatterbox`): Uses `runtime/voice-clones/rohan-updated.wav` by default (`SSF_CHATTERBOX_REFERENCE_AUDIO`).
- **Piper TTS**: Place `.onnx` and `.onnx.json` voice models in `runtime/piper-voices/` and set `SSF_PIPER_MODEL`.
- **Core RVC Voice** *(optional)*: To set up the RVC Caleb voice in an isolated Python 3.10 venv (`storage/rvc-venv`):
  ```bash
  bash scripts/setup-core-voice.sh /path/to/Caleb-model-directory
  ```

---

## Running the Application

### Background / Daemon Mode (Recommended)

Start all three services (`ssf-api`, `ssf-worker`, and Next.js web UI) in the background:

```bash
pnpm start:all
```

Check service health and PIDs:

```bash
pnpm status
```

Stop all services:

```bash
pnpm stop:all
```

### Interactive Single-Terminal Mode

Run all three services in the foreground (press `Ctrl+C` to stop all):

```bash
pnpm dev:all
```

### Running Services Individually

```bash
pnpm api       # Runs .venv/bin/ssf-api on http://127.0.0.1:8750
pnpm worker    # Runs .venv/bin/ssf-worker
pnpm web       # Runs Next.js dev server on http://localhost:3000
```

### Service Endpoints

- **Web UI**: `http://localhost:3000`
- **Backend API**: `http://127.0.0.1:8750`
- **OpenAPI / Swagger Docs**: `http://127.0.0.1:8750/docs`
- **Health Check**: `http://127.0.0.1:8750/health`

---

## Quick Start Workflow

1. **Configure Providers (Optional)**: Open `http://localhost:3000/settings` (or `/ai`) to verify or override AI, TTS, subtitle, and rendering settings without restarting services.
2. **Start a Video**:
   - **Autopilot (`/`)**: Drop in a source video to run the automated pipeline end-to-end.
   - **Manual Pipeline (`/projects`)**: Create a project, upload a source video, and trigger probing, scene detection, and transcription.
3. **Monitor Progress (`/jobs`)**: Track background worker jobs (`ssf-worker`) as analysis, candidate extraction, TTS, and rendering run.
4. **Review & Customize (`/candidates` & `/shorts`)**: Inspect scored highlight candidates, generate Shorts, adjust subtitles, metadata, watermarks, or timeline sections, and download or publish to YouTube.

---

## Web UI Routes

| Route | Purpose |
| :--- | :--- |
| `/` & `/autopilot` | Autopilot workspace for automated end-to-end Shorts creation |
| `/projects` | Manage projects and upload/ingest source videos |
| `/candidates` | Review and score extracted clip candidates |
| `/shorts` | Inspect generated Shorts, edit metadata/subtitles/timelines, and export |
| `/jobs` | Monitor background worker queue and job statuses |
| `/ai` | Configure and inspect AI providers and models |
| `/settings` | View and update runtime `SSF_*` settings |

---

## Backend API Surface

All API routers are mounted in `backend/src/shorts_factory/api/main.py` and documented interactively at `/docs`:

- `/projects` — Project CRUD and management
- `/sources` — Source video upload, probing, and analysis triggers
- `/jobs` — Job queue inspection and cancellation
- `/candidate-runs` & `/candidates` — Candidate generation runs and candidate review
- `/shorts` — Short generation, rendering, metadata, subtitles, and downloads
- `/autopilot` — Autopilot workflows
- `/core` — Core batch workflows
- `/ai` — AI provider status, model listing, and evaluation
- `/vision` — Visual intelligence & smart reframing analysis
- `/templates`, `/transitions`, `/branding` — Render templates, transition assets, and watermark/branding configs
- `/storage` — Storage layout and media management
- `/settings` — Runtime settings inspection and DB overrides

---

## Configuration (Environment Variables)

All settings use the `SSF_` prefix and are defined in `backend/src/shorts_factory/config.py` (see `.env.example` for full defaults and comments). Many settings can also be overridden at runtime via the `/settings` UI (persisted in SQLite).

| Group | Key Variables | Description |
| :--- | :--- | :--- |
| **App & Paths** | `SSF_APP_ENV`, `SSF_LOG_LEVEL`, `SSF_DB_PATH`, `SSF_MEDIA_ROOT`, `SSF_TEMP_DIR` | Environment mode, logging level, SQLite DB, and storage paths |
| **API & Worker** | `SSF_API_HOST`, `SSF_API_PORT`, `SSF_API_CORS_ORIGINS`, `SSF_WORKER_ID`, `SSF_WORKER_POLL_INTERVAL_S`, `SSF_WORKER_MAX_CONCURRENCY`, `SSF_JOB_DEFAULT_MAX_ATTEMPTS` | API bind address (`127.0.0.1:8750`), CORS origins (`http://localhost:3000`), and worker polling/concurrency |
| **AI Provider** | `SSF_AI_PROVIDER`, `SSF_AI_MODEL`, `SSF_AI_BASE_URL`, `SSF_AI_API_KEY`, `SSF_AI_MAX_RETRIES`, `SSF_AI_EVAL_BATCH_SIZE`, `SSF_AI_EVAL_AUDIO_ENABLED` | `none` \| `mock` \| `ollama` \| `openai-compatible` \| `gemini` |
| **Candidates** | `SSF_CANDIDATE_TARGET_DURATION_S`, `SSF_CANDIDATE_MIN_DURATION_S`, `SSF_CANDIDATE_MAX_DURATION_S`, `SSF_CANDIDATE_OVERLAP_S`, `SSF_CANDIDATE_DEDUP_*` | Windowing, scene snapping, and IoU/containment deduplication |
| **Media & FFmpeg** | `SSF_FFMPEG_PATH`, `SSF_FFPROBE_PATH`, `SSF_FFMPEG_TIMEOUT_S`, `SSF_FFPROBE_TIMEOUT_S` | FFmpeg/FFprobe binaries and execution timeouts |
| **Transcription** | `SSF_TRANSCRIPTION_BACKEND`, `SSF_WHISPER_MODEL`, `SSF_WHISPER_DEVICE`, `SSF_WHISPER_COMPUTE_TYPE`, `SSF_WHISPER_WORD_TIMESTAMPS`, `SSF_QWEN_ASR_MODEL`, `SSF_QWEN_ALIGNER_MODEL` | `faster-whisper` (default) or `qwen3-asr` |
| **Scene Detection** | `SSF_SCENE_THRESHOLD`, `SSF_SCENE_MIN_SCENE_LEN` | PySceneDetect `ContentDetector` parameters |
| **Narration & TTS** | `SSF_NARRATION_WORDS_PER_MINUTE`, `SSF_TTS_PROVIDER`, `SSF_CHATTERBOX_REFERENCE_AUDIO`, `SSF_PIPER_EXECUTABLE`, `SSF_PIPER_MODEL` | Narration WPM timing; TTS (`chatterbox` \| `piper` \| `mock`) |
| **Audio & Render** | `SSF_SOURCE_AUDIO_VOLUME`, `SSF_NARRATION_AUDIO_VOLUME`, `SSF_RENDER_ENCODER`, `SSF_RENDER_WIDTH`, `SSF_RENDER_HEIGHT`, `SSF_RENDER_FPS`, `SSF_RENDER_CRF`, `SSF_RENDER_PRESET` | 9:16 vertical render (`1080x1920`, 30fps, CRF 18) and audio mix |
| **Vision & Reframing** | `SSF_VISION_ENABLED`, `SSF_VISION_DETECTOR`, `SSF_RENDER_FRAMING`, `SSF_REFRAMING_*` | `none` \| `basic` \| `haar`; `centered` (default) \| `smart` |
| **Subtitles** | `SSF_CAPTIONS_ENABLED`, `SSF_CAPTION_SOURCE`, `SSF_CAPTION_FONT`, `SSF_CAPTION_FONT_SIZE`, `SSF_CAPTION_POSITION`, `SSF_CAPTION_MAX_WORDS` | Opt-in deterministic captions (`narration` \| `source`) |
| **Thumbnails** | `SSF_THUMBNAILS_ENABLED`, `SSF_THUMBNAIL_STYLE`, `SSF_THUMBNAIL_WIDTH`, `SSF_THUMBNAIL_HEIGHT`, `SSF_THUMBNAIL_HOOK_WINDOW_S` | Opt-in frame-extracted / designed thumbnails (`1280x720`) |
| **Transitions** | `SSF_TRANSITIONS_ENABLED`, `SSF_TRANSITION_INTENSITY`, `SSF_TRANSITION_MAX_ASSETS` | Motion-aware editorial transitions |
| **YouTube** | `SSF_YT_CLIENT`, `SSF_YT_CLIENT_ID`, `SSF_YT_CLIENT_SECRET`, `SSF_YT_REDIRECT_URI`, `SSF_YT_TOKEN_KEY`, `SSF_YT_DEFAULT_PRIVACY`, `SSF_YT_SCHEDULE_*` | `fake` (default) \| `google`; OAuth2 & publish scheduling |
| **OpenShorts** | `SSF_OPENSHORTS_ENABLED`, `SSF_OPENSHORTS_BASE_URL`, `SSF_OPENSHORTS_API_KEY`, `SSF_OPENSHORTS_POLL_INTERVAL_S`, `SSF_OPENSHORTS_MAX_WAIT_S` | Optional external clip-processing provider |

---

## Development & Quality Checks

### Frontend (`apps/web`)

```bash
pnpm web:typecheck    # TypeScript check (tsc --noEmit)
pnpm web:build        # Production Next.js build
```

### Backend (`backend`)

```bash
# Linting & formatting (Ruff)
.venv/bin/ruff check backend/src

# Strict type checking (Mypy)
.venv/bin/mypy backend/src

# Run test suite (Pytest)
.venv/bin/pytest backend/tests
```

---

## Logs, Storage & Troubleshooting

- **Service Logs**: `runtime/api.log`, `runtime/worker.log`, and `runtime/web.log`
- **PID Files**: `runtime/api.pid`, `runtime/worker.pid`, `runtime/web.pid`
- **Database & Media**: Stored under `storage/` (`storage/shorts_factory.db`, `storage/media/`, `storage/tmp/`, `storage/secrets/`).
- **FFmpeg not found**: Ensure `ffmpeg` and `ffprobe` are installed and on your `PATH`, or set `SSF_FFMPEG_PATH` / `SSF_FFPROBE_PATH` in `.env`.
- **Port 8750 or 3000 already in use**: Run `pnpm stop:all` to terminate lingering processes and free ports `8750` and `3000`.
- **Browser CORS / Private Network Access errors**: Ensure `SSF_API_CORS_ORIGINS` includes your frontend origin (`http://localhost:3000,http://127.0.0.1:3000` by default).
