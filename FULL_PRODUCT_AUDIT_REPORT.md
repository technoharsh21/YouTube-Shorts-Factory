# Full Product Audit Report — YouTube Shorts Factory

Audit date: 2026-10-09. Auditor: Claude Code (direct code + live-runtime review,
no subagents). Scope: whole application as of commit `84ff2e5`.
Method: read the real code, run the real checks, inspect real rendered MP4s,
drive the real API. **Nothing below is claimed working merely because its code
exists; mocks are labelled mocks; quality claims are backed by inspecting
actual output frames/audio, not metadata.**

---

## 1. Executive Summary

The core local Short factory is **genuinely complete and verified**: import →
subtitle detection/selection → transcription → scene detection → candidates →
AI Director → Qwen narration → Piper TTS → ASS captions → FFmpeg multi-shot
render → validation → review → MP4. A fresh English generation triggered live
during this audit (`c3c55b81`) ran the full real chain end-to-end and produced a
validated 1080×1920 H.264/AAC MP4 with original Qwen commentary and real Piper
audio. This is the strongest part of the product and it is real.

Around that core sits a large, well-tested surface (1,127 backend tests pass) —
batch, review/versioning, YouTube upload/schedule, OpenShorts, offline AI, VLM,
smart reframing — most of which is exercised only by **mocked/fake** tests.
That is largely honest (fakes are labelled), but several of those surfaces are
**not reachable or not meaningful through the live UI today** (VLM is a dead
path with default-OFF config; AI metadata generation does not exist; YouTube is
`fake` only; batch has never run on real data). They are not broken, but they
are not "done" in the user-facing sense either.

The most important **live defects** are cosmetic-to-moderate but real:
the **Dashboard shows "No AI providers configured" while Qwen is configured and
working** (misleading status), and the **video/audio lint & type gates are
currently RED** (ruff 21 errors, mypy 3 errors) despite `PROJECT_STATUS.md`
claiming them green — partly regressed by the last three feature commits.

**Verdict: Usable with limitations** (see §11).

---

## 2. What Works — Verified With Evidence

Each item below was checked against real behavior in this audit, not only code.

| Area | Evidence gathered this audit |
|---|---|
| Backend test suite | `pytest -q` → **1,127 passed, 5 skipped**, 97 s, exit 0 (`/tmp/pytest_audit.log`) |
| TypeScript | `tsc --noEmit` → exit 0, clean |
| Next.js build | `next build` → exit 0, all routes compiled |
| Full local generation (English default) | Live `POST /shorts/` on `cand_dfab23fdd380_0001` → `c3c55b81` reached `completed`; ffprobe 1080×1920, 30 fps, 31.2 s; `requirements.language=en`, **no `generation` key** (byte-identical default path preserved); real Qwen English commentary in `narration_json` |
| Output-language (Hindi) feature | Live `847b1b40`: `language=hi`, `generation.output_language=hi`, voice auto-paired `hi_IN-pratham-medium`; 350 Devanagari chars; audio RMS 4050 / peak 23461 (non-silent); 36 burned captions; extracted frames show **correct Hindi glyphs, no tofu** (Noto Devanagari fontconfig fallback) |
| Reference-matched quality | Side-by-side frames (`/tmp/compare_row.png`): blurred bg + sharp centered fg ✓, multi-shot cuts across the window ✓ (frame at t=16 is a different source moment), burned ASS narration captions ✓. Loudness parity: reference mean −17.2 / max −6.0 dB vs ours mean −18.7 / max −2.9 dB — comparable |
| Config actually reaches render | `GenerationConfig.apply_to()` (generation.py:152) merges voice/speech-rate/volume/captions/framing/encoder into per-short `Settings`; `_effective_deps()` (shorts.py:174) re-derives deps per stage; fingerprints cover the knobs so a changed config can't reuse stale cache (verified by Hindi short using a different voice + producing new artifacts) |
| Subtitle selection → output | `handle_transcribe` (stages.py:333) honors `subtitle_selection.method=subtitle_track`, forces a choice when multiple tracks exist, Whisper fallback; `_lazy_probe` (routes.py:444) makes embedded tracks visible before analysis |
| AI Director → render | Director plan stored in `meta.director_plan`; `_h_render` (shorts.py:1098–1240) builds `ShotRenderSpec`s with `punch_in_scale` and passes `shots=` to the renderer; corrupt plan → `director_shots=None` (safe fallback) |
| Subprocess safety | Zero `shell=True` in the codebase (the one `grep` hit is the comment "Never shell=True"); all FFmpeg via argv arrays |
| Temp-file hygiene | `.part` temp writes + `os.replace` atomic + `finally: unlink` in ffmpeg.py:348, mix.py, vertical.py:300/472 |
| Secrets | `.env` git-ignored; `git ls-files | grep .env` = 0; the live Qwen key string is absent from tracked files |
| Job retry/recovery | Atomic claim + rowcount guard (queue.py), per-job retry, stale-job recovery on startup, attempt history |
| Project delete safety | Blocks delete when published Shorts exist (routes.py:296), path-confinement check before `rmtree` (routes.py:310–318) |

