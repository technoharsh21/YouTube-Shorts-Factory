# Phase Core — Local E2E Report

**Date:** 2026-10-08
**Branch:** `main`
**Base commit:** `4f751b3`

---

## 1. Goal

Enable the complete local Short Factory flow end-to-end without touching internal files or the database:

```
LOCAL LONG VIDEO → IMPORT → ANALYZE → TRANSCRIPT+SCENES → GENERATE CANDIDATE MOMENTS →
QWEN AI EVALUATION → SELECT BEST MOMENT → GENERATE ORIGINAL COMMENTARY/NARRATION →
PIPER TTS → CAPTIONS → THUMBNAIL → 9:16 SHORT RENDER → VALIDATE → REVIEW → APPROVE →
FINAL MP4 SAVED LOCALLY → USER CAN OPEN/USE THE MP4
```

---

## 2. Reused Architecture

All of Phase 1–14 was already built. Phase Core integrates and validates it:

| Component | Phase |
|---|---|
| FFmpeg, lavfi test sources | 1–2 |
| faster-whisper transcription, PySceneDetect | 2–3 |
| Candidate generation + AI evaluation | 3, 13 |
| AIRouter, OpenAI-compatible provider, Qwen routing | 13 |
| Original narration generation | 4 |
| Piper TTS | 5 |
| ASS caption generation + wrapping | 6 |
| 9:16 vertical render | 7–8 |
| Validation | 9 |
| Human review/approval | 10 |
| Batch orchestration + sync | 11 |
| API routes + download endpoint | 14 |

---

## 3. Changes Made

### Phase Core fixes (real bugs discovered during live E2E)

**Bug 1 — Candidate windows ignored run requirements.**
`_window_config()` built `WindowConfig` from global Settings only; `ShortRequirements.max_duration_s` was loaded but never applied. A batch requesting `max_duration_s=20` produced 34s windows, causing every narration to overflow at the timing stage.

**Fix:** `_window_config(s, req)` now narrows `min/max/target/overlap` to the run's requirements (clamped to global Settings bounds), validated through `WindowConfig`'s model validators. File: `backend/src/shorts_factory/pipeline/candidates.py`.

**Bug 2 — Narration validation loop had no word-budget enforcement.**
`generate_narration()` (and `generate_narration_routed()`) sent `max_words` in the payload but never enforced it in the validation loop. An overlong script sailed through validation only to fail at the timing stage after other stages had already run.

**Fix:** Budget check added to both `generate_narration()` and `generate_narration_routed()`:
```python
total_words = sum(len(seg.text.split()) for seg in collected.segments)
if total_words > budget:
    errors.append(
        f"narration too long: {total_words} words exceed the "
        f"{budget}-word budget — rewrite SHORTER"
    )
```
`word_budget()` extracted as a public helper (`backend/src/shorts_factory/narration/generate.py`).

**Bug 3 — Caption lines could overflow the render safe area.**
`wrap_lines()` used a greedy packer that could yield `> max_lines` lines, then blindly merged the overflow tail into one long line (e.g. 32 chars on 1 line = 913px vs 888px safe area). This caused real shorts to fail at the caption stage after all other stages completed.

**Fix 3a:** Binary-search wrapper in `wrap_lines()` finds the minimum per-line budget that fits `max_lines` (`backend/src/shorts_factory/subtitles/grouping.py`).

**Fix 3b:** `_must_break()` now also breaks before a word if adding it would force a display line wider than `line_chars` (width-aware caption grouping).

**Fix 3c:** `Settings.caption_grouping()` clamps `line_chars` to the physical safe area (`render_width − margin_left − margin_right`) to guarantee the validator never receives an unwrappable caption.

**Bug 4 — Batch progress sync never wired (production bug).**
`enqueue_batch_short_sync` was defined but never called. The batch status transition table also lacked `generating → completed/partial/failed` entries. Batch status was stuck at `generating` forever even after all shorts reached terminal states.

**Fix:** `ShortRunner.run()` gains a `finally: self._sync_batch_item()` hook; `_sync_batch_item()` enqueues `batch.short` sync jobs (idempotent key prevents duplicates). `BATCH_STATUS_TRANSITIONS` extended with `generating` → `completed/partial/failed`. File: `backend/src/shorts_factory/pipeline/shorts.py`, `backend/src/shorts_factory/batch/model.py`.

**Bug 5 — Batch stuck "partial" when all items succeeded.**
`_update_batch_status()` set `partial` when any item had a non-terminal status OR when no items existed — meaning a batch with all items `completed` could still report `partial`.

**Fix:** Strict terminal-count check in `_update_batch_status()` (`backend/src/shorts_factory/batch/pipeline.py`).

### Tests added

| File | Tests | Description |
|---|---|---|
| `backend/tests/test_phase_core_e2e.py` | 5 | Default e2e (real FFmpeg/Piper/API), 3 gated real-AI tests |
| `backend/tests/test_phase_core_failure_modes.py` | 9 | All 10 failure scenarios (7 new + 3 existing) |
| `backend/tests/test_candidates.py` | 3 | Window narrowing: requirements never widen, generated windows respect max |
| `backend/tests/test_phase4_units.py` | 2 | Overlong narration fails at narrate stage (not timing), retry loop with feedback |

