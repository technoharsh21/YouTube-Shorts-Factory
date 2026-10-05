# ADR-013 — Five-stage resumable analysis pipeline

Date: 2026-10-05
Status: Accepted

## Context

Phase 2 must turn an imported source video into validated metadata, extracted
audio, a transcript, and a scene list on a CPU-only machine. Transcription is
by far the slowest step; failures (ffmpeg, model load, corrupt media) happen
at different stages with different retry costs. Phase 1's queue executes
single opaque jobs.

## Decision

Model analysis as **five independent queue jobs** chained in fixed order:

```
source.validate → source.metadata → audio.extract → transcribe → scene.detect
```

- Each stage is one `Job` with idempotency key `pipeline:{source_id}:{stage}`,
  so re-enqueuing an in-flight or completed pipeline never duplicates work
  (`enqueue_analysis` joins the existing chain and returns the current head).
- A stage handler enqueues exactly the next stage on success (`_chain`);
  failure leaves the chain stopped at that stage — resume = re-enqueue, which
  reuses completed stages' artifacts.
- **Artifact reuse**: before doing work, a handler checks for an existing
  artifact of its kind, re-verifies its SHA-256 on disk, and compares a
  `stable_fingerprint` of its effective config (stored in
  `artifacts.meta_json["fingerprint"]`). Match ⇒ reuse. Checksum mismatch ⇒
  artifact treated as corrupt ⇒ stage redoes the work and re-registers.
- Stage weights feed overall progress (validate .02, metadata .04,
  audio .10, transcribe .64, scene .20).
- Blocking work (ffmpeg subprocesses, whisper, OpenCV) runs through
  `asyncio.to_thread` inside `StageRunner`; cancellation is cooperative via
  the existing DB cancel flag checked between stages.

## Consequences

- Crash/kill mid-transcript resumes at `transcribe`, not at byte one.
- Config change (e.g. `SSF_WHISPER_MODEL=base`→`small`) changes the
  fingerprint and forces exactly the affected stages to redo work.
- One worker still executes sequentially (Phase 1 limitation); chaining is
  compatible with future parallelism since each stage is its own job.
- `enqueue_analysis` requires the DB to accept `jobs.source_id` (migration
  v2) and the queue to expose `latest_jobs_for_source`.
