# Known Issues

## FFmpeg 6.1.1 (this host): drawbox x/y expressions with `t` evaluate at init only

- description: `drawbox=x='100+200*t'` renders a STATIC box (expression
  evaluated once at init; verified — moving expression produced zero
  intended pixels, static x produced the full box).
- impact: synthetic test media (and any future feature) cannot animate a
  drawbox on this build; silently static output would masquerade as motion.
- workaround: use `overlay` of an animated source — its x/y expressions are
  evaluated per frame (verified); Phase 5 scenario media uses
  `testsrc2`-patch overlays with `eof_action=pass` (`repeat` + `-shortest`
  swallows concat segments).
- status: resolved-by-workaround (documented in `tests/phase5_scenarios.py`
  and `PHASE_5_REPORT.md`).
- discovered: 2026-10-06.

## PySceneDetect ContentDetector under-scores gray→black cuts

- description: gray(0x404040)→black cuts score ~5–12 at default threshold
  27 (undetected); gray→white scores well above. Low luma delta, not a bug —
  a detector property.
- impact: genuinely dark scene cuts can be missed at default
  `SSF_SCENE_THRESHOLD`; candidate boundaries may span them.
- workaround: none applied (threshold is user-configurable; lowering it
  over-segments bright content). Synthetic scene-cut test media uses a
  gray→white cut so the DEFAULT threshold path is exercised.
- status: open-by-design, documented 2026-10-06.

For every discovered issue record:
- description
- impact
- workaround
- status
- discovered date

Do not silently delete unresolved issues.