### E2E test requirements hardened

Both `test_full_local_short_factory_flow` (Phase 14 e2e) and `run_flow()` (Phase Core e2e) used `min=1.5s / max=4.0s` against a 6s source. After fix #1 (windows genuinely bounded by requirements), a 2s window with 190 WPM = 6-word budget. Updated to `min=3.0s / max=6.0s` — coherent with the 6s source, and production-realistic.

---

## 4. Files Changed

```
backend/src/shorts_factory/pipeline/candidates.py      # _window_config(req), window narrowing
backend/src/shorts_factory/narration/generate.py     # word_budget(), budget enforcement
backend/src/shorts_factory/ai/routed_narration.py     # budget enforcement in router path
backend/src/shorts_factory/subtitles/grouping.py      # binary-search wrap_lines, width-aware _must_break
backend/src/shorts_factory/config.py                  # caption_grouping() clamps line_chars to safe area
backend/src/shorts_factory/pipeline/shorts.py          # _sync_batch_item() hook in ShortRunner
backend/src/shorts_factory/batch/model.py             # BATCH_STATUS_TRANSITIONS: generating→terminal
backend/src/shorts_factory/batch/pipeline.py           # _update_batch_status strict terminal check
backend/src/shorts_factory/api/routes.py               # download Content-Disposition attachment
apps/web/src/app/shorts/[id]/client.tsx               # Open Video + Download MP4 links
backend/tests/test_phase_core_e2e.py                   # new file, default + 3 gated tests
backend/tests/test_phase_core_failure_modes.py          # new file, 9 failure-scenario tests
backend/tests/test_candidates.py                        # 3 window-narrowing regression tests
backend/tests/test_phase4_units.py                      # 2 word-budget regression tests
backend/tests/test_phase14_e2e.py                       # req min/max updated to 3.0/6.0s
README.md                                              # Phase Core status, run commands, real-E2E section
PROJECT_STATUS.md                                       # Phase Core summary section added
CHANGELOG.md                                           # Phase Core entry added
.gitignore                                             # models--*/, .locks/, CACHEDIR.TAG
.env                                                   # piper paths, captions+thumbs enabled (gitignored)
```

---

## 5. Real Provider / Model

**AI Provider:** `qwen` (OpenAI-compatible, hosted Qwen-compatible gateway)

**Effective model:** `coder` (configured via `SSF_AI_MODEL=coder` in `.env`)

**Provenance path:** `AIRouter` → `qwen` → `OpenAICompatibleProvider` → hosted gateway URL (`SSF_AI_BASE_URL`)

All narration records include `provider: "qwen"` and `model: "coder"`. The `ssf_ai_api_key` is read from `.env` and passed as `Authorization: Bearer <key>` header to the gateway; it is never printed, logged, or committed.

**No mock used in production.** Every stage uses the real component (FFmpeg, faster-whisper, PySceneDetect, Piper, the hosted AI gateway, SQLite).

---

## 6. Exact E2E Result

### Live run #5 — 2026-10-08

```
SOURCE:     /tmp/ssf_live_source4.mp4 (30.87s, SHA256 38f591462c9ef…, door-discovery story, Piper speech)
PROJECT:    cfaccb081e4e40818b0099e967276bad
SOURCE ID:  ac6b9e500f1a43629fca13e1693d78d3

ANALYSIS:   6.0s (whisper-base + pyscenedetect, real)

CANDIDATES: 2 candidates scored by real AI (provider: qwen, model: coder)
  #1 score=0.778  window=12.8–29.4s (16.6s)
  #2 score=0.771  window=0.0–17.0s (17.0s)

BATCH:      1 short completed (30.1s narrate→tts→compose→caption→thumbnail→render→validate)
SHORT ID:   63f667706bf246ac92afd84372eae092

REVIEW:     approved (all 11 checklist items true)
PUBLISHABLE: True (server-enforced gate)

FINAL MP4:  1080×1920 @ 30fps, h264/aac, 16.60s, 7,013 kB
```

### Final MP4

| Property | Value |
|---|---|
| Path | `storage/media/projects/cfaccb081e4e40818b0099e967276bad/renders/short_63f667706bf246ac92afd84372eae092.mp4` |
| Resolution | 1080×1920 (9:16 vertical) |
| Codec | h264 video, AAC audio |
| FPS | 30 |
| Duration | 16.60s |
| Size | 7,013 kB |
| Captions | ASS + SRT sidecars (narration source, fingerprint `8b02055ecb…`) |
| Thumbnail | JPEG extracted (`…63f6…thumb-461a6b84.jpg`) |
| Validation | Passed: codec=h264, dimensions=1080x1920, fps=30.0 |

### Narration Provenance (Real AI)

```
origin:   "generated"
provider: "qwen"
model:    "coder"
prompt_id:     <uuid>
prompt_version: <version>
words_per_minute: 150.0
```

