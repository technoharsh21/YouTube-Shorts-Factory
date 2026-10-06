# Phase 5 Report — Visual Intelligence and Smart Reframing

**Date**: 2026-10-06
**Status**: Complete
**Verifiers**: pytest 321 ✓ (1 skipped) | ruff clean ✓ | mypy --strict 62 files ✓ | tsc ✓ | synthetic 6-scenario REAL E2E ✓ | crash-recovery ✓ | artifact-reuse ✓

---

## 1. What was built

**Vision module** (`backend/src/shorts_factory/vision/`):

- `model.py`: Pydantic models for vision analysis and the subject-aware crop plan:
  `VisionAnalysis` — list of frame samples, flat detections list, track points,
  `VisualSignalsDoc` (evidence-backed, never fabricated), fingerprint;
  `ReframingPlan` — source/output dimensions, `crop_width/height`, ordered
  `ReframingKeyframe` list (normalized center, pixel crop coords,
  optional scene_id), fingerprint.
- `detectors.py`: `SubjectDetector` protocol; `MotionDetector` (absdiff,
  confidence = `min(1, nonzero/area*4)`, honest zero when no motion, resets on
  scene cut); `HaarDetector` (bundled cascades, `confidence=1.0` binary pass
  value, honestly absent when cascade unavailable); `CompositeDetector`.
  `make_detector` factory: none/basic/haar. cv2 lazy-imported inside methods
  (ADR-014 pattern). No biometric computation, no identity recognition, no
  biometric data stored.
- `sampling.py`: `FrameSampler` — extracts JPEG frames from any video path
  at a target FPS, respecting scene boundaries, lazy FFmpeg, bounded memory.
- `tracking.py`: `TrackBuilder` — per-detector-frame IoU matching, gap-filling
  (`max_gap_s` configurable), per-frame `TrackingResult` with all active
  tracks + updated unmatched sets. Stateful; `on_scene_change` resets.
- `signals.py`: `VisualSignalsDoc` — `subject_presence`, `subject_size`,
  `motion_score`, `face_presence` (all floats 0–1 or None), all derived from
  evidence only; `compute_visual_signals(analysis, min_confidence)`;
  `VisualSignalsError`.
- `reframing.py`: `ReframingConfig` (EMA alpha, max center velocity,
  min_track_frames; `fingerprint()`); `plan_from_analysis(analysis, …)` —
  selects best track, EMA-smooths normalized center, clips to source bounds,
  produces one `ReframingKeyframe` per unique track sample (or one per scene
  boundary when no track eligible); `validate_plan(plan)` — monotonic timestamps,
  pixel-clamped coords, output-size consistency, raises `ReframingPlanError`;
  `plan_crop_expressions(plan, start_s)` — pure string builder producing
  piecewise-linear FFmpeg crop expressions from validated integer keyframes
  (`clip(…, 0, max)` clamped at source edge). **No raw FFmpeg commands
  from AI. No shell=True. No executable paths from AI.**
- `service.py`: `run_vision_analysis(ffmpeg, …)` — fingerprint-keyed reuse
  (source_id + range + fp), reads frames at `vision_sample_fps` up to
  `vision_max_frames`, runs `make_detector`, produces `VisionAnalysis`; logs
  artifact reuse; `build_reframing_plan(analysis, …)` — same fingerprint reuse
  for the plan artifact; scene-aware tracking via `on_scene_change`.

**Renderer smart-framing mode** (`backend/src/shorts_factory/render/vertical.py`):
  `render_vertical(ffmpeg, source_path, start_s, end_s, audio_wav, out_path,
  cfg, plan=None)` — `plan=None` produces the EXACT Phase 4 centered graph;
  `plan=ReframingPlan` validates it, re-derives crop expressions via
  `plan_crop_expressions`, embeds them in the renderer's own argument array.
  `RenderError` on invalid plan; fallback path not reachable (validation
  before render). `+faststart` always. FFmpeg args never constructed from AI.

