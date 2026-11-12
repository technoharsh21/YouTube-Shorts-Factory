# Project Status

## Shorts quality research (2026-11-12)

Added `docs/shorts-quality-research.md`, an unapproved improvement inventory
based on sampled reference frames, current code and YouTube analytics guidance.
Audio review and representative generated-output comparisons remain open.
The user approved an original-scene baseline using the season 1 pilot; project
`cb56973bb65f43639c046e31c7b06f69` has been imported and local analysis started.
Video and frames must stay local; transcript-only external use is permitted,
subject to the user's preference for free processing and cost identification.
Local analysis and a Gemini text-only candidate run completed; five raw
candidate excerpts in `/tmp/opencode/baseline-01.mp4` through `baseline-05.mp4`
await user review. They are not finished application renders.
The user confirmed all five are suitable and approved opening/ending refinement
first, followed by music, captions/framing and discovery. Draft plan:
`docs/superpowers/plans/2026-11-12-original-scene-boundaries.md`. Implementation
has not started; candidate persistence and downstream timing integration need
further tracing. Preserve user-staged changes.

## Hindi transcript and caption review (2026-11-03)

Audio transcript cache reuse now respects the chosen subtitle track, including
when switching to a Hindi track. Caption grouping recognizes Devanagari danda
and double danda as sentence endings. Verified 118 focused backend tests,
including real FFmpeg extraction of a Hindi sidecar, focused Ruff and strict
mypy. Recognition accuracy and visual rendering still need real Hindi media.

## Motion-aware transitions (2026-10-26)

Multi-shot Shorts now receive deterministic, balanced transitions at meaningful
boundaries. Optional VLM action intensity is preferred when available; local
motion, shot purpose and source discontinuity provide the offline fallback.
Balanced mode affects at most half of boundaries and avoids adjacent effects.

The global Settings library accepts creator-owned transparent WEBM/MOV overlays
up to configured byte, duration and count limits. Files are randomly named,
FFprobed, alpha-validated, checksummed and deleted with their DB record. Real
FFmpeg coverage verifies a custom VP9 alpha overlay over `smoothleft`. This is an
editorial pacing feature, not fingerprint or Content ID bypass functionality.
Verification: 1064 backend tests passed, 4 skipped; strict mypy (152 source
files), focused Ruff, frontend typecheck/build, real FFmpeg overlay render and
`git diff --check` passed.

## Source-backed designed thumbnails (2026-10-26)

The thumbnail sidecar can now create a full-canvas designed image locally from
three frames of the completed Short. It uses the evidence-selected frame as the
hero, nearby frames as supporting tiles, and a bounded narration-hook title with
high-contrast outlined typography. The existing single-frame extractor remains
available through `SSF_THUMBNAIL_STYLE=frame`; designed mode is the default when
thumbnail generation is enabled. No generated imagery, external image service,
or new dependency was added. Artifact metadata records the style, title source,
and supporting timestamps for reproducibility.
Verification at completion: 1055 backend tests passed, 4 skipped; strict mypy and focused
Ruff passed. Full Ruff reports 16 unrelated pre-existing violations outside
the thumbnail change.
Title rendering now uses Pillow with configurable Noto text and color-emoji
fonts. It preserves Unicode and joined emoji sequences, prioritizes explicit
`hook_headline`/`text_hook` copy, and records both font choices and title source
in artifact metadata and fingerprints.
Thumbnail JPEGs can now be downloaded with `?download=1`, which sets a safe
`Content-Disposition` filename. All UI locations that already expose MP4
downloads also expose the thumbnail action when thumbnail data is available.

## Projects index UX refresh (2026-10-24)

- `/projects` now has a compact creation form, a labeled project library with
  result count, and aligned responsive cards with primary Open and quieter
  Rename/Delete actions. Fixed the shared card-spacing rule shifting cards
  inside the grid and kept rename errors next to the relevant project.
- Create, search, sort, rename, and confirmed deletion still use their existing
  API paths; all counts remain server-sourced.
- Web typecheck, production build, and `git diff --check` passed. Restarted only
  the web dev process after the build invalidated its cache; `/projects` is 200.

## Generation editorial quality — three Short styles (2026-10-23)

Candidate evaluation v2 now favors understandable openings and complete
reactions/payoffs over isolated shock or mid-sentence cuts. Highlight narration
v2 keeps the spoken joke intact; story recap narration v2 follows one causal
through-line at a 175–205 WPM script budget rather than 240–300 WPM; series
narration v2 gives each part its own payoff and only bridges to a supported next
event. The series wizard search instruction no longer forces suspense. Old v1
prompts remain available; prompt registry selects v2 for new generations.
Direct and routed AI now share the recap budget; the timing stage uses the
same default 175–205 WPM range instead of rejecting the new scripts at the
global 190 WPM ceiling. Recap Piper synthesis uses a less accelerated 0.95
length scale with 0.12s sentence pause instead of 0.80/0.08. These are
editorial settings, not a guarantee of Shorts distribution or perceived voice
naturalness. The local data reset left no episode renders to audition; review
new real outputs before claiming audience improvements.
Verification: 1047 backend tests passed, 4 skipped; focused Ruff, strict mypy
(148 source files), frontend typecheck/build and diff checks passed. The job
queue was idle before restarting API, worker, and web; all three restarted
healthy. Historical rendered Shorts were not regenerated.

## Local data reset (2026-10-23)

At the user's request, cleared the active local database's 2 projects, 4 Shorts,
and associated project records, and removed their media directories from
`storage/media/projects/`. Verified the project and Short tables are empty,
the project media directory is empty, and the API, worker, and web UI restarted.

## Current update — three Short style choices (2026-10-23)

Project creation now offers Story recap, Highlight moments and Multi-part
series. Removed the four retired wizard choices and their dedicated branches;
removed the unused Omni-Production Pack endpoint, implementation and tests.
Shared batch pipeline and render presets referenced by existing workflows are
preserved.
Verification: 1045 backend tests passed, 4 skipped; Ruff, strict mypy (148
source files), web typecheck/build passed. The live chooser shows three styles,
the retired pack API returns 404, and all services are healthy.

## Current follow-up — Shared source timeline and playable preview (2026-10-23)

- Creator-confirmed step 2 order: (1) preview/cut source, (2) transcript source,
  (3) full shared framing/canvas/logo controls, (4) all Short styles, then (5)
  settings for the selected style (including its audio/narration). Removed the
  redundant framing block and hidden audio-settings toggle after style choice.
  Live DOM check confirmed the order, one timeline editor and seven styles;
  web typecheck/build passed and API/worker/web are healthy.

- Step 2 renders one timeline editor after the style-specific settings, so the
  same cuts and video preview apply to every production style without remounting.
- The player now uses the available width, shows preview preparation/errors,
  and captures start/end positions to a tenth of a second.
- For MKV/HEVC and other browser-incompatible sources, the API creates and
  caches a low-resolution H.264/AAC MP4 proxy atomically rather than returning
  an unplayable original when transcoding fails.
- Verification: 1054 backend tests passed, 4 skipped (including an actual MKV
  to cached H.264 proxy test); Ruff, strict mypy and web build/typecheck pass.
  API, worker and web were restarted with an idle job queue.

## Current phase — Project creation and guided wizard UX (2026-10-23)

- Step 2 screenshot follow-up: global button `white-space: nowrap` made style
  cards overflow and shift the page; global 100%-width radio inputs detached
  them from subtitle text. Style buttons now wrap within their grid cells,
  radio choices are aligned, and transcript groups are compact. Removed the
  wizard's desktop max-width cap to use the available viewport. Browser checks
  on the existing project confirm non-overflowing style cards and aligned
  choices at both wide and narrow widths; frontend typecheck/build pass.

- Visual recheck: removed an obsolete high-specificity sidebar rule that forced
  a full-height 220px sidebar on phones. The shell now stacks into a horizontal
  navigation strip, leaving full width for every wizard stage. Consolidated
  duplicate stage panels into one compact progress card, fixed mobile series
  and timeline grids, scrollable stage tables, and reachable action bars.
- Verified the upload/create screens at desktop and narrow viewport sizes;
  frontend typecheck and production build pass. The web preview was restarted
  after the build. The local API was stopped, so populated later-stage browser
  screenshots were not available during this visual pass.

- Creating a project now opens `/projects/{id}/create`, which renders the real
  resumable creation wizard rather than redirecting to the project overview.
- The eight stages have a keyboard-accessible, responsive step navigator,
  plain-language guidance, and clear action/error feedback across the flow.
- Upload errors and file-size/empty-file limits appear before continuing;
  optional framing/voice/audio options are collapsible. The default recap
  style and mode now agree. The later three-style decision above supersedes
  the seven-style selection from this earlier phase.
- Review and final steps use manual-publishing language. Failed renders
  offer Retry instead of a broken Download link. Project rename/delete are
  grouped under Project options. No backend generation behavior changed.

## Current change — Manual review/publishing; Offline AI removed (2026-10-23)

- Autopilot now has Needs Review and Reviewed tabs; Reviewed filters Approved,
  Rejected and Published. Downloads work for all three review outcomes.
- Approval never schedules an upload; creator publishes outside the app and
  records Published with an optional HTTPS YouTube URL. Transition validation
  runs atomically against persisted review status.
- Removed YouTube UI/configuration routes and worker uploader/poller; retired
  Offline AI API/UI/package runner/CLI. Historical SQLite tables remain.
- Deleted dedicated retired-module tests. Verification: 1053 passed, 4 skipped;
  Ruff clean, strict mypy clean (149 files), web production build passed.
  Restarted API, worker and web with an idle queue; all healthy. Removed
  `/youtube/status` and Offline AI package endpoints return 404.

## Current Follow-up — Wizard Mode Persistence on Resume (2026-10-22)

- Persist `wizard_mode` inside candidate run requirements upon moment creation.
- On resumption from database state, accurately reload `mode` and `selectedStyleId`
  from the run requirements rather than falling back to the default `'series'` mode.
- Frontend typecheck passed (`pnpm --filter @ssf/web typecheck`).

## Previous Follow-up — Duplicate Protection & NVENC Runtime Check (2026-10-22)

- Repeated moment searches keep deterministic transcript windows and may
  re-rank AI scores; only clips already created from the same source hash
  suppress overlapping suggestions. The clip duplicate guard remains 40%
  temporal overlap/50% transcript similarity, plus intra-run deduplication.
- Fixed: macro episode-recap candidates no longer suppress every short clip;
  a second active recap for the same source/language is rejected (also across
  re-imported projects). Mixed packs skip existing same-language recaps.
- Standard Short creation now checks for overlap and enqueues under one
  transaction, so concurrent requests cannot create the same scene twice.
- `render_encoder=auto` probes actual NVENC initialization before choosing it;
  machines with FFmpeg's encoder but no `libcuda.so.1` use CPU with a recorded
  fallback. Explicit `nvenc` reports a clear driver error instead.
- Tests: 1353 passed, 5 skipped; Ruff, mypy strict (156 source files), web
  typecheck/build passed. Waited for active jobs to finish, then restarted API,
  worker and web (all healthy). Retried three failed Auto/NVENC Shorts in place:
  `2522927a`, `32b4194e`, `bace6d88`; all three completed and passed render
  validation with CPU and recorded `gpu_fallback`.

## Latest Fix — 60% Framing Preview & Episodic Moment Discovery (2026-10-22)

- The interactive 9:16 `WatermarkPositioner` now renders the `window_60` layout
  as a centered 60%-height video window with blurred top/bottom areas, matching
  the already-supported renderer and the small framing preview.
- Series AI-narration discovery was returning no moments for a re-imported
  source: 31 candidate windows were all marked duplicate because another project
  had merely ranked the same SHA-256 video. Candidate discovery and ranking now
  suppress only actual created/uploaded shorts, not unproduced suggestions.
- On returning to a project, the wizard restores narrated/original-audio series
  mode from the most recent candidate run; empty results have a clearer retry hint.
- Verified: 132 targeted backend tests passed, 1 skipped; web type-check/build,
  targeted Ruff and strict mypy (156 source files) passed. The existing completed
  empty runs remain historical; start a new moments search to see fresh results.

## Current Phase
Dev Services Running & Clean Slate Readiness — COMPLETE

