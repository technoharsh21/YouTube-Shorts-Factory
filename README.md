# YouTube Shorts Factory

Local-first pipeline: long videos → analysis → candidate moments → AI
selection → narration → TTS → vertical render → review → YouTube.
UI: Next.js. Backend: Python FastAPI API + persistent-queue worker.
Status: Phase 1 foundation complete — see `PROJECT_STATUS.md`,
`ARCHITECTURE.md`, `docs/adr/`.

## Requirements

- Python 3.12, Node ≥ 20 + pnpm, FFmpeg (Phase 2+). No GPU required for the
  current phases.

## Setup

```bash
# Python venv (repo root)
python3.12 -m venv .venv
.venv/bin/pip install -e "backend[dev]"

# Web app
pnpm install

# Config (optional — defaults work out of the box)
cp .env.example .env   # edit values; never commit .env
```

## Run (three processes)

```bash
# 1. Database + storage initialize automatically on first start.
# 2. API (http://127.0.0.1:8750, docs at /docs)
.venv/bin/ssf-api

# 3. Worker (claims jobs from the persistent queue)
.venv/bin/ssf-worker        # SSF_WORKER_ID env var names it

# 4. Web UI (http://localhost:3000)
pnpm web
```

Jobs prove the queue: `curl -X POST localhost:8750/jobs/ -H 'content-type: application/json' -d '{"type":"test.echo","input_data":{"msg":"hi"}}'`
Other test types: `test.fail` (retries then FAILED), `test.sleep` (seconds in
input; cancellable). Kill the worker mid-job and restart it — stale jobs are
requeued.

## Tests / lint / types

```bash
cd backend && ../.venv/bin/python -m pytest        # 60 tests
cd backend && ../.venv/bin/ruff check src tests    # lint
cd backend && ../.venv/bin/mypy src                # strict types
pnpm web:typecheck                                 # web types
```

## Layout

```text
apps/web/          Next.js UI shell (placeholders)
backend/src/shorts_factory/
  config.py logging_setup.py models.py
  db/          database.py (migrations) + repos.py
  storage/     layout.py (project file tree)
  jobs/        queue.py (persistent queue) runner.py (job contract)
  api/         FastAPI app + routes
  worker/      worker process
backend/tests/     pytest suite (tmp_path only)
prompts/           versioned AI prompt registry (empty until Phase 3)
docs/adr/          architecture decision records
references/        third-party repos — read-only, NOT vendored code
```