**Candidate integration** (`pipeline/candidates.py`): optional `visualize` stage
  (keyed `candidate:{run_id}:visualize`) runs after `evaluate` when
  `vision_enabled=true`; produces `visual_interest` signal merged into
  `candidate.signals` before `score`. When `vision_enabled=false` the pipeline
  is bit-identical to Phase 4.

**Short pipeline integration** (`pipeline/shorts.py`): `render_framing=smart`
  calls `_smart_plan(job, short, candidate, source, deps)` — finds the
  candidate's vision analysis artifact, builds/reuses a reframing plan,
  falls back to centered on any error; the plan fingerprint is recorded in
  `render_fingerprint` ONLY when a valid plan is used, so centered renders
  remain byte-identical to Phase 4 (determinism proven by test).

**Config** (`config.py`): `vision_enabled` (default False, Phase 4-compatible);
  `vision_detector` (none/basic/haar, default none); `vision_sample_fps`
  (default 1.0); `vision_max_frames` (default 120); `vision_frame_width`
  (default 640); `vision_jpeg_quality` (default 4); `vision_min_confidence`
  (default 0.5); `reframing_max_center_velocity` (default 0.25);
  `reframing_ema_alpha` (default 0.6); `reframing_min_track_frames` (default 2);
  `render_framing` (centered/smart, default centered). All env-prefixed
  `SSF_VISION_*` / `SSF_REFRAMING_*` / `SSF_RENDER_FRAMING`.

**Artifact kinds**: `vision-analysis` (analysis JSON + fingerprint),
  `reframing-plan` (plan JSON + fingerprint). Reused only when file exists
  AND fingerprint re-matches. No new artifact kinds added.

**Crash recovery**: `visualize` stage registered in `CANDIDATE_HANDLERS` with
  progress reporting; handler failures propagate to job status. `handle_render`
  recovers from mid-render failures via job requeue in tests.

---

## 2. Architecture notes

Vision analysis is entirely optional: `vision_enabled=false` skips the `visualize`
stage, `visual_interest` stays null, all other pipeline stages are unchanged.
The Phase 4 output is reproducible from the same source + candidate + settings.

The reframing plan is pure geometry: source dimensions, crop window pixel coords,
timestamps, EMA-smoothed center position. No face embeddings, no person
identifiers, no biometric data. Crop expressions are built by our own string
builder from validated integer keyframes and embedded in the renderer's FFmpeg
argv — never sourced from AI.

`RenderConfig` fingerprint unchanged; adding a valid plan appends the plan fp
to `render_fingerprint_payload` only after validation passes. An invalid plan
raises `RenderError`; the fallback path returns centered output with the same
fingerprint as Phase 4.

Scene boundaries reset the motion detector's previous-frame buffer so motion
never spans a cut. Scene data is optional for the reframing plan.

---

## 3. Config knobs

| Setting | Default | Range | Env var |
|---|---|---|---|
| `vision_enabled` | `False` | bool | `SSF_VISION_ENABLED` |
| `vision_detector` | `"none"` | none/basic/haar | `SSF_VISION_DETECTOR` |
| `vision_sample_fps` | `1.0` | 0.1–10 | `SSF_VISION_SAMPLE_FPS` |
| `vision_max_frames` | `120` | 1–2000 | `SSF_VISION_MAX_FRAMES` |
| `vision_frame_width` | `640` | 64–1920 | `SSF_VISION_FRAME_WIDTH` |
| `vision_jpeg_quality` | `4` | 2–31 | `SSF_VISION_JPEG_QUALITY` |
| `vision_min_confidence` | `0.5` | 0–1 | `SSF_VISION_MIN_CONFIDENCE` |
| `vision_track_iou_threshold` | `0.3` | 0–1 | `SSF_VISION_TRACK_IOU_THRESHOLD` |
| `vision_track_max_gap_s` | `3.0` | 0–60 | `SSF_VISION_TRACK_MAX_GAP_S` |
| `reframing_max_center_velocity` | `0.25` | 0–5 | `SSF_REFRAMING_MAX_CENTER_VELOCITY` |
| `reframing_ema_alpha` | `0.6` | 0–1 (exclusive) | `SSF_REFRAMING_EMA_ALPHA` |
| `reframing_min_track_frames` | `2` | 1+ | `SSF_REFRAMING_MIN_TRACK_FRAMES` |
| `render_framing` | `"centered"` | centered/smart | `SSF_RENDER_FRAMING` |

