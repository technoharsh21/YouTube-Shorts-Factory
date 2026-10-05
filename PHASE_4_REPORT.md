# Phase 4 Report — Narration, TTS and Rendering

**Date**: 2026-10-07
**Status**: Complete
**Verifiers**: pytest 254 ✓ (1 skipped) | ruff clean ✓ | mypy strict 54 files ✓ | tsc ✓ | real e2e REAL piper + MOCK AI ✓ | crash-recovery ✓

---

## What was built

### Narration core (`backend/src/shorts_factory/narration/`)

- `model.py`: `count_words()` (whitespace `\S+` regex). `NarrationSegment` —
  pydantic `model_config=dict(extra="forbid")`, frozen dataclass; roles:
  hook/context/commentary/payoff/ending; rejects word_count mismatches from
  untrusted callers. `NarrationScript` — `narration_disabled=True` emits
  `origin="disabled"`, no text, no segments; `full_text` must equal
  `segments` joined by single spaces; provenance fields:
  `prompt_id/prompt_version/provider/model/origin/words_per_minute`.
- `generate.py`: `generate_narration()` — builds payload with
  `max_words = ceil(duration_s * max_wpm / 60)`, truncates at
  `MAX_PROMPT_CHARS = 24_000`; bounded retries carrying validation errors;
  normalizes by recomputing word counts from segment text (never trusting
  model output). `disabled_narration()` for `narration_preference=original_audio`.
- `timing.py`: `apply_timing()` — deterministic two-pass tightening:
  (150 wpm, 0.3 s gap) → (150, 0.0) → (190, 0.3) → (190, 0.0).
  Gap compresses to 0 first; only then does rate rise to ceiling.
  Raises `TimingError` with regeneration guidance; defensive per-segment
  bounds check.

### TTS (`backend/src/shorts_factory/tts/`)

- `engine.py`: `TTSConfig.fingerprint()` over text sha256 + provider + executable
  + model + config + `length_scale` + `sentence_silence`. `PiperTTS` —
  argv-only invocation (no shell), atomic `.part` → rename write, 600 s timeout,
  post-synthesis `inspect_wav()` (validates duration > 0, sampwidth == 2,
  deletes file on failure — exit codes never trusted alone). `MockTTS` —
  deterministic silent 22050 Hz PCM WAV at estimated speech duration,
  clearly labelled mock; never used in production without disclosure.

### Audio mix (`backend/src/shorts_factory/audio/`)

- `mix.py`: `MixConfig` (source_volume=0.06, narration_volume=1.0, 48 kHz,
  2-channel, pcm_s16le). `compose_audio()` — amix with
  `normalize=0:duration=longest`; narration-disabled → `-map 0:a` at full
  volume; raises `MixError` when source has no audio AND no narration.

### Renderer (`backend/src/shorts_factory/render/`)

- `vertical.py`: `RenderConfig` defaults: 1080×1920 @ 30 fps, crf 18,
  preset slow, 192 k AAC, gblur sigma 20. cpu → libx264; nvenc → h264_nvenc
  p5 cq (NVENC via explicit config, never assumed). Filter graph:
  `split=2[bg][fg]; bg scale+crop+gblur; fg scale to canvas width; centered
  overlay; yuv420p; +faststart`. `validate_render()` collects ALL problems
  (container, h264 codec, dimensions, fps ±0.5, yuv420p, aac, duration ±0.35 s)
  before raising.

### Pipeline (`backend/src/shorts_factory/pipeline/shorts.py`)

6-stage chained job pipeline: narrate → timing → tts → compose → render →
validate. Idempotency keys: `short:{short_id}:{stage}`.

Status machine: `pending → narrating → timing → tts → composing → rendering →
validating → completed`. `_STATUS_RANK` reuse guards — later stages block if
earlier stage is not complete.

Fingerprint-keyed artifact reuse: `stable_fingerprint` over
text+voice config, mix params, render config + source sha256 + range.
Identical narration + TTS config never re-synthesizes.

Silent branch: `origin="disabled"` empty script → `meta.silent=True` flag →
`NULL audio_fingerprint` in DB (fingerprint not stored). Handled correctly
by all downstream stages.

`PIPELINE_MAX_ATTEMPTS = 2`. Fit check: `estimated_duration_s >
candidate.duration_s + 0.05` → failed. `ShortRunner` uses
`asyncio.to_thread`; `JobCancelledError` → `finalize_cancelled`.

### Persistence (`backend/src/shorts_factory/db/`)

