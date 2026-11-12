# ADR-028 - Motion-aware transitions and global overlay library

Status: Accepted (2026-10-26)

## Context

Multi-shot rendering already supported hard cuts, fade and dissolve, but model
output chose transitions without a consistent pacing policy. Creators also need
to reuse transition overlays they own or are licensed to use.

The goal is viewer-friendly editorial pacing. Avoiding Content ID, copyright
matching, or platform enforcement is explicitly not a goal.

## Decision

- A deterministic planner receives typed shot purpose, source discontinuity,
  local motion score, and optional VLM action intensity. It emits only
  application-owned allowlisted names: `fade`, `dissolve`, `smoothleft`, or
  `circleopen`.
- Balanced mode transitions at most half of eligible boundaries and avoids
  adjacent effects. Missing AI evidence falls back to local motion and purpose.
- Built-ins use FFmpeg `xfade` and need no downloaded assets or third-party
  license. They remain available when the custom library is empty.
- Global custom assets are short transparent WEBM/MOV overlays. Uploads use
  random filenames, bounded streaming, FFprobe content validation, an alpha
  requirement, duration/count limits, media-root confinement, checksums, and
  lifecycle deletion.
- A matching custom category (`action`, `soft`, `neutral`) may decorate an
  assigned built-in transition. A missing file degrades to the built-in effect.
- Planner decisions and evidence are persisted in render metadata and included
  in the render fingerprint.

## Consequences

- Single-shot renders are unchanged.
- Multi-shot outputs may change when transitions are enabled, requiring a new
  fingerprinted render rather than stale artifact reuse.
- Uploaded assets are untrusted media and add FFmpeg decoding exposure; strict
  validation and limits are mandatory.
- The Settings UI requires confirmation that the creator owns or may use each
  uploaded transition.