---

## 3. Critical Severity

**None found.** The core money path (generate → render → review → download MP4)
works and is verified with real media. No data-loss, no path-traversal, no
secret exposure, no misleading-success on the core path was found.

---

## 4. High Severity

### H1 — Dashboard falsely reports "No AI providers configured"
- **Module:** `api/product_routes.py:217–236` (`/dashboard` → `ai_health`).
- **Impact:** The landing page tells every user the AI is not set up, while Qwen
  is configured and actively narrating Shorts. Directly contradicts the audit
  rule against misleading status. Erodes trust in the whole dashboard.
- **Reproduction:** Load `http://localhost:3000/` → "AI provider health" card
  shows the empty state. Meanwhile `GET /ai/providers` returns
  `[{name:qwen, enabled:true}]`. Confirmed: `GET /dashboard` returns
  `ai_health: []`.
- **Root cause:** `ai_health` is built from `get_health_tracker().get_all_health()`,
  which returns **only providers already called in this process** (router.py:154
  iterates `self._states`). The **API** process never runs AI jobs — the
  **worker** does — so the API's tracker is empty. The AI/Models page is correct
  because it reads `/ai/providers` + `/ai/health` directly.
- **Fix direction:** build `ai_health` from the router's *configured* providers
  (registry / `/ai/providers` source), not the per-process health map; mark
  unprobed-but-configured providers "unknown", not absent.

### H2 — Lint and type gates are RED; `PROJECT_STATUS.md` claims them green
- **Module:** repo-wide; doc `PROJECT_STATUS.md` (Recurring claims).
- **Evidence:**
  - `ruff check src tests` → **21 errors** (12 auto-fixable). Notable:
    `api/routes.py:471: F821 Undefined name SubtitleSelection`,
    `api/product_routes.py:369/371: B008 File() in argument defaults` (voice
    upload), several `I001` import-sort, `UP037`, `UP032`, and
    `tests/test_generation_config.py` `F811`/`E741`.
  - `mypy src --strict` → **3 errors** in 2 files:
    `generation.py:245/251` (dict `Any` return) and
    `routes.py:471` `Name "SubtitleSelection" is not defined`.
  - `PROJECT_STATUS.md` states "ruff + mypy --strict (130 files) … clean" and
    "1,084 passed" — both now stale (137 files checked; 1,127 tests).
- **Impact:** CI-quality claim is currently false. `routes.py:471` is masked at
  runtime only because `from __future__ import annotations` makes the bad
  annotation lazy — the return type is nonetheless wrong and would break any
  `get_type_annotations`/OpenAPI expansion on that helper. Part of this is a
  regression introduced by the last three feature commits (voice upload B008,
  lazy-probe F821, output-language typing).
- **Fix direction:** run `ruff check --fix`, fix the two non-auto items
  (`SubtitleSelection` import scope, `File = File()` via module-level
  `File()` sentinels), fix generation.py dict typing, refresh the doc counts.

---

## 5. Medium Severity

### M1 — Source hard-subtitles bleed into output → double subtitles
- **Module:** `render/vertical.py` (crops the source frame), no hard-sub
  awareness. **Evidence:** frame strip `/tmp/compare_row.png` shows our burned
  narration captions *and* the source's own burned English subtitles
  simultaneously in the same frame. The "SUBSCRIBE" chip is from the source
  (grep confirms our renderer draws no `SUBSCRIBE`/`drawtext` overlay).