- Migration v4: `shorts` table — columns: id, project_id (CASCADE),
  source_id (CASCADE), candidate_id (FK `ON DELETE RESTRICT`), run_id,
  status (CHECK over the 10-state machine: pending/narrating/timing/tts/
  composing/rendering/validating/completed/failed/cancelled), error,
  requirements_json, narration_json (narration provenance incl. `origin`
  lives here, not in its own column), narration_fingerprint,
  tts_fingerprint, audio_fingerprint, render_fingerprint, output_path,
  meta_json, created_at, updated_at. Indexes: `ix_shorts_project`,
  `ix_shorts_source`, `ix_shorts_candidate`.
- `repos.py`: `ShortRepository` with artifact storage.

### API (`backend/src/shorts_factory/api/routes.py`)

- `POST /shorts/` — 202, requires candidate status `selected` or `ranked` (409
  otherwise), 404 unknown candidate, 409 on duplicate fingerprint + unfinished
  run (idempotent join returns existing short + active job).
- `GET /shorts/{id}` — single short.
- `GET /shorts/?project_id=&limit=100` — list by project.
- `GET /shorts/{id}/artifacts` — fingerprint-matched by stage (tts-wav,
  audio-mix, short-mp4).
- `GET /shorts/{id}/provenance` — full chain: source id/sha256/filename,
  candidate id/start/end/status/rank, run requirements_fingerprint, narration
  origin/provider/model/prompt_id/prompt_version/fingerprint, tts/audio/render
  fingerprints, output_path, validation result. No secrets.

### Web UI (`apps/web/src/app/`)

- `shorts/page.tsx`: shorts dashboard — pick project, request shorts from
  selected candidates, poll status until terminal state, show output path,
  narration origin and errors.
- `projects/[id]/client.tsx`: candidate rows gain a "make short" action.

### Worker (`backend/src/shorts_factory/worker/main.py`)

`CompositeRunner` dispatches `job.type in SHORT_STAGE_ORDER` → `ShortRunner`.

### Prompt (`backend/src/shorts_factory/ai/prompts/moment-narration/generate-v1.md`)

v1 narration prompt. Hard rules: no timestamps, no visual descriptions without
visual data, no quoted source dialogue uncredited, max_words budget, 2-6 segments
with defined roles. Strict honesty about evidence vs. inference vs. uncertainty.

### Tests (`backend/tests/`)

**44 unit tests** across 15 classes + **15 pipeline tests** + **9 API tests** =
68 new Phase 4 tests.

| Class | Coverage |
|---|---|
| `TestCountWords` | `\S+` whitespace tokenisation |
| `TestEstimateDuration` | wpm → seconds conversion |
| `TestApplyTiming` | 4-schedule tightening, gap-first, TimingError |
| `TestNarrationScript` | disabled origin, full_text invariant, word_count mismatch |
| `TestGenerateNarration` | provider call, retry, normalization, disabled |
| `TestDisabledNarration` | origin="disabled", empty segments |
| `TestTTSConfig` | fingerprint stability |
| `TestPiperTTS` | argv-only, atomic write, inspect_wav failure |
| `TestMockTTS` | silent WAV duration matches estimate, 22050 Hz |
| `TestMakeTTS` | factory for piper/mock/none |
| `TestMixConfig` | defaults |
| `TestComposeAudio` | narration+source mix, narration-only, disabled, empty source |
| `TestRenderConfig` | defaults, cpu/nvenc args |
| `TestValidateRender` | all validation checks |
| `TestStableFingerprint` | stability over multiple calls |
| `TestPipeline` | full chain, reuse guards, silent branch, crash recovery |
| `TestShortsAPI` | 404/409/202/idempotent, list/artifacts/provenance |

### Crash resilience tests

`test_narrate_reuse_guard` — second narrate job reuses existing narration if
candidate unchanged. `test_crash_after_tts_compose_reuses_tts_wav` — killed
after TTS, compose reuses WAV (fingerprint match). `test_crash_after_render_validate_reuses_output` — killed after render, validate reuses MP4. `test_second_short_shares_tts_wav` — two shorts from same candidate share one WAV.

---

## Real E2E results

**E2E date**: 2026-10-07

**Test assets**: 6 s synthetic — testsrc2 320×240 @ 30 fps + sine audio at
440 Hz. Produces stable deterministic output.

**Piper setup**:
```bash
pip install piper-tts
python -m piper.download_voices en_US-lessac-medium \
    --data-dir runtime/piper-voices
```
`SSF_TTS_PROVIDER=piper`, `SSF_PIPER_EXECUTABLE=piper`,
`SSF_PIPER_MODEL=runtime/piper-voices/en_US-lessac-medium.onnx`.
`runtime/` is `.gitignore`'d.

**Output** (ffprobe-verified):
```
Duration: 6.000000 s
Streams: video=h264 1080×1920 30/1 fps yuv420p, audio=aac 48000 Hz
Size: ~2,794 KB, bitrate ~3.82 Mbps
moov before mdat: faststart ✓
```

