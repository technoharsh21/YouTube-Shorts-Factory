# YouTube Shorts Factory

Local-first pipeline: long videos → analysis (transcript + scenes) → candidate
moments → AI evaluation → selection → **original AI narration** → TTS →
captions → thumbnail → vertical 9:16 render → validation → human review →
approved final MP4 (saved locally). Download approved shorts, publish them
yourself, then mark them Published in Autopilot.

YouTube OAuth/upload/scheduling and the separate Offline AI package workflow
have been retired. Local AI/TTS rendering and the configured AI providers remain.

UI: Next.js. Backend: FastAPI API + persistent-queue worker. SQLite (WAL).
Source/render media is stored locally; configured AI providers receive the
transcript excerpts and, when enabled, selected frames needed for analysis.

Status: Phase Core complete — the full local flow produces a real, playable,
validated 1080x1920 MP4. See `PHASE_CORE_LOCAL_E2E_REPORT.md`,
`PROJECT_STATUS.md`, `ARCHITECTURE.md`, `docs/adr/`.

## Requirements

- Python 3.12, Node ≥ 20 + pnpm
- FFmpeg + ffprobe on PATH (`ffmpeg -version`)
- No GPU required (CPU int8 Whisper, CPU x264 rendering)

## Setup

```bash
# Python venv — the ONLY supported way to install backend deps (no pip in .venv):
uv venv .venv --python 3.12                       # or: python3.12 -m venv .venv
uv pip install --python .venv/bin/python -e "backend[dev]"

# Piper TTS (offline neural voice) + voice model
uv pip install --python .venv/bin/python piper-tts
python -m piper.download_voices en_US-lessac-medium \
    --data-dir runtime/piper-voices        # writes runtime/piper-voices/en_US-lessac-medium.onnx
# in .env: SSF_TTS_PROVIDER=piper
#          SSF_PIPER_EXECUTABLE=<venv>/bin/piper   (bare "piper" works if it is on PATH)
#          SSF_PIPER_MODEL=runtime/piper-voices/en_US-lessac-medium.onnx

# faster-whisper model: downloaded automatically to the HuggingFace cache on
# first analysis (SSF_WHISPER_MODEL=base by default), or pre-seed it and set
# SSF_WHISPER_MODEL_DIR.

# Web app
pnpm install

# Config (copy, then edit — .env is gitignored, never commit it)
cp .env.example .env
```

Dependency note: `av==14.2.0` is pinned in `backend/pyproject.toml` — PyAV
14.3+ ships no cp312 wheels and breaks fresh installs (source build fails on
pkg-config/FFmpeg headers). Do not bump it casually.

## AI provider (hosted Qwen-compatible gateway)

The pipeline uses ONE routed AI abstraction (Phase 13 `AIRouter`) —
`qwen` / `webelight` / `openai-compatible` all resolve to the
OpenAI-compatible streaming provider. No provider is hard-coded in code, and
production never silently falls back to Mock: the provider name and model are
recorded in every short's provenance.

```ini
# .env
SSF_AI_PROVIDER=qwen
SSF_AI_BASE_URL=https://ai-gateway-api.webelight.co.in/openai/v1   # OpenAI-compatible path (NOT /anthropic)
SSF_AI_MODEL=<model name on your gateway>
SSF_AI_API_KEY=<your gateway key>            # secret — never logged, never committed
SSF_AI_FALLBACK_ENABLED=true                 # Phase 13 deterministic fallback chains
```

Check it from the UI (`/settings` → AI health) or:

```bash
curl -s localhost:8750/ai/health
```

`SSF_AI_PROVIDER=mock` exists for tests only; `/ai/health` and provenance make
the active provider explicit.

## Run (three processes)

### One-Command Unified Startup (Recommended)
```bash
pnpm start:all             # Starts API, Worker, and Web UI as background daemons
pnpm status                # Checks health and PIDs of all three services
pnpm stop:all              # Gracefully stops all three services
```
Or for interactive foreground development in a single terminal (Ctrl+C stops all):
```bash
pnpm dev:all
```

### Manual Individual Commands
```bash
.venv/bin/ssf-api          # http://127.0.0.1:8750  (docs at /docs)
.venv/bin/ssf-worker       # claims jobs from the persistent queue
pnpm web                   # UI at http://localhost:3000
```

## Using the Short Factory (the real flow)

Current creator defaults: English-dubbed cartoons/anime, 30–60-second main
discovery range, 50-second story recaps and shorter promotional teasers. The
wizard offers narrated moments, original-dialogue clips, full-story recaps,
multi-part series and mixed packs. Hindi variants are optional. Series retain
part context; narration matches the scene's emotion. Packs report shortages
when there are too few distinct scenes instead of filling with duplicates.

Latest verified fixes and existing-episode review: `docs/AUDIT_FIX_PROGRESS.md`.

1. UI → **New project** → **Import video** (pick a local file; it is copied
   into `storage/media/projects/<id>/` — originals are never modified).