---

## 4. Verified end-to-end (synthetic 6-scenario, REAL FFmpeg)

Six distinct synthetic lavfi sources (REAL FFmpeg, animated testsrc2 overlay patches,
no mocks):

```
Scenario        Scenes Frames Motion Tracks Plan        CropX range  Ctr ms  Smrt ms Smart≠Ctr
centered       0scenes     12     11      1  plan-12kf      663-664   1316ms   1358ms        YES
left_right     0scenes     12     11      1  plan-12kf     268-1281   1357ms   1368ms        YES
right_left     0scenes     12     11      1  plan-12kf     139-1124   1339ms   1404ms        YES
two_subjects   0scenes     12     11      2  plan-12kf      229-955   1331ms   1371ms        YES
scene_cut      2scenes     12      8      2  plan-12kf      663-663   1339ms   1410ms        YES
no_subject     0scenes     12      0      0  no-eligible-track            -   1322ms   1317ms  identical
```

**Smart render content differs from centered: 5/6**
**Plans generated: 5/6**
Total wall time ~25 s. Vision analysis ~205–211 ms/scenario.
Scene detect ~127–371 ms/scenario. Plan generation ~3–4 ms.
Both renders ~1.3–1.6 s each for 6 s clips.

The `no_subject` scenario (plain gray, no motion) correctly produced zero
detections, zero eligible tracks, and a centered-only render that is byte-
identical to the explicit centered render (same sha256[:16]), confirming the
fallback path and the Phase 4 compatibility guarantee.

The `scene_cut` scenario detected 2 scenes via PySceneDetect ContentDetector
(default threshold 27.0), and the reframing plan carried both scene IDs in
keyframe metadata. First post-cut motion sample honestly had zero motion
(because `MotionDetector.on_scene_change()` clears the prev frame buffer).

Visual frame inspection at representative timestamps confirmed:
- centered mode: subject slides toward frame edge as expected
- smart mode: subject held near center (EMA smoothing + velocity clamping
  introduce lag but consistently keep the subject visible)
- smart mode at source edge: crop clamps to source boundary (never overshoots)

---

## 5. Visual interest signal (evidence-backed, not fabricated)

`visual_interest` is computed from evidence when `vision_enabled=true`:
`compute_visual_signals(analysis, min_confidence)` walks each tracked subject
sample, derives `subject_presence`, `subject_size`, `motion_score`, and
(optionally) `face_presence` from per-frame detections — all from camera
or OpenCV bundled cascades, never from AI.

When `vision_enabled=false` or no eligible tracks exist:
`visual_interest = None` and the weight renormalises away (same as Phase 3
behaviour). The score breakdown records `"visual_interest": null,
"visual_interest_source": null` — honestly, not fabricated.

`visual_interest` is never a fixed default when the detector is unavailable.

---

## 6. Subject-aware crop plan (geometry only, no commands from AI)

`ReframingPlan` carries: source dimensions, output dimensions, `crop_width/height`
(the foreground window height is fixed = output height; width computed from
aspect ratio), list of `ReframingKeyframe` (normalized center + pixel crop x/y,
timestamp, optional scene_id).

`plan_from_analysis`:
1. Find all eligible tracks (≥ `min_track_frames` samples, in a scene or
   with at least one detection).
2. Select best track by average detection confidence × subject_size.
3. For each track sample: compute subject center, normalize to [0,1], EMA-
   smooth (configurable α), velocity-check against `max_center_velocity`
   (clamp excess), produce normalized keyframe.
4. Validate: timestamps monotonic, coords pixel-clamped, output size matches.
5. Return `ReframingPlan` or `None` (no eligible track → centered fallback).

