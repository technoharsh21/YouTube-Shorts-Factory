# ADR-017 — Optional vision, geometry-only smart reframing

Status: Accepted (Phase 5, 2026-10-06)

## Context

Phase 4 rendered every Short with a fixed centered 9:16 crop: correct, safe,
and identical for every candidate — but a subject at the left edge of a 16:9
source simply leaves the frame. The obvious fix (let a model emit crop
commands) collides with two hard constraints:

1. **The reframing plan must never produce raw FFmpeg commands.** No
   `shell=True`, no command strings from AI, no executable paths from AI.
   Anything a model can phrase, it can weaponise into the render argv.
2. **No biometric identity information, ever.** Face detection may only mean
   "a face is present here" — never "this is person X". No embeddings, no
   recognition, no cross-video identity linking.

There is also a regression constraint: the verified Phase 4 output must remain
bit-identical when the new features are off — otherwise every existing
short's recorded render fingerprint silently rots.

## Decision

Add a `vision/` module that is **optional by default**
(`vision_enabled=false`, `render_framing="centered"`, `vision_detector="none"`)
and keeps the trust boundary strictly geometric:

- **Detectors are local, CPU-only, download-free.** `basic` is
  frame-differencing motion (deterministic, model-free); `haar` adds OpenCV's
  *bundled* face/upper-body cascades — presence only, binary
  `confidence=1.0` documented as a pass value, cascade path resolved from
  `cv2.data`, never from config strings. cv2 is lazily imported (ADR-014).
- **The reframing plan is a typed document, not a command.**
  `ReframingPlan` carries normalized centers, integer pixel crop coordinates,
  timestamps, optional scene ids, and a fingerprint. The renderer re-validates
  it (`validate_plan`) and builds crop `x`/`y` expressions with its **own**
  piecewise-linear string builder from validated integers (`clip(...,0,max)`
  on both axes). Plan geometry selects *numbers*; only the renderer's own
  code produces FFmpeg arguments, still argv-array-only.
- **Signals are evidence or nothing.** `visual_interest` is computed from
  detections/tracks with per-component evidence recorded; with no eligible
  evidence it stays `null` and the scoring weight renormalises away — exactly
  the Phase 3 semantics.
- **Scene awareness is state hygiene.** Trackers and the motion detector
  reset at scene boundaries (`on_scene_change`), so temporal association never
  crosses a cut; the honest cost (first post-cut sample reports zero motion)
  is accepted rather than papered over.
- **Fingerprint-keyed artifacts** (`vision-analysis`, `reframing-plan`) reuse
  only when the stored fingerprint re-verifies against recomputed config, and
  the render fingerprint embeds the plan fingerprint **only** when a plan is
  actually used — so a smart-mode fallback render is byte-identical to Phase 4.

## Consequences

- **Centered output is provably unchanged.** `plan=None` composes the exact
  Phase 4 filter graph; tests assert sha-identical renders and unchanged
  fingerprints. `vision_enabled=false` skips the `visualize` stage entirely —
  the pipeline is bit-identical to Phase 4.
- **Command injection surface is zero by construction.** There is no code
  path where model or file content reaches FFmpeg arguments; the only inputs
  the expression builder accepts are validated `int` pixel values.
- **Honesty is measurable.** No tracks → `no-eligible-track` plan outcome and
  centered fallback, never a fabricated crop; Haar confidence is labelled
  binary in the schema; post-cut zero-motion frames stay zero.
- **Tracking quality is bounded by design**: EMA smoothing + a configurable
  center-velocity ceiling intentionally lag fast subjects; smoothness beats
  jitter for viewers.
- Cost: motion-based detection names every moving region "motion" — it is a
  geometric signal, not an understanding of the scene. Face "presence"
  weight (0.10 of visual_interest) is deliberately small.
