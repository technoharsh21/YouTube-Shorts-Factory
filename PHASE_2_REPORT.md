# Phase 2 Report — Source Ingestion + Media Intelligence

**Date**: 2026-10-05
**Status**: Complete
**Verifiers**: pytest 112 ✓ | ruff clean ✓ | mypy strict 27 files ✓ | tsc ✓ | real e2e ✓

---

## What was built

### Source ingestion (`backend/src/shorts_factory/media/ingest.py`)

- `SourceIngestor.import_source(project_id, path)`:
  - Path traversal guard; raises `PathTraversalAttemptedError`.
  - Validates path exists and is a regular file.
  - SHA-256 full-file hash via `sha256_file()`.
  - Duplicate detection: queries DB by `sha256` before copying; raises
    `DuplicateSourceError` with existing source_id.
  - Immutable copy: `shutil.copy2(src, dest)` — preserves timestamps.
  - Rollback on failure: deletes partial copy if copy fails.
  - Never stores video bytes in SQLite.
- Artifact registered with `kind="source-media"`, checksum = sha256.

### SHA-256 hashing (`backend/src/shorts_factory/media/hashing.py`)

- `sha256_file(path) -> str`: reads in 1 MiB chunks, returns hex.
- `stable_fingerprint(config: dict) -> str`: JSON-sorted deterministic
  fingerprint of any config dict — used for artifact reuse decisions.

### FFmpeg service (`backend/src/shorts_factory/media/ffmpeg.py`)

- `FFmpegService.from_settings(settings) -> FFmpegService` — reads
  `SSF_FFMPEG_PATH`, `SSF_FFPROBE_PATH`, `SSF_FFMPEG_TIMEOUT_S`,
  `SSF_FFPROBE_TIMEOUT_S`.
- `is_available() -> bool`: validates ffmpeg + ffprobe exist and are
  executable; catches `FFmpegError`/`OSError`/`SubprocessError`.
- `resolve(binary) -> Path`: raises `FFmpegError` if binary not found.
- `probe(path) -> MediaInfo`: runs ffprobe JSON, parses streams, returns
  `MediaInfo` (video/audio/container/duration/has_audio).
- `extract_audio(path, out_path) -> Path`:
  - Args as array: `["-y", "-i", input, "-vn", "-map", "0:a:0", "-f", "wav",
    "-acodec", "pcm_s16le", "-ar", "16000", "-ac", "1", output]`.
  - `.part` temp file + `os.replace` for atomic swap.
  - Graceful no-audio: ffmpeg exit 1 + "No audio" in stderr → return
    early, no artifact registered.
  - Malformed media → `FFmpegError` with ffmpeg stderr detail.

### Media info schema (`MediaInfo` in `backend/src/shorts_factory/media/ffmpeg.py`)

- `MediaInfo` dataclass: video stream (codec/width/height/fps), audio stream
  (codec/sample_rate/channels), container_format, duration_s, has_audio.
- `to_dict()` fully JSON-serializable; stored on `source_videos.media_info`.

### Audio extraction (`FFmpegService.extract_audio` + `handle_audio_extract`)

- 16 kHz mono PCM s16le WAV under `analysis/audio/`, atomic
  `.part` + `os.replace` write.
- No-audio sources: artifact registered with `meta.skipped=true`, pipeline
  continues (transcribe/scene stages record their own skip).
- Artifact `kind="audio-extract"` with sample_rate in meta.

### Transcription (`backend/src/shorts_factory/media/transcribe.py`)

- `Transcriber` Protocol + `FasterWhisperTranscriber` (lazy model load).
- CPU int8 default; configurable via `SSF_WHISPER_MODEL/DEVICE/COMPUTE_TYPE/
  LANGUAGE/WORD_TIMESTAMPS`.
- `build_transcript_document()` normalizes raw result into validated
  `TranscriptDocument` (pydantic, own schema) before persistence.

### Transcript schema (`backend/src/shorts_factory/media/transcript.py`)

- `TranscriptDocument` v2: source_sha256, language, language_probability,
  source_duration_s, model/device/compute_type/word_timestamps/configured_language,
  created_at, segments (id/start/end/text/words). Full round-trip via
  `to_json_dict()` / `model_validate`.
- Never validates audio content — only structural schema + timestamp
  invariants (schema v2 — see 'Transcript overshoot' below).

### Scene detection (`backend/src/shorts_factory/media/scenes.py`)

- `SceneDetector` Protocol + `PySceneDetectDetector`.
- `ContentDetector` (threshold=27.0, min_scene_len=15, both configurable via
  env). Lazy scenedetect import.