## Latest Action
- Updated [`scripts/dev.sh`](file:///home/web-lp-044/Documents/youtube-shorts-factory/scripts/dev.sh) for automatic NVM environment sourcing.
- Restarted all local development services (`ssf-api`, `ssf-worker`, and Next.js frontend). Both API (port 8750) and Web UI (port 3000) are healthy.
- Cleaned up 30 legacy phase report and audit documentation files across root, `backend/`, and `docs/`.
- Preserved all required persistent project memory files, architecture decisions (`docs/adr/`), and active guides.




## Latest Completed Fix
- **Issue**: Short in Project 3 failed validation: `duration 46.366667 outside 44.987±1.25s`.
- **Cause**: Multi-shot render in `render/vertical.py` applied speed filter on individual shot filters resulting in filter label collisions, freeze-frame tail padding per shot, and clamped output duration with unscaled `total_s` instead of `total_s / video_speed`.
- **Resolution**:
  - `_render_multi_shot` builds per-shot branches at `1.0x` speed and scales PTS on the concatenated `[joined]` stream before watermark and subtitle burns.
  - Duration clamping `-t {out_total_s:.3f}` uses `total_s / video_speed`.
  - Added failed-render cleanup in `pipeline/shorts.py` `_h_validate` to delete invalid output files and artifact entries on failure.
  - Cleaned stale worker processes and retried shorts `40871945f7d940ce923e8b18ebf56325` and `d9eb66225e4843c38d7776f5194442fe`; both passed validation and completed successfully.


## Latest Completed Follow-up

User requested audit improvements sequentially. Details:
`docs/AUDIT_FIX_PROGRESS.md`. Fixed hook routing/provenance, pack atomicity/diversity,
recap/template artifacts, speed-aware caption versioning, teaser boundaries,
optional-path parsing, overlay deletion/zero coordinates, series continuity and
scene-matched narration. Inspected three existing episode renders in project `1`.
Full suite: **1345 passed, 5 skipped**. Ruff, strict mypy (156 files), web
type-check/build and diff checks pass. Services restarted and healthy; live API
reports English, 30–60s, captions on, CPU encoding. No new episode batch/publish.

## Latest Session — 2026-10-21

- Creator confirmed English-dubbed cartoons/anime, all implemented types,
  30–60s main shorts, shorter teasers allowed, existing Gemini retained.
- Fixed wizard/pack defaults, pack response tracking, shared pack configuration,
  duration-bound failures, installed-language voice resolution, and missing names.
- Local `.env`: 45s candidate target, 30–60s range, Whisper word timestamps on.
- Verification: 1326 backend tests passed, 5 skipped; frontend type-check/build
  passed. Ruff has 398 remaining findings; strict mypy has 51 errors in 9 files.
- Full findings and ordered next phases: `docs/SHORTS_GENERATION_AUDIT_2026-10-21.md`.
- API/worker restart and source reanalysis are needed to apply runtime/transcript
  changes. No real-provider episode batch was generated in this session.

## Previous Completed Task
YouTube Scheduled Upload Pause & Resume Controls — COMPLETE:
1. **Database Schema Migration 16 (`db/database.py`)**:
   - Rebuilt `youtube_schedule` with `'paused'` added to `state` `CHECK` constraint and `ux_youtube_schedules_active_version` unique index.
   - Migrated local SQLite database to schema version 16.
2. **State Machine & Service (`youtube/schedule.py`, `youtube/service.py`)**:
   - Added `"paused"` state to `ScheduleState`, `ACTIVE_SCHEDULE_STATES`, and `PRE_UPLOAD_CANCEL_STATES`.
   - Implemented `pause` and `resume` methods in `ScheduleRepository` and `YouTubeUploadService`.
   - Prevented paused schedules from being queried by `due_for_upload`.
3. **API Endpoints (`api/youtube_routes.py`)**:
   - Exposed `POST /youtube/schedules/{schedule_id}/pause` and `POST /youtube/schedules/{schedule_id}/resume`.
4. **Web UI Controls (`youtube/page.tsx`, `shorts/[id]/client.tsx`, `autopilot/client.tsx`)**:
   - Added `⏸️ Pause` and `▶️ Resume` buttons in the YouTube Schedules list.
   - Added `⏸️ Pause Schedule` and `▶️ Resume Schedule` buttons on the Short details page.
   - Added Master **`⏸️ Pause All Uploads`** / **`▶️ Resume All Uploads`** button in the Autopilot Release Hub (`/autopilot`) header actions and Publishing Schedule toolbar.
   - Added individual `⏸️ Pause Upload` / `▶️ Resume Upload` buttons on each scheduled card in the daily 3/day release queue.
   - Added queue paused status banner and `PAUSED` chips.
5. **Verification**:
   - Unit tests in `test_schedule_pause_resume.py` passed (transitions, repo methods, service conflicts).
   - API tests in `test_phase9_api.py` passed (pause, resume, idempotent calls, 404/409 error handling).
   - All 215 YouTube test suite tests passed (`test_youtube*.py`, `test_phase8*.py`, `test_phase9*.py`).
   - Frontend `pnpm --filter @ssf/web typecheck` passed with 0 errors.
   - All services running healthy via `./scripts/status.sh`.

## Previous Completed Phase
Centered Video Zoom, Original-Audio Speed Shift & Color Grading — COMPLETE

## Previous Completed Phase
Elimination of Dead Video Tails & Narration Pacing Synchronization — COMPLETE
1. **Interactive Selection & 1-Button Deletion on 9:16 Canvas (`watermark-positioner.tsx`)**:
   - Implemented click-to-select for all 4 draggable overlay elements:
     - Logo Watermark (`logo`)
     - Viral Hook Title Banner (`hook`)
     - Episodic Series Badge (`badge`, e.g. `[PART 1]`)
     - Karaoke Subtitles / Captions Block (`caption`)
   - Added Top Action Bar directly above the phone frame showing live selection state and red `🗑️ Delete` button.
   - Added Floating Mini Pill Tags above each selected overlay with element badge and `🗑️ Delete` button.
   - Added Keyboard Shortcuts: `Delete` / `Backspace` to delete selected element, `Escape` to deselect.
   - Added Canvas click-to-deselect with event isolation (`e.stopPropagation()`) across all draggable elements.
2. **Quick-Restore Pills & Active Selection Inspector (`watermark-positioner.tsx`)**:
   - Added dynamic Quick Restore Badges under canvas (`+ Logo`, `+ Title`, `+ Part 1`, `+ Subtitles`) when an element is removed/disabled.
   - Added Active Selection Inspector Card in the right control panel displaying live element dimensions and a `🗑️ Delete Selected` button.
3. **Studio Workflow Synchronization (`generate-config.tsx`, `wizard.tsx`)**:
   - Wired delete and restore callbacks (`onDeleteLogo`, `onDeleteHookHeadline`, `onAddHookHeadline`, `captionEnabled`, `onToggleCaptionEnabled`, `onDeleteCaption`, `onDeleteSeriesBadge`, `onAddSeriesBadge`) across all callers.
   - Added `seriesBadgeDisabled` and `seriesHookDisabled` state to `wizard.tsx`, passing empty strings when generating if deleted while retaining interactive live editing.
4. **Clean Project 2 Video State**:
   - All previous shorts, media files (`.mp4`, `.wav`, `.ass`, `.srt`), and database records removed for Project 2; candidate moments reset to clean `ranked` state ready for generation.
5. **Verification**:
   - `pnpm web:typecheck` passed with 0 errors.
   - `backend/tests/test_speech_cutoff_fixes.py` passed (5/5).
   - Full test suite passed.
   - Dev services running healthy via `scripts/dev.sh`.

## Previous Completed Phase
Transcript Speech Completion & Video Truncation Resolution — COMPLETE
1. **Scene Dialogue Preservation on Moments & Clips (`pipeline/shorts.py`)**:
   - `_get_effective_recap_duration` now distinguishes between recaps (`is_recap == True`) and moments/clips/viral hooks (`is_recap == False`).
   - For moments/clips, preserves the full candidate scene duration (`candidate.duration_s`), guaranteeing character dialogue, reactions, and comedic punchlines play out completely rather than being artificially truncated when voiceover finishes early.
   - For recaps, trims non-voice silent video tails (`tts_dur_s + 0.4s`) across synthetic montages.
   - Dynamically bounds duration to source video availability, allowing voiceover speech to finish cleanly without mid-word clipping.
2. **Narration Word Budget Headroom & Speed Synchronization (`narration/generate.py`, `pipeline/shorts.py`)**:
   - Added a ~1.5s to 1.8s safety buffer to `word_budget()` and `target_word_budget()` (`candidate.duration_s - 1.5`), ensuring AI voiceover finishes before the video window ends.
   - Updated `recommended_segment_count()` to 15–20 word segments for moments <= 35s.
   - Synchronized Piper TTS speed for `viral_hook` presets (`eff_length_scale = 0.88`, `eff_sentence_silence = 0.10s`) to match ~165–175 WPM timing.
3. **Complete Sentences & Elimination of Dangling Ellipses (`prompts/`, `narration/generate.py`, `ai/routed_narration.py`)**:
   - Revised prompts (`viral-hook-v1.md`, `karma-downfall-v1.md`, `suspense-mystery-v1.md`, `anime-recap-v1.md`, `generate-v3.md`) to strictly mandate complete, grammatically sound endings and forbid ellipses (`...`) or open half-clauses.
   - Added validation and normalization rejecting and stripping trailing `...` and dangling prepositions.
4. **Verification**:
   - 31/31 tests in `test_generation_config.py` passed.
   - 5/5 tests in `test_speech_cutoff_fixes.py` passed.
   - 51/51 tests in `test_youtube_dedup.py` and `test_phase9_units.py` passed.
   - Frontend TypeScript type check passed with 0 errors.
   - Services running healthy via `scripts/status.sh` (API: PID 87409, Worker: PID 87413, Web: PID 87416).

1. **Core Normalization & Validation (`candidates/requirements.py`)**:
   - `TimelineCut` pydantic model with interval validation (`end_s > start_s >= 0`) and optional labels.
   - `normalize_timeline_cuts()` merges legacy `intro_skip_s` and `outro_skip_s` with arbitrary cuts, collapses overlaps in $O(N \log N)$, ensuring zero duplicate/inverted ranges reach the pipeline.
   - Added `timeline_cuts` to `ShortRequirements`, `GenerationConfig`, `EpisodeRecapCreate`, and `BatchPackRequest`.
2. **Candidate & Window Generation (`candidates/windows.py`)**:
   - `WindowConfig` normalizes cuts against video duration and excludes transcript segments falling inside cuts.
   - Window generation logic verifies that no candidate window spans across any cut interval and clamps speech boundaries away from excluded zones.
3. **Episode Story Recap & Production Pack Montage (`candidates/recap.py`, `batch/pack.py`, `autopilot/orchestrator.py`)**:
   - Excluded cut segments and scenes from narration and visual montage generation.
   - Pinned `eff_start_s` and `eff_end_s` story bounds to active non-cut ranges, preserving cold open prologues and post-credit scenes while omitting mid-intro themes and outro sequences.
   - Passed `timeline_cuts` through batch pack and autopilot orchestration.
4. **Interactive Visual UI & Live Video Preview (`apps/web/src/components/timeline-section-editor.tsx`, `api/routes.py`)**:
   - Built live embedded video player streaming source video with HTML5 byte-range seek support.
   - Stepper controls (`-5s`, `-1s`, `Play/Pause`, `+1s`, `+5s`), speed multiplier (`1x`, `1.5x`, `2x`), and large sub-second timecounter (`MM:SS.s`).
   - One-click boundary setters (`Set Cut Start` and `Set Cut End`) that capture video time directly into cut input fields.
   - Scrubbable visual timeline bar with real-time yellow playhead needle, hover tooltip, and instant seek on click.
   - Quick presets (`Mid-Intro (01:30 - 03:00)`, `Start Intro (00:00 - 01:30)`, `Outro Credits (Last 90s)`, `Mid-Ad (11:00 - 11:45)`).
   - Cut list with `▶ Jump Start` and `▶ Jump End` preview buttons.
5. **Full Web Wizard & Generation Config Integration (`apps/web`)**:
   - Integrated across `generate-config.tsx` and all 4 creation modes in `wizard.tsx` (Episodic Series, Story Recap, Omni-Production Pack, and Moments Discovery).
   - Unified backward-compatible state updates (`handleTimelineCutsChange`).
6. **Verification & Build**:
   - Added 6 unit tests in `backend/tests/test_timeline_cuts.py` (including stream endpoint, all passing).
   - Frontend TypeScript check (`pnpm run typecheck`) passed with 0 errors.

## Previous Tasks
Project & Media Data Reset — COMPLETE:
1. **Database Purge**:
   - Safely removed all 22 historical projects and cascading child rows across `projects`, `source_videos`, `candidates`, `candidate_runs`, `ai_jobs`, `shorts`, `artifacts`, `jobs`, `job_attempts`, `short_batch`, `short_batch_item`, `youtube_upload`, and `youtube_schedule`.
   - Re-verified database integrity using `PRAGMA foreign_key_check;` (0 violations).
   - Ran `VACUUM;` reclaiming 7.1 MB (reduced from 7.5 MB to 368 KB).
2. **Storage Cleanup**:
   - Cleaned all project directories in `storage/media/projects/` (reclaimed 4.2 GB of disk space; directory is now clean at 4.0 KB).
3. **Preserved Configuration**:
   - Preserved `youtube_connection` (authenticated channel "Harsh Gaming" remains active).
   - Preserved `storage/secrets/youtube.key` and `storage/branding/`.
   - Preserved `storage/media/music/` stock assets.

## Previous Tasks
Cross-Project Candidate Dedup, Dialogue Transcript Matching & Review Approval Gate — COMPLETE:
1. **Dialogue Transcript Matching Engine (`dedup.py`)**:
   - Implemented `normalize_text_tokens()` and `transcript_text_similarity()` calculating token containment and Jaccard overlap on spoken dialogue text.
   - Enhanced `candidate_overlaps_scene()` and `check_candidate_scene_overlap()` to evaluate both temporal overlap ($\ge 40\%$) and dialogue transcript similarity ($\ge 50\%$).
   - Added `text: str`, `is_approved: bool`, and `project_id: str` to `ExistingSceneRange`.
2. **Cross-Project Candidate Ranking Deduplication (`pipeline/candidates.py`, `dedup.py`)**:
   - Upgraded `get_existing_scene_ranges()` to query candidates with `status IN ('selected', 'ranked')` in other projects matching the same `source_sha256`.
   - In `handle_deduplicate` and `handle_rank`, passed `current_project_id=run.get("project_id")` and `include_ranked_candidates=True`. Candidates in a new project covering scenes already selected/ranked in another project are marked `status="duplicate"` and excluded from selection.
3. **Review Approval Gate (`api/routes.py`, `api/schemas.py`)**:
   - Added `force: bool = Field(default=False)` to `ReviewApproveRequest`.
   - In `POST /shorts/{id}/review/approve`: Checks whether the short's scene overlaps temporally ($\ge 40\%$) or by transcript dialogue ($\ge 50\%$) with any already approved short (`is_approved == True`) or uploaded video (`is_uploaded == True`) from the same video SHA-256. Rejects duplicates with HTTP 409 Conflict unless `force=True`.
4. **Autopilot Episode Pre-Checks & Multi-Type Mutual Exclusion (`autopilot/scanner.py`, `orchestrator.py`)**:
   - In `scanner.py`: Cross-references DB history using filename, storage path, and source SHA-256. If all configured short types (Hindi recap, English recap, action clips, comedy clips, dialogue punchlines) are completed, marks `already_processed=True, status="completed"`, preventing re-analysis or duplicate queueing.
   - In `orchestrator.py`: Runs intra-run window deduplication (`suppress_overlapping`), cross-project candidate suppression, and maintains `used_scenes` across types so Action Clips, Comedy Clips, and Dialogue Punchlines select mutually exclusive, non-overlapping scenes and distinct dialogues.
5. **Batch Pack Candidate Mutual Exclusion (`batch/pack.py`)**:
   - Maintains `used_pack_scenes` as clips are allocated across Hindi moments, English moments, Dialogues, and Teasers to maximize scene diversity.
6. **Testing & Verification**:
   - Expanded `backend/tests/test_creation_dedup.py` to 9 comprehensive tests covering transcript text matching, cross-project candidate suppression, review approval gate rejection with HTTP 409, and autopilot scanner pre-checks.
   - 212 tests passed across touched test suites with zero failures. Web typecheck clean.

## Previous Tasks
Creation-Time & Layered Duplicate Content Prevention Architecture — COMPLETE:
1. **Creation-Time Deduplication Engine (`dedup.py`)**:
   - Implemented `get_existing_scene_ranges()` unifying checks across `shorts` and `youtube_upload` tables matching on `(c.source_sha256 = :sha OR sv.sha256 = :sha OR s.source_id = :source_id)`.
   - Catches cross-project duplicates where the same source file was imported into multiple projects with different `source_id`s.
   - Added `suppress_previously_created_candidates()` marking overlapping candidates as `status="duplicate"` with detailed provenance in `rejection_reason`.
2. **Candidate Pipeline Pre-AI & Pre-Ranking Deduplication (`pipeline/candidates.py`)**:
   - In `handle_deduplicate`, marks duplicate candidates before AI evaluation, saving AI tokens and compute.
   - In `handle_rank`, re-evaluates candidates before `ranking.rank_candidates` so overlapping candidates are never selected or ranked.
3. **Omni-Production Pack Dedup & Disjoint Moment Allocation (`batch/pack.py`)**:
   - Filters out candidates overlapping with previously created/uploaded scenes before moment selection.
   - Enforces disjoint scene selection across Hindi moments and English moments (`(hindi_count + idx) % len(selected_moments)`), preventing identical scenes from being generated in multiple formats.
   - Popular dialogues and promo teasers prioritize candidates not already used in moments.
4. **Autopilot & Batch Selection Dedup (`autopilot/orchestrator.py`, `batch/pipeline.py`)**:
   - Excludes overlapping candidates from autopilot clip selection and batch diversity selection.
5. **Single Short Creation Guard (`api/routes.py`, `api/schemas.py`)**:
   - Added `force: bool = False` to `ShortCreate`.
   - `POST /shorts/` rejects candidates overlapping $\ge 40\%$ with previously created completed shorts or uploaded YouTube videos with HTTP 409 Conflict unless `force=True`.
6. **Cross-Project Source SHA-256 Upload & Auto-Scheduler Hardening (`auto_scheduler.py`, `service.py`)**:
   - Upgraded SQL queries in both `auto_scheduler.py` and `service.py` to match `c.source_sha256 = :sha256 OR s.source_id = :source_id`.
7. **Verification**:
   - Added `backend/tests/test_creation_dedup.py` with 4 comprehensive tests (temporal overlap metrics, candidate suppression, cross-project existing scene queries, and HTTP 409 creation guard). All 4 passed.
   - 152/152 tests passed across touched modules with zero regressions. Web typecheck clean.

## Previous Tasks
YouTube Shorts Feed Retention Recovery & Anti-Suppression Architecture — COMPLETE:
1. **Cross-Upload Temporal Scene Deduplication (`auto_scheduler.py` & `service.py`)**:
   - Integrated cross-upload candidate temporal containment/IoU detection against existing uploaded videos in `storage/shorts_factory.db`.
   - Guaranteed that repetitive cuts of previously published scenes are blocked from being repeatedly scheduled or uploaded to YouTube.
2. **Anti-Burst Protection & Upload Cadence Spacing (`auto_scheduler.py`)**:
   - Increased minimum immediate upload interval to 7,200s (2 hours).
   - Deficit catch-up assigns future slots (`publishAt`) spaced across peak daily hours rather than bursting 4 videos into `public` simultaneously.
3. **Language & Metadata Alignment (`metadata_builder.py`)**:
   - Automated prefixing of `[Hindi]` / `[Hindi Recap]` audience badges for Hindi audio tracks so viewers and searchers know the audio language, eliminating immediate swipe-away disconnects.
   - Guaranteed `#shorts` in all auto-generated titles within the 100-character ceiling.
   - Added title deduplication to prevent identical titles from being uploaded multiple times across days.
4. **Shorts Duration Ceiling Normalization (`schemas.py` & `pack.py`)**:
   - Changed default recap duration from 75s to 50s (safe under the 60s Shorts ceiling).
   - Capped moment max durations in `pack.py` at 58.0s.
   - Enabled English moments to preserve original character voices (`original_audio`), restoring the formula that yielded 13.4k views on earlier clips.
1. **Dynamic Granular Visibility Props (`generate-config.tsx`)**:
   - Added `showFraming`, `showNarration`, `showTone`, `showAudio`, `allowOriginalVoice`, and `showShield` to `PanelProps` and `GenerateConfigFields`.
   - Conditioned each configuration section (Video Style & Framing, Narration & Voice, Tone/Archetype, Audio & Voice Mode, Anti-Copyright Dialogue Shield) so options can be cleanly scoped per production style.
2. **Configuration Deduplication & Single Source of Truth (`wizard.tsx`)**:
   - Removed duplicate Series configuration blocks (deleted lines 2375–2547 and cleaned lines 1618–1725).
   - Consolidated Episodic Series Discovery, duration limits, parts count, voice mode, dialogue shield, and BGM sliders into a single dedicated top card.
   - Synchronized `seriesVoiceMode`, `seriesBgmVolume`, and `seriesAntiCopyrightShield` state directly with `gen.setForm` so `wizard.tsx` batch generation and `gen.build()` maintain identical payload state.
3. **Style-Specific Dynamic Scoping in Step 2 (`wizard.tsx`)**:
   - **Episodic Series**: Scoped bottom panel to `showNarration={false}`, `showAudio={false}`, `showFraming={true}` (Framing & Channel Branding only, as voice/audio/shield are configured in the dedicated Series card).
   - **Story Recap**: Scoped bottom panel to `allowOriginalVoice={false}`, `showShield={false}`, `showTone={false}` (Continuous story narration with show audio muted; original audio and dialogue shield hidden to prevent confusion).
   - **Omni-Pack**: Scoped bottom panel to `showNarration={false}`, `showAudio={false}`, `showFraming={true}` (Pack manages its own multi-voice Hindi/English narrators and multi-short cards).
   - **Moments (`viral_hook`, `story_drama`, `anime_recap`)**: Scoped to `showTone={false}` (archetype is tied to the selected style); `showShield` is visible only when "Original Audio" is selected.
4. **Watermark Positioner UI Simplification (`watermark-positioner.tsx`)**:
   - Removed redundant "OVERLAY ELEMENTS FREE PLACEMENT" sliders box (Top Hook Banner, Series Badge, Subtitle Y sliders), relying on intuitive drag-and-drop directly on the 9:16 canvas preview.
   - Preserved Logo X/Y/Size/Opacity sliders, zoom buttons, presets, and Default buttons.
5. **Verification**:
   - Web typecheck clean (`pnpm --filter @ssf/web typecheck` $\rightarrow$ 0 errors).
   - Pytest suites `test_branding_watermark.py` (9/9) and `test_generation_config.py` (31/31) passed (40/40 passed).
   - All 3 dev services (API, Worker, Web) running and verified healthy via `scripts/status.sh`.

## Previous Tasks
Automatic Default Channel Branding Watermark Across All Video Types — COMPLETE:
Comedic Roasting, Curiosity Hooks, Acoustic Background Life & Safe-Area Captions Across All Modes — COMPLETE:
1. **Upgraded Prompt Registry Templates**:
   - `anime-recap-v1.md`, `generate-v3.md`, `viral-hook-v1.md`, `episodic-series-v1.md` upgraded to ban passive play-by-play summaries and enforce witty comedic reaction commentary, sarcastic roasts of bad character choices, and high-energy curiosity hooks.
   - Enforced mandatory infinite loop bridge ending on all narration templates to push APV > 110%.
2. **Preset Render Profiles & Acoustic Life (`profile.py`)**:
   - Bumped `RENDER_PROFILE_VERSION = 2`.
   - Updated `_EPISODE_RECAP`, `_ANIME_RECAP`, `_VIRAL_HOOK`, and `_STORY_DRAMA` to keep `source_volume: 0.18 - 0.20` with dynamic sidechain ducking (so characters' voices, screams, and sound effects breathe in the background instead of dead silence).
   - Enforced `bottom_margin_px = 480` across all presets so subtitles never collide with YouTube Shorts UI overlays.
3. **Verification**:
   - All 48 tests in `test_phase14_renderer.py` and 169 tests across phase 4/13 suites pass cleanly.
   - Web UI typecheck completely clean (`tsc --noEmit`).
   - Background servers (API, Worker, Web) running and verified healthy.
Royalty-Free Background Music Catalog, AI Mood Matching & Anti-Copyright Dialogue Shield — COMPLETE:
1. **🛡️ Anti-Copyright Dialogue Shield (`mix.py`, `generation.py`, `pipeline/shorts.py`, `wizard.tsx`, `generate-config.tsx`)**:
   - Built to protect creators from automated YouTube Content ID and copyright fingerprint strikes when rendering Original Voice clips:
     - **Vocal Bandpass Isolation**: 180Hz highpass + 4000Hz lowpass + 2200Hz presence boost to isolate dialogue speech while suppressing underlying commercial movie/anime background soundtracks.
     - **Micro-Acoustic Tempo Perturbation**: 1.008x micro tempo shift (`atempo=1.008`) breaking exact acoustic hash matching without perceptible pitch change to human listeners.
     - **Dynamic Dialogue Sidechain Ducking**: BGM dynamically compresses under character speech and swells between dialogue pauses.
   - **Default Behavior**: Enabled (ON) by default across all generation endpoints and wizards, with an explicit toggle allowing creators to disable it anytime.
2. **🎵 Online Royalty-Free Background Music Catalog (`bgm_library.py`)**:
   - Curated high-retention CC0 / YouTube Safe ambient tracks:
     - `suspense_dark_drone`: Dark Ambient Tension Drone (sub-bass drone for suspense & cliffhangers).
     - `suspense_ticking_pulse`: Ticking Clock & Subtle Pulse (countdown urgency).
     - `drama_melancholy_pad`: Dramatic Melancholy Pad (emotional peaks and reveals).
     - `action_driving_synth`: Driving Action Synth Pulse (high-tempo combat & chase).
     - `neutral_warm_lofi`: Warm Lo-Fi Ambient Pad (modern subtle polish).
   - On-demand caching into `storage/media/music/` when used in video rendering.
   - **100% Offline Procedural Synthesis Fallback**: If network is unavailable or remote CDN fails, automatically synthesizes genuine ambient music with FFmpeg in ~50ms.
3. **🤖 AI Scene Mood & BGM Matcher (`bgm_selector.py`)**:
   - Automatically detects tone and scene signals (`suspense`, `drama`, `action`, `comedy`, `neutral`) from candidate transcript/AI evaluation and resolves the optimal BGM track when set to `'auto'`.
4. **⬆️ Creator Custom Music Uploads (`product_routes.py`, `bgm_library.py`, `wizard.tsx`)**:
   - Added `POST /music/upload` endpoint allowing creators to upload custom MP3/WAV royalty-free tracks directly from the web UI.
   - Added `GET /music/catalog` endpoint returning curated + custom uploaded tracks with download status and file size.
   - Wired upload button (`⬆️ Upload MP3...`) into Episodic Series Studio and Configure screens.
5. **Testing & Server Health**:
   - Added unit test suite `backend/tests/test_bgm_and_shield.py` (8 passed).
   - Verified `test_generation_config.py` (31 passed) and `test_phase4_pipeline.py` (15 passed).
   - Web UI typecheck 100% clean (`tsc --noEmit`).
   - All services running and healthy on API (8750), Web (3000), and Worker.

## Previous Tasks
Original Voice Dialogue & Suspense/Cliffhanger Moment Discovery for Series Generation — COMPLETE:
1. **Original Character Voice & Dialogue Mode for Episodic Series (`wizard.tsx`, `generate-config.tsx`)**:
   - Added dedicated **Audio & Voice Mode toggle** directly to the Episodic Series Studio header and Step 3 Moments Discovery bounds:
     - `🎙️ Original Voice (Clip Dialogue)`: Keeps 100% of the character voices, scene audio, and dialogue from the source video, with dynamic animated karaoke subtitles tracking character speech.
     - `🤖 AI Voiceover Narration`: Synthesizes AI narrator commentary with automated background sound ducking.
   - Automatically sets `narration_preference: 'original_audio'`, `source_audio_volume: 1.0`, and `narration_audio_volume: 0.0` when Original Voice is active.
2. **Recommended Background Music (BGM) Strategy (`wizard.tsx`, `generate-config.tsx`, `pipeline/shorts.py`)**:
   - Implemented the recommended BGM preset for Original Voice: **8% subtle suspense ambient (`0.08`)** with auto-ducking under character dialogue, ensuring 100% speech intelligibility while preserving cinematic tension.
   - Added quick BGM preset chips (`Mute 0%`, `Subtle 8% [Recommended]`, `12%`, `15%`, `20%`) and volume slider controls in both Episodic Series Studio and `GenerateConfigFields`.
3. **Suspense & Cliffhanger Moment Discovery (`evaluate-v1.md`, `wizard.tsx`, `candidates/requirements.py`)**:
   - Enhanced candidate evaluation prompt (`evaluate-v1.md`) with explicit scoring for **Suspense & Dramatic Cliffhangers** (scenes with looming threats, intense character confrontations, and natural dialogue cliffhangers where stopping leaves viewers desperate for PART 2).
   - Wired `startMoments()` in `wizard.tsx` to pass `tone: 'suspense_mystery'`, `narration_preference`, and `custom_instruction` focused on finding high-suspense scenes for episodic multi-part series.
4. **Backend Pipeline & Subtitle Routing (`pipeline/shorts.py`, `generation.py`)**:
   - `_h_compose` automatically defaults source audio to 1.0 (100%), narration volume to 0.0, and BGM to 0.08 when `narration_preference == "original_audio"`.
   - `_h_caption` automatically routes `effective_caption_source = "source"` when `narration_preference == "original_audio"`, generating verbatim karaoke ASS subtitles highlighting character speech from the Whisper transcript.
   - `_h_narrate` and `_h_tts` cleanly bypass TTS when `narration_preference == "original_audio"`.

## Previous Tasks
Free 2D Independent Positioning for Series/Part Badge & Hook Headline Banner — COMPLETE:
1. **Decoupled Series/Episode Badge from Hook Banner**:
   - Resolved user issue where moving one element also moved the other.
   - Part 1 badge (`seriesBadge`) and Hook Headline banner now have completely independent positions and drag interactions on both X and Y axes.
2. **2D Free Movement Anywhere on Screen**:
   - Both Part badge (`series_badge_x`, `series_badge_y`) and Hook Banner (`hook_x`, `hook_y`) can now be dragged freely in both horizontal and vertical directions across the 1080x1920 reference canvas.
   - Added live coordinate tooltips (`X: ... • Y: ...`) and dashed active highlights during dragging.
   - Added dedicated X & Y sliders and preset buttons in the control panel.
   - Karaoke Subtitles remain centered with vertical adjustment (`caption_y`).
3. **Pipeline & ASS Subtitle Generation**:
   - Added `hook_x`, `series_badge_x`, and `series_badge_y` to `GenerationConfig`, `caption_fingerprint()`, and ASS dialogue tags (`{\pos(x,y)}`).
4. **Testing & Server Verification**:
   - All 1272 backend tests pass (`pytest backend/tests`).
   - Web UI typecheck passes (`tsc --noEmit`).
   - All services (API, Worker, Web) restarted and verified healthy.

## Previous Tasks
Step 2 Cleanup, Viral Moment Discovery Rubrics & Serialized Curiosity Storytelling — COMPLETE:
1. **Step 2 (Configure) Wizard Cleanup (`generate-config.tsx`, `wizard.tsx`)**:
   - Resolved creator feedback: hook headlines and retention badges were inappropriately showing in Step 2 before transcription had occurred.
   - Added `showViralRetention` prop (default `true`) to `GenerateConfigFields` and wrapped `<fieldset className="gen-config-group"><legend>🔥 Viral Retention & Top Hook Banner</legend>...</fieldset>`.
   - Wired `showViralRetention={false}` in `wizard.tsx` Step 2 so the pre-transcription configure screen stays uncluttered (framing, backdrop, logo watermark, voice/language, and audio ducking only).
   - In Step 5 (Episodic Shorts Series Studio / moment picking), full AI dialogue-aware hook generation, sequential Part cards, and multi-element canvas positioner are fully active.
2. **Viral Moment Discovery Scoring Rubrics (`ai/prompts/moment-selection/evaluate-v1.md`)**:
   - Strengthened moment evaluation prompt with explicit editorial rubrics for short-form retention:
     - `hook_strength`: 0.85–1.0 for instant 3-second curiosity gaps, explosive confrontations, or unhinged dialogue; 0.0–0.49 for mundane greetings, small talk, or silence.
     - `relevance_score` & `narration_fit`: High scores for high conflict, bizarre discoveries, unhinged comedy, or plot turning points; low scores for dry exposition, administrative logistics, or incomplete sentence fragments.
     - `recommendation`: "strong" for viral scenes, "reject" for boring filler.
3. **Narration Overhaul — Anti-"Reading Paragraph" & Curiosity Storytelling (`generate-v3.md`, `episodic-series-v1.md`)**:
   - Addressed user feedback where narration sounded like an outside observer reading a descriptive synopsis paragraph.
   - Enforced strict BANNED phrases: "In this scene...", "In this video...", "Here we see...", "The dialogue starts with...", "Character X tells Character Y that...", and dry blow-by-blow summaries.
   - Upgraded `generate-v3.md` to require active curiosity-first hooks in the first 2 seconds, escalating tension, and climactic payoffs.
   - Created `moment-narration/episodic-series-v1.md` specifically for serialized Shorts (`PART 1`, `PART 2`, etc.):
     - Part 1 sets up the explosive catalyst and ends on an agonizing cliffhanger bridge into Part 2.
     - Part 2 immediately hooks back into the cliffhanger, escalates stakes, and resolves or sets up the next episode.
   - Integrated `series_badge` and `production_style` into `ShortRequirements` and wired routing in both `routed_narration.py` and `narration/generate.py`.
4. **Canvas Direct-Click Accidental Logo Jump Fixed (`watermark-positioner.tsx`)**:
   - Resolved creator feedback: dragging subtitles or hook banner, or clicking anywhere on the phone preview canvas, was triggering `handleCanvasClick` which inadvertently teleported the logo watermark to the clicked coordinate.
   - Removed `handleCanvasClick` and `onClick={handleCanvasClick}` from `canvasRef`.
   - Added `onClick={(e) => e.stopPropagation()}` to Subtitle block, Hook banner, and Logo containers.
   - Updated canvas cursor from `crosshair` to `default`. The logo now strictly moves only when explicitly dragged, when using the position presets (Top-Left, Top-Right, Center, Bottom-Left), or via the position sliders.
5. **Verification & Quality Gates**:
   - 210 backend tests passing (including `test_hook_banner.py`, `test_candidates.py`, `test_phase13_routing.py`, `test_generation_config.py`).
   - Web UI typecheck 100% green (`tsc --noEmit` exited 0).
   - Active daemons restarted and verified healthy: `ssf-api` (task-4554 on port 8750), `ssf-worker` (task-4557), Next.js web UI (task-4289 on port 3000).

Previous: Viral Retention & Hook Banner System — COMPLETE:
1. **Per-Short Generation Config Resolution (`pipeline/shorts.py`)**:
   - Fixed an issue where custom watermark coordinates chosen in Stage 2 of the wizard (`watermark_x`, `watermark_y`, `watermark_w`, `watermark_opacity`) were ignored during FFmpeg render compositing.
   - Added `_generation_config(short)` to extract parameters directly from `short["requirements"]["generation"]` (where `_merge_generation()` stores them), rather than checking empty `short["meta"]["generation_config"]`.
   - Fixed fallback precedence: explicit per-short config now takes precedence over channel defaults in `storage/branding/branding.json`.
2. **Frontend Config Bundling & Pixel-Perfect Canvas (`generate-config.tsx`, `watermark-positioner.tsx`)**:
   - Updated `buildConfig()` in `generate-config.tsx` to bundle the complete watermark tuple (`watermark_enabled`, `watermark_x`, `watermark_y`, `watermark_w`, `watermark_opacity`) whenever watermark is enabled, preventing unchanged default fields from being dropped during form diffing.
   - Replaced canvas border with `boxShadow` outline in `WatermarkPositioner` to eliminate 2px border offset, making mouse coordinate mapping to 1080×1920 reference space exact.
   - Added "Save as Channel Default" action directly to `GenerateConfigFields` so creators can optionally persist their preferred watermark positioning as the channel default.
3. **Verification**:
   - Re-rendered short `4c07be1b30b348b29e48f8cc741fdbac` with `watermark_x: 23, watermark_y: 692, watermark_w: 140`; verified in database metadata and output MP4 stream that FFmpeg applied `overlay=23:692`.

Previous: Moment Narration Schema Harmonization & Prompt Grounding — COMPLETE:
1. **Narration Role Schema Harmonization (`ai/schemas.py`, `narration/model.py`)**:
   - Resolved `literal_error` on Short generation (e.g. short `4c07be1b30b348b29e48f8cc741fdbac`) where prompts instructed the LLM to output storytelling beats like `escalation` or `body`, but Pydantic schemas only permitted `Literal["hook", "context", "commentary", "payoff", "ending"]`.
   - Added `"escalation"` to `NarrationResponseSegment.role` and domain `NarrationSegmentRole`.
   - Implemented `_ROLE_ALIASES` with `mode="before"` field validators to reliably normalize storytelling synonyms (`body` -> `commentary`, `clues` -> `escalation`, `setup` -> `context`, `twist` / `climax` / `revelation` -> `payoff`, `intro` -> `hook`, `outro` / `loop` / `bridge` -> `ending`).
2. **Prompt Grounding & Variable Completeness (`prompts/moment-narration/suspense-mystery-v1.md`, `karma-downfall-v1.md`)**:
   - Fixed missing `<<requirements>>` and `<<candidate_json>>` variables in `suspense-mystery-v1.md` and `karma-downfall-v1.md`.
3. **Pipeline Robustness & Recovery (`narration/generate.py`)**:
   - In `generate_narration()`, deterministically normalized single-candidate `candidate_id` mismatches (with logged warnings).

Previous: Channel Branding & Transformative Watermark System — COMPLETE:
1. **Interactive Draggable Watermark Canvas (`components/watermark-positioner.tsx`)**:
   - Built interactive `WatermarkPositioner` component with pointer-capture drag & drop:
     - 9:16 portrait phone canvas mockup matching the 1080×1920 reference coordinate space.
     - YouTube Shorts safe-area overlay guides: top header safe zone, bottom caption safe zone, and right-side interactive engagement buttons (Like, Comment, Share).
     - Live coordinate conversion from mouse movement to reference pixel coordinates (`x`, `y`) with canvas boundary clamping.
     - Quick-placement presets (📍 Top-Left `[60, 130]`, 📍 Top-Right `[880, 130]`, 📍 Center `[470, 890]`, 📍 Bottom-Left `[60, 1400]`).
     - Sliders for fine-tuning X position (0–940px), Y position (0–1800px), Logo Width (80–280px), and Opacity (10%–100%).
   - Integrated into Stage 2 ("Configure") of the Short Generation Wizard (`GenerateConfigFields`), allowing creators to reposition the watermark freely per short.
   - Integrated into `/settings` (`ChannelBrandingCard`) with a "Save as Channel Default" action that updates default coordinates for future generations.
2. **Backend Watermark Placement & Persistence (`api/branding_routes.py`, `generation.py`, `pipeline/shorts.py`)**:
   - Extended `GenerationConfig` and `Settings` with `watermark_x`, `watermark_y`, and `watermark_w`.
   - Added `POST /branding/logo/position` endpoint that validates coordinates and persists default channel placement to `storage/branding/branding.json`.
   - Pipeline render step (`_h_render`) resolves coordinates with hierarchical precedence: explicit short `GenerationConfig` > channel `branding.json` > system defaults (`60, 130, 140`).
3. **Asset Storage & Management (`storage/branding/`, `api/branding_routes.py`)**:
   - Persistent `storage/branding/` asset directory with default channel logo at `storage/branding/logo.png`.
   - RESTful branding endpoints: `GET /branding/logo`, `GET /branding/logo/file`, `POST /branding/logo`, `DELETE /branding/logo`, and `POST /branding/logo/reset-default`.
4. **Automated FFmpeg Overlay Filter (`render/vertical.py`, `render/layouts.py`)**:
   - `RenderConfig` with typed watermark properties (`watermark_path`, `watermark_opacity`, `watermark_x`, `watermark_y`, `watermark_w`).
   - Scales logo to `watermark_w` maintaining aspect ratio (`scale={w}:-2`).
   - Applies opacity via RGBA alpha channel mixer (`format=rgba,colorchannelmixer=aa={opacity:.2f}`).
   - Composites over finished canvas (`overlay={x}:{y}:repeatlast=1:format=auto`), chained cleanly before subtitles and `format=yuv420p`.
5. **Caption Wrapping Bug Fix (`subtitles/grouping.py`)**:
   - Fixed `CaptionError: caption document is not renderable` where overlong tokens (>24 chars) exceeded canvas safe width (888px).
   - Added `split_overlong_word()` and line-cap break enforcement in `_must_break`. Short `85c4e573` re-rendered and completed successfully.
6. **Testing & Verification**:
   - Added unit and live FFmpeg integration test suite `backend/tests/test_branding_watermark.py` (8/8 tests passing, including position persistence).
   - Next.js TypeScript check (`pnpm --filter @ssf/web typecheck`) 100% green with 0 errors.
   - Daemons restarted and verified healthy: `ssf-api` (task-2508), `ssf-worker` (task-2511), Next.js web (task-2028).
5. **Autopilot API & Daemon Alignment (`api/autopilot_routes.py`)**:
   - Fixed `NameError: name 'meta' is not defined` in `get_autopilot_status` by ensuring `meta` and `req` dictionaries are extracted cleanly per short item.
   - Enforced daemon working directory to repository root so SQLite connection resolves to the live database (`storage/shorts_factory.db`).
6. **Verification**:
   - 104 backend unit tests passing across metadata, scheduling, and publishing pipelines.
   - Channel connection confirmed live: **Harsh Gaming** (`UCXOES5RakFJfs87nAKIn3Iw`).
   - Daemons restarted and verified healthy: `ssf-api` (task-1318), `ssf-worker` (task-1495), Next.js web (task-721).
1. **Backend Global Review Queue Inclusion & Rejection Lifecycle (`api/autopilot_routes.py`)**:
   - Upgraded `get_review_queue()` with a single-query SQLite filter retrieving `s.status = 'completed'` AND `s.output_path IS NOT NULL`, excluding shorts with active/published schedules (`youtube_schedule.state IN ('scheduled', 'processing', 'retry_wait', 'awaiting_publish', 'published')`) or completed uploads (`youtube_upload.status IN ('uploaded', 'published')`).
   - Excludes explicitly rejected shorts (`meta.review.status == 'rejected'`).
   - Verifies physical file existence on disk (`Path(output_path).is_file()`).
   - `reject_short()` records rejection reason and timestamp in `meta.review`, removing the short from the review queue while preserving local media until storage reclamation or manual deletion.
   - `approve_and_schedule_short()` approves rich SEO metadata and registers into the YouTube schedule cadence.
2. **Project Wizard Navigation & Centralized Review Callouts (`apps/web/src/components/wizard.tsx`)**:
   - Automatically navigates to `/autopilot` upon generation completion (`router.push('/autopilot')`).
   - Step 6 displays `"🚀 Review in Autopilot Hub ({count} ready) →"`.
   - Step 7 displays a prominent banner explaining the centralized review hub and provides a direct `"🚀 Review & Schedule in Autopilot →"` action.
   - Project overview table displays `"Review in Autopilot →"` for completed unreviewed shorts.
3. **Cross-App Autopilot Links (`apps/web/src/app/shorts/page.tsx`, `apps/web/src/app/batches/[id]/client.tsx`, `apps/web/src/app/autopilot/client.tsx`)**:
   - The "Awaiting review" toolbar in `/shorts` links directly to `/autopilot`.
   - Completed batches in `/batches/[id]` provide a 1-click `"🚀 Review in Autopilot →"` button.
   - Autopilot Hub cards offer video preview player, metadata editing modal, 1-click "Download ⤓", 1-click "Approve & Schedule", and "✕ Reject" with reason prompt modal.
   - Approving and scheduling a short leaves you directly on the "Needs Review" queue without forcing a tab switch to "Schedule", enabling continuous queue triage.
4. **Verification & Active Daemons**:
   - 103 tests passing in targeted pytest suite (including `test_autopilot_review_pipeline.py`, `test_generation_config.py`, `test_template_routes.py`, `test_phase7_review_units.py`, `test_auto_scheduler.py`).
   - Next.js TypeScript typecheck (`pnpm --filter @ssf/web typecheck`) passing with 0 errors.
   - Unified process runner implemented in `scripts/start-all.sh`, `scripts/stop-all.sh`, `scripts/status.sh`, and `scripts/dev.sh`, with convenience npm scripts (`pnpm start:all`, `pnpm stop:all`, `pnpm status`, `pnpm dev:all`).
   - Resolved YouTube scheduled publishing stuck processing issue:
     - Added `ScheduleRepository.recover_stale_processing()` to safely transition orphaned `processing` schedules to `retry_wait`.
     - Integrated automatic recovery into `poll_schedules_once()`.
     - Updated `handle_schedule_upload()` to allow resuming in-flight uploads without illegal transition errors.
     - Updated `due_for_verify()` to immediately verify on the first attempt when the scheduled instant has already passed.
     - Successfully published the 9:30 AM Short: *"Rick and Morty Pilot Recap: The Secret Hidden Inside"* ([https://youtube.com/shorts/zOcv3onWSAI](https://youtube.com/shorts/zOcv3onWSAI)).
   - Resolved early voice completion & tail silence gap issue:
     - Reduced `_get_effective_recap_duration()` tail buffer from 1.8s to 0.4s.
     - Reduced `apply_timing()` artificial end buffer from 1.0–2.5s down to 0.2–0.5s.
     - Adjusted `_synthesize_segmented_piper()` pause ceiling from 0.18s to 0.30s to prevent segment bunching.
     - Increased `target_word_budget()` ratio from 90% to 95% of window duration.
     - Verified with 76 tests passing across `test_generation_config.py` and `test_phase4_units.py`.
   - All three services actively running as background daemons and verified healthy:
     - `ssf-api` on `http://127.0.0.1:8750`
     - `ssf-worker` queue runner
     - Next.js Web UI on `http://localhost:3000`

## Previous Phase
Custom Background Framing & Template Compositor Engine — COMPLETE
High-Retention Psychological Storytelling Archetypes & Dramatic Director — COMPLETE
Storage Management, Artifact Cleanup Utility & Project Deletion Controls — COMPLETE
1. **Storage Management & Artifact Cleanup Backend (`/storage`)**:
   - `GET /storage/stats`: Live disk usage and comprehensive application breakdown into `sources`, `renders`, `narration`, `analysis`, and `temp_and_scratch`, plus reclaimable uploaded shorts count and bytes.
   - `POST /storage/clean`: 1-click cleanup actions supporting clearing temp scratch directories and reclaiming local `.mp4` video files for shorts safely published to YouTube, resetting `shorts.output_path = NULL` while preserving channel links and thumbnails.
   - Mounted `storage_router` in `backend/src/shorts_factory/api/main.py`.
2. **Project Deletion Safety & Force Controls**:
   - Cascaded un-cascaded `youtube_schedule` and `youtube_upload` records in `ProjectRepository.delete()`, eliminating foreign key constraint failures.
   - Added `force: bool = False` query parameter on `DELETE /projects/{id}` to require explicit confirmation before deleting projects with published YouTube history.
   - Created reusable `ConfirmProjectDelete` dialog in `apps/web/src/components/confirm-delete-modal.tsx` with dedicated warning callout and confirmation checkbox for force deletion of projects with published uploads.
   - Added Project Header action controls (Rename and Delete Project with redirect) directly to `apps/web/src/components/wizard.tsx`.
3. **Frontend Settings Storage Management Panel**:
   - Implemented `StorageManagerCard` in `apps/web/src/app/settings/page.tsx` displaying system disk gauge, category table, 1-click "Clean temporary scratch files", and 1-click "Reclaim uploaded shorts".
4. **Verification**:
   - 3 new tests in `backend/tests/test_storage_routes.py` passing with 100% success.
   - 27 project management tests in `backend/tests/test_project_management.py` passing.
   - Frontend TypeScript typecheck (`pnpm --filter @ssf/web typecheck`) passing with 0 errors.

## Previous Phase
Automated YouTube Pinned Comment API Posting (`commentThreads.insert`) — COMPLETE
1. **Guided "Create a Short" Flow Now Opens by Default**:
   - `/projects/[id]` now directly renders the guided `Wizard` component with smart overview of existing videos and shorts.
   - `/projects/[id]/create` redirects directly to `/projects/[id]`.
   - Updated wizard header action from "Advanced workspace" to "← All projects".
   - Updated project list action button from "Open workspace" to "Open project".
2. **Removed Obsolete Screens and Modals**:
   - Removed `apps/web/src/app/projects/[id]/client.tsx` (1,293 lines).
   - Removed `apps/web/src/components/production-pack-modal.tsx` (361 lines).
   - Removed `GenerateShortModal`, `ModalProps`, and `RecapSettings` from `apps/web/src/components/generate-config.tsx`.
   - Removed `SubtitlePickerModal` from `apps/web/src/components/subtitle-picker.tsx`.
3. **Verification**:
   - Next.js type-check and production build passing with 0 errors.
   - All backend tests passing.
   - Dev servers running and live.

## Previous Phase
Cross-Project Global Review Hub & Auto-Publisher Release Pipeline (`Autopilot`) — COMPLETE

1. **Creator-Controlled Review Flow Replaces Autonomous Folder-Scanning**:
   - Removed unreviewed autonomous auto-spawning triggers from scene analysis hooks (`pipeline/stages.py`), ensuring videos are rendered intentionally by the creator within projects and batches.
   - Replaced folder-scanning wizard in `apps/web/src/app/autopilot/client.tsx` with a unified 3-tab cross-project release pipeline:
     - **📋 Needs Review** (`pending_review_count`): Shows all rendered shorts across all projects pending creator review, with video player preview, metadata badges, Hook/Payoff display, editable metadata modal (Title, Description, Tags, Pinned Comment, Privacy), and 1-click **✓ Approve & Queue (Daily 3)** and **✕ Reject** buttons.
     - **📅 Publishing Schedule (3/day)** (`scheduled_count`): Shows all approved shorts queued in chronological release order, countdown/date, **⚡ Publish Now** button for immediate upload, and Cadence Settings modal (Daily Target: 3, Slots: `09:30, 14:30, 19:30`, Timezone: `Asia/Kolkata`).
     - **✅ Uploaded to YouTube** (`uploaded_count`): Shows all published shorts live on the channel, direct links to YouTube Shorts (`https://youtube.com/shorts/{youtube_video_id}`), and a **🗑️ Delete Local File** button with confirmation modal to reclaim disk storage after publishing.
2. **Backend Global Review & Publishing Release API** (`backend/src/shorts_factory/api/autopilot_routes.py`):
   - Added `GET /autopilot/overview`: Aggregated counts across review, schedule, and uploaded queues, channel status, and cadence settings.
   - Added `GET /autopilot/review-queue`: Fetches all completed shorts across all projects pending creator review (`review.status NOT IN ('approved', 'rejected')`).
   - Added `POST /autopilot/review-queue/{short_id}/approve`: Approves short in the review system and automatically schedules it into the next available 3-per-day slot via `find_next_available_publishing_slot`.
   - Added `POST /autopilot/review-queue/{short_id}/reject`: Marks short rejected with creator reason.
   - Added `GET /autopilot/schedule-queue`: Retrieves chronological scheduled release queue.
   - Added `POST /autopilot/schedule-queue/{short_id}/publish-now`: Immediately uploads scheduled short.
   - Added `GET /autopilot/uploaded`: Lists all published shorts on YouTube across all projects.
   - Added `DELETE /autopilot/shorts/{short_id}` and `DELETE /shorts/{short_id}`: Deletes rendered MP4 from disk and deletes DB records with cascading FK cleanup (`youtube_schedule`, `youtube_upload`, `shorts`).
   - Added `GET /autopilot/config` & `PUT /autopilot/config`: Allows runtime editing of daily target, time slots, and timezone.
   - Preserved 100% backward compatibility for `/scan`, `/start`, `/status`, `/calendar`, `/reset`.
3. **Robustness & Deletion Infrastructure** (`db/repos.py`, `review/service.py`):
   - Added `ShortRepository.delete(short_id)` resolving FK constraints on `youtube_upload` and `youtube_schedule`.
   - Updated `get_review` in `review/service.py` to handle partial/corrupt review mappings gracefully.
4. **Auto-Filled High-CTR Entertainment Metadata & Placeholder Elimination**:
   - Eliminated all random names, hashes, and generic fallbacks (e.g. `Short 123`, `Short #...`, `... #00d343`).
   - Implemented `is_placeholder_title(...)` detecting empty strings, generic labels, and raw hex hashes.
   - Built `generate_clean_entertainment_title(...)` creating dramatic headlines with format badge, series attribution, and `#shorts` (<= 100 characters).
   - Created `enrich_short_metadata(...)` in `metadata_builder.py` that auto-populates:
     - High-converting Title (via Gemini LLM or clean deterministic fallback)
     - Structured Description (with hook, scene breakdown, attribution, and hashtags)
     - Keyword Tags (tailored to series, format, and entertainment search trends)
     - Pinned Comment (engaging debate prompt)
     - Category strictly set to **Entertainment (ID: 24)**
   - Persists enriched metadata to database on first read, guaranteeing instant subsequent lookups.
   - UI Review Queue immediately renders pre-filled Title, Description teaser, Tag chips, Pinned Comment, and `🎭 Entertainment (24)` badge.
   - "Edit Metadata" modal pre-fills all fields and clearly displays Category: Entertainment (ID: 24).
   - At approval and publishing time, Category 24 and rich non-placeholder metadata are strictly enforced.
5. **Verification**:
   - All 16 tests in `test_autopilot_metadata_enrichment.py`, `test_autopilot_review_pipeline.py`, `test_autopilot_api.py`, and `test_autopilot.py` passing.
   - Next.js frontend TypeScript typecheck (`tsc --noEmit`) and production build (`pnpm web:build`) 100% passing.
   - Running daemons (`ssf-api` on `:8750`, `ssf-worker`, and Next.js dev server on `:3000`) live and healthy.

## Pending Enhancements & Next Priorities
1. **Automated YouTube Pinned Comment API Posting (`commentThreads.insert`)**:
   - Call the YouTube Data API `POST https://www.googleapis.com/youtube/v3/commentThreads?part=snippet` upon upload to automatically publish the debate prompt comment under the uploaded Short.
2. **Autonomous Autopilot Generation of Viral Hook Shorts**:
   - Add `enable_viral_hooks: bool = True` to `ShortTypeSelection` (`autopilot/model.py`) and wire extraction into `on_episode_analysis_completed` (`autopilot/orchestrator.py`) so every scanned episode automatically receives a scheduled Viral Hook Short.
3. **Frontend Web UI Controls & Pinned Comment Editor**:
   - Add `viral_hook` to `PROFILE_LABELS` in `apps/web/src/components/generate-config.tsx`.
   - Add the `Viral Hook Shorts` checkbox in `apps/web/src/app/autopilot/client.tsx`.
   - Render the editable `Pinned Comment` field in the YouTube publish/schedule panel in `apps/web/src/app/shorts/[id]/client.tsx`.
4. **First-Frame / Thumbnail CTR Optimizer**:
   - Extract the optimal high-contrast frame at ~1.0s (where the 1.25x punch-in zoom and the bold yellow hook banner are clearly visible) and upload as the Short's custom thumbnail via `thumbnails.set`.
5. **Built-in Royalty-Free BGM Audio Library**:
   - Provide standard royalty-free background music tracks in `runtime/music/` or project assets for seamless sidechain-ducked composition without requiring manual file path inputs.

## Previous Tasks
Folder-to-Channel Autopilot & Smart Publishing Engine — COMPLETE:
1. **Live Step Indicators & Render Progress in UI** (`apps/web/src/app/autopilot/client.tsx`):
   - Added active state metrics: `🎬 Rendering (In Process)`, `⏳ Queued`, `✓ Completed Shorts`, `⚠ Failed`, and `Episodes Analyzed`.
   - Added dynamic `Pipeline Step Progress` indicator showing active stage (`idle` → `scanning` → `analyzing_episodes` → `generating_shorts` → `rendering` → `scheduling` → `active`), overall progress bar, and active rendering count banner.
   - Added `Generated Shorts & Render Queue` live table showing short ID, title, format, language, live render status (`⏳ Rendering (stage)`, `✓ Completed`, `⏳ In Queue`), and links for direct preview and MP4 download.
   - Added `Episode Processing Breakdown` table detailing scan status, detected resolution, and generated shorts count per episode.
   - Polling hook automatically speeds up to 3-second intervals whenever rendering or queued jobs exist.
2. **Server Restart Recovery & History Deduplication Across Days** (`backend/src/shorts_factory/autopilot/`):
   - State survives server/API restarts: `get_autopilot_status` queries SQLite database if in-memory cache is cold, recovering project ID, episode scan list, rendered shorts, and queue status, setting `is_resumed_from_db: True`.
   - Frontend displays a `Database History Restored` notice alerting the operator that automation state was seamlessly restored without needing to re-run scans from scratch.
   - `scanner.py` cross-references `source_videos` and `shorts` tables by file hash/name/path, identifying already-processed episodes and tagging them with `already_processed: true`, `existing_shorts_types`, and `existing_shorts_count`.
   - `orchestrator.py` and `autopilot_routes.py` guarantee deduplication:
     - Reuses existing project and source records instead of recreating duplicates.
     - On analysis completion, checks DB for existing short types (`hindi_recap`, `english_recap`, `action_clip`, `comedy_clip`) for that source. If a short type was already generated on Day 1, it is skipped so identical shorts are never regenerated.
3. **Strict English YouTube Metadata Enforcement (Manual & Autopilot)** (`backend/src/shorts_factory/youtube/metadata_builder.py`, `ai/prompts/youtube-metadata/generate-v1.md`, `pipeline/shorts.py`):
   - Guaranteed English titles, descriptions, and tags upon YouTube publishing, even when narration audio and subtitles are in Hindi:
     - `metadata_builder.py` sanitizes series titles to ASCII Latin characters, converts Devanagari labels `Hindi (हिन्दी)` to English `Hindi`, and detects non-Latin characters in titles/descriptions, automatically rewriting them to clean English format with English hashtags.
     - `generate-v1.md` AI prompt strictly requires LLM output in English regardless of the video's audio or transcript language.
     - `pipeline/shorts.py` explicitly passes `language="en"` to `generate_metadata` so manual and automated workflows generate English YouTube metadata.
4. **Automatic Offline Server Catch-Up Trigger on Boot & Action Moments Extraction Fix**:
   - `init_autopilot_service` now automatically executes `check_and_execute_daily_catchup` upon API server startup if an active autopilot project exists, fulfilling any missed daily quota sequentially without requiring manual button clicks.
   - Fixed `Candidate` schema instantiation in `orchestrator.py` (`safe_sha` fallback and `x.final_score` sort key), ensuring multi-clip extraction generates all configured action and comedy moments.
   - All tests passing (24 autopilot/metadata unit tests + 1,208 regression suite tests, Next.js build clean).





## Phase AI Metadata & Real YouTube Publishing Summary — COMPLETE

Audit M3 + M4 follow-up (Qwen + Piper + FFmpeg pipeline untouched, no new
runtime provider, no Gemini).

- **AI metadata**: prompt `youtube-metadata-generate` v1 + `ai/metadata.py`
  generator over the existing provider abstraction; schema-validated,
  YouTube-limit-clamped, provenance-stored; failures recorded, never
  fabricated. Worker sidecar job `metadata` (runs only after approval,
  never touches the status machine).
- **API**: `GET/PUT /shorts/{id}/metadata`, `POST .../metadata/generate`
  (202; 409 unapproved / no-provider / duplicate via idempotency key);
  approval-time auto-enqueue (skipped without provider or existing text).
- **Publishing honesty**: `client_mode` in `/youtube/status`; `Real YouTube
  API` vs `Fake simulator (nothing uploads)` badges; simulator warning on
  the short page. OAuth error messages scrub echoed client secrets.
  Upload privacy defaults to private everywhere; nothing public silent.
- **Tests**: 29 new (`test_yt_metadata.py`) — generator/handler/API incl.
  real-Google-client OAuth failure kinds + secret-leak assertions; opt-in
  real smoke now verifies privacy via `videos.list`.
- **Real vs mocked**: metadata E2E ran against the real Qwen gateway; all
  YouTube upload/schedule behavior is fake-simulator/mocked until real
  `SSF_YT_*` credentials exist (then: `SSF_REAL_YT_SMOKE=1` smoke run).

## Phase AI Provider Health Status Summary — COMPLETE

Config and connectivity are now separate facts (audit H1 follow-up; Qwen +
Piper + FFmpeg pipeline untouched, no new runtime providers).

- **Real check, shared truth**: `POST /ai/health-check` runs one tiny
  completion through the same `make_provider()` factory + auth the
  pipeline uses (`ai/healthcheck.py`, 20 s budget), persisting the result
  in new table `ai_health_check` (migration 14, `AiHealthCheckRepository`)
  — readable by every process, unlike the old per-process tracker.
- **Honest states**: no stored row → `unknown` everywhere
  (`/dashboard`, `/ai/health`, `/ai/providers`); only a completed request
  → `healthy`; any failure (connection refused, HTTP 401, timeout,
  incomplete config) → `unhealthy` + sanitized ≤180-char summary with a
  credential-suppression guard (`Bearer `/`Authorization`/`api_key`/`sk-`
  markers never stored or echoed).
- **Manual action, no stampede**: dashboard "Check health" button
  (`ProviderHealthCard`) with Checking… badge, last-check + latency line;
  backend in-flight guard answers 409 to duplicate concurrent checks.
- **Tests**: 11 new (`test_ai_healthcheck.py`) covering success,
  connection/auth failures, timeout, missing & incomplete config,
  unknown initial state, duplicate 409, key never leaked.
- **Verification (fresh, 2026-10-09)**: pytest **1,139 passed, 5
  skipped**; ruff clean; mypy --strict clean (138 files); tsc + `next
  build` clean. Live: `/dashboard` showed `unknown` before any check;
  real gateway check → `healthy, 1332 ms`; browser button re-check →
  `just now · 1289 ms`.

## Phase Honest Signals & Green Gates Summary — COMPLETE

Fixed the two P0 audit findings only; no refactors, no features, runtime
behavior and APIs preserved.

- **H1 — Dashboard AI health honesty** (`api/product_routes.py`):
  `ai_health` is built from the *configured* providers (same source as
  `/ai/providers`), not the per-process health tracker map — the API
  process never runs AI jobs, so its tracker is legitimately empty and
  the Dashboard falsely showed "No AI providers configured" while Qwen
  was narrating. Unprobed-but-configured providers now show health
  `unknown`, never absent. Regression test
  `test_dashboard_ai_health_configured_not_probed` (`test_phase14_e2e.py`).
  Live proof: `GET /dashboard` → `ai_health: [{provider: qwen, model:
  coder, health: unknown}]` while `GET /ai/providers` shows qwen enabled.
- **H2 — Green gates restored**: `ruff check src tests` → 0 errors
  (was 21): auto-fixed import-sort/`UP037`/`UP032`; hand-fixed `B008`
  (module-level `File()` singletons for the voice-upload endpoint),
  `F821` (`SubtitleSelection` is now a `TYPE_CHECKING` import in
  `api/routes.py` — the annotation was only lazily valid), and test
  `F811`/`E741` nits. `mypy src --strict` → 0 errors in 137 files (was
  3): `generation.py` `_voice_sidecar_doc` typed `dict[str, Any]` with
  an `isinstance` guard instead of a bare-`dict`/`Any` return.
- **CI guard**: `.github/workflows/ci.yml` runs `ruff check` and
  `mypy --strict` on every push/PR (plus web typecheck + build), so
  "clean" claims can no longer drift red silently. Backend pytest is
  deliberately NOT in CI (needs host-installed Piper + FFmpeg); it is
  run locally and the counts below are from a fresh local run.
- **Verification (fresh, 2026-10-09)**: pytest **1,128 passed, 5
  skipped** (133 s); ruff clean; mypy --strict clean (137 files);
  `tsc --noEmit` clean; `next build` exit 0; live API restarted on the
  fixed code — `/dashboard` AI-health card verified in the browser.

## Full-Episode Story Recap & Instant Subtitle Extraction — COMPLETE

- **1-Click Story Recap UI & API**: Added `POST /sources/{id}/episode-recap` endpoint and a prominent `✨ Full Episode Story Recap (75s)` action button on the source card in Project Workspace. Generates a macro candidate spanning all 20 minutes and triggers rendering directly without candidate slicing limitations.
- **Embedded Subtitle Fast Path**: Added subtitle stream detection via `ffprobe`, extraction via `ffmpeg -map 0:s:N`, and SRT parser in `media/ffmpeg.py` and `media/transcribe.py`. Ingests embedded subtitles in ~0.5s matching project language (defaulting to English or forced track), bypassing lengthy Whisper transcription while retaining Whisper as an automatic fallback.
- **Macro Candidate Engine**: Implemented `generate_episode_recap_candidate()` in `candidates/recap.py` with `GenerationMethod = "episode_recap"`. Synthesizes full 20-minute transcripts into 60–120s macro-candidates covering the whole video timeline.
- **Narrative Arc Narration Prompt**: Upgraded `moment-narration/generate-v2.md` to structure 6–8 chronological narrative segments (Hook -> Setup -> Rising Conflict -> Climax -> Resolution -> Moral) explaining the complete story arc rather than a single isolated scene.
- **Whole-Timeline Multi-Shot Assembly**: AI Director prompt (`ai-director/generate-v1.md`) and engine widened to support 8–25 chronological montage shots spanning the 20-minute episode, normalized against planned candidate duration.
- **Isolated Clean Voiceover**: Guaranteed pure clean voiceover audio (`source_volume = 0.0`) in `audio/mix.py` and `pipeline/shorts.py` by hardcoding `source_vol = 0.0` for episode recap generation and bypassing ambient mixing when source volume is 0.0, avoiding any background noise bleed.
- **Episode Recap Preset**: Registered `episode_recap` preset (`source_volume=0.0`, `narration_volume=1.0`, `layout=PRESENTATION`) in `render/profile.py`.
- **Test Suite**: **1,084 passed, 5 skipped (1,089 total)** across all backend tests; frontend TypeScript & Next.js production build verified.

## Phase Reference-Matched Short Production Quality Summary — COMPLETE

- **Reference Analysis & Production Style**: Analyzed reference video `/home/web-lp-044/Downloads/2.mp4` and created typed, immutable `ProductionStyle` in `production_style.py` with `reference_matched` preset.
- **Dynamic Audio Sidechain Ducking**: Integrated FFmpeg `sidechaincompress` filter into `audio/mix.py` (threshold=0.08, ratio=4.0, attack=20ms, release=250ms) to allow source background audio to duck under voiceover and breathe in pauses.
- **Shorts-Native ASS Captions**: Updated subtitle engine with 1-3 word bursts (`max_words_per_line=3`), 68pt DejaVu Sans bold italic font, 6px black outline, yellow accent highlights, and 480px bottom safe zone.
- **Voiceover Upgrade**: Integrated Piper `en_US-ryan-high.onnx` at `length_scale=0.92` (170 WPM) for natural, confident narrator cadence.
- **Presentation Framing & Multi-Shot Pacing**: Added `presentation` and `card` layouts to prevent blurry 3x stretch, with safe margins and reaction/payoff punch-ins (1.15x-1.35x).
- **Real E2E Verification**: Successfully processed `test1.mp4` through FasterWhisper, PySceneDetect, live Qwen AI Director, Qwen Narration, Piper Ryan-high TTS, ASS captions, sidechain ducking, and multi-shot render, validating 1080x1920 @ 30fps output MP4 and representative frames.
- **Test Suite**: 1,078 passed, 5 skipped, 0 failures across all backend tests.

## Stabilize & Harden Summary — COMPLETE

Closed the two genuine bugs and every test gap named by the product
completion audit (`PRODUCT_COMPLETION_AUDIT_V2.md`), no new features.

- **Queue claim race** (`jobs/queue.py`): atomic conditional claim —
  single UPDATE `WHERE status IN ('PENDING','RETRYING')` + rowcount guard;
  two workers can never both claim one job. 23 regression tests
  (`test_queue_claim_race.py`) incl. a real two-worker race.
- **Typed scoring weights**: `ScoringWeights` on `ShortRequirements`
  (per-signal 0–10; rejects negative/out-of-range/all-zero); defaults
  preserve Phase 3 ranking byte-identically; legacy blobs fall back. 12
  tests (`test_scoring_weights.py`).
- **mypy --strict clean again**: `transcribe.py` import-untyped regression
  fixed; 130 files, zero errors, no new ignores (one removed).
- **Requirements config UI**: typed batch-creation form (durations, content
  type, language, narration preference, instruction, exclusions, advanced
  7-signal weight editor with reset) replaces the raw JSON blob; client
  validation mirrors the authoritative backend.
- **Offline workflow tests**: 44 tests (`test_offline_workflow.py`) over the
  18 ADR-022 defenses — ZIP safety (traversal/symlink/normalization/bombs/
  executables/shebang), content verification (incl. CRC corruption),
  confined extraction, package creation + manifest round-trip, the full
  import validation chain (every rejection path + transactional
  no-mutation), helper units, `inspect_package`. Found + fixed two real
  `offline/service.py` bugs (error-message NameError; TypeError on non-dict
  evaluations). Defense-10 manifest-SHA gap documented in `KNOWN_ISSUES.md`
  (bootstrap problem — deliberately not half-fixed).
- **Per-job retry**: `POST /shorts/{id}/retry` +
  `POST /batches/{b}/items/{i}/retry` — one failed Short, in place, existing
  queue machinery; failed-attempt history immutable; artifacts reused by
  fingerprint; only `failed` retryable (409 otherwise; 409 also when an
  active RETRYING job holds the idempotency key). UI Retry buttons with
  loading states. 13 tests (`test_retry.py`).
- Bugs fixed along the way: CORS default-config startup TypeError
  (`test_cors_pna.py`, 5 tests), missing batch terminal→generating retry
  edges, `set_status_by_short_id` closed-connection read, retry test
  flakiness (`list_for_batch` no ORDER BY — documented).
- Verification: **985 passed / 5 skipped**; Phase Core E2E + batch E2E
  re-run green; ruff + mypy --strict (130 files) + tsc + build clean.

## Phase Core Summary (Complete Local Short Factory E2E) — COMPLETE

Made the REAL local flow work reliably end-to-end without touching internal
files or DB records.

- **Environment repaired**: fresh-env install was broken (`av` 14.3+ has no
  cp312 wheels) — pinned `av==14.2.0`; piper + voice model installed and
  wired (`SSF_PIPER_EXECUTABLE`/`SSF_PIPER_MODEL`); captions + thumbnails
  enabled in `.env`.
- **AI**: fixed the Qwen gateway base URL to the OpenAI-compatible path
  (`/openai/v1`); provider flows through the existing Phase 13 router — no
  hard-coded provider, no secrets in code/logs/reports, real provider +
  model recorded in every short's narration provenance. Verified real hosted
  model performs evaluation AND original-commentary narration (no transcript
  copy).
- **Downloadable artifacts**: `GET /shorts/{id}/media/video?download=1` now
  sends `Content-Disposition: attachment` (still path-confined); short pages
  expose Open Video + Download MP4.
- **Honest UI**: the project checklist now derives Batch/Review/Publish steps
  from real batch, short, and publishable state instead of showing fixed
  "not started" placeholders.
- **Tests**: new `test_phase_core_e2e.py` (full pipeline w/ real FFmpeg +
  real Piper; opt-in `SSF_REAL_AI_E2E=1` real-gateway full-AI flow, narration
  probe, provider health) and `test_phase_core_failure_modes.py` (AI
  unavailable, malformed AI JSON w/ retry accounting, TTS failure, FFmpeg
  render failure, corrupt/missing render output, captions-cannot-be-silently-
  skipped). Total: **888 passed, 5 skipped**; ruff, mypy --strict (130
 files), tsc, production build all clean.
- **Live proof**: drove the running API+worker over HTTP exactly as the UI
  does — real flite-speech clip → real whisper analysis → real Qwen eval →
  real narration/Piper/captions/thumbnail → full-quality 1080x1920@30 render
  → validation → approve → publishable → MP4 downloaded and ffprobe-verified.

## Phase 14 Summary (Full Product UI + Dashboard + Renderer Architecture) — COMPLETE

Frontend reached backend level and the renderer became a typed architecture.
Details: `PHASE_14_REPORT.md`, ADR-023.

**Renderer**: frozen validated `RenderProfile` (`render/profile.py`) with
versioned named presets (`default_shorts`/`captioned_shorts`/`clean_shorts`,
`RENDER_PROFILE_VERSION=1`) — canvas/codecs/crf/layout/blur/caption
margins/audio mix/encoder policy, NO pass-through string to FFmpeg (all args
stay application-generated). Five typed layouts → deterministic filter graphs
(centered == exact Phase 4 graph). Authoritative scaled vertical safe zones.
Encoder policy cpu/nvenc/auto with honest GPU→CPU fallback (`gpu_fallback`
note + actual encoder in provenance, nvenc hard-raise without `h264_nvenc`).
Preset identity enters the render fingerprint ONLY for named presets —
legacy fingerprints byte-identical, cached artifacts preserved (test-proven).
Non-authoritative disk-cached preview endpoint (`GET /shorts/{id}/preview`).
No DB migration.

**Product API** (read-only): `GET /dashboard` (real counts + activity, no
fabricated stats), `GET /render/profiles[/{name}]`, `GET /settings/render`
(effective config + safe zones; secret fields structurally absent,
test-enforced).

**Frontend** (`apps/web`, Next.js, 14 routes): Dashboard, Projects + workflow
checklist (Create→Upload→Analyze→Configure→Batch→Review→Publish, real
✓/◉/○), Batches (+detail), candidate semantics (Observed/Inferred/Uncertain),
Shorts review workspace (server-authoritative review preserved), Jobs
(sanitized errors, backend-gated retry/cancel), YouTube, AI/Models (Phase 13
read-only), Offline AI (A→USB→B→USB→A), Settings (grouped effective config,
secrets never rendered). Loading/empty/error/disabled states everywhere,
controlled polling, no raw DB IDs, no frontend authorization.

**Security**: frontend never receives keys/tokens/auth headers/secrets;
approval, publishability, upload, scheduling, transitions stay exclusively
backend-enforced (test-enforced).

**Bugs fixed (latent, production)** — the first-ever batch E2E + preview
bench proved `batch.select` had never run since Phase 11: json.loads on
already-decoded dicts (`batch/pipeline.py`, `api/batch_routes.py`), missing
`updated_at` in `short_batch_item` INSERT (`batch/repo.py`), unscaled safe-
zone margins on small canvases, render stage clobbering the caption stage's
meta key (broke re-renders + `/shorts/{id}/captions` + preview → renamed
`captions_burned`, legacy-safe readers), 13 pre-existing mypy --strict
violations (Phases 9–13).

**Verification**: 51 new tests (48 renderer + 3 full-flow E2E incl.
import→…→approve→schedule→upload→published with real FFmpeg media, mock
AI/TTS, fake YouTube); total **873 passed, 2 skipped**; ruff + mypy strict
(130 files) + tsc + build clean. Measured: full flow 1.59 s, /dashboard
median 7.1 ms (in-process), preview cold 0.33 s / warm 5 ms.

**Limits**: NVENC output untested (no hardware), dashboard latency measured
in-process, no analytics (next: product completion audit).

## Phase 9 Summary (OpenShorts integration + YouTube scheduling) — COMPLETE

Phase 9 adds an OPTIONAL external clip-processing provider (OpenShorts) and
time-based scheduled publication on top of Phase 8's upload path. Details:
`PHASE_9_REPORT.md`, ADR-021.

**OpenShorts (Part A)**: `external/` module — `OpenShortsClient` Protocol +
`HttpOpenShortsClient` (stdlib urllib; contracts verified against
`references/openshorts-main/app.py`: `/health`, `/api/process`,
`/api/status/{job_id}`, `/videos/*` clip downloads) + `FakeOpenShortsClient`
for every automated test. Optional hosted API key (`SecretStr`, never logged,
never returned, never in job input). Path-confined transport: only `/api/*`
and provider-returned `/videos/*` paths, traversal/absolute URLs rejected.
Output validation BEFORE import (MP4 magic, codec, dimensions, duration,
SHA-256, root-confined download dir) and registration via `SourceIngestor`.
Watermarks/attribution preserved byte-identical; `needs_confirmation` never
auto-forced. NO second queue: `external.process` jobs run on the existing
durable queue with bounded retries; a duplicate request reuses the same
`external_job` row + provider job id.

**Scheduling (Part B)**: `youtube_schedule` table + publication state machine
(`scheduled → processing → awaiting_publish → published`; `retry_wait`,
`cancelled`, `failed`) separate from the upload lifecycle. Scheduling uploads
`private` + `status.publishAt` (official YouTube semantics: YouTube flips the
video public; we VERIFY via `videos.list`, verify-only — never publish
locally). Version pinning: fingerprint over (short_id, version_number,
checksum, metadata, UTC time, privacy) UNIQUE + partial unique index = one
active schedule per exact approved version, replay returns the existing row.
Server-side publishability gate re-checked at execution. Cancellation updates
local state AND YouTube (`update_status` → private, publishAt cleared),
preserves provenance, never deletes. Worker polling only — no external cron.

**Schema v7**: `youtube_schedule` + `external_job` (both fingerprint-UNIQUE).
No data migration.

**API**: `POST/GET /shorts/{id}/youtube/schedule[s]`,
`GET /youtube/schedules/{id}`, `POST /youtube/schedules/{id}/cancel`,
`GET /openshorts/status`, `POST /openshorts/test-connection`,
`POST /projects/{id}/openshorts/process`, `GET /projects/{id}/openshorts/jobs`,
`GET /openshorts/jobs/{id}`.

**UI**: review page shows Not uploaded / Uploaded / Scheduled / Published /
Failed + state-gated actions (Upload Now / Schedule / Cancel Schedule /
Retry Thumbnail); scheduling dialog shows local + UTC + browser-local time
(no silent conversion — server recomputes authoritatively). Settings gains an
OpenShorts card (Enabled / Base URL / Test Connection; API key never shown).

**Test suite**: 78 new automated tests (43 units + 6 migration + 20 API +
9 E2E); pytest total **704 passed, 2 skipped**; ruff + mypy strict (95 files)
+ tsc clean. One production bug found + fixed via honest fake exercising
(fast provider completing before "processing" was observed → illegal
external-job transition).

**Limits**: no OpenShorts job UI beyond status/test-connection (API-driven),
no offline-AI, no batch, no analytics.

## Phase 10 Summary (Offline AI Computer Workflow) — COMPLETE

Phase 10 enables fully offline AI evaluation across two air-gapped computers.
Details: `PHASE_10_REPORT.md`, ADR-022.

**Threat model**: source media never leaves Computer A; API keys and OAuth
tokens never on removable media; results bound to source fingerprint.

**Package workflow**: deterministic ZIP packages (`ai_job` / `ai_result`).
`ai_job` never contains source video — only metadata, transcript, scenes,
candidates, and optional frame images (50 frames × 1920px × 2 MB = 100 MB max).
`ai_result` contains evaluations and narration scripts, no credentials.

**18 security defenses**: ZIP structure validation, absolute path rejection,
`../` traversal rejection, symlink rejection (Unix mode check), duplicate path
rejection, executable extension rejection, script MIME rejection, archive bomb
detection (depth > 3, ratio > 10×, zip bomb signatures), post-extraction
root confinement, per-file SHA-256 verification, manifest source fingerprint,
prompt version verification, capability declarations, result type validation,
source fingerprint mismatch rejection, duplicate candidate detection,
required field enforcement, transactional import (validate before mutate).

**Source fingerprint**: SHA-256 of (source_sha256 | run_id | project_id |
prompt_id | prompt_version | job_type). Result for Computer A rejected on Computer B.

**State machine**: `created → exported → processing → result_ready → imported`
with `failed` terminal state.

**No new queue**: `ai.export` and `ai.import` job types on the existing
`JobQueue`. `OfflineRunner` registered in `CompositeRunner`. Both single-attempt
jobs (crash recovery via queue's stale-job mechanism).

**Standalone CLI** (`ssf-ai-worker`): runs on Computer B without the main DB.
Commands: `inspect`, `validate`, `process`, `status`. Reuses existing
`LLMProvider` abstraction with local credentials. Exit codes 0-6.

**API** (Computer A): `POST /projects/{id}/offline/export`,
`POST /projects/{id}/offline/import`, `GET /projects/{id}/offline/jobs`,
`GET /projects/{id}/offline/jobs/{id}`, `GET /offline/packages/inspect`.

**Schema v8**: `offline_job` table with fingerprint UNIQUE. Sanitized JSON
columns. No credentials ever stored.

**Test suite**: 705 passed, 2 skipped; ruff + mypy strict (102 files) + tsc clean.

**Limits**: manual ZIP file transfer between computers, 100 MB frame cap,
prompt version must match between computers.

Phase 9 adds an OPTIONAL external clip-processing provider (OpenShorts) and
time-based scheduled publication on top of Phase 8's upload path. Details:
`PHASE_9_REPORT.md`, ADR-021.

**OpenShorts (Part A)**: `external/` module — `OpenShortsClient` Protocol +
`HttpOpenShortsClient` (stdlib urllib; contracts verified against
`references/openshorts-main/app.py`: `/health`, `/api/process`,
`/api/status/{job_id}`, `/videos/*` clip downloads) + `FakeOpenShortsClient`
for every automated test. Optional hosted API key (`SecretStr`, never logged,
never returned, never in job input). Path-confined transport: only `/api/*`
and provider-returned `/videos/*` paths, traversal/absolute URLs rejected.
Output validation BEFORE import (MP4 magic, codec, dimensions, duration,
SHA-256, root-confined download dir) and registration via `SourceIngestor`.
Watermarks/attribution preserved byte-identical; `needs_confirmation` never
auto-forced. NO second queue: `external.process` jobs run on the existing
durable queue with bounded retries; a duplicate request reuses the same
`external_job` row + provider job id.

**Scheduling (Part B)**: `youtube_schedule` table + publication state machine
(`scheduled → processing → awaiting_publish → published`; `retry_wait`,
`cancelled`, `failed`) separate from the upload lifecycle. Scheduling uploads
`private` + `status.publishAt` (official YouTube semantics: YouTube flips the
video public; we VERIFY via `videos.list`, verify-only — never publish
locally). Version pinning: fingerprint over (short_id, version_number,
checksum, metadata, UTC time, privacy) UNIQUE + partial unique index = one
active schedule per exact approved version, replay returns the existing row.
Server-side publishability gate re-checked at execution. Cancellation updates
local state AND YouTube (`update_status` → private, publishAt cleared),
preserves provenance, never deletes. Worker polling only — no external cron.

**Schema v7**: `youtube_schedule` + `external_job` (both fingerprint-UNIQUE).
No data migration.

**API**: `POST/GET /shorts/{id}/youtube/schedule[s]`,
`GET /youtube/schedules/{id}`, `POST /youtube/schedules/{id}/cancel`,
`GET /openshorts/status`, `POST /openshorts/test-connection`,
`POST /projects/{id}/openshorts/process`, `GET /projects/{id}/openshorts/jobs`,
`GET /openshorts/jobs/{id}`.

**UI**: review page shows Not uploaded / Uploaded / Scheduled / Published /
Failed + state-gated actions (Upload Now / Schedule / Cancel Schedule /
Retry Thumbnail); scheduling dialog shows local + UTC + browser-local time
(no silent conversion — server recomputes authoritatively). Settings gains an
OpenShorts card (Enabled / Base URL / Test Connection; API key never shown).

**Test suite**: 78 new automated tests (43 units + 6 migration + 20 API +
9 E2E); pytest total **704 passed, 2 skipped**; ruff + mypy strict (95 files)
+ tsc clean. One production bug found + fixed via honest fake exercising
(fast provider completing before "processing" was observed → illegal
external-job transition).

**Limits**: no OpenShorts job UI beyond status/test-connection (API-driven),
no offline-AI, no batch, no analytics.

## Phase 8 Summary (YouTube OAuth + upload)

Phase 8 adds YouTube channel connection, approved-short upload, thumbnail upload, resumable upload with crash recovery, and a basic publishing UI.

**OAuth**: backend-driven auth-code flow; 32-byte state, sha256-hashed (single-use, 10-min TTL); redirect to `http://127.0.0.1:8750/youtube/callback`; no tokens in URL.

**Token storage**: Fernet-encrypted refresh tokens at rest; key from `SSF_YT_TOKEN_KEY` env var (user-provided) or auto-created file at `<db dir>/secrets/youtube.key` (mode 0600); honest-limitation documented in keystore docstring and PHASE_8_REPORT.md.

**Upload gate**: `review.service.is_publishable()` is called in `handle_upload()` — the backend NEVER trusts a frontend approval flag. Revoked approval mid-flight → `UploadNotAllowed` → `failed/permission`.

**Resumable upload**: Google resumable-upload protocol; URI + byte offset persisted in `youtube_upload`; worker crash → fresh service resumes from `bytes_received`; fake enforces strict offset (wrong offset raises).

**Idempotency**: `idempotency_key=youtube:{short_id}:video`; duplicate upload request returns `already_uploaded` + existing `youtube_video_id`; exactly one video ID per short version.

**Thumbnail independence**: video stays `uploaded` even if thumbnail fails; retry via `POST /youtube/uploads/{id}/retry-thumbnail` (free idempotency key `youtube:{id}:thumbnail`).

**Scopes**: `https://www.googleapis.com/auth/youtube.upload` + `youtube.readonly`.

**Fake client**: `FakeYouTubeClient` in `youtube/fake.py`; strict offset enforcement, injectable `fail_next_chunks`/`fail_thumbnail`, cross-instance `_SESSIONS` dict for crash-recovery simulation.

**API**: `GET /youtube/status`, `POST /youtube/connect`, `GET /youtube/callback`, `POST /youtube/disconnect`, `GET /youtube/channel`, `POST /shorts/{id}/youtube/upload`, `GET /shorts/{id}/youtube/uploads`, `GET /youtube/uploads/{id}`, `POST /youtube/uploads/{id}/retry-thumbnail`.

**Schema v6**: adds `youtube_connection`, `youtube_oauth_state`, `youtube_upload` tables; no data migration required.

**Test suite**: 109 new automated tests (77 units + 24 API + 8 pipeline); 3 E2E scenarios (24/24 FAKE steps covering spec §22 all 15 items); 1 opt-in smoke test (DISABLED by default); pytest total **626 passed, 2 skipped**.

**Limits**: no scheduling, no OpenShorts, no analytics, no multi-channel, no renderer redesign.

## Phase 7 Summary (review, approval, versioning)

Server-authoritative review state machine in `shorts.meta_json.review`
(`ready_for_review → reviewing → approved | rejected | needs_changes`;
illegal moves raise `ReviewError`; **no new `ShortStatus`**, `completed` stays
terminal). One `is_publishable(short, versions)` gate (completed AND newest
version AND approved AND MP4 exists) — `ready_for_publish` is computed, never
stored. Versioning = **one new `shorts` row per version** (`meta.version`
lineage, grouped by `candidate_id`); history is never mutated. Regeneration
folds reviewer feedback into `requirements.custom_instruction` (existing AI
path, no new provider/prompt); script edits pre-seed narration and start at
`time` (narrate skipped, downstream-only recompute). 11-item checklist
(8 critical gate approval), typed notes, rating. Review dashboard
`/shorts/[id]`: native `<video>` preview, APPROVED / READY FOR PUBLISH /
NOT APPROVED badge, all reviewer + pipeline actions, version history. 13
endpoints + typed schemas; media routes root-confined (404 on traversal).
Schema **v5** fixes the Phase 5 `visualizing` CHECK bug (KNOWN_ISSUES
RESOLVED). 115 new tests → **517 passed, 1 skipped**; ruff + mypy strict
(77 files) + tsc clean. Real E2E (`phase7_scenarios.py`, real FFmpeg +
migrations, MOCK AI/TTS labelled): approve 18/18, reject 7/7, edit-script
9/9 steps. Details: `PHASE_7_REPORT.md`, ADR-019.

## Phase 6 Summary (subtitles, thumbnails, captioned rendering)

Typed caption pipeline: `source`/`narration`/`none` sources (narration
primary, never confused), never-LLM-invented timestamps (narration uses
Phase 4 deterministic word-count timing; source prefers `words[]`, falls
back to proportional segment window), deterministic grouping (max words /
chars / duration / sentence-break preference — configurable, no
randomness). Professional ASS style (large font, high-contrast outline +
shadow, safe margins, ≤2 lines, WrapStyle 2, configurable font) built from
validated pydantic `CaptionDocument`/`CaptionStyle` models — no raw ASS
text, no LLM-chosen styles. SRT written alongside ASS. `SSF_CAPTIONS_ENABLED=false`
(default) → Phase 5 output is **byte-identical** (proven by
`TestCaptionsOffPhase5Compat` SHA check + E2E A/B). `render_fingerprint`
includes caption config only when captions are on. Caption job runs between
`time` and `tts`; thumbnail job runs after `validate`. Thumbnails are
extracted frames only (single-frame JPEG, Python centre-crop, validated SOI
magic + dimensions); evidence-ranked selection: visual-peak (largest
tracked subject in Phase 5 analysis) → narration-hook (midpoint of first
segment) → midpoint — never AI-chosen. Thumbnail failure fails the JOB,
never the short. Two sidecar job types (`caption`, `thumbnail`); no DB
migration, no new `ShortStatus`. 81 new tests (70 units + 11 pipeline),
real 10-scenario synthetic E2E with real vision+plan+ffmpeg render: all
captions ASS/SRT valid, SHA differs for all 10, thumbnails correct
(9 visual-peak, 1 narration-hook for no-subject). Avg render overhead
~40 ms/scenario. Suite: **402 passed, 1 skipped**; ruff + mypy strict
(74 files) + tsc clean. API: `GET/POST /shorts/{id}/captions`,
`GET /shorts/{id}/thumbnail`; UI: Captions and Thumbnail columns.
Details: `PHASE_6_REPORT.md`, ADR-018.

## Phase 5 Summary (visual intelligence + smart reframing)

Optional vision module (default OFF — with defaults the pipeline is
bit-identical to Phase 4, sha-proven): CPU-only detectors (motion
frame-diff; bundled Haar face/person presence — no recognition, no
biometric data), IoU tracking reset at scene cuts, evidence-backed
`visual_interest` (never fabricated; null → weight renormalises), and a
typed `ReframingPlan` (geometry only — the renderer builds crop
expressions itself from validated integers; no commands from AI).
`render_framing=smart` follows subjects with EMA + velocity clamp and
falls back to the exact centered graph when no valid plan exists (byte-
identical). Real synthetic 6-scenario e2e: 5/6 plans, 5/6 smart≠centered,
no-subject smart byte-identical, scene ids in plan keyframes, artifact
reuse proven on rerun (zero new files). 61 new tests (321 total), ruff +
mypy strict (62 files) + tsc clean. Details: `PHASE_5_REPORT.md`, ADR-017.

## Phase 4A Summary (real LLM narration validation)

Production-path validation with a REAL LLM narrator (openai-compatible
gateway, streamed SSE — model `coder`), real whisper candidates (mock
evaluator, honestly labelled) and REAL Piper through the full six-stage
short chain. Narration: attempt 1, 5 segments / 109 words, witty tone +
custom instruction + exclusions all honored, no timestamps, claims verified
against transcript evidence. Output ffprobe-verified 1080x1920@30
h264/yuv420p/aac faststart, 40 s, ~19 MB; per stage narrate 19.5 s,
tts 4.6 s, render 49.9 s. Re-request of the completed short: all six stages
`reused: true`, zero new files. Invalid-model test: bounded 3 attempts,
4.2 s, sanitized error, no artifacts, no secrets. Two generic HTTP
integration fixes (CDN-blocking User-Agent header; streaming SSE in
`OpenAICompatibleProvider` — the gateway's non-stream path 500s) with 6 new
unit tests; suite now 260 passed (1 skipped). Details:
`PHASE_4A_REAL_LLM_REPORT.md`.

## Status
PHASE 7 COMPLETE. A human review/approval gate sits between a rendered Short
and any future publishing: typed server-side state machine in
`short.meta_json.review`, one authoritative `is_publishable()` function,
row-per-version lineage (nothing approved is ever mutated), regenerate /
edit-script editing loops that reuse the existing AI path and recompute only
downstream stages, and a review dashboard with real video preview. Schema v5
closes the Phase 5 `visualizing` CHECK bug. Details: `PHASE_7_REPORT.md`,
ADR-019.

PHASE 6 COMPLETE. Typed caption pipeline (source/narration/none, never
LLM-invented timestamps, deterministic grouping, professional ASS+SRT from
validated models), evidence-ranked thumbnails (visual-peak/narration-hook/
midpoint, extracted frames only, no AI compositing), caption-aware renderer
(libass filter appended only when ASS path is non-None), and two sidecar
job types with no DB migration are in place and verified. Defaults
reproduce Phase 5 byte-identically (SHA-proven). Details:
`PHASE_6_REPORT.md`, ADR-018.

PHASE 5 COMPLETE. Optional visual intelligence (motion + bundled Haar
presence detectors, scene-aware IoU tracking, evidence-backed
`visual_interest`) and subject-aware smart reframing (typed geometry-only
`ReframingPlan`, renderer-built crop expressions, centered fallback) are in
place and verified; defaults reproduce Phase 4 bit-identically. Details:
`PHASE_5_REPORT.md`.

PHASE 4 COMPLETE. Original narration generation (versioned prompt,
pydantic-validated untrusted output, honest disabled state), deterministic
word-count timing (configurable WPM), Piper/mock TTS, narration+source
audio mix, 9:16 vertical rendering (blurred bg + sharp fg, reference
1080x1920@30 CRF18 slow, AAC, faststart), post-render ffprobe validation,
shorts API + UI, fingerprint-keyed idempotent/crash-resumable pipeline, and
254 tests are in place and verified. Details: `PHASE_4_REPORT.md`.

## Completed Phases
- Phase 0 — Repository Inspection
- Phase 1 — Foundation + Persistent State
- Phase 2 — Source Ingestion + Media Intelligence
- Phase 3 — Candidate Engine + Moment Selection
- Phase 4 — Narration, TTS and Rendering
- Phase 4A — Real LLM Narration Validation
- Phase 5 — Visual Intelligence + Smart Reframing
- Phase 6 — Subtitles, Thumbnails & Captioned Rendering
- Phase 7 — Review, Approval & Short Editing Workflow
- Phase 9 — OpenShorts Integration + YouTube Scheduling
- Phase 10 — Offline AI Computer Workflow
- Phase 11 — Batch Optimization / Multi-Short Generation (schema v9; first
  worked end-to-end in Phase 14's E2E — see KNOWN_ISSUES)
- Phase 12 — VLM Semantic Understanding (optional, OFF by default; schema v10)
- Phase 13 — AI Model Routing, Fallback & Provider Optimization
  (`PHASE_13_REPORT.md`)
- Phase 14 — Full Product UI + Dashboard + Renderer Architecture (ADR-023)
- Phase Core — Complete Local Short Factory E2E
- Stabilize & Harden — queue/scoring/requirements/retry/offline hardening
  (`PHASE_STABILIZE_HARDEN_REPORT.md`)

## Phase 4 Summary

### Architecture decision (docs/adr/)
- ADR-016: shorts table with `candidate_id` RESTRICT FK (candidate window
  immutable while a short references it) and a strict sequential stage
  machine (`pending → narrating → timing → tts → composing → rendering →
  validating → completed`), six chained jobs keyed
  `short:{short_id}:{stage}`, fingerprint-keyed artifact reuse.

### Built
- `narration/`: frozen `extra="forbid"` script models (word counts
  recomputed — AI text is untrusted), `generate` (deterministic word
  budget from duration × max WPM; provider/model/prompt provenance;
  honest `origin="disabled"` script for `narration_preference=
  original_audio`), `timing` (word-count timing at configurable WPM, gap
  tightening then rate ceiling; `TimingError` on unfit narration).
- Prompt `moment-narration/generate` v1 — original commentary only, never
  timestamps, never quoting the source; roles
  hook/context/commentary/payoff/ending (`PROMPT_REGISTRY.md`).
- `tts/`: adapter protocol + piper/mock/none factory; piper CLI via argv
  arrays only (never `shell=True`), atomic write, config fingerprint;
  mock emits silent WAVs at estimated durations.
- `audio/mix.py`: FFmpeg amix, narration primary + low source bed
  (0.06/1.0 defaults), `MixConfig` fingerprint, honest silent path.
- `render/`: 9:16 renderer (blurred-enlarged bg + sharp centered fg,
  `gblur_sigma` configurable), H.264 CRF18/preset-slow reference, AAC
  192k, `+faststart`; ffprobe validation gates `completed`.
- `pipeline/shorts.py`: six chained jobs, one status step per handler,
  reuse guards via status rank + artifact fingerprint (crash resume,
  cross-short TTS WAV sharing).
- DB migration v4: `shorts` table + indexes.
- API: `POST /shorts/` (202, idempotent), GET list/detail/artifacts/
  provenance.
- UI: "Render short" button per selected/ranked candidate; Shorts page
  with live status polling.
- 68 new backend tests (254 total, 1 SSF_E2E-gated). ruff + mypy strict
  (54 files) + tsc clean.

### Verified end-to-end (2026-10-07, real media)
6 s synthetic clip through all six short stages with **REAL piper 1.8.0**
(voice `en_US-lessac-medium`, length_scale 1.0) + **MOCK AI provider**
(honestly labelled): output MP4 ffprobe-verified 1080x1920, 30/1 fps,
h264 + aac 48kHz, 6.0 s, ~2,794 KB, CRF18/preset-slow, moov before mdat
(faststart). Per-stage wall: tts 1.67 s, render 5.43 s, rest <0.15 s each,
total 7.36 s, CPU-only. Crash-recovery at three boundaries proven in tests,
and cross-process in the real E2E: a worker hard-killed mid-compose
(left RUNNING) was recovered at restart (RETRYING), resumed in 0.14 s
without regenerating the TTS WAV; a third identical short completed all
6 stages in 0.21 s with zero new artifacts (tts+mix+render reused by
fingerprint). Piper voice files live under gitignored `runtime/`. A combined
run through the real `ssf-worker` subprocess additionally exercised
ingest → REAL whisper analysis → mock-AI candidate ranking → short chain
(REAL piper) on a 40 s piper-speech clip: 40 s @1080x1920 rendered in 38.4 s;
reused short 0.9 s / zero new files.

### Known limitations (intentional)
- Automated tests keep the deterministic MOCK provider; real LLM narration
  validated in the Phase 4A manual run (see `PHASE_4A_REAL_LLM_REPORT.md`),
  not in CI.
- No subtitles/burned captions, no thumbnails, no review gate or YouTube
  upload yet (Phase 5+).
- No claim on copyright safety: narration is original commentary over a
  user-provided source; the user owns clearance responsibility.
- Single-worker sequential execution; no SSE progress (UI polls).

## Environment
Ubuntu 24.04.5, 12 cores, 22GiB RAM, NO GPU, Node v24.21.0, pnpm 12.6.0,
Python 3.12.3, FFmpeg 6.1.1, av 14.2.0, faster-whisper 1.2.1,
PySceneDetect 0.7.1, piper-tts 1.8.0 (CPU).

## Next Phase
Not started — awaiting explicit instruction. Candidates from
`PRODUCT_COMPLETION_AUDIT_V2.md` deferred out of Stabilize scope: AI
metadata generation, VLM production wiring, YouTube real verification,
analytics, storage cleanup, project rename/delete, NVENC enablement, MCP.
Also open: offline defense-10 manifest-SHA bootstrap fix (KNOWN_ISSUES).
# Duration range correction (2026-11-05)

- Wizard resumes the saved candidate-run duration and uses each candidate's run bounds when creating highlights. Newly generated candidates are filtered to the requested bounds; scene snapping and tail merging no longer expand a window past its maximum. Existing runs retain their saved candidates; regenerate moments to apply the new filtering.
- Verified candidate, timeline-cut and generation-config tests (114 passed, 1 skipped), web typecheck/build and targeted Ruff checks.
# Editorial transitions — phase 1 in progress (2026-11-05)

- The Create configuration screen now offers illustrated built-in transition previews and previews of uploaded library assets, with multiple selection for recap, highlights, and series. Choices are stored on candidate runs/Shorts and constrain the transition planner. Uploaded assets referenced by runs or Shorts are protected against deletion; missing selected assets fail rendering.
- Targeted verification: 118 tests passed, 1 skipped; web typecheck and targeted Ruff checks passed. The development server's build directory was not overwritten.
- Still needed: browser verification and full phase-1 edge-case coverage; effect overlay upload/rendering, AI placement, and approved external starter assets remain future phases. Asset validation and deletion protection should be reviewed for concurrent run creation.
# Editorial effects and transitions update (2026-11-05)

- Create step 2 now accepts transparent WEBM/MOV uploads into the shared transition library and lets creators select uploaded overlays, zoom, color enhancement, and transitions. Existing library overlays can be selected as either effects or transitions. Selections are retained across reloads in the same browser tab and associated with new Shorts.
- Selected overlays render over single- and multi-shot videos. The configured AI provider can suggest bounded placements from selected asset IDs and shot purposes; invalid/unavailable AI falls back to deterministic placement. Placements and origin are recorded, reused on retries, and included in render fingerprints with asset checksums. Assets referenced by runs/Shorts cannot be deleted through the library API.
- Verification: targeted backend suite 156 passed / 1 skipped; pipeline/director suite 76 passed / 3 skipped; web typecheck and targeted Ruff passed. Real FFmpeg tests cover both multi-shot and single-shot overlays, including a frame comparison. No production build was run against the active development server's `.next` directory; browser end-to-end and a full AI-provider render remain unverified.
- Downloadable starter assets remain pending: no individual external asset and terms have been identified and approved. Built-in previews are illustrations; uploads require transparent WEBM/MOV of up to 3 seconds under the current library limits.
# Overlay compatibility verification (2026-11-05)

- Corrected valid VP8/VP9 WebM alpha detection and configured libvpx decoders so FFmpeg preserves alpha during effect and transition compositing. A real encoded transparent VP9 WebM now passes the upload API; a pipeline integration test renders a selected effect using a mocked structured AI response and checks persisted placement provenance.
- Starter pack research reviewed Wikimedia Commons and Mixkit; no suitable, approved, short alpha overlay collection with verified asset-level reuse terms was identified. The only explicitly transparent CC0 Commons result found was a 180-second mathematical animation, outside the 3-second limit and unsuitable as a general-purpose effect. No third-party files were downloaded.
# Starter overlays and browser check (2026-11-05)

- The creator approved two specific Mixkit ink videos for local use; both were downloaded through the provider's normal download controls, converted to 2.5-second alpha WebM overlays, and added to the local shared library as `starter_mixkit_487` and `starter_mixkit_508`. Source, author, derivative hashes, terms and transformation are recorded in `PROVENANCE.md`; assets are not distributed in the repository. Default automatic transition planning excludes starter assets unless selected.
- A headless browser opened the existing Create screen, checked step-2 controls and same-tab reload persistence, and verified both new previews loaded. Targeted transition/effects/pipeline suite: 33 passed; targeted Ruff passed. Running API/worker processes predate the code changes and must be restarted before generation uses the updated implementation. A real external AI-provider render remains unverified.
# Moment types and transition selection (2026-11-06)

- Create step 2 supports selecting funny, emotional, action, suspense, inspiring and surprise/reveal for highlight and series runs. Matching candidates with validated quoted evidence rank ahead of other scored candidates, and remaining slots are filled normally. Pick screens display whole-star quality ratings, grounded type labels, and evidence availability.
- Evaluation prompt v3 requests verbatim evidence; only matching transcript or same-source VLM summaries are accepted. When VLM is enabled, discovery reuses or attempts to generate a non-fallback visual index; on failure it remains transcript-only. Failed AI evaluations retain candidates for deterministic scoring.
- Expanded FFmpeg transition choices with generated video demos. Selected built-in transition styles can be chosen by the configured AI over deterministically selected boundaries; invalid/unavailable output falls back to deterministic selection, with cached decisions for retries. Restart API and worker to load changes.
- Verification: 163 targeted backend tests passed, 1 skipped; targeted Ruff and web typecheck passed. A browser smoke test using a synthetic source verified highlight type controls and preview elements. All nine transition demos were generated by FFmpeg in API tests. A live-provider generation and browser playback against the restarted API remain unverified; production build was not run against the active development server's `.next` directory.
