# ADR-016 — Shorts table: immutable candidate link, sequential stage machine

Status: Accepted (Phase 4, 2026-10-07)

## Context

Phase 3 produced ranked, selected candidates — immutable time windows over
a hashed source video. Phase 4 turns one selected candidate into a playable
9:16 MP4 through six expensive stages (narration generation, deterministic
timing, TTS, audio mix, render, validation). Two requirements collide:

1. Every MP4 must stay reproducible: if the candidate window could change
   or vanish, the recorded provenance (fingerprints over
   `source_sha256 + range + …`) would be unverifiable.
2. Each stage costs real time (TTS synthesis, FFmpeg render). A crash
   between stages must not re-pay completed work, and re-rendering the same
   inputs must not duplicate expensive artifacts.

The candidate-scoped `ai_jobs` table (ADR-015) cannot hold short-scoped
render provenance, and jobs themselves are transient execution records —
not the durable per-short state.

## Decision

Add a `shorts` table (schema v4) — one row per render attempt for a
selected candidate:

- `candidate_id TEXT NOT NULL REFERENCES candidates(id) ON DELETE RESTRICT`
  — the immutability guarantee. Deleting or rewriting a candidate a short
  was built from is a hard FK failure, not an application convention.
- A strict sequential status machine checked in code
  (`ShortRepository.SHORT_TRANSITIONS`):
  `pending → narrating → timing → tts → composing → rendering →
  validating → completed` (plus `failed`/`cancelled` from any pre-terminal
  state). Handlers advance exactly one step; tests must walk every step.
- Per-stage fingerprint columns (`narration_fingerprint`,
  `tts_fingerprint`, `audio_fingerprint`, `render_fingerprint`) plus
  `output_path` and `meta_json`. Fingerprints are `stable_fingerprint`
  hashes over the exact inputs of each stage (source sha, candidate range,
  provider/model/voice config, text hash, mix/render config).
- Six chained queue jobs (`short:{id}:{stage}`), same completion-chains-
  next pattern as ADR-013/015. Status rank acts as a reuse guard: a stage
  that runs at or past its point is a no-op `reused` completion.

## Consequences

- **Reproducibility is enforced by SQLite**, not by discipline. A short's
  MP4 can always be tied to the exact candidate window it came from.
- **Crash recovery is free**: completed stages stay completed; the successor
  job stays PENDING (chain-on-complete), so a restarted worker resumes at
  the dead stage. Artifact reuse additionally matches the stored
  fingerprint against recomputed config before trusting a file on disk.
- **Cross-short reuse**: fingerprints key artifacts by *inputs*, not by
  short id — two shorts whose narration text and voice config match share
  one TTS WAV (verified by test).
- **Honest disabled state**: `narration_preference=original_audio` yields
  an empty script with `origin="disabled"`; the pipeline composes the
  source audio bed, or records `meta.silent` when the source itself has no
  audio. No fabricated narration, no fake audio track.
- Cost: the sequential machine is rigid — you cannot skip TTS and jump to
  compose; disabled narration flows through `timing`/`tts` as honest
  skip-transitions instead. This rigidity is intentional: every status
  edge is a provenance fact.
