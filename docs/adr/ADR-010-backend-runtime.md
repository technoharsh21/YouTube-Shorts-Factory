# ADR-010 — Backend runtime: Next.js UI + Python FastAPI (API + worker), no NestJS

Date: 2026-10-05
Status: Accepted

## Context

PROJECT_SPEC.md/ARCHITECTURE.md named "Next.js + NestJS backend". Phase 1 must
pick the runtime that actually hosts long-running jobs, workers, filesystem
media access, the AI provider abstraction, GPU/offline worker paths and video
processing (FFmpeg, later Whisper/TTS). The four downloaded reference
repositories (AutoClip, AI-YSG, OpenShorts, plus OpenAdsViewer analysis in the
assessment) are all Python backends (FastAPI/Flask) with a JS/React frontend.
Node tooling for the core pipeline work (transcription, TTS, FFmpeg
scripting, ML provider SDKs) is materially weaker than Python's.

## Options considered

1. **Next.js full-stack** (API routes do everything): no separate worker
   story; long CPU-bound FFmpeg/ML jobs inside the web server process; bad fit.
2. **Next.js + NestJS**: NestJS would own the job queue/worker and API. The AI
   pipeline (Whisper/TTS/rendering orchestration, provider SDKs) would then
   either be re-implemented in TypeScript or NestJS would become a wrapper
   around Python subprocesses — duplicated backend, two languages' worth of
   glue. Rejected: NestJS only because it is familiar is exactly the failure
   mode the Phase 1 instructions forbid.
3. **Next.js + Python FastAPI** (chosen): thin Next.js UI calls a Python
   FastAPI app; a separate Python worker process consumes the persistent job
   queue. One backend language owns API, queue, worker, storage, FFmpeg and
   all later AI integration. Matches every reference architecture.

## Decision

Option 3. `apps/web` (Next.js) is a UI shell only. `backend/` (Python 3.12)
exposes two entrypoints: `ssf-api` (FastAPI, localhost-bound) and `ssf-worker`
(persistent job executor). The API process never executes pipeline jobs.

## Consequences

- Single language for all pipeline logic; Phase 2+ deps (openai, faster-whisper
  etc.) install once.
- Two backend processes to run locally (documented in README).
- NestJS/TypeScript backend code will never be written; ARCHITECTURE.md's
  NestJS references are superseded by this ADR.
- The web shell stays trivially swappable; contract is the JSON HTTP API.
