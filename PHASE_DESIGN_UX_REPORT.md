# Phase Design & UX: Shorts Factory Product Redesign — Completion Report

**Date:** 2026-10-08
**Status:** ✅ Complete
**Commit:** the commit with subject "Phase Design: redesign Shorts Factory product UX" (self-reference — a commit cannot contain its own final hash; find it via `git log --grep "Phase Design: redesign"`)

---

## 1. Executive summary

The app was functionally complete but rendered as an admin/CRUD dashboard with a
half-lit theme and raw database output. This phase redesigned the entire frontend
into a coherent **production studio**: a real design system, a workspace-oriented
shell, every page rebuilt around the actual pipeline, and a review experience
built for actually reviewing Shorts (two-pane layout, review queue, role-based
script view). **Zero backend changes** — every endpoint, contract and the full
pipeline flow work exactly as before.

## 2. Scope

**In scope (all delivered):** design system; shell/nav; Dashboard; Projects list +
project workspace (6-step stepper); source cards; Candidates workspace; batch UX;
Shorts library (grid/list); Short detail review screen; review queue; Jobs, AI,
YouTube, Offline, Settings pages; loading/empty/error/disabled/processing states;
responsive; accessibility; subtle animation only.

**Explicitly out of scope and untouched:** backend (`backend/` — confirmed via
`git status`), VLM integration, YouTube automation, analytics, new providers,
NVENC, DB/auth/queue changes, refactoring.

## 3. Design system (`globals.css`)

Complete rewrite on tokens:

- **Color layers:** bg `#09090d` → surface `#10131a` → panel `#161921` → panel-2
  `#1d222e` → panel-3 `#242936`; text `#e8eaf0` / `#9da4b4` / `#62687a`; borders
  `#262b38` / `#31384a`; accent `#5b8cf8`; semantic ok/warn/err/info/proc each
  with `-dim` and `-border` variants (processing `#3ec9e0` is its own tone).
- **Scales:** `--radius-*`, `--sp-1..8`, `--text-xs..2xl`, `--shadow-*`,
  `--transition-*` — all spacing/radius/type in the app now comes from these.
- **Components in CSS:** buttons (primary/secondary/ghost/danger/sm/icon-btn,
  `:focus-visible` rings), badges (+ animated `.proc` pulse), chips, form fields,
  tables, progress bars, horizontal workflow stepper, tabs, spinner, skeleton
  shimmer, empty states, error/success/warning boxes, 9:16 thumbnails, score
  bars, narration role tags (`.role-tag.hook|context|commentary|payoff|ending`),
  two-pane review layout (`.detail-cols`).
- **Legacy-compat layer** (end of file, grep-derived): old class names used by
  not-yet-touched markup keep rendering on the new tokens.
- **Responsive:** @900px sidebar → horizontal wrap bar (CSS only, zero JS, still
  keyboard accessible); @700px review layout stacks; @600px type/spacing trims.

## 4. UI primitives (`ui.tsx`)

Strictly **additive**: the 14 original exports (`toneFor`, `humanize`,
`PageHeader`, `Card`, `Stat`, `Badge`, `ProgressBar`, `EmptyState`, `ErrorState`,
`Loading`, `Success`, `Steps`, `KV`, `ActionButton`) are byte-identical in
markup, so every page that used them keeps working. New: `Tabs` (ARIA
tablist/tab + aria-selected), `Chip`, `ScoreBar`, `Details` (collapsible,
aria-expanded), `Skeleton`/`SkeletonRows`, `ProgressDots` (`●●●○○ 3 / 5`),
`Warning`.

## 5. Shell & navigation

Left sidebar grouped **WORKSPACE** (Dashboard, Projects, Batches, Shorts, Jobs) /
**MANAGE** (YouTube, AI and Models, Offline AI) / **SYSTEM** (Settings). Brand
block with subtitle, `aria-current` on the active link with accent bar, icon
glyphs `aria-hidden`. Collapses to a horizontal bar on small screens.

## 6. Dashboard — command center

Answers "what needs me now?": stats with semantic tones (awaiting review = warn,
failed = err); **Active production** card (per-job badge + stage chip + elapsed +
progress bar); **Awaiting review** card derived only from real `/dashboard`
fields (`recent_shorts` review statuses + `counts.needs_review`, with an honest
"showing most recent N of total" footnote when truncated) linking into the
review queue; recent shorts mini-cards with thumbnails; recent activity; AI
provider health tiles; local-timezone footnote. Same payload, 3 s live polling.

## 7. Projects + workspace

Project tiles: name as the link, created meta, truncated storage path, single
"Open workspace" action. Workspace: **horizontal 6-step stepper**
(Import → Analyze → Find moments → Create Shorts → Review → Publish) derived
from real pipeline state (`deriveSteps` unchanged), step dots ✓/●/N with
connectors; source cards show filename, size, minutes, `sha XXXX…` and imported
date as labelled chips — no raw UUIDs. All endpoints/polling untouched.

## 8. Candidates workspace

Moment cards: recommendation badge header; the raw AI-evaluation KV dump replaced
by 7 labelled `ScoreBar` rows (Relevance, Hook, Visual, Context, Novelty,
Narration fit, Confidence) + truncated reasoning/evidence with full text in
`title`. Ranked order (rank, then score). Subtitles say "Moment run · status:
…", project/source IDs no longer displayed.