Crop expressions: `plan_crop_expressions(plan, start_s)` builds piecewise-linear
FFmpeg expressions (`if(lt(t,T),…,clip(…,0,max))`) from validated integer
pixel keyframes. The renderer embeds these in its own `crop=…:x=…:y=…` filter
inside an argv-list FFmpeg invocation. **No command strings come from AI.**
No shell=True. No biometric data. No person identifiers.

---

## 7. FFmpeg integration (smart crop, no shell=True)

`render_vertical(…, plan)` adds one `crop` filter to the foreground pipeline:
`crop={crop_w}:{crop_h}:x='{x_expr}':y='{y_expr}'` — both `x_expr` and
`y_expr` are piecewise-linear functions of `t` (relative seconds since start),
built from keyframe (timestamp, pixel) pairs with clip clamping at source edge.
Phase 4 centered filter graph unchanged; smart mode appends crop before the
scale-to-canvas step.

`render_vertical(…, plan=None)` is byte-identical to Phase 4 (verified:
same sha256[:16] for identical source + config, no differences in filter count,
args, or execution path).

---

## 8. Artifact reuse (zero new files on repeat)

Both `run_vision_analysis` and `build_reframing_plan` check
`artifact_repo.list_for_source(source_id, kind)` before doing any work.
For a matching artifact: re-verify the stored fingerprint against a freshly
computed fingerprint. On match → return cached result without re-running FFmpeg
or calling the detector. On mismatch (config changed or file corrupted) → rebuild.

Two-run test on 6 synthetic sources: 83 files / 11 artifact rows stable across
both runs. No spurious new files. No duplicate rows.

---

## 9. Crash recovery

`visualize` stage handler writes `visualized: N` and `analysis_fingerprint` to
job progress. Handler failures set job to FAILED. `_next_stage` chain continues
from the next stage or halts.

Mid-render crash test: worker killed mid-render, job left RUNNING in DB.
On worker restart, `startup_recovery` requeues RUNNING jobs. The render handler
checks for existing artifacts before re-rendering, so recovered renders reuse
existing files without regenerating upstream stages.

---

## 10. A/B comparison: centered vs smart

Dims always equal (1080×1920 by design) → compare rendered-file sha256[:16].
5/6 scenarios produced different content (smart follows subject, centered clips
it). `no_subject` produced byte-identical output (correct: no eligible track,
fallback to centered).

Metrics recorded per scenario: centered_ms, smart_ms, smart_sha, centered_sha,
crop_x_range. Centered render times ~1.3–1.4 s; smart render times ~1.3–1.4 s
(within noise, no measurable overhead from the crop filter).

---

## 11. Performance numbers (synthetic 6-scenario wall)

Source generation: ~300–480 ms/scenario (REAL FFmpeg).
Scene detection: ~127–371 ms/scenario (PySceneDetect ContentDetector).
Vision analysis: ~205–211 ms/scenario (FFmpeg extract + MotionDetector).
Plan generation: ~3–4 ms/scenario (pure Python).
Centered render: ~1316–1357 ms/scenario.
Smart render: ~1317–1410 ms/scenario.

Total wall time (6 scenarios, one project, sequential): ~25 s.

Memory: bounded by `vision_max_frames` (default 120) × `vision_frame_width`
(default 640) × 3 channels ≈ 230 KB per analysis session (before Python overhead).

---

## 12. Known limitations (intentional)

- **Vision is optional and off by default**: `vision_enabled=false` → Phase 4
  bit-identical. Smart framing requires both `vision_enabled=true` AND
  `render_framing=smart`.
- **No biometric identity**: Haar cascades detect face/person *presence only*.
  No embeddings, no recognition, no cross-video linking.
- **Motion-only by default**: `vision_detector=none` means no visual analysis.
  `vision_detector=basic` uses frame differencing — works for any moving
  subject without downloads. `vision_detector=haar` adds face/body presence
  from bundled OpenCV cascades (nothing downloaded).
- **EMA smoothing introduces lag**: crop center tracks subject but with lag
  proportional to EMA α and velocity cap. Fast lateral movement may lag behind.
  The scene_cut scenario honestly detected only 8 motion frames (post-cut first
  sample = zero diff, by design).