### Narration Text (first 300 chars)

```
"One coin. Every stall. No owner. A stranger asks the elders, and their pale
faces answer before their lips do. They say it twice, and that repetition is
the real horror. Someone who belonged to this place simply stopped..."
```

Original AI-generated commentary — not a transcript copy. 40 words, 16.6s window.

---

## 7. Timing Breakdown

| Stage | Duration |
|---|---|
| Source import | 0.0s |
| Analysis (whisper + scenes) | 6.0s |
| Candidate run (real AI eval × 2 windows) | 36.1s |
| Batch → short (narrate + time + TTS + compose + caption + thumbnail + render + validate) | 30.1s |
| Review + approve | 0.0s |
| **Total wall clock** | **~73s** |

(Provenance data collected separately via API.)

---

## 8. Tests

### All tests

```
888 passed, 5 skipped, 4 warnings in 71s
```

### Breakdown

| Suite | Passed | Skipped |
|---|---|---|
| `backend/tests/` (all) | 888 | 5 |
| `test_phase_core_e2e.py` (default, mock AI) | 1 | 3 gated |
| `test_phase_core_e2e.py` (gated, real AI) | 3 | 0 (when `SSF_REAL_AI_E2E=1`) |
| `test_phase_core_failure_modes.py` | 9 | 0 |
| `test_candidates.py` (window narrowing) | +3 | 0 |
| `test_phase4_units.py` (word budget) | +2 | 0 |

---

## 9. Lint / Typecheck / Build

| Check | Result |
|---|---|
| `ruff check backend/src backend/tests` | All checks passed |
| `mypy --strict src` | Success: no issues in 130 source files |
| `tsc --noEmit` (web) | TSC_OK |
| `pnpm build` (web) | Clean |

---

## 10. Environment Issues Found and Resolved

- **flite binary absent** — Live driver used `flite` (flite speech) which was uninstalled. Used repo's own Piper (`runtime/piper-voices/en_US-lessac-medium.onnx`) for lawful speech synthesis instead. Piper is already a dependency.
- **Global Settings vs run requirements** — The most impactful fix: global `candidate_max_duration_s=60.0` meant all runs produced 60s windows regardless of user-requested max. Now requirements genuinely narrow the windows.
- **Caption line overflow** — 32-char narration line (913px) vs 888px safe area. Fixed by width-aware grouping + binary-search wrapping + safe-area clamping of `line_chars`.

---

## 11. Limitations

- **Transcript-driven candidates**: Sources need clear speech. Music-only videos yield few candidates. VLM semantic understanding (Phase 12) is implemented but not wired into the default flow.
- **CPU rendering**: 1080×1920@30 CRF18 `slow` preset is CPU-bound. NVENC policy exists but falls back honestly when no GPU encoder is available.
- **YouTube upload**: Requires real Google OAuth. `SSF_YT_CLIENT=fake` exercises the full upload state machine offline.
- **Offline AI worker**: Implemented but deliberately outside the default flow.
- **Source deduplication**: By SHA256. Re-importing the same file returns 409 `duplicate content`.
- **No secrets in repo**: All API keys, tokens, and credentials live in `.env` (gitignored). The `.env.example` file documents required keys without values.

---

## 12. Explicit Usability Confirmation

The application is usable via the UI without touching internal files or the database:

1. **New project** → **Import video** (local file, copied into project storage)
2. **Analyze** — live progress, real whisper transcription + scene detection
3. **Find candidates** — set count/min/max/topic/tone; real AI scores all windows
4. **Create Shorts** — batch; each short runs narrate→time→TTS→compose→caption→thumbnail→render→validate
5. **Review** — preview plays; start review, tick checklist, **Approve**
6. **Download MP4** — `GET /shorts/{id}/media/video?download=1`; `Content-Disposition: attachment`
7. **Open Video** — direct playback link in short detail page

The short detail page (`/shorts/[id]`) exposes both "Open Video" and "Download MP4" buttons. The download endpoint serves the real file from the path-confined storage path.

---

## 13. Key Findings

1. **Window narrowing was completely bypassed** — `max_duration_s` from the run requirements was loaded but never applied. Every run produced 60s windows. Narration then overflowed at timing. Fix #1 closes this silently.
2. **Narrate validation loop had no budget check** — 2 retries with malformed-JSON/missing-fields checks, but no word-count check. Fix #2 adds it.
3. **Caption grouper could produce 32-char single lines** — The binary-search `wrap_lines()` guarantees a safe-width solution exists; `_must_break()` with width check prevents the grouper from building captions the validator will reject.
4. **Batch sync was never wired** — `enqueue_batch_short_sync` existed but was never called. `ShortRunner.run()` finally hook solves this for all future shorts.
5. **All 10 failure scenarios produce honest, actionable errors** — documented in `test_phase_core_failure_modes.py`.

---

*Report generated 2026-10-08. Production MP4: `storage/media/projects/cfaccb081e4e40818b0099e967276bad/renders/short_63f667706bf246ac92afd84372eae092.mp4`*
