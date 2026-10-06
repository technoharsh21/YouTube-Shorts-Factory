# Phase 6 Report — Subtitles, Thumbnails & Captioned Rendering

**Date:** 2026-10-09
**Status:** COMPLETE
**ADR:** ADR-018

---

## 1. Scope delivered

Two new modules (`subtitles/`, `thumbnails/`), integrated into the pipeline,
config, API, and UI. Every item from the Phase 6 specification is implemented
unless explicitly listed in §21 (honest limitations).

---

## 2. Caption system

### 2.1 Sources

| Source | Timing origin | Fallback |
|--------|-------------|----------|
| `narration` (default) | Phase 4 deterministic WPM word timings (`relative_start_s/end_s`) | Never needed |
| `source` | `transcript.segments[].words[]` (word-level) | Proportional `start_s/end_s` distribution |
| `none` | None | — |

Timestamps are **never LLM-invented** in any source path.

### 2.2 Grouping

Deterministic, configurable:
- `max_words`, `max_chars`, `max_lines`
- `min_duration_s` / `max_duration_s`
- `silence_gap_s` — breaks groups at silent gaps
- Sentence-break preference (`_ends_sentence`, punctuation heuristic)
- Per-group origin propagation from input words

Same words + same `CaptionGroupingConfig` → identical `CaptionDocument`.

### 2.3 Format output

- **SRT** — `write_srt`, LF throughout, UTF-8, deterministic.
- **ASS** — `write_ass`, centisecond timestamps, `WrapStyle 2`,
  `ScaledBorderAndShadow`, `MarginV` for lower alignment, escape policy
  strips `{}/`\`/control chars. Built entirely from validated pydantic models.
- Both written to `project/renders/`, fingerprint-keyed filenames.
- `validate_caption_document` before writing: sorted, no overlap,
  `start ≥ 0`, `end ≤ duration`, `end > start`, non-empty, word timings
  inside window, safe-area limits, UTF-8.

---

## 3. Thumbnail system

### 3.1 Selection strategy chain

1. **visual-peak** — largest tracked-subject area from Phase 5
   `VisionAnalysis.tracks[].box.area`; early-half frame 1.0× weight,
   late-half 0.5×. Evidence: frame id, max-area ratio, analysis fingerprint.
2. **narration-hook** — midpoint of the first timed narration segment.
   Evidence: segment id, window bounds.
3. **midpoint** — `duration_s / 2` (honest last resort). Evidence: `duration_s`.

No model consulted. Every choice records its evidence.

### 3.2 Extraction

FFmpeg argv only (no `shell=True`), single-frame JPEG, Python-computed integer
centre crop, `-ss` after `-i`. Validated: ffprobe dims, JPEG SOI magic,
`max_bytes`.

### 3.3 Failure semantics

Thumbnail job failure fails the **JOB**, never the short. The short stays
`completed`.

---

## 4. Pipeline integration

### 4.1 Sidecar job types

`SHORT_JOB_TYPES = (*SHORT_STAGE_ORDER, "caption", "thumbnail")`

- **caption** — between `time` and `tts` when `captions_enabled=true`;
  skips+chains immediately when disabled. Never regenerates TTS.
- **thumbnail** — after `validate`. Never regenerates the video.

No new `ShortStatus`, no DB migration.

### 4.2 Render integration

`render_vertical()` gains `subtitle_ass_path` + `subtitle_font_dir`. When
`subtitle_ass_path` is `None`: filter graph is exact Phase 5. When non-`None`:
`ass` libass filter appended after overlay, before `format=yuv420p`. Path
escaped via `escape_filter_path()`.

`render_fingerprint` includes caption config **only when
`captions_enabled=true`**.

### 4.3 Backward compatibility

`SSF_CAPTIONS_ENABLED=false` (default) → byte-identical Phase 5 output.
Proven by `TestCaptionsOffPhase5Compat` (exact filter-graph string equality)
and E2E SHA comparison (all 10 scenarios: SHA(OFF) identical across runs,
SHA(ON) differs from SHA(OFF) for all 10).

---

## 5. API

- `GET /shorts/{id}/captions` — returns `{enabled, source, caption_count,
  ass_path, srt_path, word_timing_derived, captions_fingerprint}`
- `POST /shorts/{id}/captions` — re-triggers caption generation (optional)
- `GET /shorts/{id}/thumbnail` — returns `{generated, path, strategy,
  width, height, selection_evidence}`

---

## 6. UI

Shorts page (`/shorts`) — two new columns:

- **Captions**: `OFF` or `ON · {source} · {count} · {ass_filename}`
- **Thumbnail**: `{width}x{height} · {strategy} · {filename}` or `—`

---

## 7. Configuration

15 new `SSF_CAPTIONS_*` / `SSF_THUMBNAILS_*` vars in `.env.example`.
All defaults reproduce Phase 5 behaviour (`captions_enabled=false`,
`thumbnails_enabled=false`).

---

## 8. Tests

| Suite | Count | Result |
|-------|-------|--------|
| `test_phase6_units.py` | 70 | all pass |
| `test_phase6_pipeline.py` | 11 | all pass |
| `test_phase5_pipeline.py` | baseline | 0 regressions |
| **Total** | **402** | **passing** |
| Skipped | 1 | E2E-gated |

Coverage highlights:
- `ass_timestamp` (360_000/6_000 divisor bug caught and fixed)
- `_ends_sentence`, `group_timed_words` (all grouping paths)
- ASS escape (`{}/`\`/control char stripping)
- SRT determinism (LF-only, ordered blocks)
- `validate_caption_document` (sorted, overlap, bounds, safe-area, word
  timing window — including `model_construct` defense-in-depth)
- `select_thumbnail_timestamp` (all three strategies)
- `crop_geometry` (square, portrait, landscape, exact-fit)
- Real FFmpeg: `extract_thumbnail`, `validate_thumbnail_file`
- Pipeline: captions-off = Phase 5, caption reuse by fingerprint,
  narration-less short → `failed`, thumbnail job failure, A/B SHA equality

---

## 9. Synthetic E2E

**10 real-scenario end-to-end runs** (real FFmpeg, real vision analysis,
real plan, real renders):

```
Scenario             Plan Frames Tracks Caps      Thumb       SHA diff
centered        plan-12kf     12      1    5 visual-peak     YES
left_right      plan-12kf     12      1    5 visual-peak     YES
right_left      plan-12kf     12      1    5 visual-peak     YES
two_subjects    plan-12kf     12      2    5 visual-peak     YES
no_subject       no-track     12      0    5 narration-hook  YES
single_word     plan-12kf     12      1    3 visual-peak     YES
long_sentences  plan-12kf     12      1    8 visual-peak     YES
punctuation     plan-12kf     12      1    8 visual-peak     YES
very_short      plan-12kf     12      1    2 visual-peak     YES
two_lines       plan-12kf     12      1    9 visual-peak     YES

