# Project Status

## Current Phase
Phase 2 — Source Ingestion + Media Intelligence (COMPLETE)

## Current Task
None. Phase 2 finished and verified 2026-10-05. Phase 3 NOT started —
awaiting explicit instruction (per Phase 2 boundary: STOP after Phase 2).

## Status
PHASE 2 COMPLETE. Source ingestion (hash dedupe, immutable copy), FFmpeg
service, audio extraction, faster-whisper transcription (CPU int8),
PySceneDetect scene detection, five-stage resumable pipeline, Phase 2 API,
Projects UI wiring, and 112 tests are in place and verified. Details:
`PHASE_2_REPORT.md`.

## Completed Phases
- Phase 0 — Repository Inspection
- Phase 1 — Foundation + Persistent State
- Phase 2 — Source Ingestion + Media Intelligence

## Phase 2 Summary

### Architecture decisions (docs/adr/)
- ADR-013: five independent chained queue jobs
  (source.validate → source.metadata → audio.extract → transcribe →
  scene.detect), idempotency key `pipeline:{source_id}:{stage}`, artifact
  reuse via SHA-256 + config fingerprint.
- ADR-014: CPU-only media stack — faster-whisper int8, PySceneDetect
  ContentDetector, lazy heavy imports, `av>=12,<15` pin (PyAV 15+ breaks
  faster-whisper 1.2.1).

### Built
- `media/` package: `ingest` (traversal guard, full-file SHA-256, dedupe by
  content, immutable copy w/ rollback), `hashing` (sha256_file,
  stable_fingerprint), `ffmpeg` (FFmpegService: argument-array subprocesses,
  from_settings/is_available/probe/extract_audio → 16 kHz mono PCM WAV,
  atomic .part writes), `transcribe` (Transcriber protocol, lazy
  faster-whisper), `transcript` (schema v1, pydantic-validated), `scenes`
  (SceneDetector protocol, ContentDetector, schema v1).
- `pipeline/stages.py`: five handlers with cancel checks, artifact reuse,
  stage-weighted progress, `_chain` enqueue; `StageRunner` (to_thread),
  `CompositeRunner` in worker dispatches test.* vs pipeline stages.
- DB migration v2: source size, sha256 index, jobs.source_id,
  artifacts.source_id + meta_json.
- API: POST /sources/import (404/409/415), GET /sources/{id},
  POST /sources/{id}/analyze (202, idempotent), GET /sources/{id}/analysis,
  health ffmpeg_available flag.
- UI: Projects list/create + project detail (import form, media info cards,
  Start Analysis, stage status table, 2s polling).
- 49 new backend tests (112 total incl. timestamp-invariant regression tests). ruff + mypy strict (27 files) + tsc clean.

### Verified end-to-end (2026-10-05, real media)
6 s 640×480 h264+aac video with synthesized speech through full pipeline:
all 5 stages COMPLETED attempt 1, **3.1 s total wall** on CPU
(faster-whisper `base` int8, model cached). Transcript: 2 segments, en,
p=0.99, correct text. Scenes: 0 (static clip, threshold 27). 5 artifacts
registered with checksums. Not committed to git (lives in /tmp).

### Known limitations (intentional)
- `source.metadata` job output `size_bytes` = artifact JSON size (video size
  is on the source row).
- Single-worker sequential execution; claim race with 2+ workers
  (BEGIN IMMEDIATE later).
- No SSE progress streaming; UI polls every 2 s.
- Scene detection threshold tuned for real content; static synthetic clips
  yield zero scenes (correct behavior).

## Environment
Ubuntu 24.04.5, 12 cores, 22GiB RAM, NO GPU, Node v24.21.0, pnpm 12.6.0,
Python 3.12.3, FFmpeg 6.1.1, av 14.2.0, faster-whisper 1.2.1,
PySceneDetect 0.7.1.

## Next Phase
Phase 3 (candidate intelligence / dashboard per DEVELOPMENT_PLAN).
Do not start without explicit instruction.
