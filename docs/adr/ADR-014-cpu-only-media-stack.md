# ADR-014 — CPU-only media intelligence stack (faster-whisper int8, PyAV pin)

Date: 2026-10-05
Status: Accepted

## Context

The dev machine has no GPU/CUDA/NVENC (12 cores, 22 GiB RAM, FFmpeg 6.1.1).
Transcription and scene detection must be usable on CPU without large model
downloads. During the real end-to-end test, PyAV 19 broke faster-whisper
(`TypeError: open() got an unexpected keyword argument 'metadata_errors'` —
faster-whisper 1.2.1 passes `metadata_errors=` to `av.open()`, removed in
PyAV ≥15).

## Decision

- **faster-whisper** with CTranslate2, defaults `device=cpu`,
  `compute_type=int8`, `vad_filter=True`; model name configurable
  (`SSF_WHISPER_MODEL`, default `base`). `base` int8 transcribed a 6 s clip
  in ~1.4 s warm (≈0.5 s of 2.4 s wall incl. model load) — CPU-feasible.
- **PySceneDetect** `ContentDetector` (threshold 27.0, min-scene-len 15, both
  configurable) with `opencv-python-headless` — deterministic, no AI.
- **Pin `av>=12,<15`** in `backend/pyproject.toml` until faster-whisper
  releases PyAV-15+ compatibility. Verified working: av 14.2.0.
- Heavy imports (`faster_whisper`, `scenedetect`, `cv2`) are lazy — inside
  the functions that need them — so API/tests never pay the import cost and
  unit tests inject fakes (`Transcriber`/`SceneDetector` protocols).

## Consequences

- Whole pipeline runs and was verified on CPU-only hardware.
- `av` upgrade requires a faster-whisper release note check first.
- int8 has small accuracy cost vs fp16/GPU; acceptable at this scale, and
  model/compute are recorded in every transcript artifact for reproducibility.
- Whisper's token-timestamp model can overshoot the end of the audio on the
  final segment (real run: 5.952 s audio → segment end 8.00 s). Transcript
  schema v2 defines explicit invariants and clamps overshoots with a
  persisted `timestamps_clamped` count instead of trusting raw model times.