**Per-stage wall time** (drain timers, 12-core CPU-only machine):

| Stage | Time |
|---|---|
| narrate | 0.01 s |
| time | 0.01 s |
| tts (REAL piper) | 1.67 s |
| compose | 0.10 s |
| render (CRF18 slow, libx264) | 5.43 s |
| validate | 0.10 s |
| **total** | **7.36 s** |

**Cross-process crash recovery** (real worker processes): a second short was
driven by a child worker that narrated, timed and synthesized TTS, then
hard-exited (`os._exit(137)`) with the compose job left RUNNING. Startup
recovery (`JobQueue._requeue_interrupted`) requeued compose as RETRYING;
a restarted worker drained the remaining 3 jobs in 0.14 s. The TTS WAV file
was verified untouched (no regeneration); tts fingerprint matched.

**Artifact reuse** (real media): a third short over the same candidate ran
all 6 stages in 0.21 s producing **zero new files** — TTS WAV, audio mix and
rendered MP4 were each reused by fingerprint; output_path identical.

**Encoder**: cpu / libx264 (NVENC config-supported, not assumed; machine has
no GPU). **Narration**: MOCK provider (MockProvider, SHA-256 deterministic)
— no real LLM call in E2E. **TTS**: REAL piper 1.8.0 `en_US-lessac-medium`.
No upload in this run.

**Combined full-pipeline run** (steps 1-14 + reuse in one flow, driven
through the real `ssf-worker` subprocess): a 40 s clip whose AUDIO is real
piper speech (5-sentence script) was ingested → analyzed with REAL
faster-whisper (5/5 stages in 6.3 s, transcript recovered) → candidate run
(mock AI evaluator; 1 candidate ranked, range 0-40 s) → short chain executed
by the worker: narrate → time → REAL piper TTS → mix → render → validate.

```
video 1080x1920 @30/1 h264 yuv420p | audio aac 48000 Hz
duration 40.000000 s | 19,014,799 bytes | faststart ✓
short chain first render: 38.4 s wall
second identical short: completed in 0.9 s with ZERO new artifacts
provenance: origin=generated, provider=mock, tts/audio/render fingerprints set
```

(The single candidate spans the whole clip because the monologue yields no
boundary inside the requested 8-20 s window band — Phase 3 honest-shortage
behavior, within source duration.)

---

## Architecture notes

- **LLM never controls timing** — word counts recomputed from segment text,
  timestamps assigned deterministically by `apply_timing()`.
- **Subprocess security** — FFmpeg and Piper receive argv arrays only (never
  `shell=True`). Model/executable paths from config, never from AI output.
- **Artifact reuse** — stable fingerprint over text + voice/config + mix params
  + render config + source sha256 + range. Identical request never
  re-synthesizes or re-renders.
- **Post-synthesis inspection** — WAV and MP4 files validated by ffprobe
  before being marked complete. Exit codes alone never trusted.
- **Honest silent/disabled states** — `origin="disabled"` for empty scripts,
  `meta.silent=True` + NULL audio_fingerprint for silent branch.
- **Provenance chain** — every short records: source id/sha256, candidate
  id/start/end, requirements fingerprint, narration provider/model/prompt
  version/fingerprint, TTS/audio/render fingerprints, validation result.

---

## Config knobs

| Knob | Default | Notes |
|---|---|---|
| `narration_words_per_minute` | 150.0 | Default TTS rate |
| `narration_max_words_per_minute` | 190.0 | Ceiling rate |
| `narration_segment_gap_s` | 0.3 | Silence between segments |
| `tts_provider` | piper | piper/mock/none |
| `piper_executable` | piper | Path or command name |
| `piper_length_scale` | 1.0 | >1 slower, <1 faster |
| `piper_sentence_silence` | 0.2 | Seconds of silence between sentences |
| `source_audio_volume` | 0.06 | Source bed level (6%) |
| `narration_audio_volume` | 1.0 | Narration is primary |
| `render_encoder` | cpu | cpu or nvenc |
| `render_crf` | 18 | Lower = higher quality, larger file |
| `render_gblur_sigma` | 20.0 | Background blur strength |
| `render_preset` | slow | Encoding speed/compression trade-off |

---

## Known limitations (intentional)

- **Narration is MOCK in all automated tests AND in the real E2E** — no real
  LLM narration exercised end-to-end. Phase 4 covers the pipeline and tooling;
  production narration quality requires a live LLM provider.
- Single-worker sequential execution.
- Upload to platform deferred (render to local MP4 only in Phase 4).
- Silent/no-audio branch is functional but has not been exercised in a real
  E2E run (only in unit/pipeline tests).
- No parallel short generation within a single project yet.
