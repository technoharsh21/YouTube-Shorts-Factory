# Provenance Specification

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
artifact → source hash). Script/TTS/render versions become meaningful in
Phase 4+ and are not yet written.

Notes:
- `ai_jobs` rows are written for failures too — a failed evaluation is
  part of history, not a silent gap.
- `score_breakdown_json` records exactly which signals were missing and
  how weights renormalised, so "which signal caused the ranking" is
  answerable from the DB alone.
- API keys never appear in any table, log line, or artifact.
