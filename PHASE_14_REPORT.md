# Phase 14: Full Product UI + Dashboard + Renderer Architecture

**Status: Complete**

The frontend reached backend parity — a real product surface (dashboard,
project workflow, batches, candidate semantics, review workspace, jobs,
YouTube, AI/Models, Offline AI, settings) — and the renderer became a typed,
versioned, composable architecture (ADR-023) with zero new injection surface.
No analytics, no new pipeline features, no backend replacement: every
authority (approval, publishability, upload, scheduling, transitions) stayed
server-side and untouched.

## What was built

### Renderer architecture (`render/`, ADR-023 — `docs/adr/ADR-023-typed-render-profiles.md`)

| File | Purpose |
|------|---------|
| `profile.py` | Frozen validated `RenderProfile` (canvas/codecs/crf/layout/blur/caption margins/audio mix/encoder policy). `RENDER_PROFILE_VERSION = 1`; presets `default_shorts` / `captioned_shorts` / `clean_shorts`; `profile_from_settings` (empty `SSF_RENDER_PROFILE` ⇒ exact legacy path); `resolve_encoder` (cpu no-probe / nvenc hard-raise / auto honest fallback + note); `identity_payload`, `is_legacy_default`, `fingerprint()` byte-identical to `RenderConfig` for the default. |
| `layouts.py` | Five typed layouts → deterministic filter graphs: `centered` (byte-identical to Phase 4 graph), `smart` (plan-gated, centered fallback), `full_bleed`, `blurred_background`, `top_bottom`. Every argument application-generated from validated integers. |
| `safe_zones.py` | Authoritative YouTube chrome bands (1080x1920 reference: top 144 / bottom 480 / right 140 / left 40), scaled to any canvas, caption margins honored, degenerate canvases raise. |
| `preview.py` | Low-resolution preview render (non-authoritative), used by the preview endpoint. |

Fingerprint semantics: preset identity (name + version + layout + margins +
audio) enters the render fingerprint ONLY when a named preset is selected —
legacy projects keep byte-identical fingerprints and reuse cached MP4s
(proven by byte-identical fingerprint tests); switching presets provably
changes the fingerprint (proven by a two-full-flow E2E).

### Product API (`api/product_routes.py`, read-only)

- `GET /dashboard` — real counts + activity feed; honest zeros, no fabricated
  stats, no analytics.
- `GET /render/profiles`, `GET /render/profiles/{name}` — preset registry
  (names, version, layout, captions); unknown name → 404.
- `GET /settings/render` — effective config + scaled safe zones; secret-named
  fields structurally absent (test scans the payload for forbidden
  substrings).
- `GET /shorts/{id}/preview` — non-authoritative look-check, disk-cached per
  (source, range, profile, captions, audio) fingerprint sidecar; never
  validated, never an artifact, never publishable.

### Encoder policy (config + `media/ffmpeg.encoder_available`)

`SSF_RENDER_ENCODER = cpu|nvenc|auto`. CPU: no probe. NVENC: hard raise when
the ffmpeg build lacks `h264_nvenc`. AUTO: NVENC when present, else CPU with
a recorded `gpu_fallback` note. The ACTUAL encoder lands in short meta +
render provenance — no silent downgrade path exists.

### Frontend (`apps/web`, Next.js + TypeScript, 14 routes)

Dashboard `/`; Projects `/projects`, `/projects/[id]` (workflow checklist
Create→Upload→Analyze→Configure→Batch→Review→Publish with real ✓/◉/○ state
from server data, gated actions with reasons); Batches `/batches`,
`/batches/[id]` (counts, progress, per-item state, no raw DB IDs); candidate
run `/candidates/[runId]` (semantics tagged **Observed / Inferred /
Uncertain** — model speculation never presented as fact); Shorts `/shorts`,
`/shorts/[id]` (review workspace; actions gated by server state; existing
server-authoritative review system preserved); Jobs `/jobs` (sanitized
errors, retry/cancel only where the backend allows); YouTube `/youtube`;
AI/Models `/ai` (Phase 13 providers/models/tasks/health, read-only);
Offline AI `/offline` (A→USB→B→USB→A workflow, export/import/jobs);
Settings `/settings` (grouped effective config, presets with Effective
badge, secret fields never rendered — the removed YouTube-connect form lives
on `/youtube` only). Every page implements loading/empty/error/disabled
states with actionable errors; polling is controlled (stops on terminal
states and while the tab is hidden); responsive from 1280px; dark theme.

