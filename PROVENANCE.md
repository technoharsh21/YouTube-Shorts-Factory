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