- `build_scenes_document()` → `SceneListDocument` v1: scenes
  (id/start/end/start_frame/end_frame/duration), detector/threshold/min_scene_len,
  frame_rate, source_duration_s.

### Artifacts (Phase 1 `artifacts` table + `ArtifactRepository`)

- Every stage registers a DB artifact: kind, absolute path, SHA-256 checksum,
  size, `meta_json` (stage name + config fingerprint + stage-specific meta).
- Kind map: source-media, media-metadata, audio-extract, transcript,
  scene-list.
- `ArtifactRepository.list_for_source(source_id)` added for the API.

### Pipeline (`backend/src/shorts_factory/pipeline/stages.py`)

Five handlers: `handle_validate`, `handle_metadata`, `handle_audio_extract`,
`handle_transcribe`, `handle_scene_detect`.

Each handler:
- Checks `queue.is_cancelled(job.id)` → raises `JobCancelledError`.
- Checks for reusable artifact (sha match + fingerprint match) → skips if clean.
- Does work via `asyncio.to_thread` (blocking off the event loop).
- On success: calls `queue.complete_job()` + `_chain()` to enqueue next stage.
- On failure: calls `queue.fail_job()` (up to `PIPELINE_MAX_ATTEMPTS=2`).

`StageRunner` orchestrates; `CompositeRunner` dispatches `test.*` → TestRunner,
`pipeline:…` → StageRunner.

`enqueue_analysis(queue, source_id, project_id) -> Job`: idempotent via the
existing source+stage key. On `ValueError` (key conflict), falls back to
returning the existing source.validate job.

### Progress tracking

`analysis_progress(source_id, db) -> float | None`: walks `latest_jobs_for_source`,
applies per-stage weights (validate .02, metadata .04, audio .10, transcribe .64,
scene .20). Returns `None` if no analysis started.

### API (`backend/src/shorts_factory/api/routes.py`)

- `POST /sources/import` (SourceImportRequest) → 201 SourceVideoResponse.
  Errors: 404, 409 (duplicate), 415 (unsupported format).
- `GET /sources/{source_id}` → SourceVideoResponse with media_info + size_bytes.
- `POST /sources/{source_id}/analyze` → 202 {job_id, source_id, stage,
  status}. Idempotent.
- `GET /sources/{source_id}/analysis` → AnalysisStatusResponse (overall
  progress, per-stage list with status/result/artifacts).
- `GET /health` gains `ffmpeg_available: bool | None`.

### DB migration v2

- `source_videos.size_bytes INTEGER`.
- Unique index on `source_videos(sha256)`.
- `jobs.source_id TEXT`.
- `artifacts.source_id TEXT, meta_json TEXT`.

### UI wiring (`apps/web/src/app/projects/[id]/`)

- Project detail: import form (path input → POST /sources/import), source
  cards with media info, Start Analysis button, stage status table with
  progress bars, artifact list. 2 s polling while jobs are PENDING/RUNNING.

---

## Real local test results

**Video**: `/tmp/ssf-real-test/real-test.mp4` — 6 s, 640×480, H.264 + AAC,
1,785,041 bytes, sha256 `596cdeee…`

**Environment**: CPU-only (no GPU), av 14.2.0, faster-whisper 1.2.1

| Stage | Status | Attempt | Wall time |
|---|---|---|---|
| source.validate | COMPLETED | 1 | — |
| source.metadata | COMPLETED | 1 | — |
| audio.extract | COMPLETED | 1 | — |
| transcribe | COMPLETED | 1 | ~1.9 s (warm, model cached) |
| scene.detect | COMPLETED | 1 | ~0.1 s |

**Total pipeline**: 2.5–3.1 s end-to-end (two runs)
**Model**: `base` int8 CPU
**Transcript**: 2 segments, English, p=0.99

```
[  0.00 →   4.00] Hello there, this is a real test of the transcription pipeline.
[  4.00 →   5.95] The quick brown fox jumps over the...
```

**Scenes**: 0 detected (static test video, threshold 27.0)

### Transcript overshoot — investigation + fix

The first e2e persisted a final segment `4.00 → 8.00` on a 6 s video.
Measured facts:

| Layer | Duration |
|---|---|
| MP4 container | 6.000 s |
| h264 video stream | 6.000 s (150 frames @ 25 fps) |
| AAC audio stream | 5.952 s |
| extracted WAV | 5.952 s |
| whisper `info.duration` | 5.952 s (correct, persisted) |
| whisper final segment end | **8.00 s** ← overshoots audio by 2.05 s |