- **Impact:** For hard-subbed source video (extremely common for fan-uploaded
  cartoons) the output looks cluttered/unprofessional — the exact opposite of
  the reference-matched goal. This is a real quality gap the reference-matched
  phase did not address.
- **Fix direction:** offer a "source has burned-in subs" crop option (extra
  bottom trim of the sharp window) and/or caption placement that avoids the
  burned band; document that soft subs ≠ hard subs.

### M2 — Batch pipeline never exercised on live data
- **Module:** `batch/*`, `api/batch_routes.py`.
- **Evidence:** DB has **0 `short_batch` rows** despite the feature being
  "COMPLETE". It is proven only by Phase 14 E2E (`test_phase14_e2e.py`) and unit
  tests. Batch is the single most regression-prone subsystem in this repo's
  history (broken from Phase 11 to Phase Core/14, per `KNOWN_ISSUES.md`).
- **Risk:** No live proof the current batch selection/progress/retry works on
  real Qwen+Piper today. Code path looks correct (`_merge_generation` shared
  with single-Short flow — parity confirmed at batch_routes.py:161).
- **Fix direction:** run one real batch (3 shorts) on a real source before
  claiming batch done for users.

### M3 — AI metadata generation (title/description/tags) does not exist
- **Module:** `api/youtube_routes.py:173–176, 289–305`.
- **Evidence:** upload/schedule `title` falls back to `meta.title → script.hook
  → "Short"`; description/tags come only from the caller. `grep` finds no code
  that *generates* YouTube title/description/tags; the AI page even renders a
  description "AI metadata is not generated in the current build … not a
  backend failure." Confirms the prior audit's P1 gap is still open.
- **Impact:** Publishing produces hook-text titles and empty descriptions — poor
  for real YouTube use.
- **Fix direction:** add a versioned metadata prompt + provider call at
  approve/publish time, stored in `meta` and surfaced in the publish UI.

### M4 — YouTube is fake-only; real integration unverified
- **Module:** `youtube/client.py` (`SSF_YT_CLIENT=fake`), `oauth.py`, `schedule.py`.
- **Evidence:** `.env` sets `SSF_YT_CLIENT=fake`; `/youtube/connect` returns a
  self-generated callback URL with `code=FAKE_AUTH_CODE` — no Google call. The
  OAuth/upload/scheduling/resumable/retry logic is thorough but proven only
  against `FakeYouTubeClient`. This matches the audit's "distinguish mocks from
  real" rule: **the real YouTube path is unverified**, not broken.
- **Fix direction:** one opt-in real smoke (connect → upload 1 approved private
  short → verify via `videos.list`) before any publishing claim.

### M5 — VLM semantic understanding is a dead production path
- **Module:** `pipeline/*` (grep: **0** VLM references), `api/vlm_routes.py`
  (3 GET-only routes, no POST trigger), `config.py:333` `vlm_enabled=false`.
- **Impact:** Phase 12 shipped the VLM engine and Phase 13 wired routing for it,
  but nothing invokes it; `/vision/*` only reports status. Not harmful (correctly
  OFF by default, pipeline is bit-identical without it), but the UI/status can
  imply a capability that never runs. Low-risk but worth a product decision.

### M6 — Offline import doesn't verify manifest SHA-256 (defense-10 gap)
- **Module:** `offline/service.py` (documented in `KNOWN_ISSUES.md`, still open).
- **Impact:** defense-in-depth only; a tampered ZIP whose manifest is also
  rewritten passes the checksum layer. All other import validations
  (type, job binding, source fingerprint, schema, prompt version, capabilities)
  still reject it. Bootstrap problem — needs an out-of-band manifest hash.

---

## 6. Low Severity

- **L1 — No favicon:** every page logs `404 /favicon.ico` (Playwright console on
  `/`). Trivial polish; add `app/favicon.ico`.
- **L2 — Storage has no retention/cleanup UI:** grep finds cleanup only on
  project delete (`routes.py:308`); no disk-usage surface, no artifact GC. Disk
  today: storage 814 MB, runtime 358 MB, whisper model 142 MB. Fine locally,
  grows unbounded otherwise. (Was flagged in prior audit; only project-delete
  cleanup was added.)
- **L3 — `list_for_batch` has no ORDER BY** (`KNOWN_ISSUES.md`): positional
  consumers would be flaky; current UI keys by id, so latent.