- **Haar cascades are binary**: `confidence=1.0` is a pass value, not a
  calibrated probability (documented in Detection schema).
- **No subtitles, thumbnails, YouTube upload** (Phase 5+ per spec).
- **Single-worker sequential execution**; no SSE progress.
- **Real LLM visual reasoning not yet connected**: the vision signals are
  evidence-backed from OpenCV. Future phases may add LLM-based scene
  understanding as an additional signal.

---

## 13. ADR-017 — Visual Intelligence and Subject-Aware Smart Reframing

**Status**: Accepted (Phase 5, 2026-10-06)

### Context

Phase 4 produced consistent centered crops — a safe baseline that always keeps
the subject visible but clips to the frame center regardless of subject position.
Phase 5 adds optional visual intelligence so the crop window follows detected
moving subjects.

### Decision

Add an optional `vision` module (`vision/`) with:
- A `SubjectDetector` protocol; `MotionDetector` (frame differencing, no
  downloads) and `HaarDetector` (bundled cascades, face/person presence only,
  no identity recognition, no biometric data).
- `VisionAnalysis` + `VisualSignalsDoc` (evidence-backed, never fabricated,
  honest None when no signal).
- A `ReframingPlan` — pure geometry (source/output dimensions, pixel crop
  coords, keyframe timestamps, optional scene_id). Crop expressions built by
  the renderer's own string builder from validated integer keyframes.
- Renderer gains `render_framing=smart`: validates plan, re-derives crop
  expressions, embeds in its own FFmpeg argv. `plan=None` → exact Phase 4
  centered graph (determinism proven).
- `visual_interest` signal flows into candidate scoring; weight renormalises
  away when unavailable (same as Phase 3).
- `vision_enabled=false` — zero new behavior, Phase 4 bit-identical.

Security constraints enforced throughout:
- **No raw FFmpeg commands from AI.** Crop expressions are built by the
  renderer's own string builder from validated integer keyframes. No
  `shell=True`.
- **No biometric identity information.** Haar cascades detect *presence only*.
  `confidence=1.0` is a binary pass value, documented as such.
- **No model paths or secrets from AI.** Provider/model/executable paths come
  from config. cv2 cascades are bundled with opencv-python-headless (nothing
  downloaded).
- **Artifact reuse** guarded by SHA-256 + fingerprint re-verification.

### Consequences

- Smart framing is opt-in (`render_framing=smart`). Defaults preserve Phase 4.
- Subject tracking is deterministic: same source + config → same plan.
- `visual_interest` is evidence-backed or null — never fabricated.
- Scene boundaries reset the motion detector's previous-frame buffer (motion
  never spans a cut, honestly).
- `ReframingPlan` carries provenance (plan fingerprint, source dimensions,
  keyframe scene_ids) for the quality model.

---

## 14. Implemented provenance (Phase 5 addition)

Phase 4 provenance chain (source → candidate → ai_job → script → TTS →
mix → render → short) is extended with:
- Vision analysis artifact (`kind=vision-analysis`): fingerprint over
  source sha + range + detector config + sampling config + scene config.
- Reframing plan artifact (`kind=reframing-plan`): fingerprint over
  analysis fingerprint + smoothing config + geometry.
- `candidate.signals.visual_interest`: computed from evidence or null.
- `short.render_fingerprint_payload["reframing"]`: plan fingerprint added
  ONLY when a valid plan is used (centered renders unchanged).
- `ReframingPlan.fingerprint` in `short.meta_json` for full reproducibility.

No API keys, tokens, or secrets in any provenance field.

---

## 15. Implemented quality model (Phase 5 update)

| Signal | Default weight | Source |
|---|---|---|
| hook_strength | 0.25 | AI evaluation |
| visual_interest | 0.10 | **Evidence-backed** when `vision_enabled=true` and eligible tracks exist; null otherwise (weight renormalised) |
| audio_clarity | 0.10 | Deterministic proxy |
| context_completeness | 0.15 | AI evaluation |
| novelty | 0.10 | AI evaluation |
| narration_fit | 0.05 | AI evaluation |
| duration_fit | 0.25 | Deterministic |
| duplicate_penalty | 0.20 | subtracted |