**Cause**: faster-whisper behavior, not our media handling or
normalization. Whisper predicts timestamps from tokens and is known to
extend the final segment past the end of the audio (text also truncated:
"…over the..."). Not a container/A-V mismatch — the overshoot exceeds even
the audio duration.

**Fix** (schema v2, invariant-based, in `media/transcript.py` +
`build_transcript_document`):

- INV-1: `0 ≤ segment.start ≤ segment.end ≤ source_duration_s`
- INV-2: same bounds for word timestamps
- INV-3: `source_duration_s` = duration of the audio actually transcribed
  (`info.duration`), not the container
- End-of-audio overshoots are clamped and every adjustment counted in the
  persisted `timestamps_clamped` field (the recorded reason); segment
  *text* is never edited.
- A segment starting at/past audio end is hallucinated timing → dropped
  (counted). Ordering violations (end before start) are never repaired —
  pydantic raises.
- `TranscriptDocument` gained a model validator rejecting any persisted
  document violating INV-1/INV-2; when `source_duration_s` is None the
  invariant is documented as unenforceable by that value itself.
- `schema_version` 1 → 2.

Verified: 3 new regression tests (`test_media.py`); full suite 112 passed;
e2e re-run persists `end: 5.952`, `timestamps_clamped: 1`, v2.

---

## Notable decisions and trade-offs

1. **PyAV version pin `av>=12,<15`**: faster-whisper 1.2.1 uses
   `metadata_errors=` kwarg removed in PyAV 15. Pin in `pyproject.toml`
   until faster-whisper catches up.
2. **Artifact size_bytes**: `source.metadata` artifact records artifact JSON
   size, not video size. Video size is stored in `source_videos.size_bytes`.
3. **Five independent jobs vs. one pipeline job**: Each stage is individually
   retryable, resumable, and reusable. Chaining via `_chain()` keeps the
   pipeline moving without a monolithic job runner.
4. **Lazy imports**: All heavy deps (faster_whisper, scenedetect, cv2) imported
   inside functions. API and unit tests never load them.

---

## Known limitations (Phase 2 scope only)

- `source.metadata` artifact `size_bytes` is artifact JSON size, not video size
  (video size is in `source_videos.size_bytes`).
- Single worker; stages run sequentially (compatible with future parallelism).
- Job claim has a SELECT-then-UPDATE race with 2+ concurrent workers
  (BEGIN IMMEDIATE deferred to Phase 3+).
- No progress streaming/SSE yet (subscriber hooks exist in queue).

---

## Deferred work (not in Phase 2 scope)

AI moment selection, virality scoring, candidate ranking, human approval,
narration generation, Piper TTS, video rendering, vertical reframing, subtitles,
thumbnails, YouTube OAuth/upload, OpenShorts integration, offline AI transfer,
analytics.

---

## Files added by Phase 2

New:
```
backend/src/shorts_factory/media/
  ingest.py       — SourceIngestor (traversal guard, sha256 dedupe, immutable copy, rollback)
  hashing.py      — sha256_file, stable_fingerprint
  ffmpeg.py       — FFmpegService (from_settings, is_available, probe, extract_audio), MediaInfo
  transcribe.py   — Transcriber protocol, FasterWhisperTranscriber, build_transcript_document
  transcript.py   — TranscriptDocument/Segment/Word (schema v2, timestamp invariants)
  scenes.py       — SceneDetector protocol, PySceneDetectDetector, SceneListDocument (v1)
backend/src/shorts_factory/pipeline/
  __init__.py, stages.py — five handlers, StageRunner, StageDeps, enqueue_analysis,
                           artifact reuse (sha + fingerprint), STAGE_ORDER, weights
backend/tests/
  conftest.py (synthetic media fixtures), test_media.py (18), test_ingest.py (6),
  test_pipeline.py (18), test_api_phase2.py (10)
apps/web/src/app/projects/       — page.tsx (list/create), [id]/page.tsx + client.tsx
docs/adr/ADR-013-five-stage-analysis-pipeline.md
docs/adr/ADR-014-cpu-only-media-stack.md
PHASE_2_REPORT.md
```

Changed:
```
backend/pyproject.toml            — deps: faster-whisper, av>=12,<15 pin, scenedetect, opencv-headless
db/database.py                    — migration v2 (source size_bytes, sha256 index, jobs.source_id,
                                    artifacts.source_id + meta_json)
db/repos.py                       — ArtifactRepository.list_for_source
jobs/queue.py                     — Job.source_id, latest_jobs_for_source
api/{schemas,routes,main}.py      — import/analyze/analysis endpoints, ffmpeg_available health flag
worker/main.py                    — CompositeRunner (test.* + pipeline stages), StageDeps wiring
```
