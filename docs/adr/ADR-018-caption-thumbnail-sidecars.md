# ADR-018 — Caption + thumbnail sidecar jobs, no new short state

Status: Accepted (Phase 6, 2026-10-09)

## Context

Phase 6 must add burned-in subtitles and a thumbnail frame to every short
without disturbing the Phase 5 pipeline, without a DB migration, and
without introducing a new lifecycle state that could break `completed`'s
terminality.

Captions depend on two already-ready inputs: the timed narration script
(written by the `time` stage) and the source transcript (available from
Phase 1). Thumbnails depend on the finished MP4 (written by the `render`
stage). Neither requires new upstream data — only new work keyed to
existing artifacts.

## Decision

Add two **sidecar job types** — `caption` and `thumbnail` — to
`SHORT_JOB_TYPES` without adding a new `ShortStatus` or DB migration.

### Caption job (`caption`)

- Runs **between `time` and `tts`** when `captions_enabled=true`; when
  disabled it completes immediately and chains `tts` (no-op).
- Reads the timed narration script (word-level `relative_start_s`/
  `relative_end_s` from Phase 4 deterministic WPM timing) or the source
  transcript (word-level `segments[].words[]`; segment `start_s/end_s`
  proportionally distributed when absent) — **never LLM-invented
  timestamps**.
- Groups words deterministically (max words / max chars / min+max duration
  / sentence-break preference — all configurable, no randomness).
- Validates the `CaptionDocument` before writing anything: sorted, no
  overlap, `start ≥ 0`, `end ≤ duration`, `end > start`, non-empty text,
  word timings inside their caption window, safe-area limits, UTF-8.
- Writes ASS (preferred for burn-in) and SRT (portable sidecar) via
  `write_ass` / `write_srt` into the project `renders/` dir; stores
  `ass_path`, `srt_path`, `caption_count`, `timing_origin`, `source` in
  `short.meta.captions`. Fingerprint-keyed: identical caption config reuses
  existing files.
- **Failure fails the short**: enabling captions but rendering without them
  would silently ship something the operator did not ask for.

### Thumbnail job (`thumbnail`)

- Runs **after `validate`** (requires the finished MP4).
- A failure fails the **JOB only** — the short stays `completed`.
  `completed` is terminal; the video itself is fine.
- Selection is evidence-ranked, no model consulted:
  1. `visual-peak` — frame with the largest tracked subject (Phase 5
     `VisionAnalysis.tracks[].box.area`, early-short weighted).
  2. `narration-hook` — midpoint of the first narration segment.
  3. `midpoint` — dead centre (honest last resort).
- Frame is extracted as a single-frame JPEG via FFmpeg (`-ss` after `-i`,
  Python-computed centre crop, no `shell=True`, argv array only).
  Dimensions, JPEG SOI magic, and size are validated after extraction.
- Stores `strategy`, `path`, `width`, `height`, `generated` in
  `short.meta.thumbnail`.

#### 2026-10-26 amendment: designed source-backed output

- `SSF_THUMBNAIL_STYLE=designed` (default) composes the selected hero frame,
  two nearby support frames, and bounded narration-hook title text locally via
  OpenCV. `frame` preserves the original single-frame behavior.
- No generative image model creates pixels or copy. The narration may have AI
  provenance, but its validated hook is sanitized and length-bounded before
  deterministic rendering.
- Style, title, title source, and support timestamps join the artifact
  fingerprint and metadata, so configuration changes cannot reuse stale files.
- Title rendering preserves Unicode through Pillow, resolves configurable text
  and color-emoji fonts with fontconfig, and keeps joined emoji clusters intact.
  Explicit editorial hook fields take precedence over narration fallback.

### Render integration

- `render_vertical()` gains optional `subtitle_ass_path` and
  `subtitle_font_dir`. When `subtitle_ass_path` is `None`, the filter graph
  is the exact Phase 5 graph.
- When non-`None`, the `ass` libass filter is appended after the overlay,
  before `format=yuv420p`. The ASS path is escaped with
  `escape_filter_path()` (single-quote escaping for FFmpeg filtergraph).
- `render_fingerprint` includes caption config **only when
  `captions_enabled=true`** — captions-off fingerprints are unchanged from
  Phase 5.

### Config

`SSF_CAPTIONS_ENABLED=false` is the default. With that default, no caption
job does any work, no ASS filter appears in the render graph, and Phase 5
output is byte-identical (proven by `TestCaptionsOffPhase5Compat` in
`test_phase6_pipeline.py` and by SHA comparison in the E2E script).

`SSF_THUMBNAILS_ENABLED=false` by default; a thumbnail failure fails its job
without touching the short.

## Consequences

- No schema migration; existing DBs work unchanged.
- `SHORT_TRANSITIONS` is untouched — `completed` remains terminal.
- Caption artifacts are separate files in `renders/`; they are never
  overwritten by a different short (fingerprint-keyed, unique filenames).
- Phase 5 A/B regression test: render OFF, render ON with identical
  parameters except captions → OFF SHA equals the Phase 5 SHA exactly.
- The thumbnail strategy chain is deterministic and auditable: every
  selection records the evidence that produced it in `evidence`.