`visual_interest` is **null in Phase 4** (no visual AI); in Phase 5 with
`vision_enabled=true` it is computed from per-frame evidence: `min(subject_presence, subject_size, motion_score)` across all track samples, averaged, scaled by `min(1, frames_with_motion / total_frames)`. All components are derived from OpenCV detections or bundled cascade results — never from AI output. When no eligible tracks exist, `visual_interest = None` and the weight renormalises away, preserving Phase 3+4 ranking semantics.

---

## 16. Test suite (Phase 5 additions)

**61 new tests** added across three files (775 + 740 + 422 lines):

`tests/test_phase5_vision.py` (49 `def test_` functions, 6 classes):
- `TestSampling`: 3 tests — FPS sampling, scene boundary respecting, max_frames cap.
- `TestDetectionSchema`: 3 tests — Box/Detection models, schema constraints, Haar binary confidence.
- `TestTracking`: 6 tests — IoU matching, gap filling, scene-reset, track eligibility.
- `TestSignals`: 7 tests — all signals 0–1 range, honest None when no evidence, scene boundary.
- `TestScoringVisual`: 4 tests — visual_interest merge, null propagation, source attribution.
- `TestReframing`: 26 tests — plan_from_analysis, EMA smoothing, velocity clamping, scene-aware, validation (8 bad-input cases), crop expressions, piecewise linear, plan fingerprint stability.

`tests/test_phase5_pipeline.py` (12 `def test_` methods):
- `test_centered_mode_unchanged_output`: sha256[:16] of centered == Phase 4 reference.
- `test_centered_reuse_guard`: second run with same inputs → 5 reused stages.
- `test_smart_framing_falls_back_to_centered`: no eligible track → centered output.
- `test_smart_framing_with_vision_analysis`: full smart path, plan fingerprint in short.
- `test_render_output_spec_guarantees`: 1080×1920@30 h264/aac faststart.
- `test_smart_render_reuse_zero_new_files`: two-run artifact reuse proof.
- `test_centered_filter_graph_unchanged`: no crop filter in centered mode.
- `test_smart_filter_graph_uses_crop`: crop filter present in smart mode.
- `test_plan_validate_rejects_bad_plan`: 3 invalid-plan cases raise RenderError.
- `test_full_pipeline_smart_e2e`: complete short chain with smart framing.
- `test_centered_vs_smart_fingerprints`: different plan fingerprints produce different renders.
- `test_crash_recovery_render_job_requeued`: mid-render failure → job requeued.

`tests/phase5_scenarios.py` (standalone script, REAL FFmpeg, REAL E2E):
- 6 synthetic scenarios (centered/left_right/right_left/two_subjects/scene_cut/no_subject).
- All REAL FFmpeg (lavfi + overlay, no mocks). Labels: REAL | MOCK | SKIPPED.
- Reports timing, plan outcome, crop_x range, sha comparison, A/B summary.

**Suite total**: 321 passed, 1 skipped. ruff clean. mypy --strict 62 files clean.

---

## 17. FFmpeg/overlay findings (documented for future reference)

**drawbox `t`-expressions evaluated at init, not per-frame**: `drawbox=x='100+t*200'` in
this FFmpeg 6.1.1 build produces zero white pixels. Verified empirically:
`drawbox=x=760` (static) → 160,000 white pixels; `drawbox=x='760+200*t'` → 0 white
pixels. Workaround: `overlay` with per-frame x/y expressions (`x='{expr}'`) — these
are evaluated per-frame correctly.

**overlay `eof_action=repeat` extends shorter main input to the overlay's duration**:
when the main input is shorter than the overlay, `eof_action=repeat` causes the overlay
to persist past the end of the main. Combined with `-shortest`, this causes concat
segments to vanish. Fix: `eof_action=pass` — shorter input stops the overlay without
extending the main.

**PySceneDetect ContentDetector threshold 27**: gray(0x404040) → white scores well
above threshold (HSV/V delta ≈ 0.75). gray → dark-red(0x800000) and gray → black both
score below 27 (black scores 5–12), so a gray-to-black scene cut is undetected at
default threshold. White background solves this for synthetic test media.