- **L4 — Docs drift:** `PROJECT_STATUS.md` counts (1,084 tests / 130 files /
  "clean") are stale vs reality (1,127 / 137 / ruff+mypy red). Misleads the next
  phase.

---

## 7. UI / Misleading-Functionality Review

Live-loaded every screen (Playwright, read-only) + audited each control's target
endpoint. Findings:

- **All 8 top-level screens render** without error states given live data:
  `/`, `/projects`, `/shorts`, `/batches`, `/jobs`, `/youtube`, `/ai`,
  `/offline`, `/settings`. Only console noise was the favicon 404 (L1).
- **Every frontend API call maps to a real backend endpoint.** Cross-referenced
  ~90 backtick/`'`-quoted paths in `apps/web/src` against the live OpenAPI
  (88 routes). No dead-endpoint buttons found. Project rename/delete (PATCH +
  DELETE, `app/projects/page.tsx:81/98`), upload, analyze, candidate-run, batch,
  retry, cancel, review approve/reject/request-changes, edit-script, regenerate,
  YouTube upload/schedule/cancel, thumbnail retry — all call real routes.
- **Genuinely misleading:** H1 (dashboard "No AI providers configured").
- **Honest gaps (labelled in UI, not misleading):** AI metadata card on `/ai`
  states plainly it isn't generated; the `/ai` provider health correctly shows
  Qwen "Unknown" (unprobed) rather than faking green.
- **Backend-gated actions respected:** Jobs page shows backend-allowed
  retry/cancel; frontend never authorizes approval/publish (server re-checks).
- **No frontend authorization bypass:** approval/publishability/upload stay
  server-side (Phase 14 test-enforced; spot-checked review/upload handlers).

**Note (environment, not a defect):** an HTTP 500 on `/projects/[id]/create`
appeared once during the sweep with `Cannot find module './638.js'`. This is
`next build` clobbering the live dev server's `.next` (I ran a production build
against the same `.next` the running `next dev` uses). Repeat curls returned 200;
`next build` itself exits 0. **Dev-server artifact — not a product bug.** Restart
dev cleanly if it recurs.

---

## 8. Security Audit

| Check | Result |
|---|---|
| Subprocess injection | No `shell=True` anywhere; all FFmpeg/Piper via argv arrays |
| Media path traversal | Project delete + offline inspect resolve + `is_relative_to(media_root)` (routes.py:310, 1628); OpenShorts transport path-confined to `/api/*` + provider `/videos/*` |
| Secrets | `.env` ignored; no secrets tracked; API/settings responses structurally omit secret fields (Phase 14 test-enforced); YouTube tokens Fernet-encrypted (key-file limitation documented) |
| ZIP handling | 18 offline defenses incl. absolute-path/`../`/symlink/dup-path/executable/zip-bomb rejection, root confinement, schema + fingerprint + capability checks; **defense-10 manifest-SHA gap = M6** |
| Temp files / disk | Atomic `.part` + `os.replace` + `finally: unlink`; no unbounded temp leak observed; storage cleanup only on project delete (L2) |
| Multi-worker | Atomic claim + rowcount (Stabilize fix); recovery of stale RUNNING at startup; `SSF_WORKER_MAX_CONCURRENCY=1` here so single-worker sequential in practice |
| Untrusted AI output | Pydantic `extra="forbid"` narration/director models, word counts recomputed, never-LLM timestamps, bounded retries |

No exploitable security defect found. The one open item (M6) is defense-in-depth
with no reachable exploit in the current A→B→A flow.

---

## 9. Failed Checks & Untested Integrations (honest list)

**Currently failing:**
- `ruff check` — 21 errors (H2).
- `mypy --strict` — 3 errors (H2), incl. one wrong-but-runtime-masked annotation
  at `routes.py:471`.

**Untested / integration-only (real path never exercised):**
- Real YouTube OAuth + upload + scheduling (fake client only — M4).
- NVENC encoder output (no GPU on host; CPU path is the default and is proven).
- OpenShorts real provider (disabled; fake only).
- Offline A→B→A across two air-gapped machines (unit-tested; not run live here).
- Batch on real media with real AI (0 live batch rows — M2).
- Source reuse across projects, duplicate-detection live behavior (unit-tested).
- Dashboard latency over real network/browser (measured in-process only — doc).

