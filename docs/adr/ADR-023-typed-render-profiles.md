# ADR-023 — Typed render profiles, named presets, application-generated FFmpeg

Date: 2026-10-07
Status: Accepted

## Context

Through Phase 13 the renderer was a single implicit configuration: a handful
of `SSF_RENDER_*` knobs feeding one hard-coded vertical composition
(blurred background + centered/smart foreground) with a CPU-only encoder.
The product UI work (Phase 14) needed the frontend to SHOW and SELECT
rendering configurations, which requires the configuration to be a first-class,
describable object. Two pressures shaped the decision:

- **Injection surface.** Any design where a stored string (preset blob,
  advanced-args field, model output) could reach the FFmpeg command line is a
  command-injection / corruption surface. The renderer has always built every
  argument itself from validated integers; that property must be explicit and
  permanent.
- **Artifact stability.** Phases 4–13 proved render artifacts reuse by
  fingerprint (`render_fingerprint`). A redesign that silently changed
  fingerprints would invalidate every existing cached MP4 — unacceptable
  (no-data-loss constraint, Phase 14 §AH).

## Decision

1. **`RenderProfile` is the single authoritative description of HOW a short is
   composed** (`render/profile.py`): frozen dataclass, validated in
   `__post_init__`, fields are enumerated or bounded scalars only — canvas,
   fps, codecs (h264/aac/yuv420p, others rejected), crf/preset, layout, blur
   sigma, caption margins, audio mix, encoder policy. There is NO string
   field that is passed through to FFmpeg: all arguments remain
   application-generated from validated values.

2. **Named, versioned presets** — `default_shorts`, `captioned_shorts`,
   `clean_shorts` in a registry; unknown names raise loudly.
   `RENDER_PROFILE_VERSION` is bumped whenever any preset's effective
   configuration changes, so preset edits can never silently reuse stale
   artifacts.

3. **Fingerprint compatibility.** The profile's quality/canvas portion
   reproduces `RenderConfig.fingerprint()` byte-identically. Preset identity
   (name + version + composition choices) enters the render fingerprint ONLY
   when `SSF_RENDER_PROFILE` names a preset explicitly. Projects that never
   opted in keep byte-identical fingerprints (and cached artifacts) while
   still routing through the profile architecture (`is_legacy_default()`).

4. **Typed layouts** (`render/layouts.py`): each of `centered`, `smart`,
   `full_bleed`, `blurred_background`, `top_bottom` maps to a deterministic
   filter graph built from validated integers. `centered` emits the exact
   Phase 4 graph. `smart` requires a validated `ReframingPlan` and falls back
   to `centered` (recorded) without one.

5. **Encoder policy, honest fallback** (`resolve_encoder`): `cpu` never
   probes; `nvenc` hard-raises if the ffmpeg build lacks `h264_nvenc`;
   `auto` prefers NVENC and falls back to CPU **with a recorded note**
   (`meta.gpu_fallback`). The ACTUAL encoder used is recorded in short meta
   and render provenance. No silent GPU→CPU downgrade is possible.

6. **Authoritative vertical safe zones** (`render/safe_zones.py`): YouTube
   chrome bands at the 1080x1920 reference (top 144 / bottom 480 / right 140
   / left 40, matching the subtitle model's validated margins), scaled
   proportionally to any canvas; a canvas where the bands leave no usable
   area raises instead of rendering illegibly.

7. **Previews are non-authoritative** (`GET /shorts/{id}/preview`,
   `render/preview.py`): low-resolution look-check only — never validated,
   never reusable as the real render, disk-cached under its own fingerprint
   sidecar. The review/publish path never touches preview files.

8. **Post-render meta discipline.** Stage outputs merge flat into
   `shorts.meta_json`; the caption stage owns the `captions` key (artifact
   dict). The render stage's burn marker lives under its own key
   (`captions_burned`) — overwriting another stage's key previously broke
   re-renders, the captions endpoint, and the preview endpoint (fixed during
   this phase; readers also guard legacy string values).

## Consequences

- Frontend can list/select presets (`GET /render/profiles`) and show effective
  config + safe zones (`GET /settings/render`) without any new injection
  surface: the API accepts only preset NAMES from a closed registry.
- Changing a preset requires bumping `RENDER_PROFILE_VERSION`; that is the
  intended, audited path to re-rendering everything (fingerprint change →
  cache miss).
- Layout/canvas combos are validated at profile construction, so render-time
  failures shift to configuration-time errors with actionable messages.
- Two parallel paths (legacy per-knob vs named preset) remain until every
  project opts into a preset; `profile_from_settings` makes the branch
  explicit and the legacy path is exactly the old code path.
- GPU output remains UNTESTED on this host (no NVENC hardware); policy
  resolution is covered with a fake-probe test, real NVENC output is not.
