# Provenance Specification

## Local Mixkit starter overlays (2026-11-05)

The creator approved these two clips for this local installation. They were
downloaded using Mixkit's normal download controls; their individual pages
label them as Mixkit Stock Video Free License for commercial or personal use.
Mixkit's [user terms](https://mixkit.co/terms/) also restrict making items
available to third parties as a stock/inventory collection. These converted
assets are stored in the local media library and are not bundled with this repo.

| Library ID | Source | Creator | Derived SHA-256 |
| --- | --- | --- | --- |
| `starter_mixkit_487` | [Black and white ink underwater](https://mixkit.co/free-stock-video/black-and-white-ink-underwater-487/) | franklandgrave | `a20020252cec08929c8e8e2adcb1bc668e799ae5abce3a1fbc5806da5ff0a917` |
| `starter_mixkit_508` | [White and black ink underwater](https://mixkit.co/free-stock-video/white-and-black-ink-underwater-508/) | franklandgrave | `c9c7b36d7cb2ae63a2c1b43e28b8870d9d1201c148dd35e69a6989deb56c97ac` |

Each derivative is a 2.5-second excerpt starting at 2 seconds, scaled to 540px
wide, with near-white keyed transparent and encoded VP9 WebM. They are
opt-in: automatic default transition selection excludes `starter_` assets.

## Motion-aware transition provenance (2026-10-26)

Each selected boundary records index, allowlisted transition, category, score,
reason, evidence source (`vlm-action` or `local-motion-purpose`) and optional
uploaded asset ID. These decisions enter both render metadata and fingerprint.
Uploaded assets record server-generated ID/name, category, dimensions, duration,
codec, alpha pixel format, byte size, SHA-256 and creation time. Files are never
downloaded automatically from third parties; built-ins are native FFmpeg xfade
effects and custom files are supplied under the creator's lawful-use assertion.

Every generated Short must have a traceable provenance record.

Minimum chain:

```text
Source Video
  ↓
Source Hash
  ↓
Scene(s)
  ↓
Transcript Segment(s)
  ↓
Candidate
  ↓
AI Job
  ↓
Prompt Version + Provider + Model
  ↓
Selected Moment
  ↓
Script Version
  ↓
TTS Version
  ↓
Render Version
  ↓
Review Decision
  ↓
YouTube Publication
```

## Minimum provenance fields

```json
{
  "source_video_id": "...",
  "source_sha256": "...",
  "source_start": 0,
  "source_end": 0,
  "scene_ids": [],
  "transcript_segment_ids": [],
  "candidate_id": "...",
  "ai_job_id": "...",
  "provider": "...",
  "model": "...",
  "prompt_name": "...",
  "prompt_version": "...",
  "script_version": "...",
  "tts_provider": "piper",
  "tts_model": "...",
  "tts_voice": "...",
  "renderer_version": "...",
  "ffmpeg_version": "...",
  "created_at": "..."
}
```

Never expose API credentials in provenance.

## Implemented chain (Phase 3, 2026-10-05)

Parts of the chain up to *Selected Moment* are persisted and queryable:

```text
source_videos (id, sha256, size)
  ↓
artifacts (transcript v2 / scenes v1: checksum + config fingerprint,
           reused only when both re-verify)
  ↓
candidate_runs (requirements_json + requirements_fingerprint, status,
               counts_json incl. reported_shortage)
  ↓
candidates (source_sha256, start/end/duration_s on transcript/scene
           boundaries, transcript_segment_ids, scene_ids,
           generation_config, source_analysis_version, signals_json,
           ai_evaluation_json, final_score, score_breakdown_json, rank,
           rejection_reason for every dropped candidate)
  ↓
ai_jobs (provider, model, prompt_id, prompt_version, candidate_ids_json,
        status succeeded|partial|failed, attempts, prompt_chars, error)
```

`GET /candidate-runs/{id}/provenance` returns the AI-job half; the
candidate row carries the deterministic half (segment IDs → transcript
artifact → source hash).

## Implemented chain (Phase 4, 2026-10-07) — through the rendered MP4

The full chain from Phase 3 plus:

```text
shorts (id, project/source/candidate/run ids, requirements_json,
       status, error,
       narration_json + narration_fingerprint,   ← script version
       tts_fingerprint,                          ← TTS version
       audio_fingerprint,                        ← mix version
       render_fingerprint, output_path,          ← render version
       meta_json: provider, model, prompt_id,
       prompt_version, adapter, validation,
       tts_skipped / silent flags)
  ↓
artifacts (kind: tts-wav | audio-mix | short-mp4;
          checksum_sha256 + size + meta.fingerprint — reused only when
          the file exists AND its fingerprint re-matches current config)
  ↓
GET /shorts/{id}/provenance → {source, candidate, run, narration,
                               stages, output_path}
```

- Narration provenance records `origin` (`generated` | `disabled`),
  provider, model, `prompt_id` + `prompt_version`
  (`moment-narration/generate` v1) and a text fingerprint over the script
  — "which exact words, from which prompt version" is answerable from the
  DB. A disabled-narration short records `origin="disabled"` with no
  fabricated text.
- TTS/mix/render fingerprints hash the exact stage inputs (text or audio
  config sha, source sha + candidate range, voice model, mix volumes,
  render config), so any artifact on disk can be checked against the
  short's recorded stage fingerprint.
- `meta_json.validation` stores the post-render ffprobe facts (codec,
  dimensions, fps, duration, audio codec) that the validate stage
  verified; a short is `completed` only when they match config.
- No secret values (API keys, tokens) are stored in any provenance field,
  log line, or artifact meta.

## Implemented chain (Phase 5, 2026-10-06) — visual evidence + framing

```text
vision-analysis artifact (source sha + window range + detector/sampling
  config fingerprint; detections, tracks, evidence-backed signals)
  ↓
reframing-plan artifact (analysis fingerprint + smoothing config +
  geometry; keyframes carry scene_ids; plan fingerprint)
  ↓
candidate.signals.visual_interest  ← computed from evidence, or null
  (score_breakdown_json records visual_interest_source)
  ↓
shorts.render_fingerprint ⊕ plan.fingerprint   ← ONLY when a plan is used
shorts.meta_json / render artifact meta: framing = smart |
  centered-fallback (+ framing_reason)
```

- A smart render is reproducible from its recorded plan fingerprint; a
  fallback render's fingerprint is unchanged from Phase 4 (centered), so
  provenance never claims framing it did not apply.
- Detection confidence is recorded per detection; Haar values are binary
  pass values (documented), not calibrated probabilities.
- No biometric identity information anywhere: detections are boxes +
  class + confidence only; no embeddings, no recognition, no linkage.

## Implemented chain (Phase 6, 2026-10-09) — captions + thumbnails

```text
timed narration script (Phase 4) OR source transcript (Phase 1)
  ↓ (narration: deterministic word timings; source: words[] preferred,
     proportional segment fallback — never LLM-invented timestamps)
CaptionDocument (typed: words with per-word timing_origin,
                 captions with line groups, style fingerprint)
  ↓ validate_caption_document (sorted, no overlap, bounds, safe-area)
ASS + SRT written to renders/ (fingerprint-keyed, idempotent)
  ↓
shorts.meta_json.captions: {enabled, source, caption_count,
  ass_path, srt_path, word_timing_derived, resolved_font,
  captions_fingerprint}

rendered MP4 (Phase 4/5) + optional Phase 5 VisionAnalysis
  ↓ select_thumbnail_timestamp (visual-peak → narration-hook → midpoint;
     evidence recorded, never AI-chosen)
  ↓ frame mode: one FFmpeg-extracted frame
    designed mode: hero + two nearby frames + bounded editorial/narration hook copy
thumbnail JPEG written to renders/ (local OpenCV composition, validated JPEG)
  ↓
shorts.meta_json.thumbnail: {generated, path, strategy, style, title,
  title_source, support_timestamps_s, width, height, selection_evidence}
```

- `word_timing_derived` records whether word timings came from
  `source-word` (transcript words array) or `source-segment` (proportional
  segment window) — provenance distinguishes them explicitly.
- `captions_fingerprint` enters `render_fingerprint` only when
  `captions_enabled=true`, so a captions-disabled render's fingerprint is
  unchanged from Phase 5.
- Thumbnail strategy is recorded with its evidence (frame id + area ratio
  for visual-peak; segment id + window for narration-hook) so "why this
  frame" is answerable from metadata alone without re-running selection.
- No AI picks caption timestamps or thumbnail frames. Narration can have AI
  provenance, but thumbnail copy is bounded text from its validated hook; no
  image model generates or alters thumbnail imagery. Font families and title
  source are fingerprinted and recorded with the artifact.

## Implemented chain (Phase 7, 2026-10-29) — review decision + versions

```text
short reaches `completed` (_h_validate)
  ↓ meta_json.review = {status: ready_for_review, reviewer, created_at,
    updated_at, checklist, notes, reason, requested_changes,
    approved_at, rating}
  ↓ start_review → approve | reject | request_changes  (server-side gates:
    approve requires every critical checklist item, reject requires a
    reason, request-changes requires the requested edits)
  ↓ meta_json.version = {version_number, parent_short_id, lineage: [...]}
    (one `shorts` row per version, same candidate_id, never mutated history)
  ↓ is_publishable(short, versions)  ← computed, never stored:
    completed AND newest version for candidate_id AND approved AND MP4 exists

YouTube Publication arrives with Phase 8 (records video id, published url,
channel, published_at — and must call is_publishable(), never re-derive it).
```

- Every review state change stamps `updated_at` and keeps the previous
  record's history through the version rows: an approved v1 that v2
  supersedes is still readable, and v2's `lineage` lists every ancestor
  short id, so "what did the reviewer see" is answerable per version.
- `reviewer` is an optional free-text label (default `local-reviewer`) —
  no auth, no user table, and no claim of identity. Rating is optional.
- Regenerated versions record the reviewer's `requested_changes` in the new
  row's `requirements.custom_instruction`, so the narration provenance
  (provider/model/prompt version) shows exactly which feedback produced it.
- Edited-script versions pre-seed `meta.narration` with the human's text:
  `origin` stays from the original generation and `meta.version` records the
  parent, so a human-edited script is distinguishable from an AI one and is
  never attributed to the provider as if unmodified.
- No secret values in review metadata or logs; reasons/notes/checklist are
  the only new fields and they are reviewer-authored text.

Notes:
- `ai_jobs` rows are written for failures too — a failed evaluation is
  part of history, not a silent gap.
- `score_breakdown_json` records exactly which signals were missing and
  how weights renormalised, so "which signal caused the ranking" is
  answerable from the DB alone.


## YouTube uploads (Phase 8)

Each `youtube_upload` row records: `id`, `short_id`, `version_number`,
`video_checksum_sha256`, `fingerprint` (deterministic hash of immutable inputs),
`youtube_video_id`, `created_at`, `updated_at`, `privacy_status`,
`thumbnail_status`.

NEVER in provenance: access token, refresh token, client secret,
`credential_blob`, `resumable_uri`.

- API keys never appear in any table, log line, or artifact.


## YouTube schedules (Phase 9)

Each `youtube_schedule` row records: `id`, `short_id`, `version_number`,
`video_checksum_sha256`, `fingerprint` (deterministic hash of immutable
inputs — tokens structurally excluded), `upload_id`, `youtube_video_id`,
`state` (every transition validated), `scheduled_at_utc` + the user-chosen
IANA `timezone` (both kept — the conversion is auditable in both directions),
frozen metadata (title/description/tags/category/privacy), `verify_attempts`,
`failure_reason`/`error_kind`, `published_at`. Cancellations keep the row
forever; nothing is deleted.

NEVER in a schedule row: access/refresh tokens, `credential_blob`, OAuth state.

## External (OpenShorts) jobs (Phase 9)

Each `external_job` row records: `id`, `provider`, `project_id`,
`external_job_id` (provider-side id — duplicates reuse it, never re-submit),
`fingerprint` (sha256 over provider + source checksum/normalized URL +
normalized options), `status`, sanitized `request_json` (source ref + options
ONLY), `result_json` (clip summaries + per-clip import outcome),
`imported_source_ids_json` (every imported clip traces to the registered
`source_video` via content checksum → provenance chain back to the provider
job), timestamps.

NEVER in an external_job row or any log line: the API key, any
`Authorization` value. Error messages carry only method + redacted path.
Provider clips are imported byte-identical — watermarks and attribution
survive by construction (no re-encode path exists).

## Render profile + encoder (Phase 14)

Render provenance extends: short meta records the ACTUAL `encoder`
("cpu"/"nvenc") used, plus `gpu_fallback` (an explanatory note) whenever an
`auto` policy downgraded, and `captions_burned` when the validated ASS
sidecar was burned (the caption stage's own artifact dict — fingerprint,
ass/srt paths, count, font — remains intact under `captions`). When a named
preset is selected, its `identity_payload()` (name, `RENDER_PROFILE_VERSION`,
layout, caption margins, audio mix) is part of the render fingerprint stored
in `render_fingerprint` and mirrored in the render artifact meta — so a
render can be traced to the EXACT preset version that produced it. Legacy
per-knob projects carry no profile identity in the fingerprint (byte-identical
to pre-Phase-14 renders; nothing was invalidated).

Preview MP4s are deliberately OUTSIDE the provenance chain: never recorded
as validated artifacts, never publishable, purely ephemeral look-checks.

NEVER in render provenance: encoder-probe raw output beyond the single
availability boolean, file system beyond the project root, any credential.
