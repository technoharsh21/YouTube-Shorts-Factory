# Implementation Notes

This file stores details needed by future coding agents.

## Current baseline

No implementation phase has been completed in this specification package.

## Reference-Matched Production Implementation Notes (2026-10-08)

### Audio Ducking Filter Complex
- Implemented via FFmpeg `sidechaincompress`:
  `[source][narration]sidechaincompress=threshold=0.08:ratio=4.0:attack=20:release=250[ducked]`
- Source bed volume default: `0.20`, Narration volume: `1.0`.
- Fast attack (20ms) ensures immediate ducking when speech starts; smooth release (250ms) allows ambient bed audio to recover during natural speech gaps (>0.2s) without audible volume pumping.

### Presentation Layout Filter Graph
- Source 16:9 frame is scaled sharply to center width (`1080:1920:force_original_aspect_ratio=decrease`) with `lanczos` flags.
- Ambient background is enlarged (`scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920`) and smoothed with `gblur=sigma=20.0`.
- Composite overlay: `[bg][fg]overlay=(W-w)/2:(H-h)/2[v]`.
- Output preserves vertical safe margins: top margin 144px, bottom margin 480px.

### ASS Subtitle Styling
- Format: Advanced SubStation Alpha v4.00+
- Font: DejaVu Sans, 68pt, Bold (`\b1`), Italic (`\i1`).
- Styling: `PrimaryColour=&H00FFFFFF`, `OutlineColour=&H00000000`, `Outline=6.0`, `Shadow=2.0`, `Alignment=2`, `MarginV=480`.
- Burst length: 1 to 3 words (`max_words_per_line=3`).

### Piper Voice Model
- Model: `runtime/piper-voices/en_US-ryan-high.onnx`
- Length scale: `0.92` (maps to ~170 WPM delivery)
- Sentence silence: `0.20s`

## Full-Episode Story Recap Implementation Notes (2026-10-08)

### Macro Candidate Generation (`candidates/recap.py`)
- `generate_episode_recap_candidate()` synthesizes full-episode transcripts into a single macro-candidate with `GenerationMethod = "episode_recap"`.
- Candidate boundaries span the entire episode (`start_s = 0.0`, `end_s = total_duration_s`), while `duration_s` specifies the desired Short duration (default 75s, range 60–120s).
- Full transcript text is formatted chronologically with timestamp stamps `[MM:SS] text` to give the AI model context across the entire 20-minute timeline.

### AI Director Whole-Timeline Montage (`director/generate.py`)
- `MAX_SHOTS = 25` accommodates 8–20 chronological montage shots across 20-minute episodes.
- `_normalize_shot_totals()` accepts `candidate_duration` (`candidate.duration_s`) as the normalization target instead of `(candidate_end - candidate_start)`.
- `_parse_director_response()` normalizes transition strings ("cut", "none", "") into valid `ShotPlan` transitions.

### Isolated Voiceover Mixing (`audio/mix.py`)
- When `cfg.source_volume <= 0.0`, the mixing pipeline entirely bypasses source audio extraction and sidechain compression, producing pure voiceover narration without background noise bleed.
- Preserves the optional background music audio path during render.

## Future implementation requirements

### Job idempotency
Each expensive job must have an idempotency key derived from stable input references/configuration where appropriate.

### Provenance
Every Short should be traceable to:
source → candidate → AI job → prompt → script → TTS → render.

### Validation
LLM responses must pass schema and business validation before persistence.

### Cleanup
Temporary media and extracted frames need configurable retention.

### Reproducibility
Store software/model/configuration versions where practical.
