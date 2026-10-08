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