**Security posture (verified by tests):** the frontend never receives API
keys, OAuth refresh tokens, authorization headers, or internal secrets;
approval, publishability, upload, scheduling and review transitions remain
exclusively backend-enforced; the UI only reflects server state.

## Bugs found & fixed (real, latent, production)

The first-ever full-product E2E (batch.select had NEVER completed since
Phase 11 shipped) plus the preview benchmark surfaced:

1. `batch/pipeline.py` + `api/batch_routes.py`: `json.loads()` applied to
   already-decoded dict columns → TypeError on every batch run.
2. `batch/repo.py`: `short_batch_item` INSERT omitted `updated_at` →
   `IntegrityError: NOT NULL constraint failed` — the actual reason
   batch.select never ran.
3. `render/safe_zones.py`: unscaled 1080x1920-authored caption margins made
   small canvases degenerate ("no usable area"); now proportional,
   production canvas unchanged.
4. Render stage merged `"captions": "burned"` FLAT into short meta,
   clobbering the caption stage's artifact dict → second render crash,
   `GET /shorts/{id}/captions` 500 (`dict("burned")`), preview 500, UI badge
   loss. Burn marker renamed to `captions_burned`; the three readers guard
   legacy values; `test_phase6_pipeline` now asserts the caption dict
   survives render.
5. 13 pre-existing mypy `--strict` violations (Phases 9–13, never
   type-checked because the Phase 13 environment was broken) fixed —
   including a real `vision_analysis` upsert race guard and removed
   redundant casts.
6. `product_routes` loop-variable shadowing (`s` as str then dict).

## Performance (measured, this host, CPU-only)

- Full product flow E2E — import → analyze → candidates → evaluate → batch →
  3 shorts (narrate/TTS/captions/thumbnail/render/validate, real FFmpeg
  media + real 270x480 renders, mock AI/TTS/transcriber, fake YouTube):
  **1.59 s** wall.
- `GET /dashboard` with seeded data (in-process TestClient, 10 runs):
  **median 7.1 ms, max 8.0 ms** (in-process only — KNOWN_ISSUES).
- `GET /shorts/{id}/preview`: cold **0.33 s**, warm cache **~5 ms**.
- `RenderProfile.fingerprint()`: **~7 µs** per call (1000-call loop).
- Full backend suite: **873 passed, 2 skipped in ~68–70 s**.
- Frontend build: 14 routes, shared First Load JS 103 kB, per-route First
  Load ~108–112 kB.

## Verification

- `pytest -q`: **873 passed, 2 skipped** (51 new: 48 renderer/profile/layout/
  safe-zone/encoder tests in `test_phase14_renderer.py` incl. byte-identical
  legacy-fingerprint proofs and a fake-probe `_FakeFFmpeg`, + 3 E2E in
  `test_phase14_e2e.py` — full flow to `published`, preset-changes-
  fingerprint, product routes + secret scan).
- `ruff check .`: clean. `mypy --strict backend/src`: clean, 130 files.
  `py_compile`: clean. `tsc --noEmit`: clean. `pnpm build`: success, 14 routes.
- E2E integrity: real media/ffmpeg scenes+renders; mock AI/TTS/whisper
  honestly injected via the documented seam; fake YouTube OAuth full
  connect→schedule→upload→verify→published lifecycle; no external
  credentials; review start→approve→`is_publishable` proven through the real
  state machine.
- No DB migration; nothing deleted or invalidated — legacy render
  fingerprints byte-identical (test-proven), existing projects/shorts/
  reviews/uploads untouched.

## Explicitly out of scope / limitations

- No analytics, no new pipeline stages, no backend feature changes beyond
  the render/profile layer + bug fixes.
- NVENC output untested (no hardware) — policy logic fake-probe-tested only.
- Preview is look-check-only by contract; post-render the preview uses the
  burned-caption ASS that survives under `captions`.
- Dashboard latency is in-process; browser-side performance unmeasured.
- Product completion audit is the next, separate instruction.