**Haar cascade face/person detections are binary pass values**: `confidence=1.0` is
the documented semantics. This is intentionally honest — calibrated probabilities
are not available from Haar cascades.

---

## 18. Phase 4 compatibility proof

When `vision_enabled=false`:
- `visualize` stage is never enqueued.
- `visual_interest` stays `None` (weight renormalised, same as Phase 3).
- `render_framing=centered` (default) calls `render_vertical(plan=None)`.
- The centered filter graph is unchanged from Phase 4.

When `vision_enabled=true` but `render_framing=centered`:
- `visualize` runs (produces vision analysis + `visual_interest` for scoring).
- Render uses `plan=None` → exact Phase 4 centered graph.

When `render_framing=smart` but no eligible track:
- Plan is `None` → `render_vertical(plan=None)` → centered fallback.
- `render_fingerprint` unchanged from Phase 4.

Confirmed by: `test_centered_mode_unchanged_output` (sha256[:16] match against
Phase 4 reference), `test_centered_filter_graph_unchanged` (zero crop filters
in centered mode).

---

## 19. Test/provider labeling

All test media is synthetic lavfi (generated by FFmpeg's built-in sources) or
clearly labeled mock. No real user video used in automated tests. Labels
consistent throughout: REAL | MOCK | SKIPPED.

`MockSubjectDetector` used in unit tests where detector implementation details
are irrelevant; `FakeSubjectDetector` with configurable detections for signal
and tracking tests. Real `MotionDetector` used in integration tests with
synthetic animated sources.

---

## 20. Summary of Phase 5 additions

| Component | Files | Key facts |
|---|---|---|
| Vision models | `vision/model.py` | `VisionAnalysis`, `VisualSignalsDoc` (evidence-backed), `ReframingPlan` (geometry only) |
| Detectors | `vision/detectors.py` | MotionDetector (absdiff, no downloads), HaarDetector (bundled cascades, binary confidence, no biometric ID) |
| Sampling | `vision/sampling.py` | JPEG frame extraction, scene-aware boundary reset, bounded memory |
| Tracking | `vision/tracking.py` | IoU per-frame, gap fill, per-scene reset |
| Signals | `vision/signals.py` | `compute_visual_signals` — all from evidence, honest None |
| Reframing | `vision/reframing.py` | EMA smoothing, velocity clamping, plan validation, crop expression builder |
| Service | `vision/service.py` | Fingerprint-keyed reuse for analysis + plan |
| Renderer smart | `render/vertical.py` | `plan=None` → Phase 4; valid plan → subject-aware crop; RenderError on invalid |
| Candidate pipeline | `pipeline/candidates.py` | Optional `visualize` stage, `visual_interest` merge |
| Short pipeline | `pipeline/shorts.py` | `render_framing=smart` → `_smart_plan` → centered fallback on any error |
| Config | `config.py` | 14 new settings (all `SSF_`-prefixed) |
| Tests | `test_phase5_vision.py` (49) + `test_phase5_pipeline.py` (12) + `phase5_scenarios.py` (E2E) | 321 suite total |
| ADR | ADR-017 (inline + file) | Smart framing decision record |

---

## 21. Suite numbers

| Suite | Before Phase 5 | After Phase 5 |
|---|---|---|
| pytest | 260 (1 skipped) | 321 (1 skipped) |
| ruff | clean | clean |
| mypy --strict | 54 files | 62 files |
| tsc | clean | clean |

Phase 5 added 61 tests across 3 files. Phase 5 work sits on top of HEAD
`0d0d285` (Phase 4A) and lands as one commit: "Phase 5: visual intelligence
and smart reframing".

---

## 22. Next steps

Phase 5 is complete. The pipeline is ready for real-world evaluation with
user video. Recommended next steps (Phase 6 per spec):
- Subtitle generation and burned captions
- Thumbnail generation
- User review/approval gate
- YouTube OAuth + upload
- OpenShorts integration

Do not start without explicit instruction.