**Environmental, not code:** dev-server 500 from concurrent `next build` (§7);
Whisper word-timestamps OFF by default; Hindi WPM budget is English-calibrated
(Hindi pacing relies on existing validation — accepted scope).

---

## 10. Remaining Gaps From Earlier Phase Reports

Carried from `PRODUCT_COMPLETION_AUDIT_V2.md` "deferred" list and `KNOWN_ISSUES`:

- AI metadata generation — **still missing** (M3).
- VLM production trigger — **still unwired** (M5).
- YouTube real verification — **still not done** (M4).
- Storage cleanup/retention beyond project-delete — **still missing** (L2).
- Offline defense-10 manifest-SHA — **still open** (M6).
- NVENC enablement — **still unverified** (env-limited).
- Scoring weights / requirements UI / per-job retry / queue race / batch —
  **fixed** in Stabilize & Harden (verified: retry endpoints live, atomic claim
  present, requirements form present).
- Analytics — not started (was never in scope beyond dashboard counts).
- Doc drift re-introduced by the last three feature commits (L4, H2).

---

## 11. Recommended Fixes — Priority Order

**P0 (product truth — do first):**
1. Fix Dashboard AI health (H1) — source from configured providers, not the
   empty per-process health map. ~15 lines in `product_routes.py:217`.
2. Restore green gates (H2): `ruff check --fix`, hand-fix `SubtitleSelection`
   import scope + `File()` defaults + generation.py typing, refresh
   `PROJECT_STATUS.md`. Add a CI guard so "clean" claims stay honest.

**P1 (quality + completeness for real users):**
3. Batch on real media (M2): one live 3-Short batch, verify progress/retry/counts.
4. Hard-sub handling (M1): crop/padding option so source burned-subs don't
   collide with our captions.
5. AI metadata generation (M3): versioned prompt + call at approve/publish.
6. Real YouTube smoke (M4): opt-in connect→upload-private→verify.

**P2:**
7. VLM product decision (M5): wire a trigger or remove the status affordance.
8. Offline manifest-SHA bootstrap (M6).
9. Storage retention/GC + disk-usage UI (L2).

**P3 / nice:** favicon (L1), `ORDER BY` in `list_for_batch` (L3).

---

## 12. Proposed Implementation Roadmap + Acceptance Criteria

**Phase "Honest Signals & Green Gates"** (smallest, do immediately)
- Fix H1 + H2.
- Accept: `/dashboard.ai_health` lists Qwen (health unknown is fine) whenever
  `/ai/providers` shows it enabled; `ruff check` and `mypy --strict` exit 0;
  CI runs both; `PROJECT_STATUS.md` numbers match a fresh run.

**Phase "Real Batch + Real Publish Proof"**
- Run + fix one real batch; run one real YouTube private upload + verify.
- Accept: `short_batch` rows exist with correct terminal status and per-item
  counts; one real `youtube_video_id` verified via `videos.list`; screenshots +
  ffprobe saved.

**Phase "Reference-Matched Polish, Round 2"**
- Hard-sub crop handling + AI metadata generation.
- Accept: side-by-side frame vs `/home/web-lp-044/Downloads/2.mp4` shows **no**
  double captions on a hard-subbed source; generated title/description/tags
  present in `meta` and shown in publish UI (labelled AI-generated).

**Phase "Feature Honesty Sweep"**
- VLM trigger-or-hide, offline manifest-SHA, storage retention.
- Accept: no UI implies a capability that does not run; disk usage surfaced;
  offline import verifies manifest hashes.

---

## 13. Verdict

**Usable with limitations.** The core single-Short factory is production-solid
and verified on real media (both default English and the new Hindi path). The
limitations are peripheral: a misleading dashboard AI-status card, red lint/type
gates that contradict the status doc, and several large subsystems (real batch,
real YouTube, VLM, AI metadata, OpenShorts, offline cross-machine) that are
mock/fake-tested but not yet proven on real integrations.

**Three most important next actions:**
1. **Fix the Dashboard "No AI providers configured" false signal (H1)** and
   **restore green `ruff`/`mypy` (H2)** — cheap, and they restore trust in the
   product's own reporting.
2. **Prove batch on real media (M2)** — the historically most fragile subsystem
   has zero live runs; don't call it done without one.
3. **Close the two quality/completeness gaps that block real YouTube use:**
   hard-sub bleed (M1) and AI metadata generation (M3), then one real YouTube
   verification (M4).
