# Implementation Notes

This file stores details needed by future coding agents.

## Current baseline

No implementation phase has been completed in this specification package.

## Known desired behavior

- faster-whisper large-v3-turbo when hardware permits.
- Piper preferred voice: en_US-ryan-high.
- Accepted render: blurred 9:16 background + centered sharp 16:9 source.
- No burned subtitles by default.
- Original source audio low when narration is enabled.
- Deterministic overlap/deduplication.
- Representative frames instead of every frame to an LLM.
- Original source remains on GPU machine during offline AI workflow.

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