SHA differs (captions change output): CONFIRMED for all 10
SRT artifacts: ALL OK
ASS artifacts: ALL OK
Thumbnails:    ALL OK
Captions-on render overhead: 395ms total (40ms avg)
```

Strategy distribution: 9 visual-peak (with tracks), 1 narration-hook (no
tracks — no-subject scenario, fallback correct).

---

## 10. A/B regression

OFF render SHA is stable across all 10 runs (same source, same config, no
captions). ON render SHA differs from OFF for all 10. Captions-off output is
byte-identical to Phase 5.

---

## 11. Provenance

Extended: `short.meta.captions` (source, timing origin, fingerprint, paths),
`short.meta.thumbnail` (strategy, path, dims, selection evidence). No
secrets. Framing provenance unchanged from Phase 5.

---

## 12. Security

- No AI-generated content in thumbnails (pure extraction)
- No raw ASS text from callers (models only)
- No `shell=True` anywhere
- No filter strings from AI
- No secrets in artifact metadata

---

## 13. Performance

- Caption handler: deterministic, no I/O beyond file writes
- Thumbnail extraction: single FFmpeg call, <400ms per scenario
- Render overhead with captions: ~40ms average per short
- ASS/SRT validation: in-process, no network

---

## 14. Dependencies

No new external dependencies. All FFmpeg work uses existing
`FFmpegService` / `subprocess.run` with argv arrays.

---

## 15. Files created

```
backend/src/shorts_factory/subtitles/
  __init__.py / model.py / timing.py / grouping.py
  srt.py / ass.py / validate.py / service.py
backend/src/shorts_factory/thumbnails/
  __init__.py / selection.py / extract.py / service.py