2. Click **Analyze**: validate → metadata → audio extract → faster-whisper
   transcript → PySceneDetect scenes. Progress is live in the UI.
3. **Find candidate moments**: set count / min-max duration / topic / tone.
   The configured AI provider scores and ranks every candidate.
4. **Create Shorts** (batch): pick the run, request N shorts. Each short runs
   narrate → time → TTS → compose → caption → thumbnail → render → validate.
5. **Review** the short (preview plays in the UI): start review, tick the
   checklist, **Approve**. Approval is server-enforced — critical checklist
   items must be true.
6. **Download / open the MP4**: on the short page use *Open Video* or
   *Download MP4*. When a thumbnail exists, *Download Thumbnail* is shown
   beside it. Both files use path-confined media endpoints:
   `GET /shorts/{id}/media/video?download=1` and
   `GET /shorts/{id}/media/thumbnail?download=1`.

Where artifacts live:

| What | Path |
|---|---|
| Final MP4 | `storage/media/projects/<project>/renders/short_<id>.mp4` |
| Narration WAV, captions (`.ass`/`.srt`), thumbnail | under `storage/media/projects/<project>/` |
| Database | `storage/shorts_factory.db` (SQLite, WAL) |

Thumbnail generation is local and disabled by default. Set
`SSF_THUMBNAILS_ENABLED=true`; the default `SSF_THUMBNAIL_STYLE=designed`
combines three real frames from the completed Short with bounded title text
from an editorial hook or its narration hook. Unicode titles use a configurable
bold font and emoji render through a separate color-emoji font. Use
`SSF_THUMBNAIL_STYLE=frame` for the original single-frame behavior. No cloud
image generator or synthetic imagery is used.

Motion-aware transitions are enabled for multi-shot DirectorPlan renders. The
default balanced policy uses optional VLM action evidence plus local motion and
shot purpose, while restricting output to native FFmpeg effects. Settings also
provides a global library for creator-owned transparent WEBM/MOV overlays.
Built-ins require no asset download. This feature is for pacing, not Content ID
or copyright-matching avoidance.

## Tests / lint / types / build

```bash
cd backend && ../.venv/bin/python -m pytest            # 1345 passed, 5 skipped at last verification
~/.local/bin/ruff check backend/src backend/tests
cd backend && ../.venv/bin/python -m mypy --strict src
cd apps/web && npx tsc --noEmit && pnpm build
```

### Real end-to-end tests (opt-in, they hit your real provider)

```bash
cd backend
SSF_REAL_AI_E2E=1 ../.venv/bin/python -m pytest tests/test_phase_core_e2e.py -v -s
```

This runs: direct real-AI narration probe (asserts original commentary, no
transcript copy), the **full real-AI pipeline** (real AI eval + real narration
+ real Piper + captions + thumbnail + render + validation + review/approve +
HTTP download), and a provider health check. Without the flag these tests
skip; the default `test_phase_core_e2e.py::test_full_local_short_factory_flow`
still exercises real FFmpeg + real Piper + real API download with mock AI.

Failure modes (AI unavailable, malformed AI JSON, TTS/FFmpeg failure, corrupt
or missing render output, cancelled jobs, duplicate/retry idempotency) are
covered in `backend/tests/test_phase_core_failure_modes.py` and the
phase-4/6/7/13 suites.

## Layout

```text
apps/web/              Next.js UI (14 routes)
backend/src/shorts_factory/
  config.py            env-driven settings (.env, SSF_ prefix)
  db/                  SQLite migrations + repositories
  storage/             project file tree layout
  jobs/                persistent queue (6-state, retries, cancel, idempotent)
  media/               FFmpeg service, ingest, faster-whisper transcriber
  candidates/          candidate generation + AI evaluation
  narration/           original-commentary generation (hosted AI, validated)
  tts/                 Piper adapter (argv-safe, offline)
  subtitles/ render/   ASS captions, RenderProfile + vertical renderer
  pipeline/            stage handlers (analysis, candidates, shorts)
  batch/               multi-short batch selection + orchestration
  review/              server-authoritative review/approval state machine
  ai/                  provider abstraction + Phase 13 AIRouter + routing
  api/ worker/         FastAPI app, routes, worker process
  youtube/             scheduling (fake client default; real client opt-in)
backend/tests/         pytest suite (tmp_path only; real FFmpeg where gated)
prompts/               versioned AI prompt registry
docs/adr/              architecture decision records
runtime/piper-voices/  offline TTS voice models
references/            third-party repos — read-only, NOT vendored code
```

## Current limitations

- Transcript-driven candidates: sources need clear speech (music-only videos
  yield few candidates). VLM semantic understanding is implemented but not
  wired into the default flow.
- YouTube upload requires real Google OAuth (opt-in; `SSF_YT_CLIENT=fake`
  exercises the full upload state machine offline).
- Offline AI worker, batch analytics, and OpenShorts post-production are
  implemented but deliberately outside the default flow.
- Rendering is CPU x264 (1080x1920@30 CRF18 `slow`); NVENC policy exists but
  falls back honestly when no GPU encoder is available.