## 9. Batches

List rows read "Batch of N Shorts" (id only in `title`). Detail: real progress
as `ProgressDots` + badge + updated-ago, stage chips per item (narrating /
voicing / rendering / queued), items numbered "Short 01…" with Open-Short links,
failed items get a Retry button on the dark theme. Full typed requirements form
(count, durations, tone, language, narration preference, exclusions, scoring
weights mirroring server defaults) preserved verbatim.

## 10. Shorts library

Project selector, filters (all / awaiting review / approved / processing /
failed) with live counts and `aria-pressed`, **grid/list toggle**, "Start review
(N)" primary action opening the newest awaiting-review short. Grid: 9:16
thumbnails with `#NN` (stable creation-order numbering) and `vN` version corner
badges; primary action Review / Inspect / Open per state. List: dense table with
thumbnail, status, review, version, captions, error. Same `/shorts/?project_id=`
polling (2 s while non-terminal).

## 11. Short detail — the review screen

- **Two-pane layout:** sticky 9:16 video column (Open Video / Download MP4,
  thumbnail) left; review panel right. Stacks below 700 px.
- **Review queue:** sibling shorts fetched from `/shorts/?project_id=`, ordered
  by creation. Header shows "X of Y reviewed" plus **← Prev / Next →** (disabled
  at ends); counters re-sync after every action. Title is `Short #NN`, not a
  UUID.
- **Primary actions:** Approve / **Needs Changes** / Reject — plus Start Review,
  Save Notes, and secondary Regenerate / Re-render / Regenerate Captions /
  Regenerate Thumbnail. Retry on failed shorts. All bodies identical
  (`reviewer: "local-reviewer"`, checklist, note items, rating, reasons) against
  the existing review API only.
- **Technical details** (validation, captions, thumbnail, fingerprints) collapsed
  behind `Details`.
- **Publishability reasons** surfaced in a warning box; YouTube panel (upload,
  schedule with DST-safe UTC preview, cancel, thumbnail retry) restyled dark,
  server-authoritative gates unchanged.

## 12. Narration as a script, not JSON

Script tab labels every segment with its production role — **HOOK / CONTEXT /
COMMENTARY / PAYOFF / ENDING** — via `.role-tag` styling (roles come from the
real `narration.segments[].role`). Editing + `/edit-script` flow untouched.

## 13. States & no-fake-UI

Every page: loading (spinner/skeleton), empty (with next-step guidance), error
(with retry), disabled (with explanatory `title`), processing (pulsing badge /
animated bar). No placeholder data, no dead buttons: every visible control hits
a real endpoint or is clearly disabled/informational. **Secrets:**
`ai_api_key`, `vlm_api_key`, `openshorts_api_key`, `yt_client_secret`,
`yt_token_key` are not listed in Settings and are never rendered anywhere
(Settings remains read-only by design — no settings write API exists).

## 14. Accessibility & motion

Keyboard: full tab coverage, `:focus-visible` rings on all interactive elements,
tabs/queue/filters carry roles and `aria-selected`/`aria-pressed`/`aria-current`,
all form fields labelled, no unlabeled icon-only controls (decorative glyphs
`aria-hidden`). Motion: badge pulse, skeleton shimmer, hover/focus transitions
only — all ≤ 200 ms, no parallax/particles.

## 15. Validation

| Check | Result |
|---|---|
| Backend `pytest` (backend untouched) | **985 passed, 5 skipped** — identical to baseline |
| Backend E2E (`test_phase_core_e2e`, `test_phase9_e2e`, `test_phase14_e2e`, real smoke) | passed (within pytest suite) |
| `mypy src` | Success — no issues in 130 files |
| `ruff check .` | All checks passed |
| `tsc --noEmit` (web) | clean |
| `next build` | clean — all 14 routes |
| Live smoke (API started locally, read-only) | `/health`, `/dashboard`, `/projects/`, `/shorts/?project_id=`, `/jobs/status/queue`, `/youtube/status` — response shapes match what the new UI consumes |
| Pipeline flow Project→Import→Analyze→Candidates→Batch→Short→Review→Approve→Download | contracts preserved: every endpoint + request body byte-checked; no backend diff |

## 16. Files changed & follow-ups

All under `apps/web/` (11 files, ~+1915/−776):

`app/globals.css` · `components/ui.tsx` · `components/nav.tsx` · `app/page.tsx` ·
`app/projects/page.tsx` · `app/projects/[id]/client.tsx` ·
`app/candidates/[runId]/client.tsx` · `app/batches/page.tsx` ·
`app/batches/[id]/client.tsx` · `app/shorts/page.tsx` ·
`app/shorts/[id]/client.tsx`

Already-restyled pages verified during the pass (no light-theme inline colors,
correct primitives): `ai`, `youtube`, `offline`, `jobs`, `settings`. Unused
`Steps`/`RUN_DONE`/`scorePct` leftovers removed.

**Follow-ups (deliberately deferred, none blocking):** client-side sort/search
in the Shorts grid; keyboard shortcuts for the review queue (J/K, A/R/N); moving
the local `api()` helper in the detail client onto the shared lib once a write
helper exists there.