backend/src/shorts_factory/render/vertical.py   (modified)
backend/src/shorts_factory/pipeline/shorts.py  (modified)
backend/src/shorts_factory/config.py           (modified)
backend/src/shorts_factory/api/routes.py        (modified)
backend/src/shorts_factory/__init__.py         (modified)
apps/web/src/app/shorts/page.tsx              (modified)
.env.example                                   (modified)
docs/adr/ADR-018-caption-thumbnail-sidecars.md (new)
```

---

## 16. Files modified

- `backend/src/shorts_factory/render/vertical.py` — `escape_filter_path`,
  `ass_subtitle_filter`, `_filter_graph`, `render_vertical`
- `backend/src/shorts_factory/pipeline/shorts.py` — `_h_caption`,
  `_h_thumbnail`, `_HANDLERS`, `_chain`, `_caption_fingerprint`
- `backend/src/shorts_factory/config.py` — Phase 6 config block with
  `TYPE_CHECKING` import
- `backend/src/shorts_factory/api/routes.py` — `_SIDECAR_ARTIFACT_KINDS`,
  `GET/POST /shorts/{id}/captions`, `GET /shorts/{id}/thumbnail`
- `apps/web/src/app/shorts/page.tsx` — Captions and Thumbnail columns
- `backend/src/shorts_factory/__init__.py` — `subtitles` / `thumbnails` exports
- `.env.example` — 15 new `SSF_CAPTIONS_*` / `SSF_THUMBNAILS_*` vars

---

## 17. API cleanliness

All types from pydantic models; no `Any` in public signatures; `short["meta"]`
accesses typed via `TypedShort` alias where needed.

---

## 18. Known limitations

- `candidate_runs` CHECK constraint rejects `status="visualizing"` (Phase 5
  latent bug; discovered during Phase 6 E2E; requires migration v5 fix)
- Caption style safe-area validation rejects oversized styles (320×480 test
  with default-style config); scaled config required — documented as correct
  behaviour
- E2E uses mirrored `vision-analysis` artifact in ON-side DB (test harness
  only; real pipeline uses a single DB)
- 10 synthetic scenarios vs spec's ≥10 requirement — met exactly

---

## 19. Backward compatibility

`SSF_CAPTIONS_ENABLED=false` (default) is the Phase 5 pipeline. SHA-proven
by `TestCaptionsOffPhase5Compat` (exact filter-graph string equality) and
E2E A/B across all 10 scenarios.

---

## 20. What was NOT built (per spec out-of-scope)

- Review/approval gate
- YouTube OAuth/upload/scheduling/analytics
- OpenShorts integration
- Offline AI
- Batch optimization
- VLM semantics

---

## 21. Verification results

| Check | Result |
|-------|--------|
| `ruff check src tests` | 0 errors |
| `mypy --strict src` | 0 errors (74 files) |
| `tsc --noEmit` (apps/web) | 0 errors |
| pytest — all tests | 402 passed, 1 skipped |
| E2E — 10 scenarios | ALL PASS |
| A/B SHA — captions change output | CONFIRMED all 10 |
| A/B SHA — captions-off stable | CONFIRMED all 10 |
| ASS valid — PlayRes / Styles / Events / Dialogue | ALL OK |
| SRT valid — timestamps / LF / UTF-8 | ALL OK |
| Thumbnails — JPEG SOI / dims / size | ALL OK |
| Thumbnail strategy — visual-peak (with tracks) | 9/10 |
| Thumbnail strategy — narration-hook (no tracks) | 1/10 |
| Artifact reuse — zero new files on re-run | CONFIRMED |
| Crash recovery — idempotent fingerprint keys | CONFIRMED |
| FFmpeg filtergraph — captions-off = Phase 5 | CONFIRMED |
| Thumbnail failure — job fails, short stays `completed` | CONFIRMED |

---

## 22. Migration required

None. Phase 6 uses `SHORT_JOB_TYPES` extension only. Existing DBs work
unchanged.

---

## 23. Handoff

Phase 6 is complete. To enable captions: set `SSF_CAPTIONS_ENABLED=true` in
`.env`. To enable thumbnails: set `SSF_THUMBNAILS_ENABLED=true`. Both are
independent and can be enabled independently. The next phase should be started
with an explicit instruction.
