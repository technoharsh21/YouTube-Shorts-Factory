# Changelog

## 2026-11-12

- Hide ink-named uploaded overlays from the second-step transition and visual effects choices.

## 2026-11-03

- Respect selected subtitle tracks when an audio transcript is cached, and
  recognize Hindi danda punctuation when grouping captions.

## Motion-aware transition library (2026-10-26)

- Add balanced transition planning from shot purpose, source discontinuity,
  local motion, and optional VLM action intensity. Outputs are restricted to
  four application-owned FFmpeg transitions and recorded with evidence.
- Add schema v17 global transition assets plus secure WEBM/MOV upload, list,
  confined preview, and lifecycle deletion APIs. Custom alpha overlays are
  category-matched and aligned to planned shot boundaries.
- Add a Settings library with licensing confirmation, upload category, preview,
  and deletion. Native FFmpeg built-ins require no downloaded asset.
- Explicit boundary: pacing and viewer experience only, never Content ID or
  copyright-enforcement avoidance.
- Verification: 1064 backend tests passed, 4 skipped; strict mypy (152 source
  files), focused Ruff, frontend typecheck/build, real FFmpeg alpha-overlay
  render, and diff checks passed.

## Source-backed designed thumbnails (2026-10-26)

- Replace plain screenshot thumbnails with an optional local OpenCV composition:
  one hero frame, two supporting frames, contrast treatment, and outlined title
  text derived from the validated narration hook.
- Keep thumbnail pixels grounded in the completed render; no cloud image API or
  generative image model is required. Preserve `frame` mode as a fallback.
- Fingerprint and persist style, title, title source, and supporting timestamps;
  validate the final JPEG through the existing thumbnail quality gate.
- Verification at completion: 1055 backend tests passed, 4 skipped; strict mypy and focused
  Ruff passed. Full Ruff remains blocked by 16 pre-existing errors in unrelated
  AI metadata, BGM selection, and retired YouTube metadata modules.
- Improve title hierarchy with adaptive Unicode wrapping, a translucent
  outlined card, yellow lead line, white supporting lines, and a dedicated
  `Noto Color Emoji` badge. Explicit editorial hook copy now wins over the
  narration fallback; Hindi titles select Noto Sans Devanagari automatically.
- Add path-confined thumbnail attachment downloads and show Download Thumbnail
  beside existing MP4 downloads on Short detail, wizard completion, and
  Autopilot screens.

## Viewer-focused generation for three styles (2026-10-23)

- Select self-contained highlights with an interesting opening and complete
  joke/reaction; stop forcing suspense in the series moment search.
- Use one clear recap story with a listenable 175–205 WPM script budget and
  grounded resolution. Make each narrated series part understandable with its
  own payoff; only use a cliffhanger where the next excerpt supports it.
- Route new candidate evaluation and recap, highlight and series narration to
  versioned v2 prompts; keep the v1 templates for historical provenance.
- Align direct/routed recap word budgets and timing; ease the Piper recap
  acceleration and simplify conflicting examples in v2 prompt text.
- Verification: 1047 backend tests passed, 4 skipped; Ruff, strict mypy,
  frontend typecheck/build passed; services restarted with an idle queue.

## Short style simplification (2026-10-23)

- Remove Dramatic Cinema, Anime Explainer, Custom/Classic Highlights and
  Omni-Production Pack from the project wizard. Delete their wizard-only state,
  Omni-Pack API/schema/service and dedicated tests; keep shared batch features.

## Common source timeline in step 2 (2026-10-23)

- Move cut selection and playable video preview out of individual styles into
  one shared configuration section. Expand preview to the available width,
  show preparation status and retain tenth-second boundary captures.
- Generate a cached browser-compatible MP4 proxy for non-browser source video
  formats; fail clearly rather than silently serving unsupported formats.

## Project creation wizard UX (2026-10-23)

- Follow-up visual pass: fix mobile sidebar consuming the page, simplify wizard
  progress to one row, and keep configuration and scene-selection actions in
  view while scrolling long forms.

- Take creators straight from new project to guided video upload. The create
  route now renders the same resumable wizard as the project workspace.
- Improve stage navigation, inline explanations and upload validation; make
  all seven style cards keyboard accessible, and collapse
  fine-tuning controls. Correct misleading save/publish copy and retry failed
  renders from the final screen.

## Manual publishing and Offline AI removal (2026-10-23)

- Replace YouTube upload/schedule Autopilot screens with review, approved,
  rejected and manually published states, downloadable videos and optional URL.
- Unmount YouTube OAuth/upload APIs and stop upload jobs and schedule polling.
- Remove YouTube configuration screens and the separate Offline AI module, API,
  CLI, worker, UI and their dedicated obsolete test files. Preserve historical
  database rows and working video-generation features.
- Verification: 1053 backend tests passed, 4 skipped; Ruff, strict mypy and
  web build passed.

## Wizard Mode Persistence & Candidate Run Resume (2026-10-22)

- Persist `wizard_mode` in candidate run requirements so resuming a completed run
  accurately reloads the selected style and mode (highlights, recap, pack, series).
- Fix issue where non-series workflows defaulted to the Episodic Shorts Series Studio
  after moments discovery or page reload.
- Web typecheck and component validation verified.

## Deduplication & Auto Encoder Probe (2026-10-22)

- Prevent same-language episode recap duplication, including cross-project
  re-imports, while allowing ordinary clips after a recap is generated.
- Serialize single-Short scene deduplication and enqueue; reject a second
  orphaned pending Short for the same candidate.
- Test actual NVENC/CUDA initialization for Auto mode and fall back to CPU with
  recorded provenance; explicit GPU-only mode fails early with useful details.
- Verification: 1353 passed, 5 skipped; backend Ruff and strict mypy passed,
  frontend type-check and production build passed.

## 60% Framing Preview & Series Moments (2026-10-22)

- Render `window_60` correctly on the large interactive 9:16 preview canvas.
- Allow re-imported videos to discover unused scenes despite another project's
  ranked/selected-only candidates; still reject overlap with created shorts.
- Restore the chosen series voice mode from the latest run on page reload and
  explain empty search results with an actionable retry hint.
- Verification: 132 focused backend tests passed, 1 skipped; web build and
  type-check, targeted Ruff, strict mypy passed.

## Service Startup & Node Environment Resolution (2026-10-22)

- Updated [`scripts/dev.sh`](file:///home/web-lp-044/Documents/youtube-shorts-factory/scripts/dev.sh) to automatically source NVM environment if `pnpm` is not present in the current subshell PATH (resilient to Node.js version updates).
- Restarted all local development services (`ssf-api`, `ssf-worker`, and Next.js frontend). Both API (port 8750) and Web UI (port 3000) are healthy.


## Documentation Clean-up (2026-10-21)

- Removed 24 historical phase report files (`PHASE_1_REPORT.md` through `PHASE_14_REPORT.md`, `PHASE_AI_*`, etc.) and 6 historical audit report files from the repository root, `backend/`, and `docs/`.
- Preserved mandatory persistent memory documentation (`PROJECT_SPEC.md`, `ARCHITECTURE.md`, `DEVELOPMENT_PLAN.md`, `PROJECT_STATUS.md`, `DECISIONS.md`, `IMPLEMENTATION_NOTES.md`, `CHANGELOG.md`, `KNOWN_ISSUES.md`, `AI_CONTEXT.md`, `PROVENANCE.md`, `PROMPT_REGISTRY.md`, `QUALITY_MODEL.md`, `docs/adr/*`).


## User Data Reset & Media Purge (2026-10-21)

- Purged all project media directories (`storage/media/projects/*`), including all uploaded source video files, analysis files, speech extractions, and rendered shorts (~1.5GB freed).
- Cleared all operational and project database tables (`projects`, `source_videos`, `shorts`, `candidates`, `candidate_runs`, `artifacts`, `jobs`, `job_attempts`, `ai_jobs`, `youtube_schedule`, `youtube_oauth_state`).
- Vacuumed SQLite database (`storage/shorts_factory.db`), restoring clean slate with zero projects and zero jobs.
- Preserved branding setup (`storage/branding/`) and background audio tracks (`storage/media/music/`).
- Restarted backend worker and web server processes.


## 60% Screen Window Cropped Framing Layout (`window_60`) (2026-10-21)

- **New Framing Layout `LayoutName.WINDOW_60` (`render/layouts.py`, `render/profile.py`)**:
  - Implemented 60% screen window layout: scales and crops 16:9 video footage into a centered window occupying 60% of vertical screen height (`1080 x 1152px`, `y = 384px`), with cinematic blurred video fill covering the top 20% and bottom 20% safe zones.
  - Avoids extreme 68% side-cropping of 9:16 full-bleed while preventing the small 32% letterbox of centered mode.
  - Leaves dedicated margin space for hook headlines/branding at the top and animated dynamic subtitles at the bottom.
  - Supports optional custom window height/position overrides via `bg_window_h` and `bg_window_y`.
- **Pipeline & UI Integration (`generation.py`, `config.py`, `schemas.py`, `pipeline/shorts.py`, `generate-config.tsx`)**:
  - Added `"window_60"` to `render_framing` literal schemas and API validation.
  - Exposed `🖼️ 60% Window (Cropped 60% Height, Blurred Fill)` in the generator framing options dropdown.
  - Preserved `LayoutName.FULL_BLEED` and `LayoutName.WINDOW_60` in multi-shot director plan resolution.
- **Verification**:
  - Added `test_window_60_filter_graph` in `test_phase14_renderer.py` asserting correct scale-to-cover (`scale=1080:1152`), center crop (`crop=1080:1152`), blur background, and overlay positioning (`overlay=0:384`).
  - All 49 renderer tests and 9 effects tests passed; frontend TypeScript checked cleanly (`tsc --noEmit`).


## Multi-Shot Director Render Timeline Speed Scaling & Artifact Cleanup (2026-10-21)

- **Multi-Shot Render Video Speed Scaling (`render/vertical.py`)**:
  - Fixed render validation failure where multi-shot director shorts with speed alteration (e.g., anti-copyright shield `video_speed=1.03` with original audio) failed validation due to duration mismatch (`46.367s` rendered vs `44.987s` expected).
  - In `_render_multi_shot`, per-shot chains are now built with `shot_cfg = replace(cfg, video_speed=1.0)` to prevent pad label collisions (`[v_spd]`) and per-shot freeze frame padding across individual cuts.
  - Accelerated the joined video stream PTS post-concat (`setpts=PTS/{cfg.video_speed:.4f}[v_spd]`) and set output duration clamping to `out_total_s = total_s / cfg.video_speed` on both video and audio streams (`-t {out_total_s:.3f}`).
- **Defective Render Artifact Cleanup (`pipeline/shorts.py`)**:
  - In `_h_validate`, if vertical video validation fails, any invalid output `.mp4` file on disk and its corresponding database artifact entry are immediately unlinked/deleted to ensure clean retry execution.
- **Verification**:
  - Added unit test `test_multishot_render_with_video_speed` in `test_zoom_speed_color_effects.py`.
  - Retried Project 3 short `40871945f7d940ce923e8b18ebf56325` (and sibling `d9eb66225e4843c38d7776f5194442fe`), both successfully rendered and validated at 45.0s / 43.6s and transitioned to `completed`. All 9 effects tests and 48 renderer tests passed.


## Sequential Generation Audit Fixes (2026-10-21)

- Repaired AI hook invocation, output validation, bounded attempts and visible
  AI/template provenance; removed unsupported automatic six-word banners.
- Made pack writes atomic with rollback, enforced distinct scene allocation,
  exposed shortages, prevalidated voices and created speech-boundary teasers.
- Fixed recap artifact persistence/reuse, excluded-shot boundaries, real template
  thumbnails/URLs, speed-scaled caption sidecars and fingerprinted filenames.
- Added grounded SeriesContext and match-scene narration guidance/final-part
  closure validation; retained current Gemini and English 30–60s defaults.
- Fixed blank optional paths, overlay deletion/zero positioning, preset ducking,
  invalid autopilot profile names and remaining lint/type failures.
- Verification: **1345 passed, 5 skipped**; Ruff, strict mypy, frontend
  type-check/build pass. Existing episode outputs reviewed; services restarted.
- Full report: `docs/AUDIT_FIX_PROGRESS.md`.

## Anime/Cartoon Generation Audit & Configuration Corrections (2026-10-21)

- Set creator defaults to English, 30–60s main discovery and 50s recaps;
  Hindi pack outputs are opt-in and short teasers remain available.
- Fixed production-pack UI response tracking, shared config/template propagation,
  caption disable handling and invalid short/58s duration bounds.
- Resolve language-only narration voices from installed models; original audio
  does not require an installed voice for its output-language selection.
- Enabled word timestamps in local/example configuration and fixed missing names
  in scanner, caption, metadata and publishing paths.
- Added four regression cases; full suite: 1326 passed, 5 skipped. Web build/type
  checks passed. Remaining lint/type failures and recommendations are documented
  in `docs/SHORTS_GENERATION_AUDIT_2026-10-21.md`.

## YouTube Scheduled Upload Pause & Resume Controls (2026-10-21)

- **Database Schema Migration 16 (`db/database.py`)**:
  - Rebuilt `youtube_schedule` table to add `'paused'` to the `state` `CHECK` constraint (`scheduled`, `paused`, `processing`, `awaiting_publish`, `published`, `cancelled`, `failed`, `retry_wait`).
  - Updated partial unique index `ux_youtube_schedules_active_version` so that a `paused` schedule counts as an active schedule for the short version, preventing conflicting duplicate schedules while paused.
  - Bumped `LATEST_SCHEMA_VERSION = 16`.
- **Schedule State Machine & Repository (`youtube/schedule.py`)**:
  - Added `"paused"` to `ScheduleState`, `ACTIVE_SCHEDULE_STATES`, and `PRE_UPLOAD_CANCEL_STATES`.
  - Added valid transitions:
    - `scheduled` -> `paused`
    - `paused` -> `scheduled` (resume)
    - `retry_wait` -> `paused`
    - `paused` -> `cancelled`
    - `paused` -> `failed`
  - Added `ScheduleRepository.pause(schedule_id)` and `ScheduleRepository.resume(schedule_id)`.
  - Background queue query `due_for_upload` queries `state = 'scheduled' OR (state = 'retry_wait' AND updated_at <= ?)`, automatically skipping paused uploads without deleting local records.
- **YouTube Upload Service & API Endpoints (`youtube/service.py`, `api/youtube_routes.py`)**:
  - Added `YouTubeUploadService.pause_schedule(schedule_id)` and `YouTubeUploadService.resume_schedule(schedule_id)` with conflict checks against terminal states (`cancelled`, `published`, `failed`) and active in-flight states (`processing`, `awaiting_publish`).
  - Added `POST /youtube/schedules/{schedule_id}/pause` and `POST /youtube/schedules/{schedule_id}/resume` endpoints with detailed 409 conflict and 404 not found responses.
- **Web UI Controls (`youtube/page.tsx`, `shorts/[id]/client.tsx`)**:
  - On the YouTube Schedules Dashboard (`/youtube`):
    - Added `⏸️ Pause` button for active `scheduled` and `retry_wait` items.
    - Added `▶️ Resume` button for `paused` items.
    - Added visual `PAUSED` status badge styling.
  - On the Short Details Page (`/shorts/[id]`):
    - Updated active schedule detection to treat `"paused"` as active so details remain visible.
    - Added `⏸️ Pause Schedule` / `▶️ Resume Schedule` action buttons alongside `Cancel Schedule`.
- **Autopilot Master Pause All & Resume All (`autopilot/client.tsx`, `api/autopilot_routes.py`, `youtube/schedule.py`)**:
  - Added `ScheduleRepository.pause_all()` and `ScheduleRepository.resume_all()` bulk state transitions.
  - Added endpoints `POST /autopilot/schedule-queue/pause-all` and `POST /autopilot/schedule-queue/resume-all`.
  - Added `paused_count` and `is_all_paused` metrics to `GET /autopilot/overview`.
  - In Autopilot Release Hub (`/autopilot`):
    - Added a master **`⏸️ Pause All Uploads`** / **`▶️ Resume All Uploads`** button directly in the page header actions and in the Publishing Schedule toolbar.
    - Added an alert banner in the Publishing Schedule tab indicating when the queue is paused with a 1-click **`▶️ Resume All Now`** button.
    - Added individual **`⏸️ Pause Upload`** / **`▶️ Resume Upload`** buttons and `⏸️ PAUSED` status chips on each scheduled card in the daily 3/day release queue.
- **Testing & Verification**:
  - Added `backend/tests/test_schedule_pause_resume.py` covering transition matrix, repository pause/resume, `due_for_upload` exclusion, and service conflict handling.
  - Added `test_pause_and_resume_flow`, `test_pause_unknown_404`, and `test_resume_unknown_404` to `backend/tests/test_phase9_api.py`.
  - All 215 YouTube test suites passed; frontend typecheck passed with 0 errors.

## Centered Video Zoom, Original-Audio Speed Shift & Color Grading (2026-10-21)

- **Centered Video & Layout Zoom Effect (`render/vertical.py`, `render/layouts.py`)**:
  - Added `zoom_scale` (default `1.0`, configurable e.g. `1.06` for 106% anti-fingerprint micro-crop) to `RenderConfig`.
  - Added deterministic center crop `crop=trunc(iw/{s}/2)*2:trunc(ih/{s}/2)*2:(iw-ow)/2:(ih-oh)/2` on the foreground layer across all layouts (`CENTERED`, `SMART`, `FULL_BLEED`, `PRESENTATION`, `CARD`, `TOP_BOTTOM`, `CUSTOM_TEMPLATE`).
  - Supports punch-in / zoom effects in single-candidate renders while preserving full blurred background framing in centered layouts. Default `zoom_scale = 1.0` is 100% byte-identical to legacy graphs.
- **Original-Audio Speed Shift (`audio/mix.py`, `render/vertical.py`, `pipeline/shorts.py`)**:
  - Enforced that video/audio playback speed modification (e.g. `1.03x`) applies **only when using original scene audio** (`narration_preference == "original_audio"` or un-narrated shorts with `anti_copyright_shield`), keeping neural TTS voiceovers completely unaffected and in sync.
  - In `render/vertical.py`: added `setpts=PTS/{video_speed:.4f}` and scaled duration clamping `-t out_duration_s`.
  - In `audio/mix.py`: applied synchronized `atempo={atempo_shift:.4f}` and output duration calculation so audio and video terminate in exact lockstep.
  - In `validate_render`: updated duration validation tolerance to measure against `expected_duration_s / cfg.video_speed`.
- **Vibrant Color Grading (`render/vertical.py`, `render/layouts.py`)**:
  - Added `contrast` (default `1.0`, e.g. `1.05` for +5%), `saturation` (default `1.0`, e.g. `1.05` for +5%), and `brightness` (default `0.0`) to `RenderConfig`.
  - Injects deterministic FFmpeg `eq=contrast={contrast:.2f}:saturation={saturation:.2f}` into the composited video stream before burning watermarks and captions, preserving clean graphic text and subtitle legibility while modifying raw digital pixel signatures.
- **UI & Generation Configuration Controls (`generation.py`, `generate-config.tsx`)**:
  - Added typed fields `zoom_scale`, `zoom_effect`, `video_speed`, `color_grade_enabled`, `contrast`, and `saturation` to `GenerationConfig`.
  - Exposed UI controls in `generate-config.tsx` under the Anti-Copyright Dialogue Shield section:
    - 🔍 Center Zoom Effect (106% micro-crop) toggle.
    - 🎨 Vibrant Color Grade (+5% Contrast & Saturation) toggle.
    - Dynamic status guidance indicating 1.03x synchronized video/audio speedup when using Original Audio.
- **Comprehensive Unit Tests (`test_zoom_speed_color_effects.py`)**:
  - Added 8 dedicated unit tests verifying zoom crops across all layouts, color grade `eq` placement before watermark overlay, video speed PTS scaling, combined effect chains, `GenerationConfig` serialization, and `MixConfig` speed multipliers. All 95 core tests and 170 full-suite regression tests pass.

## Elimination of Dead Video Tails & Narration Pacing Synchronization (2026-10-20)

- **Elimination of Dead Video Tails After Narration Completes (`pipeline/shorts.py`)**:
  - Resolved issue where videos continued playing with dead background footage for 4–11 seconds after AI voiceover narration had already concluded.
  - In `_get_effective_recap_duration`: for any narrated Short (`tts_dur_s > 0`), the video duration now directly synchronizes to `round(tts_dur_s + 0.4, 3)` (bounded by available source media `max_avail_s`).
  - Removed `max(candidate.duration_s, needed_narration_s)` which previously forced videos to play to the candidate's full duration even when narration had finished much earlier.
  - For un-narrated shorts (`narration_preference == 'original_audio'` or no TTS), preserves the full `candidate.duration_s` for original scene dialogue.
- **Narration Word Budget & Speech Rate Natural Alignment (`narration/generate.py`, `pipeline/shorts.py`)**:
  - Calibrated `target_word_budget()` to natural duration scaling (`round((candidate.duration_s - 0.6) * (wpm / 60.0))`), removing artificial 0.90 reduction factor and excessive headroom subtraction so narration smoothly and naturally fills the full candidate moment.
  - Adjusted Piper TTS speed for viral hooks to natural energetic pacing (`eff_length_scale = 0.95`, `eff_sentence_silence = 0.10s`), preventing rushed audio that finished prematurely.
- **Clean Project Workspace**:
  - Cleared all 8 previous shorts with dead video tails from Project `75093f538af5443e9f0578d64a064c17` and reset candidate moments to clean `ranked` state, ready for fresh generation.

## Interactive 9:16 Canvas Overlay Selection, 1-Button Delete & Quick Restore (2026-10-20)

- **Interactive Selection & 1-Button Deletion on 9:16 Canvas (`watermark-positioner.tsx`)**:
  - Implemented click-to-select interaction for all four draggable video overlay elements on the phone frame:
    1. **Logo Watermark** (`logo`)
    2. **Viral Hook Title Banner** (`hook`)
    3. **Episodic Series Badge** (`badge`, e.g. `[PART 1]`)
    4. **Karaoke Subtitles / Captions Block** (`caption`)
  - Added dedicated **Selection & Delete Action Bar** directly above the 9:16 canvas showing live selection state and an active red `🗑️ Delete` button.
  - Added floating contextual mini pill tags above each active selected overlay containing element type tag and mini `🗑️ Delete` button.
  - Added keyboard shortcuts: `Delete` / `Backspace` to delete currently selected element, `Escape` to deselect.
  - Added canvas backdrop click-to-deselect (`ref={canvasRef}`) with `e.stopPropagation()` on all draggable overlay containers.
- **Quick-Restore Action Pills & Active Selection Inspector (`watermark-positioner.tsx`)**:
  - Added dynamic **Quick Restore Pills** beneath the canvas (`+ Logo`, `+ Title`, `+ Part 1`, `+ Subtitles`) that appear when any element is deleted or disabled, enabling instantaneous one-click restoration.
  - Added **Active Selection Inspector Card** in the right control panel displaying the selected element's coordinates (X, Y, Width) and a red `🗑️ Delete Selected` button.
- **Workflow & Form State Synchronization (`generate-config.tsx`, `wizard.tsx`)**:
  - Wired `onDeleteLogo`, `onDeleteHookHeadline`, `onAddHookHeadline`, `captionEnabled`, `onToggleCaptionEnabled`, `onDeleteCaption`, `onDeleteSeriesBadge`, `onAddSeriesBadge` across `<WatermarkPositioner />` in both `generate-config.tsx` and episodic series studio in `wizard.tsx`.
  - Added `seriesBadgeDisabled` and `seriesHookDisabled` state tracking in `wizard.tsx`, allowing users to selectively omit badges or hook titles when creating episodic batch shorts while retaining full drag-and-drop and restore functionality.
- **Clean Project 2 Video State**:
  - Removed old short videos, audio tracks, and subtitles for Project 2 and reset candidate moments to clean `ranked` state, ready for new short generation.

## Transcript Speech Completion & Video Truncation Resolution (2026-10-20)

- **Preserve Full Scene Dialogue for Clips & Moments (`pipeline/shorts.py`)**:
  - Resolved video scene truncation bug in `_get_effective_recap_duration`: clips, moments, and viral hooks (`generation_method != "episode_recap"`) now preserve the full candidate scene duration (`candidate.duration_s`), ensuring scene dialogue, reactions, and comedic punchlines play out completely rather than being truncated early when voiceover completes.
  - Episode Recaps retain dynamic duration bounding (`round(tts_dur_s + 0.4, 3)`) to eliminate non-voice silent video tails across synthetic montages.
  - Added source boundary bounding so if neural TTS speech takes slightly longer than candidate duration, duration automatically extends up to source video availability, preventing mid-word speech clipping.
  - Added multi-shot montage proportional scaling (`abs(eff_duration_s - total_orig_s) > 0.35`) in `_h_render` for bidirectional duration adjustments.
- **Neural TTS Voiceover Headroom & Speed Synchronization (`narration/generate.py`, `pipeline/shorts.py`)**:
  - Updated `word_budget()` and `target_word_budget()` with a ~1.5s to 1.8s safety buffer (`candidate.duration_s - 1.5`), ensuring AI voiceover finishes comfortably before the video window ends.
  - Updated `recommended_segment_count()` to recommend balanced 15–20 word segments for <= 35s moments.
  - In `_h_tts`, enabled energetic pacing (`eff_length_scale = 0.88`, `eff_sentence_silence = 0.10s`) for `viral_hook` styles, synchronizing Piper synthesis speed with the ~165–175 WPM timing calculation.
- **Complete Sentences & Elimination of Dangling Ellipses (`prompts/`, `narration/generate.py`, `ai/routed_narration.py`)**:
  - Revised Rule 3 in `viral-hook-v1.md`, `karma-downfall-v1.md`, `suspense-mystery-v1.md`, `anime-recap-v1.md`, and `generate-v3.md`: strictly mandated that the final segment must deliver a complete, grammatically sound sentence/punchline. Forbade open half-clauses and trailing ellipses (`...`).
  - Added validation checks in `generate.py` and `routed_narration.py` rejecting trailing ellipses (`...`, `…`) and dangling conjunctions/prepositions (`that`, `of`, `because`, etc.).
  - Added defensive normalization to clean any trailing ellipses on segments into properly punctuated sentences.
- **Unit Testing**:
  - Added comprehensive test suite `backend/tests/test_speech_cutoff_fixes.py` verifying full scene dialogue preservation on moments, speech extension on long voiceover, silent tail trimming on recaps, and word budgeting headroom.
  - Updated `backend/tests/test_generation_config.py` verifying both recap and moment duration behaviors.

- **YouTube Direct & Schedule Mutual Deduplication (`youtube/service.py`, `worker/main.py`)**:
  - Implemented automatic mutual cancellation between direct uploads and scheduled releases. When direct upload is requested or completed for a short, any pending/active schedules for that short are automatically transitioned to `cancelled`.
  - Added duplicate upload guards in `request_schedule()`: rejects attempts to schedule a short that is already marked `uploaded` with a YouTube video ID.
  - Added schedule execution and poller safeguards in `worker/main.py` and `_do_schedule_upload()`: before enqueueing or uploading an overdue schedule, verifies whether the short already has a completed upload, safely cancelling the redundant schedule and skipping duplicate video publication.
- **YouTube Live Deletion & Synchronization Engine (`youtube/service.py`, `api/youtube_routes.py`, `db/repos.py`)**:
  - Added `sync_upload_status()` service method querying YouTube Data API for live video resource status.
  - Handled external video deletions on YouTube Studio (`videos.list returned no resource` / 404): updates the local record status to `failed` with `error_kind='deleted'`, keeping the local dashboard and short views strictly synchronized with YouTube reality.
  - Updated `UPLOAD_TRANSITIONS` in `db/repos.py` to allow transition `'uploaded' -> 'failed'` for externally deleted resources.
  - Added API endpoints `POST /shorts/{short_id}/youtube/sync` and `POST /youtube/uploads/{upload_id}/sync`.
- **UI "Sync YouTube" Integration (`apps/web/src/app/shorts/[id]/client.tsx`)**:
  - Added a `🔄 Sync YouTube` button in the Step 3 Publish to YouTube panel header to trigger live status reconciliation with the channel at any time.
- **Reconciliation of Duplicate Uploads**:
  - Cleaned up orphan duplicate schedule and upload records (`xLihHIQ7y50`) resulting from the previous overdue schedule collision, preserving the single valid active YouTube upload (`loA2YAvNzYw`).
- **Comprehensive Unit Testing**:
  - Added `backend/tests/test_youtube_dedup.py` testing schedule prevention on uploaded shorts, direct upload auto-cancellation of active schedules, poller suppression of redundant overdue schedules, and live deletion detection via `sync_upload_status()`.


## Short Creation Duplicate Deduplication & Candidate Collision Fix (2026-10-19)

- **Creation & Review Dedup Scoping (`api/routes.py`, `candidates/dedup.py`)**:
  - Fixed `POST /shorts/` and `POST /shorts/{id}/review/approve` inadvertently comparing new short creation candidates against unrendered candidates within the same project.
  - Set `include_ranked_candidates=False` by default in `get_existing_scene_ranges()` and filtered deduplication checks to strictly existing shorts (`s.short_id != ""`) that are completed or uploaded to YouTube.
  - Required `include_ranked_candidates and resolved_sha256 and current_project_id` when querying candidates, ensuring candidates from the current project are never treated as existing scenes.
- **Transcript Dialogue Similarity & Stop-Word Filtering (`candidates/dedup.py`)**:
  - Implemented comprehensive `STOP_WORDS` set and stop-word filtering in `normalize_text_tokens(..., filter_stops=True)`.
  - Refined `transcript_text_similarity()`: now filters high-frequency English stop words (`oh, boy, here, go, you, have`) before computing token overlap, and applies Jaccard thresholding when one text sample is significantly shorter than the other.
  - Prevented false-positive collisions across completely distinct scenes (e.g. 184s scene vs 445s scene dropped from 57% false match to 6%).
  - Clarified deduplication rejection reason formatting so empty short IDs are never emitted.
- **Unit Test Coverage**:
  - Added comprehensive test suite `backend/tests/test_creation_dedup.py` testing candidate creation against empty shorts, candidate-against-candidate cross-project isolation, and stop-word filtered dialogue matching.


## Multi-Timeline Sectioning & Exclusion Crop Engine (2026-10-19)

- **Multi-Timeline Sectioning Engine (`candidates/requirements.py`)**:
  - Implemented `TimelineCut` pydantic model with interval validation (`end_s > start_s`, non-negative) and optional user labels.
  - Implemented `normalize_timeline_cuts()`: automatically merges legacy `intro_skip_s > 0` (as `[0, intro_skip_s]`) and `outro_skip_s > 0` (as `[D - outro_skip_s, D]`) with any arbitrary timeline exclusion cuts, collapses overlapping intervals, and guarantees $O(N \log N)$ clean non-overlapping exclusion ranges.
  - Added `timeline_cuts: list[TimelineCut]` to `ShortRequirements`, `GenerationConfig`, `EpisodeRecapCreate`, and `BatchPackRequest`.
- **Candidate Discovery & Window Snapping Guard (`candidates/windows.py`)**:
  - Enhanced `WindowConfig` to parse and normalize timeline cuts against source duration.
  - Excluded transcript segments falling within any cut from scoring and word counts.
  - Window generation logic checks each candidate span: skips any window that would cross a cut boundary, and clamps speech-boundary snapping away from excluded intervals, ensuring candidate moments never include theme songs, mid-episode ads, or credits.
- **Story Recap & Production Pack Montage Exclusion (`candidates/recap.py`, `batch/pack.py`)**:
  - Excluded scenes and transcript dialogue falling inside any cut interval from recap narration generation and visual montage selection.
  - Pinned `eff_start_s` and `eff_end_s` story bounds to active non-cut ranges, preserving cold open prologues and post-credit scenes while omitting mid-intro themes and outro sequences.
  - In `batch/pack.py` and `autopilot/orchestrator.py`, passed `timeline_cuts` seamlessly through batch generation and autopilot recipes.
- **Interactive Visual Timeline Component (`apps/web/src/components/timeline-section-editor.tsx`)**:
  - Built full interactive visual timeline editor featuring:
    - `MM:SS` duration parsing and formatting.
    - Proportional horizontal timeline bar visualizing kept story content (green) and exclusion cuts (striped red pattern).
    - One-click presets: `+ Mid-Intro (01:30 - 03:00)`, `+ Start Intro (00:00 - 01:30)`, `+ Outro Credits (Last 90s)`, and `+ Mid-Ad (11:00 - 11:45)`.
    - Detailed list of active cuts with custom labeling, duration indicators, and instant removal.
    - Custom cut input with start/end time validation.
- **Live Video Crop Preview & Scrubbing Engine (`api/routes.py`, `timeline-section-editor.tsx`)**:
  - Implemented `GET /sources/{source_id}/media/video` route streaming the source video MP4 with byte-range support for browser seeking.
  - Added live embedded `<video>` player inside `TimelineSectionEditor` featuring:
    - Real-time timecounter (`MM:SS.s` precision).
    - Stepper controls (`-5s`, `-1s`, `Play/Pause`, `+1s`, `+5s`) and speed selectors (`1x`, `1.5x`, `2x`) for frame-by-frame inspection.
    - One-click `Set Start` and `Set End` buttons capturing the video player's current timestamp directly into cut input fields.
    - Interactive scrubbable timeline bar with live yellow playhead needle, hover time tooltip, and instant click-to-seek.
    - `▶ Jump Start` and `▶ Jump End` preview buttons on each active cut in the list.
- **Frontend Integration Across All Creation Workflows (`apps/web`)**:
  - Integrated `TimelineSectionEditor` into `apps/web/src/components/generate-config.tsx` with two-way sync to form configuration.
  - Integrated `TimelineSectionEditor` across all 4 modes in `apps/web/src/components/wizard.tsx` (Episodic Series, Story Recap, Omni-Production Pack, and Moments Discovery), replacing rigid scalar skip inputs while maintaining backward compatibility with legacy `intro_skip_s` and `outro_skip_s`.


## Complete Project & Media Data Purge (2026-10-19)

- **Comprehensive Project & Processing Data Reset**:
  - Purged all 22 historical test and generation projects and their cascading dependencies from `storage/shorts_factory.db`:
    - `projects`: 22 rows deleted
    - `source_videos`: 22 rows deleted
    - `candidates`: 839 rows deleted
    - `candidate_runs`: 24 rows deleted
    - `ai_jobs`: 90 rows deleted
    - `shorts`: 88 rows deleted
    - `artifacts`: 615 rows deleted
    - `jobs`: 1,534 rows deleted
    - `job_attempts`: 1,577 rows deleted
    - `short_batch`: 3 rows deleted
    - `short_batch_item`: 46 rows deleted
    - `youtube_upload`: 24 rows deleted
    - `youtube_schedule`: 72 rows deleted
  - Cleaned all project directories under `storage/media/projects/`, reclaiming 4.2 GB of disk space (reduced from 4.2 GB to 4.0 KB).
  - Executed SQLite `VACUUM;` compacting database file size from 7.5 MB down to 368 KB.
  - Successfully verified `PRAGMA foreign_key_check;` with 0 integrity violations.
  - **Preserved Core Credentials & Configuration**:
    - Preserved `youtube_connection` (Harsh Gaming channel connection intact).
    - Preserved `storage/secrets/youtube.key` (token encryption key).
    - Preserved `storage/branding/` (branding logo and configuration).
    - Preserved `storage/media/music/` (stock background music assets).

## Cross-Project Candidate Dedup, Dialogue Transcript Matching & Review Approval Gate (2026-10-19)

- **Transcript Text / Dialogue Matching Engine (`dedup.py`)**:
  - Implemented `normalize_text_tokens()` and `transcript_text_similarity()` calculating token containment and Jaccard overlap on spoken dialogue text.
  - Enhanced `candidate_overlaps_scene()` and `check_candidate_scene_overlap()` to evaluate both temporal overlap ($\ge 40\%$) and dialogue transcript similarity ($\ge 50\%$). Timing shifts (e.g. 1–3s offset or window hop) can no longer bypass duplicate detection if the underlying dialogue matches.
  - Added `text: str`, `is_approved: bool`, and `project_id: str` to `ExistingSceneRange`.
- **Cross-Project Candidate Ranking Deduplication (`pipeline/candidates.py`, `dedup.py`)**:
  - Upgraded `get_existing_scene_ranges()` to query candidates with `status IN ('selected', 'ranked')` in other projects matching the same `source_sha256`.
  - In `handle_deduplicate` and `handle_rank`, passed `current_project_id=run.get("project_id")` and `include_ranked_candidates=True`. Candidates in a new project covering scenes already selected/ranked in another project are marked `status="duplicate"` and excluded from ranking/selection.
- **Review Approval Gate (`api/routes.py`, `api/schemas.py`)**:
  - Added `force: bool = Field(default=False)` to `ReviewApproveRequest`.
  - In `POST /shorts/{id}/review/approve`: Before approving a short, checks whether its candidate scene overlaps temporally ($\ge 40\%$) or by transcript dialogue ($\ge 50\%$) with any already approved short (`is_approved == True`) or uploaded video (`is_uploaded == True`) from the same video SHA-256. If a duplicate is found and `not body.force`, rejects with HTTP 409 Conflict.
- **Autopilot Episode Pre-Checks & Multi-Type Mutual Exclusion (`autopilot/scanner.py`, `orchestrator.py`)**:
  - In `scanner.py`: Cross-references DB history using filename, storage path, and source SHA-256. If all configured short types (Hindi recap, English recap, action clips, comedy clips, dialogue punchlines) are completed, marks `already_processed=True, status="completed"`, preventing re-analysis or duplicate queueing.
  - In `orchestrator.py`: Runs intra-run window deduplication (`suppress_overlapping`), cross-project candidate suppression, and maintains `used_scenes` across types so Action Clips, Comedy Clips, and Dialogue Punchlines select mutually exclusive, non-overlapping scenes and distinct dialogues.
- **Batch Pack Candidate Mutual Exclusion (`batch/pack.py`)**:
  - Maintains `used_pack_scenes` as clips are allocated across Hindi moments, English moments, Dialogues, and Teasers to maximize scene diversity.
- **Autopilot Master Pause All & Resume All (`autopilot/client.tsx`, `api/autopilot_routes.py`, `youtube/schedule.py`)**:
  - Added `ScheduleRepository.pause_all()` and `ScheduleRepository.resume_all()` bulk state transitions.
  - Added endpoints `POST /autopilot/schedule-queue/pause-all` and `POST /autopilot/schedule-queue/resume-all`.
  - Added `paused_count` and `is_all_paused` metrics to `GET /autopilot/overview`.
  - In Autopilot Release Hub (`/autopilot`):
    - Added a master **`⏸️ Pause All Uploads`** / **`▶️ Resume All Uploads`** button directly in the page header actions and in the Publishing Schedule toolbar.
    - Added an alert banner in the Publishing Schedule tab indicating when the queue is paused with a 1-click **`▶️ Resume All Now`** button.
    - Added individual **`⏸️ Pause Upload`** / **`▶️ Resume Upload`** buttons and `⏸️ PAUSED` status chips on each scheduled card in the daily 3/day release queue.
- **Testing & Verification**:
  - Expanded `backend/tests/test_creation_dedup.py` to 9 comprehensive tests covering transcript text matching, cross-project candidate suppression, review approval gate rejection with HTTP 409, and autopilot scanner pre-checks.
  - Passed 212 tests across touched test suites with zero failures. Web typecheck clean.

## Creation-Time Duplicate Content Prevention & Cross-Project Dedup Architecture (2026-10-19)

- **Creation-Time Scene Duplicate Suppression Engine (`dedup.py`)**:
  - Implemented `get_existing_scene_ranges()` to query all existing completed/in-progress shorts and uploaded YouTube videos across projects using unified `(c.source_sha256 = :sha OR sv.sha256 = :sha OR s.source_id = :source_id)`.
  - Implemented `check_candidate_scene_overlap()` and `candidate_overlaps_scene()` testing for temporal containment / IoU $\ge 40\%$.
  - Implemented `suppress_previously_created_candidates()` marking overlapping candidates as `status="duplicate"` with detailed provenance in `rejection_reason` (`previously_created_scene: overlaps X% with short/uploaded video Y`).
- **Candidate Pipeline Deduplication (`pipeline/candidates.py`)**:
  - Pre-AI evaluation suppression: In `handle_deduplicate`, marks candidates that overlap with existing scenes as `duplicate` before AI evaluation, reducing AI token spend and compute cost.
  - Pre-ranking & selection gate: In `handle_rank`, re-evaluates candidates against existing scenes so that candidates overlapping previously created or uploaded scenes are never assigned `status="selected"` or `status="ranked"`.
- **Omni-Production Pack Dedup & Disjoint Moment Allocation (`batch/pack.py`)**:
  - Filters out candidates overlapping with previously created/uploaded scenes before moments/dialogue/teaser selection.
  - Enforces intra-pack disjoint scene selection: Hindi moments and English moments select non-overlapping slices of the candidate pool (`(hindi_count + idx) % len(selected_moments)`), ensuring the pack never produces identical scenes across Hindi and English highlight formats.
  - Popular dialogues and promo teasers prioritize candidates not already allocated in moments.
- **Autopilot & Batch Selection Dedup (`autopilot/orchestrator.py`, `batch/pipeline.py`)**:
  - Suppresses duplicate scenes in autopilot clip generation and batch diversity selection against `get_existing_scene_ranges()`.
- **Single Short Creation Guard (`api/routes.py`, `api/schemas.py`)**:
  - Added `force: bool = False` to `ShortCreate`.
  - In `POST /shorts/`, rejects candidates overlapping $\ge 40\%$ with previously created completed shorts or uploaded YouTube videos with HTTP 409 Conflict unless `force=True`.
- **Cross-Project Source SHA-256 Upload & Auto-Scheduler Hardening (`auto_scheduler.py`, `service.py`)**:
  - Upgraded SQL queries in both `auto_scheduler.py` and `service.py` to match `c.source_sha256 = :sha256 OR s.source_id = :source_id`, guaranteeing cross-project duplicate detection at upload time.
- **Autopilot Master Pause All & Resume All (`autopilot/client.tsx`, `api/autopilot_routes.py`, `youtube/schedule.py`)**:
  - Added `ScheduleRepository.pause_all()` and `ScheduleRepository.resume_all()` bulk state transitions.
  - Added endpoints `POST /autopilot/schedule-queue/pause-all` and `POST /autopilot/schedule-queue/resume-all`.
  - Added `paused_count` and `is_all_paused` metrics to `GET /autopilot/overview`.
  - In Autopilot Release Hub (`/autopilot`):
    - Added a master **`⏸️ Pause All Uploads`** / **`▶️ Resume All Uploads`** button directly in the page header actions and in the Publishing Schedule toolbar.
    - Added an alert banner in the Publishing Schedule tab indicating when the queue is paused with a 1-click **`▶️ Resume All Now`** button.
    - Added individual **`⏸️ Pause Upload`** / **`▶️ Resume Upload`** buttons and `⏸️ PAUSED` status chips on each scheduled card in the daily 3/day release queue.
- **Testing & Verification**:
  - Added `backend/tests/test_creation_dedup.py` with 4 comprehensive tests (temporal overlap metrics, candidate suppression, cross-project existing scene queries, and HTTP 409 creation guard). All 4 passed.
  - Full suite of 152 tests passed across touched modules with zero regressions. Web typecheck clean.

## YouTube Shorts Feed Retention Recovery & Anti-Suppression Architecture (2026-10-19)

- **Cross-Upload Temporal Scene Deduplication**:
  - Implemented cross-upload temporal scene overlap detection in `auto_scheduler.py` (`get_ready_unprocessed_shorts`) and `service.py` (`request_upload`).
  - Automatically identifies if a proposed Short overlaps (temporal IoU / containment >= 40%) with an already published YouTube video from the same source file.
  - Halts duplicate scene cuts from being repeatedly published to YouTube, directly eliminating the duplicate content suppression penalty that dropped new video impressions to 0.
- **Upload Spacing & Anti-Burst Protection**:
  - Increased `min_gap_between_immediate_uploads_s` in `PublishingSlotConfig` to 7200 seconds (2 hours).
  - Enforced single-upload immediate execution with remaining deficits scheduled across future peak slots (`publishAt`), preventing 4-video simultaneous burst uploads.
- **Audience Language & Metadata Alignment**:
  - In `metadata_builder.py`, added automated language badge prefixing (`[Hindi]` / `[Hindi Recap]`) for Hindi audio tracks so viewers and searchers know the audio language, eliminating immediate swipe-away disconnects.
  - Guaranteed that all auto-generated YouTube Short titles end with `#shorts` within the 100-character ceiling.
  - Added title deduplication to prevent identical titles from being uploaded multiple times across days.
- **Duration Normalization & Dialogue Audio Defaults**:
  - Reduced default recap duration from 75s to 50s in `schemas.py`, ensuring all recaps stay strictly under the 60-second native Shorts carousel threshold.
  - Capped moment max durations in `pack.py` at 58.0s.
  - Enabled English moments to preserve original character voices (`original_audio`) when requested or dialogue-rich, restoring the viral formula that yielded 13.4k views on earlier clips.
- **Verification**:
  - Full test suite passed (63/63 tests passing across auto_scheduler, metadata_builder, phase 8 pipeline, production pack, and recap modules).

## Step 2 Dynamic Production Style Scoping and Configuration Deduplication (2026-10-18)

- **Granular Configuration Field Visibility Props (`generate-config.tsx`)**:
  - Added visibility controls (`showFraming`, `showNarration`, `showTone`, `showAudio`, `allowOriginalVoice`, `showShield`) to `PanelProps` and `<GenerateConfigFields>`.
  - Conditioned fieldsets for Video Framing, Narration TTS, Tone / Archetype, Audio & Voice Mode, and Anti-Copyright Dialogue Shield to render only when requested by the active workflow.
- **Deduplication of Creation Step 2 Controls (`wizard.tsx`)**:
  - Removed duplicate Episodic Series configuration blocks (deleted lines 2375–2547 and cleaned lines 1618–1725).
  - Consolidated all Episodic Series controls (discovery mode, target parts, min/max length, skip intro/outro, voice mode, dialogue shield, and BGM volume) into a single unified top card.
  - Linked `seriesVoiceMode`, `seriesBgmVolume`, and `seriesAntiCopyrightShield` state handlers to update `gen.setForm` directly, keeping batch generation and single-short generation states 100% in sync.
- **Context-Aware Dynamic Scoping by Production Style**:
  - **Episodic Series (`series`)**: Displays dedicated top series card with audio controls; bottom panel scopes strictly to `Framing & Channel Branding` (`showNarration={false}`, `showAudio={false}`), eliminating duplicate voice/audio/shield sliders.
  - **Story Recap (`recap`)**: Dynamic legend `Framing, Narrator Voice & Audio Mixing`; hides Original Audio and Dialogue Shield (`allowOriginalVoice={false}`, `showShield={false}`, `showTone={false}`) since recap is dedicated to full AI narration over muted source audio.
  - **Omni-Pack (`pack`)**: Scopes bottom panel strictly to `Framing & Channel Branding`; hides single-language voice controls that conflict with pack's multi-voice Hindi/English engine.
  - **Curated Moments (`viral_hook`, `story_drama`, `anime_recap`)**: Hides redundant tone selector (`showTone={false}`) and displays dialogue shield only when `original_audio` is selected.
- **Watermark & Overlay Positioner Cleanup (`watermark-positioner.tsx`)**:
  - Removed redundant "OVERLAY ELEMENTS FREE PLACEMENT" sliders card (Top Hook Banner, Series Badge, Subtitles Y sliders).
  - Streamlined UI by keeping direct 9:16 canvas drag-and-drop as the primary interface for repositioning overlay text/subtitles, while keeping logo dimensions, opacity, zoom controls, presets, and default buttons intact.
- **Autopilot Master Pause All & Resume All (`autopilot/client.tsx`, `api/autopilot_routes.py`, `youtube/schedule.py`)**:
  - Added `ScheduleRepository.pause_all()` and `ScheduleRepository.resume_all()` bulk state transitions.
  - Added endpoints `POST /autopilot/schedule-queue/pause-all` and `POST /autopilot/schedule-queue/resume-all`.
  - Added `paused_count` and `is_all_paused` metrics to `GET /autopilot/overview`.
  - In Autopilot Release Hub (`/autopilot`):
    - Added a master **`⏸️ Pause All Uploads`** / **`▶️ Resume All Uploads`** button directly in the page header actions and in the Publishing Schedule toolbar.
    - Added an alert banner in the Publishing Schedule tab indicating when the queue is paused with a 1-click **`▶️ Resume All Now`** button.
    - Added individual **`⏸️ Pause Upload`** / **`▶️ Resume Upload`** buttons and `⏸️ PAUSED` status chips on each scheduled card in the daily 3/day release queue.
- **Testing & Verification**:
  - Web TypeScript compilation clean (`tsc --noEmit`).
  - Pytest suites `test_branding_watermark.py` and `test_generation_config.py` passed (40/40 passed).
  - Verified API, Worker, and Web services healthy.

## Automatic Default Channel Branding Watermark Across All Video Types (2026-10-18)

- **Universal Default Watermark Enablement**:
  - Automatically burns the channel branding logo (`storage/branding/logo.png`) by default onto all generated shorts (recap, episodic series, viral hook, highlights, autopilot, and manual generation) whenever a logo asset exists on disk.
  - Automatically loads default coordinates from `storage/branding/branding.json` (`x: 12, y: 663, w: 140, opacity: 0.6`).
- **Backend Pipeline & Route Defaults**:
  - [`backend/src/shorts_factory/pipeline/shorts.py`](file:///home/web-lp-044/Documents/youtube-shorts-factory/backend/src/shorts_factory/pipeline/shorts.py): In `_h_render`, if `watermark_enabled` is omitted/`None`, defaults to `True` when `storage/branding/logo.png` is present, with fallback coordinates resolving from `branding.json`.
  - [`backend/src/shorts_factory/api/product_routes.py`](file:///home/web-lp-044/Documents/youtube-shorts-factory/backend/src/shorts_factory/api/product_routes.py): In `GET /generation/config-options`, returns `defaults.watermark_enabled = True` when a logo file exists, mirroring server-side behavior in UI initialization.
- **Frontend Controls & Preset Positioning**:
  - [`apps/web/src/components/generate-config.tsx`](file:///home/web-lp-044/Documents/youtube-shorts-factory/apps/web/src/components/generate-config.tsx): Initialized `DEFAULT_FORM` with `watermark_enabled: true` and `(12, 663)` coordinates. In `buildConfig()`, unchecking the toggle explicitly passes `cfg.watermark_enabled = false` to guarantee user opt-out is respected.
  - [`apps/web/src/components/wizard.tsx`](file:///home/web-lp-044/Documents/youtube-shorts-factory/apps/web/src/components/wizard.tsx): Updated `generateSeriesBatch` and `WatermarkPositioner` props fallback from `(60, 130)` to `(12, 663)`.
  - [`apps/web/src/components/watermark-positioner.tsx`](file:///home/web-lp-044/Documents/youtube-shorts-factory/apps/web/src/components/watermark-positioner.tsx): Added `Channel Default (x=12, y=663)` quick preset and updated reset button to restore channel default placement.
  - [`apps/web/src/app/settings/page.tsx`](file:///home/web-lp-044/Documents/youtube-shorts-factory/apps/web/src/app/settings/page.tsx): Updated branding positioner state fallbacks to `(12, 663)`.

## Viral Retention Overhaul: Comedic Roasting, Curiosity Gaps & Replay Loops for All Modes (2026-10-16)

- **Comprehensive Narrative Scripting Overhaul Across All Modes**:
  - Upgraded prompt templates ([`anime-recap-v1.md`](file:///home/web-lp-044/Documents/youtube-shorts-factory/backend/src/shorts_factory/ai/prompts/moment-narration/anime-recap-v1.md), [`generate-v3.md`](file:///home/web-lp-044/Documents/youtube-shorts-factory/backend/src/shorts_factory/ai/prompts/moment-narration/generate-v3.md), [`viral-hook-v1.md`](file:///home/web-lp-044/Documents/youtube-shorts-factory/backend/src/shorts_factory/ai/prompts/moment-narration/viral-hook-v1.md), [`episodic-series-v1.md`](file:///home/web-lp-044/Documents/youtube-shorts-factory/backend/src/shorts_factory/ai/prompts/moment-narration/episodic-series-v1.md)):
    - **Strict Ban on Boring Play-by-Play Synopsis**: Prohibited passive descriptions ("Rick tells Morty...", "This clip shows...", "In the beginning...", "Soon after...").
    - **Comedic Roast & Witty Host Commentary**: Narrator now acts as a funny, fast-talking reaction co-host calling out bad decisions, highlighting comedic irony, and roasting absurd plot holes.
    - **Absurd WTF Curiosity Hooks**: Enforces shock curiosity questions in the first 2.5 seconds (VVSA > 80%).
    - **Mandatory Infinite Replay Loops**: Final segment concludes with an open grammatical half-clause bridging directly back into the opening hook upon auto-replay (driving APV > 110%).
- **Render Profile & Acoustic Balancing Upgrade (`profile.py`)**:
  - Bumped `RENDER_PROFILE_VERSION = 2`.
  - **Acoustic Background Life**: Raised `source_volume` to `0.18 - 0.20` with dynamic sidechain ducking in `episode_recap`, `anime_recap`, `viral_hook`, and `story_drama` so character reactions, laughs, and sound effects remain subtly audible during narration rather than dead silence.
  - **YouTube Vertical Safe Area**: Enforced `bottom_margin_px = 480` across all presets, preventing captions from colliding with YouTube Shorts title overlays, channel handles, and subscribe buttons.
- **Verification & Test Suite**:
  - Ran `test_phase14_renderer.py` (48/48 passed).
  - Ran full suite `test_phase4_units.py`, `test_phase4_pipeline.py`, `test_phase4_api.py`, `test_phase13_routing.py` (169/169 passed).
  - Web UI typecheck completely clean (`tsc --noEmit`).

## Viral Dialogue Shorts Playbook & 10K-View Production Blueprint (2026-10-16)

- **Production Performance Analysis & Reverse-Engineering**:
  - Analyzed live channel metrics across 17 published Shorts on `@gamingharsh21`. Identified top performers [`BU7CPE7h2T0`](https://youtube.com/shorts/BU7CPE7h2T0) (9,909 views) and [`sLGL0vlGPpE`](https://youtube.com/shorts/sLGL0vlGPpE) (7,484 views).
  - Extracted exact configuration parameters: `narration_preference: original_audio` (AI voiceover disabled), `category: popular_dialogue`, `source_audio_volume: 0.85`, `render_framing: centered`, `duration: 30.3s - 31.0s`, and curiosity-gap metadata.
- **Created Comprehensive Guide & Flowchart (`docs/VIRAL_DIALOGUE_SHORTS_PLAYBOOK.md`)**:
  - Step-by-step UI selection walkthrough covering every button, slider, and toggle in the Web UI.
  - Mermaid end-to-end flowchart from single 20-minute episode ingest to YouTube auto-scheduling.
  - Multi-clip extraction strategy for harvesting 5 to 8 viral moments from one source video.
  - Pre-flight quality checklist.

## Royalty-Free BGM Engine & Anti-Copyright Dialogue Shield for Original Voice Shorts (2026-10-16)

- **Anti-Copyright Dialogue Shield (`mix.py`, `generation.py`, `pipeline/shorts.py`, `wizard.tsx`, `generate-config.tsx`)**:
  - Implemented multi-stage acoustic protection to prevent YouTube Content ID automated copyright claims on Original Voice clips:
    - **Center Vocal Bandpass Filter**: Passes 180Hz–4000Hz with a 2200Hz presence boost to preserve speech clarity while suppressing low-end bass and high-end stereo synthesizers from commercial movie/anime background soundtracks.
    - **Micro-Acoustic Tempo Perturbation**: 1.008x micro-speed shift (`atempo=1.008`) breaking acoustic hash fingerprinting without audible distortion.
    - **Dynamic Sidechain Dialogue Ducking**: Automatically ducks royalty-free BGM under character speech.
  - Enabled (ON) by default across the entire application with an instant toggle allowing creators to disable it anytime.
- **Online Royalty-Free Background Music Catalog & On-Demand Caching (`bgm_library.py`)**:
  - Curated CC0 / YouTube Safe tracks (`suspense_dark_drone`, `suspense_ticking_pulse`, `drama_melancholy_pad`, `action_driving_synth`, `neutral_warm_lofi`).
  - Automatically downloads and caches on-demand into `storage/media/music/`.
  - Offline fallback synthesizes procedural ambient audio with FFmpeg in ~50ms if network is unreachable.
- **AI Scene Mood & BGM Matcher (`bgm_selector.py`)**:
  - Intelligent mood inference mapping tone and candidate signals to the ideal royalty-free track when BGM is set to `'auto'`.
- **Custom Music Upload & Catalog API (`product_routes.py`, `wizard.tsx`)**:
  - `POST /music/upload` for uploading custom creator tracks with automatic registration.
  - `GET /music/catalog` to inspect all online, cached, and custom tracks.
  - Added track picker chips and `[⬆️ Upload MP3...]` button into Episodic Series Studio and Configure screens.
- **Verification & Testing**:
  - Added `backend/tests/test_bgm_and_shield.py` (8/8 passed).
  - All existing pipeline and generation tests passing (31/31 `test_generation_config.py`, 15/15 `test_phase4_pipeline.py`).
  - Web UI typecheck 100% clean (`tsc --noEmit`).
  - All services running and verified healthy (API, Web, Worker).

## Original Voice Dialogue & Suspense/Cliffhanger Moment Discovery for Series Generation (2026-10-16)

- **Original Character Voice & Dialogue Mode for Episodic Series (`wizard.tsx`, `generate-config.tsx`)**:
  - Added dedicated **Audio & Voice Mode toggle** directly to the Episodic Series Studio header and Step 3 Moments Discovery bounds:
    - `🎙️ Original Voice (Clip Dialogue)`: Keeps 100% of the character voices, scene audio, and dialogue from the source video, with dynamic animated karaoke subtitles tracking character speech.
    - `🤖 AI Voiceover Narration`: Synthesizes AI narrator commentary with automated background sound ducking.
  - Automatically sets `narration_preference: 'original_audio'`, `source_audio_volume: 1.0`, and `narration_audio_volume: 0.0` when Original Voice is active.
- **Recommended Background Music (BGM) Strategy (`wizard.tsx`, `generate-config.tsx`, `pipeline/shorts.py`)**:
  - Implemented the recommended BGM preset for Original Voice: **8% subtle suspense ambient (`0.08`)** with auto-ducking under character dialogue, ensuring 100% speech intelligibility while preserving cinematic tension.
  - Added quick BGM preset chips (`Mute 0%`, `Subtle 8% [Recommended]`, `12%`, `15%`, `20%`) and volume slider controls in both Episodic Series Studio and `GenerateConfigFields`.
- **Suspense & Cliffhanger Moment Discovery (`evaluate-v1.md`, `wizard.tsx`, `candidates/requirements.py`)**:
  - Enhanced candidate evaluation prompt (`evaluate-v1.md`) with explicit scoring for **Suspense & Dramatic Cliffhangers** (scenes with looming threats, intense character confrontations, and natural dialogue cliffhangers where stopping leaves viewers desperate for PART 2).
  - Wired `startMoments()` in `wizard.tsx` to pass `tone: 'suspense_mystery'`, `narration_preference`, and `custom_instruction` focused on finding high-suspense scenes for episodic multi-part series.
- **Backend Pipeline & Subtitle Routing (`pipeline/shorts.py`, `generation.py`)**:
  - `_h_compose` automatically defaults source audio to 1.0 (100%), narration volume to 0.0, and BGM to 0.08 when `narration_preference == "original_audio"`.
  - `_h_caption` automatically routes `effective_caption_source = "source"` when `narration_preference == "original_audio"`, generating verbatim karaoke ASS subtitles highlighting character speech from the Whisper transcript.
  - `_h_narrate` and `_h_tts` cleanly bypass TTS when `narration_preference == "original_audio"`.
- **Verification & Testing**:
  - TypeScript validation 100% clean (`tsc --noEmit`).
  - Unit tests added and passing in `backend/tests/test_generation_config.py` (`test_original_audio_generation_config`).
  - All factory daemons gracefully restarted and healthy (API: port 8750, Web: port 3000, Worker).

## Free 2D Independent Positioning for Series/Part Badge & Hook Headline Banner (2026-10-16)

- **Independent 2D Drag & Drop for Series Badge & Hook Banner (`watermark-positioner.tsx`)**:
  - Decoupled Series/Episode Badge (`seriesBadge`, e.g. `[PART 1]`) from the Hook Headline Banner:
    - Previously, Series Badge was locked to `activeHookY` and `left: '6%'` with `pointerEvents: 'none'`, causing it to move whenever Hook Banner Y changed.
    - Added dedicated independent coordinates: `seriesBadgeX` (default 65px) and `seriesBadgeY` (default 154px) with dedicated drag handler `handleBadgePointerDown` and pointer move tracking.
    - Upgraded Hook Headline Banner from 1D vertical constraint to full 2D free dragging (`hookX` default 540px center-anchored, `hookY` default 154px).
    - Both elements are now completely independent: moving one never affects or moves the other.
    - Added real-time coordinate badges (`X: ... • Y: ...`) and dashed active highlights during dragging on the 9:16 phone mockup canvas.
  - Added dedicated 2D placement sliders and preset buttons in the controls panel for both Hook Banner (`hookX`, `hookY`) and Series Badge (`seriesBadgeX`, `seriesBadgeY`).
  - Preserved centered vertical adjustment for Karaoke Subtitles (`captionY`).
- **Generation Configuration & Pipeline Integration (`generation.py`, `pipeline/shorts.py`, `product_routes.py`, `generate-config.tsx`, `wizard.tsx`)**:
  - Extended `GenerationConfig` with `hook_x`, `series_badge_x`, and `series_badge_y` (validated within 0..1080 X, 0..1920 Y).
  - Included coordinates in `merged_requirements` and extraction in `pipeline/shorts.py`.
  - Added defaults in `product_routes.py` and form state in `generate-config.tsx` & `wizard.tsx`.
- **Pixel-Accurate ASS Subtitle Generation (`subtitles/ass.py`, `subtitles/service.py`)**:
  - Updated `render_ass` and `write_ass` to support explicit coordinate positioning:
    - SeriesBadge uses `{\an7\pos(series_badge_x, badge_mv)}` when custom coordinates are provided.
    - HookBanner uses `{\an8\pos(hook_x, top_mv)}` when custom coordinates are provided.
    - Full backward compatibility when coordinates are omitted.
  - Bound `hook_x`, `series_badge_x`, and `series_badge_y` into `caption_fingerprint()` to guarantee deterministic artifact cache provenance.
- **Verification & Server Restart**:
  - Full backend test suite passing (1272 passed in `pytest backend/tests`).
  - Added unit test `test_write_ass_free_independent_hook_and_series_badge_coords` in `test_hook_banner.py`.
  - Web UI typecheck 100% green (`tsc --noEmit`).
  - Gracefully stopped previous instances and restarted all services in daemon mode: API (port 8750), Web (port 3000), Worker.


- **Step 2 (Configure) Wizard Cleanup (`generate-config.tsx`, `wizard.tsx`)**:
  - Hid the Viral Retention & Top Hook Banner fieldset in Step 2 by adding `showViralRetention={false}` in `wizard.tsx`.
  - Step 2 remains clean and focused solely on pre-transcription configuration (framing, backdrop, logo watermark, voice/language, audio ducking, and generation options).
  - Top hook headlines, series badges, and AI hook generation are presented cleanly in Step 5 where real dialogue transcript is available.
- **Viral Moment Discovery Scoring Rubrics (`ai/prompts/moment-selection/evaluate-v1.md`)**:
  - Integrated viral editorial rubrics into candidate evaluation:
    - `hook_strength`: 0.85–1.0 for instant 3-second curiosity gaps, high-stakes conflict, or unhinged statements; 0.0–0.49 for mundane greetings, small talk, or silence.
    - `relevance_score` & `narration_fit`: High scores for dramatic confrontation, bizarre reveals, comedic gold, or plot climaxes; low scores for dry exposition or sentence fragments.
    - `recommendation`: "strong" for viral scenes, "reject" for boring filler.
- **Narration Overhaul — Anti-"Reading Paragraph" & Curiosity Storytelling (`generate-v3.md`, `episodic-series-v1.md`)**:
  - Eliminated passive synopsis and paragraph-reading voiceover across all narration generation.
  - Strictly banned passive synopsis phrases: "In this scene...", "Rick tells Morty that...", "Here we see...", "This video shows...", "The dialogue begins with...".
  - Mandated active curiosity-first hooks in the first 2 seconds, escalating narrative stakes, and climactic payoffs.
  - Created dedicated `moment-narration/episodic-series-v1.md` prompt for serialized Shorts (`PART 1`, `PART 2`, etc.) with cliffhanger bridges between parts.
  - Wired prompt routing in `routed_narration.py` and `narration/generate.py` via `ShortRequirements.series_badge` and `ShortRequirements.production_style`.
- **Canvas Accidental Logo Jump Fix (`watermark-positioner.tsx`)**:
  - Removed `handleCanvasClick` from the preview phone canvas which was causing the logo watermark to jump to the cursor whenever the user clicked anywhere on the canvas or finished dragging subtitles/hook banners.
  - Added `onClick={(e) => e.stopPropagation()}` to Subtitle block, Hook banner, and Logo containers.
  - Changed canvas cursor from `crosshair` to `default`. The logo now strictly moves only when explicitly dragged, when using the position presets (Top-Left, Top-Right, Center, Bottom-Left), or via the position sliders.
- **Quality Gates & Tests**:
  - 210 backend unit tests passing (including `test_hook_banner.py`, `test_candidates.py`, `test_generation_config.py`).
  - Web UI typecheck 100% green (`pnpm --filter @ssf/web typecheck`).
  - Active daemons restarted and healthy: `ssf-api` (task-4554 on port 8750), `ssf-worker` (task-4557), Next.js web UI (task-4289 on port 3000).

## Universal Modern Subtitles, Multi-Element Repositioning & Episodic Shorts Series Studio (2026-10-15)

- **Universal Modern Subtitles (`subtitles/ass.py`, `subtitles/service.py`, `pipeline/shorts.py`)**:
  - Permanently standardized on word-by-word dynamic karaoke highlighting as the universal default across all generated Shorts (`highlight_color="#FFE600"`, 5px solid black outline, pure white context words, bottom-bar layout).
  - Deprecated and removed old plain subtitle styling across all production modes.
  - Parameterized vertical placement: `hook_y` (distance from top) and `caption_y` (distance from bottom) with deterministic cache fingerprinting and ASS file generation.
- **Multi-Element Interactive Canvas Repositioning (`watermark-positioner.tsx`, `generate-config.tsx`)**:
  - Upgraded 9:16 phone mockup canvas with interactive pointer-capture drag & drop for:
    - Channel Logo Watermark (`x`, `y`, `w`, `opacity`).
    - Top Hook Headline Banner (`hook_y`).
    - Dynamic Karaoke Subtitles block (`caption_y`).
  - Added range sliders and quick preset chips for Hook Y (Top Safe 154px, Mid-Top 260px) and Subtitle Y (Lower-Third 1320px, Standard 1420px, Low 1560px).
- **AI Dialogue-Aware Hook & Title Generator (`api/routes.py`)**:
  - Implemented `POST /candidates/{candidate_id}/suggest-hooks` endpoint.
  - Reads verbatim Whisper dialogue transcript from CandidateRepository and uses the AI Router (`METADATA_GENERATION` task) to suggest 3 viral angles (Curiosity Gap, Shock & Drama, Comedic / Punchline) along with matching sequential YouTube titles.
- **Episodic Shorts Series Two-Stage Workflow (`components/wizard.tsx`)**:
  - **Step 2 (Configure)**: Added `🎬 Episodic Shorts Series` style card (`mode: 'series'`) while preserving existing `recap`, `highlights`, and `pack` modes completely untouched. Only sets high-level bounds (parts count: 2–5, length bounds, skip parameters) without requiring blind hook guessing.
  - **Step 5 (Series Studio)**: Once Whisper transcription finishes, the creator enters the dedicated **Series Studio**:
    - Displays candidate moments sequentially as Part 1, Part 2, Part 3... with verbatim dialogue transcripts.
    - 1-click **"✨ AI Suggest Hook & Title"** generates hooks and titles from real dialogue.
    - Live 9:16 phone mockup allows interactive canvas dragging of Logo, Hook Banner, and Subtitles.
    - 1-click **"🚀 Generate Complete Series"** batch-renders all parts in parallel inside the **same project**, guaranteeing identical visual branding and sequential cross-linking.
- **Automated Verification**:
  - 129 backend unit tests passing (including `tests/test_hook_banner.py`).
  - Next.js TypeScript check (`pnpm --filter @ssf/web typecheck`) 100% clean with 0 errors.

## Viral Retention & Hook Banner System (2026-10-15)

- **Top Hook Headline Banner (`subtitles/ass.py`, `subtitles/service.py`, `pipeline/shorts.py`)**:
  - Implemented high-contrast yellow top banner (`HookBanner` ASS style with `&H0000FFFF&` fill, solid black outline, top safe-area vertical margin, and balanced two-line wrapping for long text).
  - Designed specifically to stop viewer drop-off in the first 2 seconds, directly boosting YouTube's **Viewed vs. Swiped Away (VVSA)** metric.
  - Extended `caption_fingerprint()` to include `text_hook`, `hook_duration_s`, and `series_badge` for exact cache provenance and deterministic reproducibility.
  - Implemented configurable banner duration (e.g. 3.5s hook vs full video persistent banner) in `_h_caption`.
- **Episodic Series Badge (`subtitles/ass.py`, `pipeline/shorts.py`)**:
  - Implemented top-left pinned series badges (`[PART 1]`, `[EP 01]`) to encourage binge-watching across creator channels.
- **GenerationConfig & Metadata Builder Alignment (`generation.py`, `youtube/metadata_builder.py`)**:
  - Added `hook_headline`, `hook_headline_duration_s`, `series_badge`, `production_style`, `bgm_track`, and `bgm_volume` to `GenerationConfig` and API defaults.
  - Connected `hook_headline` into `metadata_builder.py` so YouTube upload titles automatically adopt high-CTR lead hooks (e.g. `[Epic Dialogue] RICK ASKS MORTY TO DO WHAT?! 💀 | Rick and Morty #shorts`).
- **Frontend Configuration & WYSIWYG Phone Preview (`generate-config.tsx`, `watermark-positioner.tsx`)**:
  - Added dedicated `🔥 Viral Retention & Top Hook Banner` section in Stage 2 with viral preset chips (`WAIT FOR THE END 💀`, `WHAT HE SAID AT 0:20 😱`, `THE MOST UNHINGED MOMENT 🚀`, `HE ACTUALLY SAID THIS?! 🤯`, `WATCH HIS REACTION 👀`).
  - Rendered live real-time preview of the Hook Banner and Series Badge right on the interactive 9:16 phone canvas mockup.
- **Automated Verification**:
  - Added test suite `tests/test_hook_banner.py` validating ASS output, line wrapping, and deterministic fingerprinting.
  - All 116 backend tests passed, and frontend TypeScript check passed with 0 errors.

## Watermark Position Pipeline & Config Alignment Fix (2026-10-15)

- **Per-Short Generation Config Resolution (`pipeline/shorts.py`)**:
  - Fixed an issue where custom watermark coordinates chosen in Stage 2 of the wizard (`watermark_x`, `watermark_y`, `watermark_w`, `watermark_opacity`) were ignored during FFmpeg render compositing.
  - Added `_generation_config(short)` to extract parameters directly from `short["requirements"]["generation"]` (where `_merge_generation()` stores them), rather than checking empty `short["meta"]["generation_config"]`.
  - Fixed fallback precedence: explicit per-short config now takes precedence over channel defaults in `storage/branding/branding.json`.
- **Frontend Config Bundling & Pixel-Perfect Canvas (`generate-config.tsx`, `watermark-positioner.tsx`)**:
  - Updated `buildConfig()` in `generate-config.tsx` to bundle the complete watermark tuple (`watermark_enabled`, `watermark_x`, `watermark_y`, `watermark_w`, `watermark_opacity`) whenever watermark is enabled, preventing unchanged default fields from being dropped during form diffing.
  - Replaced canvas border with `boxShadow` outline in `WatermarkPositioner` to eliminate 2px border offset, making mouse coordinate mapping to 1080×1920 reference space exact.
  - Added "Save as Channel Default" action directly to `GenerateConfigFields` so creators can optionally persist their preferred watermark positioning as the channel default.
- **Verification**:
  - Re-rendered short `4c07be1b30b348b29e48f8cc741fdbac` with `watermark_x: 23, watermark_y: 692, watermark_w: 140`; verified in database metadata and output MP4 stream that FFmpeg applied `overlay=23:692`.

## Moment Narration Schema Harmonization & Prompt Grounding Fix (2026-10-15)

- **Narration Role Schema Harmonization (`ai/schemas.py`, `narration/model.py`)**:
  - Resolved `literal_error` on Short generation (e.g. short `4c07be1b30b348b29e48f8cc741fdbac`) where prompts instructed the LLM to output storytelling beats like `escalation` or `body`, but Pydantic schemas only permitted `Literal["hook", "context", "commentary", "payoff", "ending"]`.
  - Added `"escalation"` to `NarrationResponseSegment.role` and domain `NarrationSegmentRole`.
  - Implemented `_ROLE_ALIASES` with `mode="before"` field validators to reliably normalize storytelling synonyms (`body` -> `commentary`, `clues` -> `escalation`, `setup` -> `context`, `twist` / `climax` / `revelation` -> `payoff`, `intro` -> `hook`, `outro` / `loop` / `bridge` -> `ending`).
- **Prompt Grounding & Variable Completeness (`prompts/moment-narration/suspense-mystery-v1.md`, `karma-downfall-v1.md`)**:
  - Fixed missing `<<requirements>>` and `<<candidate_json>>` variables in `suspense-mystery-v1.md` and `karma-downfall-v1.md`. Previously, these prompts lacked candidate placeholders, preventing the LLM from receiving the video transcript or candidate ID.
  - Added explicit instructions requiring the output `candidate_id` to strictly match the input moment data.
- **Pipeline Robustness & Recovery (`narration/generate.py`)**:
  - In `generate_narration()`, deterministically normalized single-candidate `candidate_id` mismatches (with logged warnings) rather than exhausting retries on harmless placeholder strings.
  - Added comprehensive unit tests in `test_phase4_units.py` validating role parsing, alias mapping, and error resilience.
  - Retried failed short `4c07be1b30b348b29e48f8cc741fdbac` through the full pipeline; successfully completed directing, narration, TTS, audio mixing, rendering (1080x1920 9:16 H.264+AAC), captioning, and thumbnail generation.

## Channel Branding & Transformative Watermark System (2026-10-14)

- **Channel Branding Storage & API (`storage/branding/`, `api/branding_routes.py`)**:
  - Created `storage/branding/` asset directory with default logo at `storage/branding/logo.png`.
  - Added RESTful branding endpoints:
    - `GET /branding/logo`: Returns status, physical file path, dimensions, safe zone positioning, and connected channel name (`Harsh Gaming`).
    - `GET /branding/logo/file`: Serves logo image with no-cache headers.
    - `POST /branding/logo`: Uploads/replaces logo image. Direct fast-path saving for PNGs (preserves native alpha transparency) and automated conversion for JPG/WebP with explicit 30s FFmpeg timeout.
    - `DELETE /branding/logo`: Removes branding logo from storage.
    - `POST /branding/logo/reset-default`: Generates a high-resolution starter badge for the connected channel ("HARSH GAMING") with FFmpeg drawtext on a transparent canvas.
- **Automated FFmpeg Overlay Filter (`render/vertical.py`, `render/layouts.py`)**:
  - Extended `RenderConfig` with typed watermark properties (`watermark_path`, `watermark_opacity`, `watermark_x`, `watermark_y`, `watermark_w`).
  - Added deterministic watermark caching to `RenderConfig.fingerprint()`, preserving byte-identical fingerprints for non-watermarked renders.
  - Built filtergraph compositing:
    - Scales logo to `watermark_w` maintaining aspect ratio (`scale={w}:-2`).
    - Applies opacity via RGBA alpha channel mixer (`format=rgba,colorchannelmixer=aa={opacity:.2f}`).
    - Composites over finished canvas in top-left safe zone (`overlay=60:130:repeatlast=1:format=auto`), chained cleanly before subtitles and `format=yuv420p`.
    - Integrated across all single-shot layouts and multi-shot editorial director pipeline (`_render_multi_shot`).
- **Generation & Pipeline Integration (`config.py`, `generation.py`, `pipeline/shorts.py`)**:
  - Added watermark configuration to `Settings` and `GenerationConfig` (with 0.05-1.0 range validation).
  - Wired watermark into `_h_render` and short artifact metadata (`watermark_burned: true`).
  - Auto-captures watermark onto generated thumbnails directly from rendered MP4.
- **Overlong Word Subtitle Splitting & Safe-Area Wrapping (`subtitles/grouping.py`)**:
  - Fixed `CaptionError: caption document is not renderable` where overlong tokens (such as URLs like `rickandmortyadventures.com` or words > 24 characters) caused caption text length and estimated line width to exceed canvas safe area bounds (`888px`).
  - Implemented `split_overlong_word(text, max_len)`: splits words longer than `min(line_chars, max_chars)` at logical punctuation boundaries (`.`, `-`, `_`, `/`, `@`) or hyphenates them, allocating proportional timestamps.
  - Added line-count break enforcement (`len(lines) > cfg.max_lines`) in `_must_break`.
  - Added unit tests in `test_phase6_units.py` confirming 0 validation issues and renderability on overlong words.
  - Retried failed short `85c4e573`, which transitioned from `failed` to `completed` and rendered successfully.
- **UI Watermark Toggle & Settings Card (`generate-config.tsx`, `settings/page.tsx`)**:
  - Added "Burn Channel Watermark ({channelName})" switch with dynamic opacity slider (10% to 100%, default 60%) and active badge in `GenerateConfigFields`.
  - Added `ChannelBrandingCard` to `/settings` with live watermark overlay preview canvas, opacity slider, file metadata, channel title display, drag-and-drop/upload button, reset starter badge, and delete button.
- **Interactive Framing Canvas & Logo Zoom In / Out (`components/watermark-positioner.tsx`, `generate-config.tsx`)**:
  - Unified the Framing & Layout Strategy section directly with the interactive 9:16 canvas:
    - Real-time video framing layers rendered inside the phone canvas: 16:9 Centered Video (Blurred Fill), 9:16 Full Bleed, Inset Card Video (94% width), Top Pinned Video, AI Subject Tracked, and Custom Cutout Window.
    - Word captions safe area guide and YouTube Shorts UI controls overlay.
    - Logo Zoom Controls:
      - 4 corner drag handles (`se`, `sw`, `ne`, `nw`) on the logo box for interactive resizing.
      - Mouse wheel zoom: scrolling over the logo smoothly zooms in and out.
      - Dedicated 🔍+ Zoom In and 🔍− Zoom Out buttons with live pixel/percentage feedback.
      - Quick size preset chips (`S 100px`, `M 140px`, `L 200px`, `XL 280px`).
    - Seamless 1-click watermark enable/disable toggle directly within the framing strategy card.
- **Backend Watermark Placement & Persistence (`api/branding_routes.py`, `generation.py`, `pipeline/shorts.py`)**:
  - Added `watermark_x`, `watermark_y`, and `watermark_w` to `GenerationConfig` and `Settings`.
  - Added `POST /branding/logo/position` endpoint that validates coordinates and persists default channel placement to `storage/branding/branding.json`.
  - Pipeline render step (`_h_render`) resolves coordinates with hierarchical precedence: explicit short `GenerationConfig` > channel `branding.json` > system defaults (`60, 130, 140`).
- **Automated Verification**:
  - Created `backend/tests/test_branding_watermark.py` with 8/8 passing unit & FFmpeg execution tests.
  - Next.js TypeScript typecheck (`pnpm --filter @ssf/web typecheck`) 100% green. All 8 backend branding tests passing.

## Offline Schedule Catch-Up & High-CTR AI Metadata Enhancement (2026-10-14)

- **Network Failure Kind Preservation (`youtube/service.py`)**:
  - Fixed bug where `client.refresh()` raising `kind="network"` during token refresh was unconditionally converted into `kind="token_refresh"`.
  - Preserved `kind="network"` on transient errors so that `exc.retryable` remains `True`, preventing temporary network resolution outages during machine boot from being mistaken for revoked credentials and permanently failing schedules.
- **Offline & Overdue Schedule Catch-Up (`youtube/service.py`, `youtube/schedule.py`)**:
  - Implemented overdue upload detection: if a scheduled short is past its scheduled instant (e.g. system was turned off during scheduled publish time), `_do_schedule_upload` avoids passing an invalid, expired `publishAt` timestamp to YouTube Data API (which causes HTTP 400 Bad Request). Instead, it publishes immediately with target `privacy_status` (public) and marks the schedule as `published`.
  - Added `recover_transient_failures()` to `ScheduleRepository` and wired it into `worker/main.py`: automatically transitions schedules that failed due to temporary network/DNS errors back to `retry_wait` once network connectivity is restored.
- **High-CTR AI Metadata Generation (`ai/prompts/youtube-metadata/generate-v1.md`)**:
  - Replaced bland, robotic, anti-clickbait prompt instructions with viral YouTube Shorts generation rules:
    - Bans generic placeholder titles (`"Rick and Morty S01E01 Pilot Clip"`, `"... Clip"`, `"... Scene"`, `"Episode Highlight"`).
    - Requires curiosity gaps, emotional hooks, character stakes, and `#shorts` ending.
    - Generates 4-part structured descriptions: The Hook, The Story / Breakdown, Community Debate & CTA question, and Trending Hashtags.
- **Original Audio Spoken Dialogue Support (`pipeline/shorts.py`, `youtube/metadata_builder.py`)**:
  - Fixed `_handle_metadata_job` failing with `"short has no narration text to base metadata on"` for original-audio shorts: now feeds candidate transcript excerpt / spoken dialogue into the prompt so AI metadata can be generated for Dialogue, Punchline, and Hook clips.
  - Expanded `is_placeholder_title()` and added `is_placeholder_description()` to catch generic series clips and replace them with high-CTR entertainment titles.
- **Pending Uploads Auto-Recovery & Worker Cron Job (`worker/main.py`, `youtube/schedule.py`, `worker/check_pending.py`, `scripts/check-pending-uploads.sh`)**:
  - Implemented automatic recovery of pending, overdue, or failed uploads:
    - `ScheduleRepository.recover_transient_failures()` upgraded with `connection_active=True` support. When YouTube is connected, schedules that failed due to `"not connected"` or offline/network drops are automatically re-armed:
      - Uploaded videos (with `youtube_video_id`) transition to `awaiting_publish` with `verify_attempts = 0` for immediate verification.
      - Unuploaded videos transition to `retry_wait` for immediate upload.
      - Uses `NOT EXISTS` checks against active version schedules to prevent duplicate schedule conflicts.
    - Added `reset_exhausted_overdue_verifications()` to give past-due awaiting-publish videos fresh verification attempts upon system reconnection.
    - Added `YouTubeUploadRepository.list_pending_stale()` to re-enqueue direct uploads stalled in `pending` or `uploading` without active queue jobs.
    - Added standalone CLI tool `ssf-check-pending` (`shorts_factory.worker.check_pending`), shell script `scripts/check-pending-uploads.sh`, and npm script `pnpm check:pending` for direct invocation or standard Linux `crontab` scheduling.
  - Successfully published overdue shorts to YouTube:
    - Short `92e7d93a`: *"Rick Wants to Blow Up the Earth Just for Morty's Love Life?! 🤯 #shorts"* ([https://youtube.com/shorts/BU7CPE7h2T0](https://youtube.com/shorts/BU7CPE7h2T0)).
    - Short `09d47ac8`: *"Rick and Morty S01E01 Pilot Moment"* ([https://youtube.com/shorts/uDA5CZ6MyyE](https://youtube.com/shorts/uDA5CZ6MyyE)).
- **Autopilot Overview & Status Robustness (`api/autopilot_routes.py`)**:
  - Fixed `NameError: name 'meta' is not defined` in `get_autopilot_status` by properly extracting `meta` and `req` dictionaries from each short item.
  - Verified daemon execution root alignment: `ssf-api` correctly runs with repository root as working directory to match the primary SQLite database path `storage/shorts_factory.db`.
- **Automated Verification**:
  - 104 backend tests passing across metadata generation, auto-scheduler, and publishing pipelines.
  - Live AI metadata test verified: generated rich title `"Rick Wants to Blow Up Earth Just So Morty Can Get a Girlfriend?! 💀 #shorts"` with engaging 4-part description and tags.
  - Channel connection confirmed live: **Harsh Gaming** (`UCXOES5RakFJfs87nAKIn3Iw`).

## Unified Production Style Selector & Deduplication Refactor (2026-10-13)

- **Unified Style Card Matrix (`components/wizard.tsx`)**:
  - Replaced the disconnected "What kind of Short?" radio selector and separate "Production Style" dropdown with a single, unified interactive Style Card Matrix featuring:
    - 📖 **Full Episode Story Recap** (`episode_recap` layout, full narrative arc, muted source audio, karaoke captions)
    - 🚀 **Viral Hook Moments** (1.25x punch-in zooms, curiosity hook headline, dynamic ducking)
    - 🎭 **Dramatic Cinema Moments** (24fps cinema feel, deep ducking, suspense/mystery pacing)
    - ⚡ **Anime Explainer Moments** (hyper-speed 260 WPM, 2.0s fast scene cuts)
    - 📦 **1-Click Omni-Production Pack** (multi-lingual batch generator)
    - 🛠️ **Custom / Classic Highlights** (manual framing and audio control)
  - Bound format selection directly to backend presets and narration tones in one click (`render_profile: 'episode_recap'`, `tone: 'anime_recap'`).
- **Context-Sensitive Option Disclosure (`components/wizard.tsx`)**:
  - Dynamically renders only relevant configuration fields for the active style:
    - **Story Recap**: Displays Target Duration (s) with quick chips (45s, 60s, 75s, 90s), Skip Intro (s), and Skip Outro (s). Completely hides irrelevant candidate count and min/max duration fields.
    - **Highlight Moments**: Displays Candidate Count, Min/Max Duration, and Skip Intro/Outro.
    - **Omni-Pack**: Displays batch matrix toggles, duration, skip intro/outro, and dual Hindi/English voice selectors.
- **Redundancy & Duplication Elimination (`components/generate-config.tsx`)**:
  - Added `showProductionStyle` prop to `PanelProps` and `GenerateConfigFields` (defaulting to `true` for backwards-compatibility with `/batches`).
  - Wizard Step 2 passes `showProductionStyle={false}`, completely eliminating the duplicate "Episode Recap" dropdown and preventing confusing conflicting options.
- **Verification**:
  - Full Next.js production build (`pnpm --filter web build`) passing with zero errors.
  - Python backend unit tests passing (83 passed).

## Unified Service Automation & Process Management (2026-10-13)

- **Unified Runner Scripts (`scripts/start-all.sh`, `scripts/stop-all.sh`, `scripts/status.sh`, `scripts/dev.sh`)**:
  - `scripts/start-all.sh`: Launches `ssf-api` (FastAPI backend on port 8750), `ssf-worker` (persistent queue runner), and Next.js Web UI (`pnpm web` on port 3000) as background daemons with automated health polling.
  - `scripts/stop-all.sh`: Gracefully shuts down all services using PID files and fallback process/port detection.
  - `scripts/status.sh`: Real-time health, PID tracking, and port status display.
  - `scripts/dev.sh`: Single-terminal interactive runner streaming all 3 processes with clean Ctrl+C trap termination.
- **NPM / PNPM Automation (`package.json`)**:
  - Added `pnpm start:all`, `pnpm stop:all`, `pnpm status`, `pnpm dev:all`, `pnpm api`, and `pnpm worker`.
- **YouTube Scheduled Publishing Stuck Processing Fix (`youtube/schedule.py`, `worker/main.py`, `youtube/service.py`)**:
  - Added `ScheduleRepository.recover_stale_processing()` to detect and recover orphaned schedules left in `processing` by process restarts, transitioning them to `retry_wait`.
  - Wired automated recovery into `poll_schedules_once()`.
  - Updated `handle_schedule_upload()` to allow resuming in-flight uploads when `schedule['state'] == 'processing'` without illegal state transition crashes.
  - Updated `due_for_verify()` to immediately verify on the first attempt when `scheduled_at_utc <= now`.
  - Successfully recovered and published the 9:30 AM Short: *"Rick and Morty Pilot Recap: The Secret Hidden Inside"* ([https://youtube.com/shorts/zOcv3onWSAI](https://youtube.com/shorts/zOcv3onWSAI)).
- **Audio/Video Tail Alignment & Pacing Fix (`pipeline/shorts.py`, `narration/timing.py`, `tts/engine.py`, `narration/generate.py`)**:
  - Eliminated the 2–3s awkward tail silence gap where voiceover completed before video end.
  - Reduced `_get_effective_recap_duration()` tail buffer from 1.8s down to 0.4s (ideal audio decay margin).
  - Reduced `apply_timing()` artificial end buffer from 1.0–2.5s down to 0.2–0.5s so speech spans the video timeline.
  - Increased `_synthesize_segmented_piper()` pause ceiling from 0.18s to 0.30s to prevent premature speech bunching.
  - Increased `target_word_budget()` ratio from 90% to 95% of window duration.
- **Active daemons**:
  - `ssf-api` (:8750), `ssf-worker`, and Next.js dev server (:3000) started and verified active.

## Universal Autopilot Review Routing & Centralized Release Workflow (2026-10-13)

- **Backend Review Queue Inclusion & Rejection Lifecycle (`api/autopilot_routes.py`)**:
  - Upgraded `get_review_queue()` to use a single-query SQLite filter retrieving `s.status = 'completed'` AND `s.output_path IS NOT NULL`, excluding shorts with active/published schedules (`youtube_schedule.state IN ('scheduled', 'processing', 'retry_wait', 'awaiting_publish', 'published')`) or completed uploads (`youtube_upload.status IN ('uploaded', 'published')`).
  - Filter excludes explicitly rejected shorts (`meta.review.status == 'rejected'`).
  - Verifies physical file existence on disk (`Path(output_path).is_file()`), ensuring missing/purged media are skipped cleanly.
  - `reject_short()` records rejection reason and timestamp in `meta.review`, removing the short from the review queue while preserving local media until storage reclamation or manual deletion.
  - `approve_and_schedule_short()` approves rich SEO metadata and automatically registers the short into the YouTube publishing schedule according to creator cadence.
- **Project Wizard Seamless Navigation (`apps/web/src/components/wizard.tsx`)**:
  - Automatically navigates to `/autopilot` upon rendering completion (`router.push('/autopilot')`).
  - Step 6 displays `"🚀 Review in Autopilot Hub ({count} ready) →"`.
  - Step 7 displays a prominent banner explaining the centralized review hub and provides a direct `"🚀 Review & Schedule in Autopilot →"` action.
  - Project overview table displays `"Review in Autopilot →"` for completed unreviewed shorts.
- **Cross-App Autopilot Links (`apps/web/src/app/shorts/page.tsx`, `apps/web/src/app/batches/[id]/client.tsx`, `apps/web/src/app/autopilot/client.tsx`)**:
  - The "Awaiting review" toolbar in `/shorts` links directly to `/autopilot`.
  - Completed batches in `/batches/[id]` provide a 1-click `"🚀 Review in Autopilot →"` button.
  - Autopilot Hub cards offer video preview player, metadata editing modal, 1-click "Download ⤓", 1-click "Approve & Schedule", and "✕ Reject" with reason prompt modal.
  - Persistent Tab Review Experience: Approving and queuing a short into the schedule keeps you directly on the "Needs Review" tab so you can continue reviewing and approving remaining shorts without being switched away to the schedule tab.
- **Verification**:
  - 103 tests passing in targeted pytest suite (including `test_autopilot_review_pipeline.py`, `test_generation_config.py`, `test_template_routes.py`, `test_phase7_review_units.py`).
  - Next.js TypeScript typecheck (`pnpm --filter @ssf/web typecheck`) passing with 0 errors.

## Custom Background Framing & Template Compositor Engine (2026-10-12)

- **Database Migration & Storage Layout (`db/database.py`, `storage/layout.py`, `db/repos.py`)**:
  - Implemented SQLite migration 15 creating `background_templates` table storing template UUIDs, display names, media types (`image`, `video`, `gif`), storage paths, dimensions, alpha transparency flags, and default window coordinates (`1080×608` centered at `Y=656`). Bumped `LATEST_SCHEMA_VERSION = 15`.
  - Added `StorageLayout.templates_dir` (`storage/media/templates/`).
  - Added typed `BackgroundTemplate` model and `BackgroundTemplateRepository` (create, get, list, delete).
- **Template Upload & Management API (`api/template_routes.py`, `api/main.py`)**:
  - `POST /templates/upload`: Validates allowed extensions (`.png`, `.jpg`, `.jpeg`, `.webp`, `.gif`, `.mp4`, `.webm`), extracts dimensions/alpha via ffprobe, generates preview thumbnails, and persists to template storage.
  - `GET /templates`, `GET /templates/{id}`, `GET /templates/{id}/thumbnail`, `GET /templates/{id}/file`, `DELETE /templates/{id}`: Full CRUD and asset streaming endpoints. Mounted in `api/main.py`.
- **FFmpeg Compositor Engine (`render/layouts.py`, `render/vertical.py`, `render/profile.py`)**:
  - Registered `LayoutName.CUSTOM_TEMPLATE = "custom_template"`.
  - Implemented Smart Layering: Transparent cutout frames (alpha PNG) sit over the episode video (`[base][fg]overlay=...[mid]; [mid][frame]overlay=0:0[v]`); solid media sit under (`[bg][fg]overlay=...[v]`).
  - Looping input support: `-stream_loop -1` for looping video/GIF assets, `-loop 1` for static images.
  - Dynamic audio index calculation (`audio_idx`) preventing stream desync when an additional media asset is bound to the FFmpeg filter graph.
- **Pipeline & Generation Config Integration (`generation.py`, `config.py`, `pipeline/shorts.py`)**:
  - Added `bg_template_id`, `bg_window_x`, `bg_window_y`, `bg_window_w`, `bg_window_h` to `GenerationConfig` and `Settings`.
  - Updated `_h_render` to resolve template from database, populate `RenderConfig`, and automatically invalidate render fingerprints when template or coordinates change.
- **Creator Web UI (`apps/web/src/components/generate-config.tsx`)**:
  - Added `🎨 Custom Frame Template` to framing options with live 9:16 wireframe preview mockup.
  - Implemented `CustomTemplateManager` with gallery card selector, 1-click drag-and-drop uploader, and interactive cutout window placement sliders (X, Y, W, H) with quick presets.
- **Verification**:
  - 54 unit tests passing (`test_template_routes.py`, `test_production_style.py`, `test_generation_config.py`).
  - Frontend TypeScript typecheck (`pnpm --filter @ssf/web typecheck`) passing with 0 errors.

## High-Retention Psychological Storytelling Archetypes & Dramatic Director (2026-10-12)

- **Psychological Storytelling Archetypes (`karma-downfall-v1.md`, `suspense-mystery-v1.md`)**:
  - Implemented 5-beat emotional arc prompt `karma-downfall-v1.md` (Hubris Hook $\rightarrow$ Forbidden Advantage $\rightarrow$ Greed Escalation $\rightarrow$ Chaotic Karma Payoff $\rightarrow$ Seamless Loop Bridge) targeting viewer schadenfreude and moral satisfaction.
  - Implemented 5-beat investigation arc prompt `suspense-mystery-v1.md` (Concealed Truth Hook $\rightarrow$ Deceptive Surface Illusion $\rightarrow$ Creeping Clues $\rightarrow$ Shocking Revelation Payoff $\rightarrow$ Seamless Loop Bridge) maximizing curiosity gaps.
  - Added prompt constants `KARMA_DOWNFALL_PROMPT_PATH` and `SUSPENSE_MYSTERY_PROMPT_PATH` in `ai.registry`.
  - Dynamically routed tones `karma_downfall`, `karma`, `downfall`, `greed_karma`, `hubris`, and `suspense_mystery`, `suspense`, `mystery`, `dark_secret` across `narration.generate` and `ai.routed_narration`.
- **Beat-Responsive Visual Director & Multi-Tier Punch-Ins (`semantic_matcher.py`, `profile.py`)**:
  - Semantic matcher staggers punch-in zoom scaling to match narrative tension: `1.25x` on Hook and Payoff beats, `1.15x` on middle action beats, and `1.05x` for seamless loop ending.
  - Registered `story_drama` render profile in `shorts_factory.render.profile` (24fps cinema grading, 165 WPM dramatic pacing, 0.4s pauses).
- **Dynamic Audio Punctuation & Sidechain Ducking (`pipeline/shorts.py`)**:
  - When dramatic styles or tones are detected, audio pipeline triggers aggressive sidechain ducking (`ducking_threshold=0.06`, `ducking_ratio=6.0`, `attack=12ms`, `release=200ms`), preserving voiceover intelligibility over heavy cinematic music beds and punchy musical surges during speech pauses.
- **Creator UI Story Archetype Chips & Cleaned Style Dropdown (`apps/web/src/components/generate-config.tsx`)**:
  - Added interactive archetype chips: 🚀 Viral Hook, ⚖️ Karma & Downfall, 🕵️ Suspense & Mystery, 📖 Story Recap, and ⚡ High Energy with helper descriptions and profile options.
  - Filtered out 5 redundant layout presets (`default_shorts`, `captioned_shorts`, `clean_shorts`, `reference_matched`, `production_shorts`) from the Style dropdown to avoid confusing creators who choose framing directly in the Framing Strategy selector below.
- **Verification**:
  - Added 3 unit tests in `backend/tests/test_production_style.py`; all 20 tests passing.
  - Next.js typecheck (`pnpm --filter @ssf/web typecheck`) passing with 0 errors.

## Storage Management, Artifact Cleanup Utility & Project Deletion Controls (2026-10-12)

- **Storage Management & Artifact Cleanup Backend**:
  - Implemented `GET /storage/stats` in `shorts_factory.api.storage_routes` reporting disk usage, per-category breakdown (`sources`, `renders`, `narration`, `analysis`, `temp_and_scratch`), and reclaimable uploaded shorts.
  - Implemented `POST /storage/clean` supporting clearing temporary processing scratch files and reclaiming local `.mp4` video files for shorts safely published to YouTube. Sets `shorts.output_path = NULL` while preserving all database records, thumbnail assets, and YouTube links.
  - Added Pydantic schemas in `shorts_factory.api.schemas`: `StorageCategoryStats`, `StorageStatsResponse`, `StorageCleanRequest`, and `StorageCleanResponse`.
- **Project Deletion Safety & Force Controls**:
  - Resolved SQLite foreign key constraint integrity crashes by cascading un-cascaded `youtube_schedule` and `youtube_upload` rows in `ProjectRepository.delete()`.
  - Added `force: bool = False` query parameter to `DELETE /projects/{id}`. Blocks deletion if published YouTube uploads exist unless `force=true` is explicitly passed.
  - Extracted reusable `ConfirmProjectDelete` modal in `apps/web/src/components/confirm-delete-modal.tsx` with dedicated safety callout and confirmation checkbox for force deletion of projects with published uploads.
  - Integrated Project Workspace Header controls (Rename and Delete Project with redirect) directly into `apps/web/src/components/wizard.tsx`.
- **Storage Management Frontend UI**:
  - Added interactive `StorageManagerCard` in `apps/web/src/app/settings/page.tsx` displaying system disk gauge, category table, 1-click "Clean temporary scratch files", and 1-click "Reclaim uploaded shorts".
- **Verification**:
  - 3 unit/integration tests in `backend/tests/test_storage_routes.py` passing with 100% success.
  - 27 project management tests in `backend/tests/test_project_management.py` passing (including `test_delete_with_published_content_allowed_when_forced`).
  - Next.js typecheck (`pnpm --filter @ssf/web typecheck`) passing with 0 errors.

- **Automated YouTube Discussion Thread Insertion**:
  - Implemented `post_comment_thread(access_token, video_id, text)` on `YouTubeClient` protocol, `GoogleYouTubeClient` (`POST https://www.googleapis.com/youtube/v3/commentThreads?part=snippet`), and `FakeYouTubeClient`.
  - Added `post_pinned_comment(video_id, text)` to `YouTubeUploadService`.
  - Automatically posts the discussion prompt comment immediately following video upload in `handle_upload` and following scheduled video publishing in `_do_schedule_upload`.
  - Fail-safe execution: comment failures are isolated via `contextlib.suppress(Exception)` so they never interrupt video upload success or record integrity.
- **REST API Endpoints & Schemas**:
  - Added `pinned_comment: str | None = None` to `YouTubeUploadCreate`, `YouTubeScheduleCreate`, `MetadataResponse`, and `MetadataUpdateRequest`.
  - Exposed `POST /shorts/{short_id}/youtube/comment` to manually post or update comment threads under published live Shorts.
  - Updated `PUT /shorts/{short_id}/metadata` and `GET /shorts/{short_id}/metadata` to support viewing and editing pinned debate prompts alongside title and description.
- **Frontend Creator Controls**:
  - Added "Pinned Comment (Debate Prompt)" textarea in Step 2 of Short workspace (`apps/web/src/app/shorts/[id]/client.tsx`).
  - Added 1-click "💬 Post Comment to YouTube" button for uploaded Shorts.
  - Linked pinned comments into `uploadToYouTube()` and `submitSchedule()`.
- **Verification**:
  - 8 new unit and integration tests in `backend/tests/test_youtube_pinned_comment.py` passing with 100% success.
  - 93 existing YouTube pipeline and metadata builder tests passing with 0 regressions.
  - Frontend TypeScript typecheck (`pnpm web:typecheck`) passing with 0 errors.

## Project Workspace Refactor: Guided Flow as Default & Legacy Screen Removal (2026-10-12)

- **Guided "Create a Short" Flow Now Opens by Default on `/projects/[id]`**:
  - Updated [`apps/web/src/app/projects/[id]/page.tsx`](file:///home/web-lp-044/Documents/youtube-shorts-factory/apps/web/src/app/projects/[id]/page.tsx) to directly render the [`Wizard`](file:///home/web-lp-044/Documents/youtube-shorts-factory/apps/web/src/components/wizard.tsx) component with smart project overview (existing videos and shorts list, plus a 1-click "New Short — Upload Video" action).
  - Configured [`apps/web/src/app/projects/[id]/create/page.tsx`](file:///home/web-lp-044/Documents/youtube-shorts-factory/apps/web/src/app/projects/[id]/create/page.tsx) to redirect cleanly to `/projects/[id]` to consolidate navigation into a single unified route.
  - Replaced the "Advanced workspace" self-referential header link in [`apps/web/src/components/wizard.tsx`](file:///home/web-lp-044/Documents/youtube-shorts-factory/apps/web/src/components/wizard.tsx) with a clean "← All projects" navigation button linking back to `/projects`.
  - Updated project card actions in [`apps/web/src/app/projects/page.tsx`](file:///home/web-lp-044/Documents/youtube-shorts-factory/apps/web/src/app/projects/page.tsx) from "Open workspace" to "Open project".
- **Cleaned Up Obsolete Screens and Modals**:
  - Deleted legacy `ProjectDetailClient` (`apps/web/src/app/projects/[id]/client.tsx`, 1,293 lines).
  - Deleted unused `ProductionPackModal` (`apps/web/src/components/production-pack-modal.tsx`, 361 lines).
  - Removed obsolete `GenerateShortModal`, `ModalProps`, and `RecapSettings` from [`apps/web/src/components/generate-config.tsx`](file:///home/web-lp-044/Documents/youtube-shorts-factory/apps/web/src/components/generate-config.tsx).
  - Removed unused `SubtitlePickerModal` from [`apps/web/src/components/subtitle-picker.tsx`](file:///home/web-lp-044/Documents/youtube-shorts-factory/apps/web/src/components/subtitle-picker.tsx).
- **Verification**:
  - Next.js type-check (`pnpm web:typecheck`) and production build (`pnpm web:build`) passing with 0 errors.
  - All 4 backend unit tests passing.
  - Development servers (`ssf-api` on `:8750`, `ssf-worker`, and Next.js dev server on `:3000`) live and healthy.



- **Replaced Autonomous Folder-Scanning with Creator-Controlled Review Flow**:
  - Deprecated autonomous unreviewed video creation on episode analysis hooks in `pipeline/stages.py`, ensuring only intentional creator-initiated renders occur.
  - Replaced the folder-scanning setup wizard with a cross-project **Global Review & Auto-Publisher Release Hub** at `/autopilot`.
- **Cross-Project 3-Tab Release Pipeline (`apps/web/src/app/autopilot/client.tsx`)**:
  - **Tab 1: 📋 Needs Review**: Cross-project aggregation of all completed, unreviewed Shorts. Features HTML5 video player preview, metadata chips, Hook/Payoff display, editable metadata modal (Title, Description, Tags, Pinned Comment, YouTube Privacy), and 1-click **✓ Approve & Queue (Daily 3)** and **✕ Reject** buttons.
  - **Tab 2: 📅 Publishing Schedule (3/day)**: Displays all approved shorts queued in chronological release order, scheduled dates/times, **⚡ Publish Now** button for immediate upload, and Cadence Settings modal (Daily Target: 3, Slots: `09:30, 14:30, 19:30`, Timezone: `Asia/Kolkata`).
  - **Tab 3: ✅ Uploaded to YouTube**: Displays all published shorts with clickable links to YouTube Shorts (`https://youtube.com/shorts/{youtube_video_id}`) and a **🗑️ Delete Local File** button with confirmation modal to safely reclaim disk storage.
- **Backend API & Deletion Infrastructure (`backend/src/shorts_factory/api/autopilot_routes.py`, `backend/src/shorts_factory/db/repos.py`)**:
  - Added `GET /autopilot/overview`, `GET /autopilot/review-queue`, `POST /autopilot/review-queue/{id}/approve`, `POST /autopilot/review-queue/{id}/reject`.
  - Added `GET /autopilot/schedule-queue`, `POST /autopilot/schedule-queue/{id}/publish-now`, `GET /autopilot/uploaded`.
  - Added `DELETE /autopilot/shorts/{id}` and `DELETE /shorts/{id}` with complete cascading foreign key cleanup across `youtube_schedule`, `youtube_upload`, and `shorts`.
  - Added `GET /autopilot/config` and `PUT /autopilot/config` for runtime cadence management.
- **Auto-Filled High-CTR Entertainment Metadata & Placeholder Elimination (`metadata_builder.py`, `autopilot_routes.py`)**:
  - Eliminated all random names and placeholder fallbacks (e.g. `Short 123`, `Short #...`, `Episode #00d343`).
  - Implemented `is_placeholder_title()` detecting empty strings, generic labels, and raw hex hashes.
  - Implemented `generate_clean_entertainment_title()` extracting punchy headline snippets from hook/payoff and pairing them with format badge, series attribution, and `#shorts` tag within the 100-character YouTube limit.
  - Implemented `enrich_short_metadata()` to auto-populate high-converting Title, structured Description, keyword Tags, Pinned Comment, and strictly enforce YouTube Category 24 (`Entertainment`).
  - Enriched metadata is persisted to `shorts.meta_json` so subsequent page views and queries are instant.
  - Review queue immediately renders the auto-filled metadata, description teaser, tag chips, pinned comment, and `🎭 Entertainment (24)` badge.
  - "Edit Metadata" modal pre-fills all fields and clearly displays Category: Entertainment (ID: 24).
  - Approving or publishing directly enforces Category 24 and proper entertainment metadata.
- **Verification**:
  - 16 tests in `test_autopilot_metadata_enrichment.py`, `test_autopilot_review_pipeline.py`, `test_autopilot_api.py`, and `test_autopilot.py` passing.
  - 1,223 total backend tests passing.
  - Next.js frontend TypeScript typecheck and production build passing with 0 errors.

## High-Retention Viral Hook Video Style & Entertainment Publishing Category (2026-10-11)

- **New Dedicated Viral Hook Video Preset & Prompt** (`backend/src/shorts_factory/ai/prompts/moment-narration/viral-hook-v1.md`, `backend/src/shorts_factory/ai/registry.py`):
  - Created versioned prompt `moment-narration/viral-hook-v1.md` enforcing the 4 psychological hook archetypes on Segment 1 (Curiosity Gap, Contrarian Shock, In Medias Res, Direct Challenge) with strict 10–18 word sub-2.5-second delivery.
  - Requires on-screen text hook headlines for mobile viewers watching on mute.
  - Preserves 100% backward compatibility with existing narration prompts (`generate-v3.md`, `anime-recap-v1.md`).
- **Dynamic Prompt Selection & Render Profile** (`backend/src/shorts_factory/narration/generate.py`, `backend/src/shorts_factory/ai/routed_narration.py`, `backend/src/shorts_factory/render/profile.py`, `backend/src/shorts_factory/render/production_style.py`):
  - Updated narration generators to route `viral_hook` tones/methods to `VIRAL_HOOK_PROMPT_PATH` with target 165–175 WPM pacing.
  - Registered `viral_hook` render profile with 1.25x punch-in zoom, safe-zone captions, and dynamic audio sidechain ducking.
- **Sticky Top Text-Hook Banner for Silent Viewers** (`backend/src/shorts_factory/subtitles/ass.py`, `backend/src/shorts_factory/subtitles/service.py`, `backend/src/shorts_factory/pipeline/shorts.py`):
  - Added dedicated `HookBanner` ASS style (bold yellow with thick black outline, top-center Alignment 8, safe-zone MarginV) rendered during 0.0s–2.5s on Layer 1.
  - Automatically extracts 4–6 word headline from the hook segment, stopping mobile users scrolling with sound muted without colliding with spoken subtitles.
- **Dynamic Visual Pacing & Multi-Tier Punch-ins** (`backend/src/shorts_factory/director/semantic_matcher.py`):
  - Implemented dynamic zoom punch-in scaling (`1.25x` on Hook, `1.20x` on Payoff, `1.10x` on alternating action shots) ensuring visual pattern interrupts every 2.0–2.8 seconds to eliminate mid-video retention decay.
- **Infinite Seamless Loop Engine** (`backend/src/shorts_factory/ai/prompts/moment-narration/viral-hook-v1.md`):
  - Added mandatory grammatical loop connector rules to `viral-hook-v1.md` forbidding generic endings and requiring final segment to flow directly back into the opening hook upon video replay, boosting Average Percentage Viewed (APV) above 100%.
- **YouTube Automatic Publishing Category: Entertainment** (`backend/src/shorts_factory/config.py`, `backend/src/shorts_factory/youtube/model.py`, `backend/src/shorts_factory/youtube/metadata_builder.py`, `.env`, `.env.example`):
  - Updated default YouTube video category across the entire platform from legacy `22` (People & Blogs) to `24` (Entertainment) for all automatic uploads, schedules, and metadata generation.
- **On-Screen Episodic Series Badging** (`backend/src/shorts_factory/subtitles/ass.py`, `backend/src/shorts_factory/pipeline/shorts.py`):
  - Added `SeriesBadge` ASS style (compact translucent pill at top-left `\an7`) showing `[EP 16]` or `[PART 1]` throughout the video to give binge-watching context.
  - Automatically parses episode numbers from source filenames or short requirements.
- **Comment Ignition & Pinned Comment Engine** (`backend/src/shorts_factory/youtube/metadata_builder.py`, `backend/src/shorts_factory/youtube/model.py`):
  - Built `generate_pinned_comment()` creating high-engagement debate prompts in `UploadMetadata.pinned_comment` to boost comment drawer dwell time and loop APV.
  - Added `related_video_id` support for YouTube Shorts deep-linking.
- **Background Music (BGM) Mixing with Dynamic Ducking** (`backend/src/shorts_factory/audio/mix.py`, `backend/src/shorts_factory/pipeline/shorts.py`, `backend/src/shorts_factory/render/profile.py`):
  - Implemented 3-input audio composition in `compose_audio` with `bgm_volume` level controls and dual-channel sidechain compression ducking both source bed audio and background music under voiceover narration.

## Autonomous Folder-to-Channel Autopilot & Smart Publishing (2026-10-11)

- **Phase 1: Multi-Type Recipe Generator & Autonomous Scanner** (`backend/src/shorts_factory/autopilot/`):
  - Created `scan_episodes_directory` discovering `.mp4`, `.mkv`, `.mov`, `.ts`, `.avi`, `.webm` files with natural numerical sorting (e.g. `Ep 1`, `Ep 2`, `Ep 10`), ffprobe duration checks, and total output estimation.
  - Added embedded & sidecar subtitle track inspection during directory scanning (`detect_subtitles_for_file`, `match_subtitle_track`).
  - Implemented `build_episode_short_specs` generating tailored Short types:
    - **Narrated Hindi Story Recap** (75s, Pratham voice, Devanagari subtitles, fast 1.25x pacing, loudness mastering).
    - **Narrated English Story Recap** (75s, Ryan voice, English yellow karaoke subtitles).
    - **Real Exciting Episode Clips (Original Audio - No Voiceover)**: 30–60s raw peak-action, hilarious comedy, or dramatic climax scenes with original audio + styled subtitles.
    - **Dialogue Punchlines**: Short punchy character one-liners.
  - Implemented `AutopilotOrchestrator` managing sequential state machine, project registration, and automatic subtitle selection configuration (fast-path transcript extraction bypassing Whisper ASR).
- **Phase 2: Daily Target Scheduler & Offline Catch-Up Engine** (`backend/src/shorts_factory/youtube/auto_scheduler.py`):
  - Created `PublishingSlotConfig` for daily target configuration (default 3/day), peak slot hours (09:30, 14:30, 19:30), timezone awareness, and deterministic organic jitter (+/- 15 mins).
  - Implemented `interleave_shorts_by_type_or_lang` for multi-bucket round-robin scheduling alternating Hindi recaps, English recaps, and original action clips.
  - Built `allocate_publishing_plan` mapping shorts to consecutive calendar slots with canonical UTC ISO timestamps and YouTube `status.publishAt` scheduling.
  - Built `check_and_execute_daily_catchup` offline server resiliency engine: verifies today's quota against the daily target upon server startup/poll and immediately triggers missing daily uploads sequentially with safe spacing (e.g. if server is turned on at 11:00 PM).
- **Phase 3: Autopilot API Endpoints & Ingestion Integration** (`backend/src/shorts_factory/api/autopilot_routes.py`, `backend/src/shorts_factory/autopilot/orchestrator.py`, `backend/src/shorts_factory/pipeline/stages.py`):
  - Created `POST /autopilot/scan` verifying episode folder paths, probing subtitle tracks, and computing total output estimates.
  - Created `POST /autopilot/start` initializing autopilot project, registering episode sources with resolved subtitle preferences, and immediately enqueuing the 5-stage analysis pipeline (`source.validate` → `source.metadata` → `audio.extract` → `transcribe` → `scene.detect`).
  - Added `on_episode_analysis_completed` hook in `scene.detect` stage to automatically parse transcripts/scenes and generate/enqueue the chosen Shorts (Hindi/English story recaps, action/comedy clips) for sequential rendering.
  - Created `GET /autopilot/status` providing real-time pipeline execution status and counts.
  - Created `POST /autopilot/catchup` triggering daily quota deficit evaluation and sequential catch-up uploads.
  - Created `GET /autopilot/calendar` generating multi-day publishing schedule view.
- **Phase 4: Autonomous Folder-to-Channel Dashboard UI** (`apps/web/src/app/autopilot/`):
  - Built full-featured Autopilot Web UI (`/autopilot`):
    - Multi-step wizard: directory scanner with instant file discovery, duration summary, output estimation, and **Transcript Source & Subtitle Track Preference** selector (`⭐ English Subtitles`, `Hindi Subtitles`, `First Available Subtitle Track`, `Force Faster-Whisper ASR`).
    - Episode list table with real-time detected subtitle track badges and active fast-path indicators (`⚡ Fast Subtitle` vs `🎙️ Whisper ASR`).
    - Channel recipe builder with intro/outro theme trimmers ($90\text{s}$/$30\text{s}$), and multi-type Short checkboxes (Hindi/English story recaps, raw exciting action clips, comedy moments, punchlines).
    - Smart Publishing Engine controls: daily target selector ($3\text{ Shorts/day}$), peak viewing hour slots ($09:30, 14:30, 19:30 \pm 15\text{m}$ jitter), timezone, playlist ID, and offline cloud scheduling notice.
    - Live Pipeline Monitor: progress bar, active episode name, generated Shorts count, and scheduled slots.
    - 14-day publication calendar: visual day cards showing slot times, titles, and publication states.
    - Added `⚡ Daily Catch-Up Check` action button for on-demand offline quota fulfillment.
- **Phase 5: Automated YouTube SEO Metadata Builder & Rich Title/Description Generator** (`backend/src/shorts_factory/youtube/metadata_builder.py`, `backend/src/shorts_factory/youtube/auto_scheduler.py`, `backend/src/shorts_factory/autopilot/orchestrator.py`, `backend/src/shorts_factory/api/youtube_routes.py`):
  - Created `clean_series_title` to clean noisy video filenames (e.g. `Avengers Assemble S01E16 [RareToonsIndia].mkv` → `Avengers Assemble S01E16`, stripping release group tags, quality brackets, and codec noise).
  - Built `build_youtube_upload_metadata` generating tailored, SEO-optimized YouTube titles (e.g. `[Hindi Recap] Avengers Assemble S01E16 #shorts`, `[Story Explainer] Avengers Assemble S01E16 #shorts`, `[Action Climax #1]...`), structured descriptions with hook, scene breakdown, series attribution, audio language badge, and topic hashtags, plus up to 20 relevant keyword tags.
  - Resolved metadata priority across all endpoints (`schedule_slots`, `check_and_execute_daily_catchup`, `POST /shorts/{id}/youtube/upload`, `POST /shorts/{id}/youtube/schedule`) eliminating raw placeholder fallback titles (such as `Short #41925d83 #shorts` or generic `#shorts #anime #viral`).
  - Added unit test suite in `backend/tests/test_youtube_metadata_builder.py`.
- **Phase 6: Server Restart Persistence, Live Render Step Tracking & English Metadata Enforcement** (`backend/`, `apps/web/`):
  - **Server Restart Recovery & History Deduplication**:
    - `get_autopilot_status` automatically queries SQLite if the in-memory cache is empty (e.g., following an API/worker server restart on "Day 2"), recovering the project ID, episode scan list, rendered shorts, and queue status (`is_resumed_from_db: True`).
    - `scan_episodes_directory` inspects `source_videos` and `shorts` records in SQLite, tagging already-created files (`already_processed: true`, `existing_shorts_types`, `existing_shorts_count`) and discounting completed shorts from the output estimate.
    - `orchestrator.py` checks existing short types per source video (`hindi_recap`, `english_recap`, `action_clip`, `comedy_clip`) and skips re-generating duplicates.
  - **Live Step Indicators & Rendering Queue in Web UI**:
    - Overhauled Autopilot Live Monitor: added 6-stat live metrics with dedicated `🎬 Rendering (In Process)` card, dynamic pipeline step tracker, and active render banner.
    - Added `Generated Shorts & Render Queue` table with live stage statuses (`⏳ Rendering (stage)`, `✓ Completed`, `⏳ In Queue`), and direct preview/download links.
    - Polling interval dynamically speeds up to 3s during active rendering or queued work.
  - **Universal English YouTube Publishing Metadata**:
    - Guaranteed English title, description, and tags across both Autopilot and manual upload/schedule flows, even when video narration and subtitles are in Hindi.
    - Added non-Latin script detection and ASCII Latin translation fallbacks in `metadata_builder.py`.
    - Configured AI prompt `youtube-metadata-generate` v1 and `pipeline/shorts.py` to strictly produce English copy (`language="en"`).





- **Anime Story Explainer / Full Episode Recap Prompt Engine** (`backend/src/shorts_factory/ai/prompts/moment-narration/anime-recap-v1.md`, `backend/src/shorts_factory/ai/registry.py`, `backend/src/shorts_factory/narration/generate.py`):
  - Created `anime-recap-v1.md` prompt specialized for chronological, scene-by-scene cause-and-effect story explainer narrations (350–450 words) matching high-retention cartoon/anime recaps (like benchmark `1.mp4`).
  - Auto-routed `generate_narration` to `anime-recap-v1.md` when processing episode recaps or when tone is set to `anime_recap` / `story_explainer`.
- **High-Speed TTS Pacing & Zero-Gap Voice Delivery** (`backend/src/shorts_factory/pipeline/shorts.py`, `backend/src/shorts_factory/render/production_style.py`):
  - Added ultra-fast speech profile for recaps: `length_scale: 0.80` (~1.25x speed / 260–300 WPM) and minimized inter-sentence pause padding to `0.08s` (from `0.20s`).
- **Karaoke Word-by-Word Highlighting & Bottom-Bar Safe-Zone Placement** (`backend/src/shorts_factory/subtitles/ass.py`, `backend/src/shorts_factory/subtitles/model.py`, `backend/src/shorts_factory/config.py`, `backend/src/shorts_factory/pipeline/shorts.py`):
  - Implemented dynamic ASS word karaoke generator: emits sub-second dialogue events highlighting active spoken words in bright yellow (`#FFE600`) over crisp white text (`#FFFFFF`) with dark outline.
  - Added `position: "bottom-bar"` to place subtitles centered squarely inside the bottom Gaussian-blurred bar (`Y ≈ 1040–1080px` on 1280h canvas, ~11.5% margin), ensuring 100% of the centered anime footage remains completely visible and unblocked.
- **Broadcast Loudness Mastering (-11 LUFS, 1.0 LRA)** (`backend/src/shorts_factory/audio/mix.py`, `backend/src/shorts_factory/pipeline/shorts.py`):
  - Added FFmpeg `-af loudnorm=I=-11:LRA=1:TP=-1.5` filter to `MixConfig` and `compose_audio`, mastering finished audio to punchy, radio-ready mobile earphone standards.
- **VLM Scene Keyframe Semantic Indexer & Visual-Action Scene Matcher** (`backend/src/shorts_factory/vlm/scene_indexer.py`, `backend/src/shorts_factory/director/semantic_matcher.py`, `backend/src/shorts_factory/pipeline/shorts.py`):
  - Created `VLMSceneIndexer` extracting lightweight keyframe midpoints across detected scenes, analyzing visual events, character actions, emotional mood, and visual hook scores via Gemini Vision / VLM.
  - Caches `vlm_scene_index.json` under source artifacts for instant, zero-cost reuse across all Shorts created from that episode.
  - Enhanced `build_semantic_recap_director_plan` to match narration lines against both dialogue transcripts and VLM visual scene summaries, guaranteeing accurate video cuts even for non-verbal slapstick, chases, and gadget reveals.
  - Implemented zero-failure fallback (`build_fallback_scene_index`) when VLM is offline or disabled.
- **Registered `_ANIME_RECAP` Preset & Style Profile** (`backend/src/shorts_factory/render/profile.py`, `backend/src/shorts_factory/render/production_style.py`):
  - Registered `anime_recap` preset in renderer profile registry with `blurred_background` layout, bottom-bar captions, and ducked audio.

## YouTube Playlists Integration & Category-Aware Publishability Gate (2026-10-10)

- **Redesigned Short Studio & Publishing Flow with Auto-Synced Metadata & Single Regenerate Action** (`apps/web/src/app/shorts/[id]/client.tsx`):
  - Redesigned the Short Detail page into a clean, 3-step progressive workflow: (1) Quality & Review, (2) YouTube Metadata & SEO, (3) Publish to YouTube.
  - Unified all Title, Description, and Tags inputs with live character counters (`/100`, `/5000`) and tag chips preview. All edits are auto-synced live to the YouTube upload payload without requiring manual "Save Metadata" clicks first.
  - Added one-click **"✨ Generate with AI"** metadata drafting with active status spinner.
  - Consolidated confusing multiple regenerate actions into a single clean **"🔄 Regenerate Short"** button.
  - Added prominent **"✓ Published on YouTube"** success card with direct links to **"▶ Watch on YouTube Shorts"** and **"Open in YouTube Studio"**.
- **YouTube Upload Visibility Selector & Live Status Auto-Polling** (`apps/web/src/app/shorts/[id]/client.tsx`, `apps/web/src/app/youtube/page.tsx`, `backend/src/shorts_factory/config.py`):
  - Changed default YouTube upload visibility from `private` to `public`.
  - Added Visibility dropdown (`Public`, `Unlisted`, `Private`) in both the Short details page and YouTube hub.
  - Added live auto-polling so the frontend automatically refreshes every 2 seconds while uploads/thumbnails are processing and flips to a prominent **"✓ Published to YouTube"** card with direct Shorts & YouTube Studio links as soon as upload completes.
- **Vertical 9:16 Thumbnail Extraction for Shorts** (`backend/src/shorts_factory/pipeline/shorts.py`):
  - Updated thumbnail extraction to probe video orientation and preserve vertical 9:16 aspect ratio (720x1280) for vertical Shorts rather than forcing horizontal 16:9 crop.
- **YouTube Upload Schema & Forward Ref Resolution Fix** (`backend/src/shorts_factory/api/schemas.py`, `backend/src/shorts_factory/api/youtube_routes.py`, `backend/src/shorts_factory/youtube/service.py`):
  - Fixed `PydanticUserError` in FastAPI dependency resolver caused by unimported `PrivacyStatus` type in `schemas.py`, which had resulted in `HTTP 500` / `Failed to fetch` when clicking "Upload Now".
  - Passed `playlist_id` from upload request body through job queue to worker, automatically adding published videos to the user's selected YouTube playlist upon upload completion.
- **YouTube Resumable Upload Metadata Payload Fix** (`backend/src/shorts_factory/youtube/client.py`):
  - Fixed `start_resumable_upload` to serialize and send the full JSON `body` (`title`, `description`, `tags`, `categoryId`, `defaultLanguage`, `defaultAudioLanguage`, `privacyStatus`, `selfDeclaredMadeForKids`) instead of hardcoded empty `b"{}"` payload.
  - Fixes issue where uploaded YouTube videos appeared with title "unknown" and blank description.
- **YouTube Custom Thumbnail Endpoint URL Fix** (`backend/src/shorts_factory/youtube/client.py`):
  - Fixed `set_thumbnail` URL from invalid `thumbnails/{video_id}` (HTTP 404) to official Google YouTube Data API v3 endpoint `thumbnails/set?videoId={video_id}&uploadType=media`.
- **Dynamic Short Language & Audio Language Mapping** (`backend/src/shorts_factory/youtube/model.py`, `backend/src/shorts_factory/youtube/service.py`):
  - Added `defaultAudioLanguage` and dynamically set `defaultLanguage` + `defaultAudioLanguage` to match the Short's language (`"hi"` for Hindi Shorts, `"en"` for English Shorts).
- **YouTube Upload Route Request Body & Re-upload Support** (`backend/src/shorts_factory/api/schemas.py`, `backend/src/shorts_factory/api/youtube_routes.py`, `backend/src/shorts_factory/youtube/service.py`, `apps/web/src/app/youtube/page.tsx`, `apps/web/src/app/shorts/[id]/client.tsx`):
  - Added `YouTubeUploadCreate` Pydantic schema to parse JSON request body on `POST /shorts/{short_id}/youtube/upload`.
  - Added `force: bool` support to allow clean re-upload when a video has been deleted from YouTube.
  - Automatically pre-populate title, description, and tags from generated AI metadata in the YouTube hub upload form.

- **Gemini & AI Provider Rate-Limit Backoff & Retry** (`backend/src/shorts_factory/ai/providers.py`):
  - Added automatic HTTP 429 and 5xx exponential backoff retry loop (with random jitter across 4 attempts) in `_HttpProviderBase._post_json`.
  - Fixes parallel batch generation failures (`HTTP 429 Too Many Requests`) when generating 16 Shorts simultaneously against Gemini rate limits.
- **Pure Devanagari Hindi Subtitle Script Locking (Prevent Whisper Overwrite)** (`backend/src/shorts_factory/subtitles/timing.py`):
  - In `narration_words_from_audio()`, fixed subtitle text generation so that `TimedWord` text is strictly preserved from the authoritative `script.segments` rather than being overwritten with raw Faster-Whisper ASR tokens.
  - Prevents Whisper from substituting phonetically transcribed Romanized Hindi ("aa raha he") or Urdu/Arabic-like tokens onto Hindi Shorts, guaranteeing 100% authentic Devanagari Hindi (हिन्दी) typography and pure English subtitles.
- **Speech Rate & Natural Pacing Optimization** (`backend/src/shorts_factory/batch/pack.py`, `backend/src/shorts_factory/tts/engine.py`):
  - In `batch/pack.py`, configured tuned `speech_rate` across all pack formats (`1.12x` for Hindi moments and story recaps, `1.08x` for English moments and recaps, `1.15x` for promo teasers).
  - In `_synthesize_segmented_piper`, reduced inter-segment silence padding from `0.25–0.35s` to crisp, dynamic `0.10–0.18s` pauses for modern high-retention pacing.
- **Male Hindi Default Voice Selection & Descriptive Voice Labels** (`backend/src/shorts_factory/batch/pack.py`, `backend/src/shorts_factory/generation.py`, `apps/web/src/components/production-pack-modal.tsx`, `apps/web/src/components/wizard.tsx`):
  - Changed default Hindi voice from female (`hi_IN-priyamvada-medium`) to male (`hi_IN-pratham-medium`), with male `hi_IN-rohan-medium` as second priority.
  - Enhanced voice labeling across backend and frontend to include clear gender and language markers (`Pratham (Male, Hindi)`, `Rohan (Male, Hindi)`, `Priyamvada (Female, Hindi)`, `Ryan (Male, English - High Quality)`, `Lessac (Female, English)`).
  - Added Hindi and English voice selection dropdowns directly into Wizard Step 2 pack configuration.
- **YouTube OAuth Callback Resilience & Auto Keyfile Fallback** (`backend/src/shorts_factory/api/youtube_routes.py`, `backend/src/shorts_factory/youtube/keystore.py`, `backend/src/shorts_factory/config.py`, `apps/web/src/app/youtube/page.tsx`):
  - Fixed `TokenStoreError` when `SSF_YT_TOKEN_KEY` is empty/blank in `.env` by automatically cleaning empty string secrets and falling back to the auto-generated Fernet keyfile at `storage/secrets/youtube.key`.
  - Hardened `/youtube/callback` endpoint to handle optional parameters, catch all exceptions, and redirect to the frontend with clear error banners instead of throwing 500 pages.
- **Complete Database & Storage Purge**:
  - Wiped all stale projects, jobs, attempts, candidates, and media files, reinitializing a clean SQLite database at schema version 14.

## 1-Click Multi-Format Omni-Production Pack (2026-10-10)

- **1-Click Multi-Format Omni-Production Pack** (`backend/src/shorts_factory/batch/pack.py`, `backend/src/shorts_factory/batch/__init__.py`, `backend/src/shorts_factory/api/schemas.py`, `backend/src/shorts_factory/api/routes.py`):
  - Built unified multi-format production pack orchestrator creating up to 16 coordinated Shorts from a single video source in one click:
    - **5x Hindi Highlight Moments** (top-scored diverse highlight moments with Hindi script & Devanagari subtitles)
    - **5x English Highlight Moments** (top-scored diverse highlight moments with English script & styled word captions)
    - **1x Hindi Whole Episode Story Recap (75s)** (whole-episode narrative story arc in Hindi with muted source audio)
    - **1x English Whole Episode Story Recap (75s)** (whole-episode narrative story arc in English with muted source audio)
    - **2x Popular Dialogue Punchline Shorts** (highest dialogue-density windows with preserved original audio `0.85` and punchline captions)
    - **2x Promotional Teaser Shorts (20–30s)** (fast-paced high-motion cliffhangers with CTA hooks)
  - Creates typed `Short` records with custom `GenerationConfig`, links them under a unified `Batch` in the database, and atomically enqueues pipeline jobs on `JobQueue`.
  - Added `POST /sources/{source_id}/production-pack` API endpoint returning `ProductionPackResponse` with detailed breakdown.
- **Frontend Omni-Production Pack UI Modal & Action Button** (`apps/web/src/components/production-pack-modal.tsx`, `apps/web/src/app/projects/[id]/client.tsx`, `apps/web/src/app/batches/[id]/client.tsx`, `apps/web/src/components/ui.tsx`, `apps/web/src/components/wizard.tsx`):
  - Created `ProductionPackModal` with granular format toggles, quantity counters, language/voice selectors, timeline intro/outro trimming, and 9:16 interactive wireframe layout preview.
  - Added 3rd mode option (`📦 1-Click Omni-Production Pack`) in Creation Wizard Step 2 with full format customization and direct batch generation flow.
  - Added primary `📦 Omni-Production Pack (16 Shorts)` action button on analyzed source cards in the Project Workspace.
  - Enhanced Batch tracker table (`/batches/[id]`) with color-coded format badges (`🇮🇳 Hindi Moment`, `🇬🇧 English Moment`, `🇮🇳 Hindi Recap`, `🇬🇧 English Recap`, `💬 Dialogue`, `🎬 Teaser`).
  - Hardened all array mappings (`.map`, `.filter`, `.some`, `.every`) across [`wizard.tsx`](file:///home/web-lp-044/Documents/youtube-shorts-factory/apps/web/src/components/wizard.tsx), [`subtitle-picker.tsx`](file:///home/web-lp-044/Documents/youtube-shorts-factory/apps/web/src/components/subtitle-picker.tsx), and [`client.tsx`](file:///home/web-lp-044/Documents/youtube-shorts-factory/apps/web/src/app/projects/[id]/client.tsx) with strict `Array.isArray(...)` fallbacks, eliminating runtime `Cannot read properties of undefined (reading 'map')` crashes on page resume and in-flight polling states.
- **Automatic Caption Source Fallback & Sparse Dialogue Resilience** (`pipeline/shorts.py`, `subtitles/service.py`):
  - Added automatic fallback from `caption_source="narration"` to `"source"` in `_h_caption` when a Short has no synthesized voiceover (such as popular dialogue punchlines, promotional teasers, or shorts with `narration_preference="original_audio"`). Eliminates the `caption source is 'narration' but this short has no narration` failure.
  - Gracefully handles windows with sparse/zero spoken words in `ensure_captions()` by generating empty valid subtitle documents rather than raising a hard `CaptionError`, allowing videos to render cleanly.
- **Strict Target Language Enforcement & Translation Mandate** (`ai/prompts/moment-narration/generate-v3.md`, `narration/generate.py`, `pipeline/shorts.py`):
  - Updated narration prompt and requirements payload with explicit translation directives: narration and captions are strictly written in the target language (100% pure Devanagari Hindi for Hindi, and 100% natural English for English) regardless of whether source video audio/subtitles are Japanese, French, Spanish, or foreign dialogue.
  - Automatically activates `Noto Sans Devanagari` font whenever target language is Hindi (`hi`).
- **Enhanced Wizard Generation Failure Handling & Live State Tracking** (`apps/web/src/components/wizard.tsx`):
  - Changed `shortsMap` updater in `refreshShorts` to preserve previous entries across polling ticks, preventing transient dropouts from stalling auto-progression.
  - Added prominent failure alert banner on Step 6 Generate with a 1-click `Retry all failed` button and direct navigation to Review when successful shorts are ready.
- **Comprehensive Verification & Regression Suite** (`backend/tests/test_production_pack.py`):
  - Added unit and integration tests verifying 16-short suite creation, custom format counts, missing source handling, and state machine integrity. All 1,178 backend tests pass; `mypy --strict` (140 source files) clean; Next.js production build clean.

## Smart Reframing On-Demand Tracking & Centered Blurred Background Fallback (2026-10-10)

- **Smart Framing Fallback Fix** (`render/vertical.py`): In `_render_multi_shot`, changed the fallback layout for shots requesting `LayoutName.SMART` from `LayoutName.FULL_BLEED` to `LayoutName.CENTERED`. Prevents smart reframing requests from accidentally rendering as full bleed 9:16 crops when a reframing plan is unavailable.
- **On-Demand Vision Analysis** (`pipeline/shorts.py`): In `_smart_plan`, added automatic on-demand vision analysis (`run_vision_analysis` using OpenCV Haar cascades for face/person/motion tracking) when vision analysis was not pre-computed during candidate discovery. Enables real subject tracking for smart framing during Short rendering.
- **Director Shot Layout Honor** (`pipeline/shorts.py`): In `_h_render`, generalized `_resolve_shot_layout` so that each multi-shot director cut inherits the user's chosen framing layout (such as `smart`, `presentation`, `centered`), ensuring consistent composition across the full Short.
- **Unit & Pipeline Regression Tests** (`tests/test_generation_config.py`): Added `test_smart_framing_layout_and_fallback_to_centered`. Full backend suite passes (1,175 passed, 5 skipped); mypy --strict (139 files) + ruff clean; Next.js frontend build clean.

## Shorts Generation: Always-Visible Intro/Outro Skip, Framing Layout Preview, Audio/Video Duration Sync & Hindi Typography (2026-10-10)

- **Always-Visible Skip Intro & Skip Outro Controls** (`candidates/requirements.py`, `candidates/windows.py`, `pipeline/candidates.py`, `apps/web/src/components/generate-config.tsx`, `apps/web/src/components/wizard.tsx`, `apps/web/src/app/batches/page.tsx`):
  - Made `intro_skip_s` and `outro_skip_s` first-class fields on `ShortRequirements` and `WindowConfig`.
  - In `generate_windows()`, transcript segments and candidate sliding windows are deterministically filtered within `[eff_min_start, eff_max_end]`, preventing opening themes, title sequences, and ending credits from being sliced into candidate highlight moments.
  - Added always-visible `Skip intro (s)` and `Skip outro (s)` inputs alongside duration settings across Creation Wizard Step 2, Workspace Generation Modal, and Batches Creation UI.
- **Eliminated Trailing Silent Video for All Narrated Shorts** (`pipeline/shorts.py`, `audio/mix.py`):
  - Removed `candidate.generation_method != "episode_recap"` restriction from `_get_effective_recap_duration()` so that whenever synthesized narration audio (`tts_dur_s > 0`) is present on ANY Short, $T_{\text{effective}} = \min(\text{candidate.duration\_s}, T_{\text{audio}} + 1.8\text{s})$.
  - In `_h_render`, generalized multi-shot scaling across all director montage plans so shot cuts scale proportionally across $T_{\text{effective}}$ with 100% video coverage and a clean 1.8s outro visual buffer, eliminating non-voice dead silence at the end of Shorts (such as in Short `1948beef64bd48c2852e978f83dcf204`).
  - Added `apad=whole_dur={duration_s:.3f}` to audio mixing filter complex in `audio/mix.py` to ensure composite audio strictly matches duration without stream clipping.
- **Framing Options & Interactive 9:16 Visual Layout Preview** (`render/profile.py`, `config.py`, `generation.py`, `apps/web/src/components/generate-config.tsx`):
  - Expanded `render_framing` enum across backend and frontend (`centered`, `smart`, `full_bleed`, `presentation`, `top_bottom`, `blurred_background`).
  - Added `FramingPreview` 9:16 wireframe component in `generate-config.tsx` with live interactive visual representations of blurred background canvas, centered video insets, top/bottom bands, and caption safe-zones.
- **Hindi Font & Devanagari Typography Resolution** (`pipeline/shorts.py`):
  - In `ensure_captions`, when language is Hindi (`language.startswith("hi")`) and the default `DejaVu Sans` font is configured, the font family is automatically resolved to `Noto Sans Devanagari`, ensuring clean rendering of Hindi Devanagari script glyphs without missing boxes or fallback rendering issues.
- **Full Test & Build Verification** (`tests/test_candidates.py`, `tests/test_generation_config.py`):
  - Added unit test coverage for intro/outro window trimming and adaptive duration bounding across all short types. Full backend suite: 1,174 passed, 5 skipped; mypy --strict (139 files) + ruff clean; Next.js frontend build clean.

## RootLayout Hydration Mismatch Guard (2026-10-10)

- **Browser Extension Hydration Guard** (`apps/web/src/app/layout.tsx`): Added `suppressHydrationWarning` to `<html>` and `<body>` tags in `RootLayout`. Prevents Next.js / React 19 hydration mismatch console errors caused by third-party browser extensions (such as ColorZilla injecting `cz-shortcut-listen`, password managers, quick blox, or dark mode plugins) injecting attributes into root tags before React hydrates.

## Multilingual Subtitle Alignment & Strict Monotonic Caption Bounds (2026-10-10)

- **Strict Non-Overlapping Caption Ordering** (`subtitles/grouping.py`): Enforced monotonic non-decreasing start times and non-overlapping bounds across caption groups in `group_timed_words`. Fixes validation crashes (`caption cap-xxx overlaps or is unordered (starts X, previous ended Y)`) when acoustic Whisper word timestamps from continuous speech or multilingual TTS (such as Hindi Piper TTS) have minor inter-segment boundary overlaps.
- **Strict `max_duration_s` Ceiling on Caption Groups** (`subtitles/grouping.py`): Clamped both individual word timings and extended caption blocks to `start_s + cfg.max_duration_s`, preventing long single-word detections in non-English audio from exceeding render safe-area duration limits.
- **Unit & Regression Tests** (`tests/test_phase6_units.py`): Added `test_overlapping_words_across_segments` to verify cross-segment boundary sanitization. All 1,171 unit and pipeline tests pass.

## Seamless Narration Pacing & Full-Timeline Voice Coverage (2026-10-10)

- **Eliminated Inter-Segment Sound Gaps** (`tts/engine.py`, `narration/timing.py`): In `_synthesize_segmented_piper`, clamped the inter-segment silence between synthesized audio chunks to a natural, crisp conversational breath pause ($0.25\text{s} - 0.35\text{s}$). In `timing.py`, capped distributed pause allocation to a maximum of $0.35\text{s} - 0.40\text{s}$, completely eliminating multi-second audio drops and sound gaps between sentences.
- **Full-Duration Narration Coverage** (`narration/generate.py`, `ai/prompts/moment-narration/generate-v3.md`): Raised `min_word_budget` to $82\%$ and `target_word_budget` to $90\%$ of total video duration with updated segment count guidelines (7–8 segments for 75s, 9–11 segments for 90–100s). Instructs and validates the LLM to deliver continuous, rich commentary from 0.0s to the final frame, leaving only a clean 1.0–2.0s ending visual buffer and completely eliminating non-voice silent video at the end of Shorts.
- **Full Unit & Regression Suite** (`tests/test_phase4_units.py`): All 1,170 backend tests pass cleanly.

## Configurable Short Duration & Source Intro/Outro Skip Controls (2026-10-10)

- **Configurable Video Duration & UI Presets** (`candidates/recap.py`, `api/schemas.py`, `apps/web/src/components/generate-config.tsx`, `apps/web/src/components/wizard.tsx`): Added user-configurable `target_duration_s` (30s–180s, default 75s) with 1-click quick preset chips (60s, 75s, 90s, 100s) on both the Project Workspace Generation Modal and the Creation Wizard.
- **Source Intro & Outro Exclusion Window** (`candidates/recap.py`, `api/routes.py`, `api/schemas.py`, `apps/web/src/components/generate-config.tsx`, `apps/web/src/components/wizard.tsx`): Added `intro_skip_s` and `outro_skip_s` parameters to `EpisodeRecapCreate` and `generate_episode_recap_candidate()`. Automatically computes effective sampling window `[eff_start_s, eff_end_s]` and trims transcript segments and scene boundaries so opening themes, intros, and ending credits are never included in the montage or story recap.
- **Unit & Schema Tests** (`tests/test_episode_recap.py`): Added unit test coverage for intro and outro trimming boundaries (`test_episode_recap_intro_outro_skip`). Full backend suite: 1,170 passed, 5 skipped; frontend build clean.

## Perfect Voice-Subtitle Synchronization & Segmented Narration Pacing (2026-10-09)

- **Natural Narration Flow & Conversational Pacing** (`narration/timing.py`): Capped distributed inter-segment silence in `apply_timing` to a natural conversational breath pause (maximum 0.6s) instead of artificially expanding pauses up to 3.5s. Completely eliminates unnatural multi-second dead silences between sentences and ensures continuous, fluent narration flow.
- **Duration-Proportional Narration Word Budgeting** (`narration/generate.py`, `ai/routed_narration.py`, `ai/prompts/moment-narration/generate-v3.md`): Introduced duration-proportional `min_word_budget`, `target_word_budget`, and `recommended_segment_count` into narration payloads and validation loops. Instructs and enforces the LLM to generate 6–8 rich commentary segments (~80% video coverage) for 60–120s Shorts instead of brief 5-sentence summaries, preventing voiceovers from ending halfway through the video and leaving silent ending tails.
- **Audio-Derived Caption Duration Clamping** (`subtitles/timing.py`, `subtitles/grouping.py`, `subtitles/service.py`): Clamped Whisper word timestamps strictly to `duration_s` and sanitized word groups so words or captions that slightly exceed the video duration (e.g. `100.12s` on a `100.0s` video) do not trigger `CaptionDocument` validation errors (`caption cap-xxx ends at ... beyond duration ...`) or get stuck in the `tts`/`caption` stage.
- **Multi-Shot Frame-Exact Stream Padding** (`render/vertical.py`): Added `tpad=stop_mode=clone:stop_duration={seg_len},trim=duration={seg_len}` to per-shot FFmpeg filter chains, ensuring shots near the container boundary never end prematurely due to keyframe seeks or audio/video stream duration discrepancies, guaranteeing the composite Short always matches the planned duration.
- **Safe Source Video Montage Boundaries** (`director/generate.py`): In `make_default_plan()`, added boundary safety margins so multi-shot montage cuts do not seek directly to the last fractional millisecond of the source container, preventing early EOF underflow.
- **Director Multi-Shot Duration Gap Normalization** (`director/generate.py`): Replaced single-shot gap absorption in `_normalize_shot_totals()` with multi-shot iterative distribution and increased `MAX_ABSORB_RATIO` to `0.50`. When an AI Director plan's duration differs from the candidate duration by $>0.35\text{s}$, the difference is absorbed across all shots in descending order of shot length.
- **Render Duration Validation Tolerance** (`render/vertical.py`): Updated `duration_tolerance_s` from $0.75\text{s}$ to $1.25\text{s}$ in `validate_render()` to gracefully accommodate container frame/packet-level timebase quantization and crossfade padding drift without failing valid renders.
- **TTS-to-Subtitle Word-Level Synchronization** (`subtitles/timing.py`, `subtitles/service.py`, `subtitles/model.py`): Replaced theoretical mathematical word-slot estimation with audio-derived `faster-whisper` word timestamps (`origin="narration-word-timestamps"`). Captions now align to the exact spoken audio timestamps of the synthesized WAV with millisecond precision, eliminating subtitle lag/drift.
- **Pipeline Stage Reordering for Captions** (`pipeline/shorts.py`): Moved caption sidecar execution after `tts` (`time` $\rightarrow$ `tts` $\rightarrow$ `caption` $\rightarrow$ `compose` $\rightarrow$ `render`), ensuring `ensure_captions` receives the real synthesized audio (`tts_{short_id}.wav`) for whisper word timestamp extraction.
- **Segmented Multi-Segment Composite Synthesis** (`tts/engine.py`): Added `_synthesize_segmented_piper()` to synthesize each narration segment independently and composite them with exact inter-segment silence matching planned segment timestamps. Prevents rushed single-block voice synthesis and guarantees voiceover breathes naturally across scenes.
- **Proportional Narration Pacing across Full Video Duration** (`narration/timing.py`, `ai/prompts/moment-narration/generate-v3.md`): When candidate duration has available headroom, `apply_timing` now distributes inter-segment pauses proportionally across the moment (leaving a clean 0.5–2.0s ending buffer) instead of bunching all voiceover at the start and leaving 20–35s of dead silence at the end of the Short.
- **Unit & Pipeline Regression Tests** (`tests/test_phase6_units.py`, `tests/test_phase6_pipeline.py`, `tests/test_director.py`): Added unit test coverage for `narration_words_from_audio` fallback, word alignment, duration clamping, and multi-shot duration normalization. Full test suite passes (1,169 passed, 5 skipped).



Added:
- **1-Click Episode Story Recap UI & API** (`api/routes.py`, `apps/web/src/app/projects/[id]/client.tsx`): Added `POST /sources/{id}/episode-recap` endpoint and a dedicated `✨ Full Episode Story Recap (75s)` action button on the Project Workspace page, allowing immediate whole-episode short generation without candidate slicing limitations.
- **Embedded Subtitle Fast-Path Extraction** (`media/ffmpeg.py`, `media/transcribe.py`, `pipeline/stages.py`): Detects embedded container subtitles via `ffprobe`, extracts matched language tracks (SRT/VTT/ASS) in <0.5s with FFmpeg, and converts directly to `TranscriptDocument`, skipping Whisper AI while gracefully falling back to Whisper when no embedded subtitle tracks are present.
- **Episode Recap Candidate Engine** (`candidates/recap.py`): Added `generate_episode_recap_candidate()` with `GenerationMethod = "episode_recap"`. Synthesizes full 20-minute episode transcripts into structured 60–120s macro-candidates covering the full video timeline.
- **Story Arc Narration Prompt** (`ai/prompts/moment-narration/generate-v2.md`): Enhanced narration generation to craft a 6–8 segment whole-episode story arc (Hook $\rightarrow$ Setup $\rightarrow$ Rising conflict/failures $\rightarrow$ Climax turning point $\rightarrow$ Resolution $\rightarrow$ Moral/Takeaway).
- **Whole-Timeline Multi-Shot Montage** (`director/generate.py`, `ai/prompts/ai-director/generate-v1.md`): Extended AI Director to orchestrate 8–25 chronological montage shots across the entire 20-minute episode, normalized against target candidate duration.
- **Isolated Clean Voiceover Mix** (`audio/mix.py`, `pipeline/shorts.py`): Guaranteed pure voiceover audio (`source_volume = 0.0`) for episode recaps by hardcoding zero source volume and completely bypassing ambient audio mixing, ensuring 0% background noise leakage.
- **Episode Recap Profile Preset** (`render/profile.py`): Added `episode_recap` preset (`source_volume=0.0`, `narration_volume=1.0`, `layout=PRESENTATION`).
- **Unit & E2E Tests** (`tests/test_episode_recap.py`, `tests/test_episode_recap_api.py`, `tests/test_subtitles_extract.py`): Added unit tests for macro-candidate generation, subtitle extraction, and API endpoints. Full backend suite passes (1,084 passed, 5 skipped).
- **Real E2E Verification**: Successfully processed full 20-minute episode `/home/web-lp-044/Downloads/test1.mp4` into a 67.13s 1080x1920 Short with 11 montage cuts across 1249s of footage and Piper Ryan-high TTS narration.

## Reference-Matched Short Production Quality (2026-10-08)

Added:
- **Production Style System** (`render/production_style.py`): Typed, validated, fingerprinted `ProductionStyle` dataclass and default `REFERENCE_STYLE_PROFILE` derived from empirical analysis of `/home/web-lp-044/Downloads/2.mp4`.
- **Dynamic Sidechain Ducking** (`audio/mix.py`): FFmpeg `sidechaincompress` audio filter graph with configurable threshold (0.08), ratio (4.0), attack (20ms), and release (250ms), allowing background audio bed (0.20 volume) to duck under narration and breathe during pauses.
- **Shorts-Native ASS Subtitle Styling** (`subtitles/ass.py`, `subtitles/model.py`): Added bold italic typography support, 68pt DejaVu Sans font, 6.0px solid black outline, `#FFE600` keyword accent coloring, and 480px bottom safe zone.
- **Card and Presentation Render Layouts** (`render/layouts.py`, `render/profile.py`): Added `LayoutName.PRESENTATION` and `LayoutName.CARD` with Gaussian-blurred ambient background fill (`sigma=20.0`) and sharp Lanczos video scaling, eliminating blurry 3x digital stretch artifacts. Registered `reference_matched` and `production_shorts` presets.
- **AI Director Pacing & Crop Strategies** (`director/model.py`, `ai/prompts/ai-director/generate-v1.md`): Extended `CropStrategy` with `presentation` and `card` options; updated AI Director prompt with 2.0-3.5s target cut pacing and reaction/payoff punch-in multipliers (1.15x-1.35x).
- **Voiceover Upgrade**: Integrated `en_US-ryan-high.onnx` Piper voice model at `length_scale=0.92` (170 WPM) for natural, energetic Shorts narrator delivery.
- **Unit & Regression Tests** (`tests/test_production_style.py`): 7 new comprehensive unit tests covering production style validation, sidechain ducking filter synthesis, layout graphs, and ASS typography generation. Full backend suite passes (1,078 tests).
- **Real E2E Verification**: Real Short generated from `test1.mp4` (`reference_matched_short.mp4`, 1080x1920 @ 30fps, 30.67s) with frame extraction and quality inspection.

## Stabilize & Harden (2026-10-08)

Fixed:
- **Queue claim race** (`jobs/queue.py`): `claim()` now performs ONE atomic
  conditional UPDATE (`SET status='RUNNING' ... WHERE id=? AND status IN
  ('PENDING','RETRYING')`) with a rowcount guard — two workers can no longer
  both transition the same job to RUNNING. The old SELECT-then-UPDATE was a
  TOCTOU race.
- **CORS middleware startup TypeError** (`api/main.py`): the private-network
  header middleware assumed a config attribute the default CORS settings do
  not provide; API would not start with defaults (shipped in 5ad3d61,
  regression-tested here — `tests/test_cors_pna.py`, 5 tests).
- `BATCH_STATUS_TRANSITIONS` missing terminal→generating edges
  (`batch/model.py`): per-item retry of a failed/partial batch raised
  `ValueError` on the reopen transition; edges added (additive — existing
  transitions unchanged).
- `batch/repo.py` `set_status_by_short_id` read `conn` after the
  `with Database.connect()` block (closed connection) — latent crash for any
  caller; SELECT moved inside the block.
- `offline/service.py` `_validate_evaluations`: error message interpolated
  `field` (the `dataclasses.field` function) instead of `{req_field}`; and a
  non-dict evaluation entry crashed with TypeError instead of yielding a
  validation error — `isinstance(ev, dict)` guard added.
- Retry endpoints 500'd when the short's idempotency key was still held by an
  active RETRYING job — now guarded (try/except → 409 "already has an active
  pipeline job").
- Test flakiness: `test_retry.py` assumed `list_for_batch` positional order
  (no `ORDER BY`) — role-based item lookups now (gap documented in
  `KNOWN_ISSUES.md`).
- `media/transcribe.py` mypy `import-untyped` regression (mypy 2.4.0
  reclassification) fixed — `mypy --strict src` clean again (130 files).
- `candidates/scoring.py`: stray quoted forward reference removed (ruff
  UP037); `_at_least_one_signal` returns real `ScoringWeights`.

Added:
- **Typed scoring weights**: `ScoringWeights` model on `ShortRequirements`
  (per-signal 0–10, rejects negative/out-of-range/all-zero), threaded
  through `handle_score`/`_window_config`. Defaults preserve Phase 3 ranking
  byte-identically; legacy requirement blobs without the key fall back to
  defaults. 12 tests (`test_scoring_weights.py`).
- **Requirements config UI**: batch-creation form replaces the raw JSON blob
  — duration range, content type, language, narration preference, custom
  instruction, exclusions, and an advanced section for the 7 scoring-signal
  weights with reset-to-defaults. Client-side validation mirrors the backend
  (backend stays authoritative).
- **Per-job retry**: `POST /shorts/{id}/retry` (202) and
  `POST /batches/{b}/items/{i}/retry` (200) — retry ONE failed Short in
  place, reusing the existing queue/retry machinery. Failed-attempt history
  is immutable (old FAILED job row + `job_attempts` untouched); artifacts
  reused by fingerprint; only `failed` state is retryable (409 otherwise).
  Batch-item retry creates a fresh short when the item failed before short
  creation and re-opens terminal batches. UI Retry buttons (short detail +
  batch detail per failed item) with loading states. 13 tests
  (`test_retry.py`).
- **Offline workflow tests**: 44 tests (`test_offline_workflow.py`) over the
  ADR-022 security surface — ZIP safety (absolute path, `..` traversal,
  backslash normalization, symlink, duplicate, count/size/individual caps,
  executable extensions, shebang, non-ZIP), content verification (unexpected
  file, SHA-256 fill, CRC corruption), confined extraction, result-package
  creation + manifest round-trip, the FULL import validation chain (happy
  path + every rejection: wrong type, job-id/source/prompt-version mismatch,
  missing file, empty/unknown/duplicate/malformed evaluations, AI-invented
  narration timestamps, empty segment text, capability mismatch, transactional
  no-mutation on failure), plus direct unit tests for the validation helpers
  and `inspect_package`.
- Queue claim regression tests: 23 (`test_queue_claim_race.py`) — two-worker
  race, per-state claim, RETRYING claimable, terminal states refused.

Verification: 985 passed / 5 skipped (was 888 + 92 new − adjustments for
existing suites); ruff clean; mypy --strict clean (130 files); `tsc --noEmit`
clean; `pnpm build` clean. Phase Core E2E and batch E2E suites re-run green.
Details: `PHASE_STABILIZE_HARDEN_REPORT.md`.

Out of scope (deliberately NOT done): VLM wiring, AI metadata, YouTube real
verification, analytics, storage cleanup, project rename/delete, NVENC, MCP,
OpenShorts expansion, new auth, PostgreSQL, new AI providers.


## Phase Core — Complete Local Short Factory E2E (2026-10-08)

Fixed:
- **Fresh-environment install was broken**: `av>=12,<15` resolved to PyAV
  14.3/14.4 which ship no cp312 manylinux wheels, so `pip install -e
  "backend[dev]"` died in a source build ("pkg-config is required for
  building PyAV"). Pinned `av==14.2.0` (last wheel-rich release satisfying
  faster-whisper's `av>=11`; PyAV 15 removed `metadata_errors`).
- **AI gateway misconfigured**: `SSF_AI_BASE_URL` pointed at the gateway's
  `/anthropic` path, which 404s for `/chat/completions`; corrected to the
  OpenAI-compatible `/openai/v1` path. No code or credential changes — the
  existing routed provider abstraction now reaches the hosted Qwen model and
  the real model performs both candidate evaluation and narration.
- **Download produced no file dialog**: `GET /shorts/{id}/media/video` now
  accepts `?download=1` and responds with
  `Content-Disposition: attachment; filename="short-<id>.mp4"` (filename
  sanitized; path confinement unchanged).
- **Project checklist showed aspirational steps**: Batch/Review/Publish steps
  were hard-wired to "not started". They now derive from real batch status,
  real short status and the server's `/shorts/{id}/publishable` verdict.
- Stale aspirational README text replaced (setup commands that actually work
  — uv-based, no bare pip in `.venv` — AI env vars, real flow, artifact
  locations, download, opt-in real E2E, limitations).

Changed:
- `SSF_CAPTIONS_ENABLED`/`SSF_THUMBNAILS_ENABLED` default-on in local `.env`;
  Piper executable + vendored `en_US-lessac-medium` voice wired via env.

Added:
- `tests/test_phase_core_e2e.py` — full local flow with real FFmpeg + real
  Piper + real API download (mock AI for determinism), plus opt-in
  `SSF_REAL_AI_E2E=1` tests: provider health check, direct real-AI narration
  probe (asserts `origin=generated`, real provider, no transcript copy), and
  the **complete real-AI pipeline** (real eval + real narration → MP4 on
  disk with provenance).
- `tests/test_phase_core_failure_modes.py` — 7 integration-boundary failure
  tests: AI unavailable → failed (never silent Mock), malformed AI JSON →
  retried then honest failure with attempt accounting, broken Piper →
  actionable `TTS:` error, FFmpeg render error → `render:` failure with no
  output recorded, corrupt render output → `validation:` failure, missing
  output file → refused, captions-enabled-without-artifacts → refuses to
  render uncaptioned.
- Short detail page exposes **Open Video** and **Download MP4**.

Verification: 888 passed / 5 skipped; ruff + mypy --strict (130 files) + tsc
+ `pnpm build` clean; live HTTP run against the real api+worker produced a
1080x1920@30 h264+aac MP4, approved, publishable, ffprobe-verified after
download. Full details: `PHASE_CORE_LOCAL_E2E_REPORT.md`.


## Phase 14 — Full Product UI + Dashboard + Renderer Architecture (2026-10-07)

Added:
- **Typed render profiles** (`render/profile.py`, ADR-023): frozen validated
  `RenderProfile` (canvas, fps, codecs, CRF/preset, layout, blur, caption
  margins, audio mix, encoder policy). Named presets
  `default_shorts`/`captioned_shorts`/`clean_shorts`, versioned via
  `RENDER_PROFILE_VERSION = 1`. NO path exists by which an arbitrary FFmpeg
  argument string, user text, or model output reaches the render command —
  every argument stays application-generated. Preset identity (name+version+
  composition) enters the render fingerprint ONLY when a named preset is
  selected, so legacy projects keep byte-identical fingerprints and cached
  artifacts. `SSF_RENDER_PROFILE` empty = exact pre-Phase-14 behavior.
- **Typed layouts** (`render/layouts.py`): `centered`, `smart`, `full_bleed`,
  `blurred_background`, `top_bottom` → deterministic filter graphs
  (centered is byte-identical to the Phase 4 graph).
- **Vertical safe zones** (`render/safe_zones.py`): authoritative YouTube
  chrome bands at 1080x1920 (top 144 / bottom 480 / right 140 / left 40),
  scaled to any canvas, honoring caption margins; degenerate canvases raise.
- **Encoder policy** (`resolve_encoder` + `SSF_RENDER_ENCODER`):
  `cpu` (no probe) / `nvenc` (hard raise when ffmpeg lacks `h264_nvenc`) /
  `auto` (NVENC when present, else CPU with a recorded `gpu_fallback` note —
  never a silent downgrade). Actual encoder recorded in short meta + render
  provenance.
- **Preview endpoint** (`GET /shorts/{id}/preview`): fast low-res look-check,
  NON-authoritative (never validated, never reusable as the real render),
  disk-cached per (source, range, profile, captions, audio) fingerprint.
- **Product API** (`api/product_routes.py`): `GET /dashboard` (real counts +
  activity feed — no fabricated stats), `GET /render/profiles[/{name}]`,
  `GET /settings/render` (effective config + safe zones; secret-named fields
  structurally absent, test-enforced).
- **Full product frontend** (`apps/web`, Next.js, 14 routes): Dashboard,
  Projects (per-project workflow checklist Create→Upload→Analyze→Configure→
  Batch→Review→Publish with real ✓/◉/○ state), Batches (+detail), Candidate
  run detail (semantics tagged Observed/Inferred/Uncertain), Shorts (+review
  workspace), Jobs (sanitized errors, state-gated retry/cancel), YouTube,
  AI/Models (Phase 13 routing via read-only endpoints), Offline AI (A→USB→B→
  USB→A explainer + export/import/jobs), Settings (grouped effective config,
  secret fields never rendered). Every page has loading/empty/error/disabled
  states; controlled polling (stops on terminal state / hidden tab). No raw
  DB IDs exposed; no frontend-side authorization.
- **First true full-product E2E** (`tests/test_phase14_e2e.py`, 3 tests,
  real FFmpeg media + renders, mock AI/TTS/transcriber, fake YouTube):
  import → analyze → candidates → evaluate → batch → shorts (narrate/TTS/
  captions/thumbnail/render/validate) → review → approve → publishability →
  fake-OAuth connect → schedule → upload → verify → published. Plus preset
  fingerprint-change test and product-route API tests.
- 51 new tests (48 renderer + 3 E2E); suite **873 passed, 2 skipped**.

Fixed (latent bugs the first-ever batch E2E exposed — batch.select had
never run end-to-end since Phase 11):
- `batch/pipeline.py` + `api/batch_routes.py`: `json.loads()` on
  already-decoded dict columns (`_row_to_batch` decodes `*_json`) → TypeError.
- `batch/repo.py`: `short_batch_item` INSERT omitted `updated_at` →
  `IntegrityError: NOT NULL constraint failed` on every batch short creation.
- `render/safe_zones.py`: caption margins unscaled → degenerate safe zones on
  small canvases ("no usable area"); now proportional (1080x1920 unchanged).
- Render stage wrote `"captions": "burned"` FLAT into short meta, clobbering
  the caption stage's artifact dict → re-render crash, `GET
  /shorts/{id}/captions` 500 (`dict("burned")`), preview 500, UI caption
  badge loss. Burn marker moved to its own key `captions_burned`; all three
  readers defensively guard legacy string values.
- 13 pre-existing mypy --strict violations (Phases 9–13, previously never
  type-checked) fixed; `product_routes` variable shadowing fixed.

No DB migration. No data touched — schema and all existing rows untouched.

## Phase 13 — AI Model Routing, Fallback & Provider Optimization (2026-10-07)

Added:
- `ai/routing.py` + `ai/router.py`: deterministic `AIRouter` — explicit task
  override → highest-priority compatible enabled `ModelProfile` → ordered
  fallback chain. Capability gating (TEXT/STRUCTURED_JSON/VISION/STREAMING),
  thread-safe provider health (HEALTHY/DEGRADED/UNAVAILABLE, windowed
  auto-recovery), typed failure categories (transient retries + falls back;
  permanent fail fast), `sanitize_error()` (redacts api_key/bearer/sk-
  tokens/credential URLs), request fingerprints, cost estimate.
- `ai/routed_evaluation.py`, `ai/routed_narration.py`,
  `vlm/routed_service.py`: routed execution preserving every existing
  validation semantic; graceful degradation to the direct-provider path on
  any router failure.
- `GET /ai/providers|models|health|config|tasks` (read-only; never exposes
  credentials). Config: `ai_fallback_enabled` (false = legacy path byte-
  identical), per-task provider/model overrides, `Settings.build_router()`.
- Telemetry: `AIExecutionRecord` (task, provider/model actually used,
  attempts, fallback level, sanitized error) stored in result metadata.
- 49 new tests; bugs fixed in hardening (health deadlock, missing registry
  lock, profile-key mismatch, `enabled=False` ignored, sanitizer gaps).
  Details: `PHASE_13_REPORT.md`.

## Phase 12 — VLM Semantic Understanding (2026-10-07)

Added:
- `vlm/` module (optional, OFF by default — bit-identical to Phase 11 when
  disabled): strict pydantic semantic schemas (subjects, action/object/
  setting/relationship claims, tone, uncertainty notes, evidence), provider
  protocol + OpenAI-compatible/Gemini/Mock providers, deterministic frame
  sampling with image validation, versioned prompt
  `vision-semantic/analyze-v1`, requirement matching, semantic scoring
  signals injected into candidate scoring, semantic diversity bonus for
  batch selection.
- `GET /vision/candidates/{id}`, `/vision/sources/{id}`, `/vision/status`.
- Schema v10: `vision_analysis` table (deterministic fingerprint). Config:
  `vlm_enabled` + 13 tuning keys. Candidate field `visual_semantics`
  (Observed/Inferred/Uncertain classification carried in the evidence model).
- 68 new tests (773 total at the time).

## Phase 11 — Batch Optimization: Multi-Short Generation (2026-10-07)

Added:
- `batch/` module: "analyze once, generate many." Diversity-aware greedy
  selection (temporal IoU overlap rejection, scene-reuse soft penalties,
  content-type/duration diversity bonuses, deterministic stable sort, every
  decision stored and explainable), `BatchRunner` handling `batch.select` /
  `batch.short` on the existing durable queue, partial-success support,
  progress tracking.
- Schema v9: `short_batch` + `short_batch_item` (fingerprint UNIQUE =
  idempotent batch creation).
- API: batch create/list/detail + per-item shorts; UI batch pages.
- (Note: `batch.select` never actually ran end-to-end until the Phase 14
  E2E — three latent crashes fixed there, see Phase 14 Fixed.)


## Phase 10 — Offline AI Computer Workflow (2026-10-07)

Added:
- `offline/` module (ADR-022): `package.py` (ZIP creation, 18-defence validation,
  extraction), `model.py` (schema v8 `offline_job` table, fingerprint UNIQUE,
  repository), `service.py` (export, import, inspection logic),
  `runner.py` (`ai.export`/`ai.import` handlers), `cli.py` (standalone
  `ssf-ai-worker` for Computer B).
- `ai_job` package: source metadata, transcript, scenes, candidates, optional
  frames (50×1920px×2MB=100MB max). Source video NEVER included.
- `ai_result` package: evaluations, narration scripts, provenance (no credentials).
- 18 security defences: ZIP structure validation, absolute path/traversal/symlink
  rejection, duplicate path rejection, executable/script rejection, archive bomb
  detection (depth>3, ratio>10×, signatures), root confinement, per-file SHA-256,
  manifest fingerprint, prompt version verification, capability declarations,
  result type/fingerprint validation, duplicate candidate detection,
  required field enforcement, transactional import.
- Source fingerprint: SHA-256 of (source_sha256 | run_id | project_id |
  prompt_id | prompt_version | job_type). Result for source A rejected on source B.
- State machine: `created → exported → processing → result_ready → imported`
  with `failed` terminal.
- No new queue: `ai.export`/`ai.import` on existing `JobQueue`, single-attempt,
  `OfflineRunner` in `CompositeRunner`.
- `ssf-ai-worker` CLI: `inspect`, `validate`, `process`, `status`. Exit codes
  0-6. Reuses `LLMProvider` abstraction with local credentials.
- REST API: `POST/GET /projects/{id}/offline/export|import|jobs`,
  `GET /offline/packages/inspect`. Schema v8 `offline_job` table.
- Idempotent export (fingerprint check) and import (status=`imported` check).

## Phase 9 — OpenShorts Integration + YouTube Scheduling (2026-10-07)

Added:
- `external/` module (ADR-021): `OpenShortsClient` Protocol +
  `HttpOpenShortsClient` (stdlib urllib) + `FakeOpenShortsClient`. Provider
  contracts verified against `references/openshorts-main/app.py` — never
  assumed: `/health`, `/api/process` (multipart, `acknowledged` gate,
  `output_format`), `/api/status/{job_id}`, `/videos/*` clip downloads.
- Path-confined transport: only `/api/*` + provider-returned `/videos/*`
  paths against the configured base URL; absolute URLs, traversal (raw and
  percent-decoded), NUL rejected. Self-generated local filenames
  (`clip-###.mp4`) — remote names never touch the local layout.
- Output validation BEFORE import: MP4 `ftyp` magic, codec allow-list,
  dimension + duration caps, SHA-256; accepted clips registered via
  `SourceIngestor` (content-hash dedup → `deduplicated` reuse).
  Watermarks/attribution preserved byte-identical (spec rule).
- `needs_confirmation` (provider quality gate) surfaced, never auto-forced.
- `external_job` table + fingerprint (provider, source checksum/URL, options)
  UNIQUE: duplicate request reuses the row + provider job id, no duplicate
  submit. NO second queue — `external.process` runs on the durable queue with
  bounded retries (poll-in-handler, `openshorts_max_wait_s` ceiling).
- YouTube scheduling (ADR-021): `youtube_schedule` table + publication state
  machine (`scheduled → processing → awaiting_publish → published`;
  `retry_wait`/`cancelled`/`failed`) SEPARATE from upload lifecycle.
  Upload as `private` + `status.publishAt`; YouTube flips to public; we
  VERIFY via `videos.list` (verify-only, `not_due_yet` preserves attempts).
- Version pinning: fingerprint over (short_id, version_number, checksum,
  frozen metadata, UTC time, privacy) UNIQUE + partial unique index = one
  active schedule per exact approved version; replay returns existing row.
  Execution re-checks completed+approved+version+checksum server-side.
- Cancellation: local + YouTube (`update_status` → private, publishAt
  omitted); published/processing refused; rows preserved, never deleted.
- Worker scheduling poller + verify poller (`youtube.schedule_upload` /
  `youtube.schedule_verify` job types); NO external cron. Lead window
  (`yt_schedule_lead_s`, default 3600 s) starts the upload before publish time.
- Timezone: client sends wall-clock parts + IANA zone; server normalizes to
  UTC; dialog previews local + UTC + browser-local (server authoritative).
- API: `POST/GET /shorts/{id}/youtube/schedule[s]`,
  `GET /youtube/schedules/{id}`, `POST /youtube/schedules/{id}/cancel`,
  `GET /openshorts/status`, `POST /openshorts/test-connection`,
  `POST /projects/{id}/openshorts/process`, `GET /projects/{id}/openshorts/jobs`,
  `GET /openshorts/jobs/{id}`. No credentials in any response.
- UI: review-page publication status (Not uploaded/Uploaded/Scheduled/
  Published/Failed) + state-gated actions (Upload Now / Schedule / Cancel
  Schedule / Retry Thumbnail); scheduling dialog with local+UTC+final time.
  Settings: OpenShorts card (Enabled / Base URL / Test Connection; API key
  never exposed).
- Schema v7: `youtube_schedule` + `external_job` (fingerprint UNIQUE both);
  additive, works on fresh and v6 DBs.
- Settings: `SSF_YT_SCHEDULE_POLL_INTERVAL_S`, `SSF_YT_SCHEDULE_LEAD_S`,
  `SSF_YT_SCHEDULE_MIN_ADVANCE_S`, `SSF_YT_SCHEDULE_VERIFY_MAX_ATTEMPTS`,
  `SSF_YT_SCHEDULE_VERIFY_INTERVAL_S`, `SSF_OPENSHORTS_ENABLED`,
  `SSF_OPENSHORTS_BASE_URL`, `SSF_OPENSHORTS_TIMEOUT_S`,
  `SSF_OPENSHORTS_API_KEY` (SecretStr), `SSF_OPENSHORTS_POLL_INTERVAL_S`,
  `SSF_OPENSHORTS_MAX_WAIT_S`.
- 78 new automated tests (43 units + 6 migration + 20 API + 9 E2E); total
  **704 passed, 2 skipped**; ruff + mypy strict (95 files) + tsc clean.

Fixed (found by Phase 9 tests):
- `external/service.py`: fast provider completing before "processing" was
  ever observed caused `illegal external-job transition: 'submitted' →
  'importing'`; `_drive` now makes the required hop.

Limits: no OpenShorts job-management UI (API-driven), no provider-credential
UI (env-only), no analytics, no offline AI.

## Phase 8 — YouTube OAuth + Upload (2026-10-07)

Added:
- `youtube/` module: OAuth state repo, Fernet keystore, typed `YouTubeClient`
  Protocol + `GoogleYouTubeClient` + `FakeYouTubeClient`, `YouTubeApiError`
  with kind taxonomy, resumable-upload runner, `YouTubeUploadService`.
- OAuth 2.0 auth-code flow: 32-byte state, sha256-hashed, single-use,
  10-min TTL; backend exchanges code server-side; no tokens in URL/response.
- Fernet-encrypted refresh tokens at rest (honest limitation documented;
  key from `SSF_YT_TOKEN_KEY` or auto-created file).
- `review.service.is_publishable()` called in `handle_upload()` — backend never
  trusts frontend approval. Revoked approval mid-flight raises `UploadNotAllowed`.
- Google resumable upload: URI + byte offset persisted; crash recovery via fresh
  service resuming from `bytes_received`.
- Upload fingerprint = sha256(short_id, version, checksum, title, desc, tags,
  privacy). Duplicate request returns existing `youtube_video_id`.
- Thumbnail (`thumbnails.set`) independent: video stays `uploaded` if thumbnail
  fails; retry via `POST /youtube/uploads/{id}/retry-thumbnail`.
- FakeYouTubeClient: in-package, strict byte-offset enforcement, injectable
  `fail_next_chunks`/`fail_thumbnail`, cross-instance `_SESSIONS` dict for
  crash-recovery simulation. `SSF_YT_CLIENT=fake` default.
- 9 API routes; no tokens in any response or log.
- Schema v6: `youtube_connection` (singleton), `youtube_oauth_state`,
  `youtube_upload` (fingerprint UNIQUE constraint). Works on fresh DB and v5.
- `youtube.upload` + `youtube.thumbnail` job types; CompositeRunner handles both.
- Settings: `SSF_YT_CLIENT`, `SSF_YT_CLIENT_ID`, `SSF_YT_CLIENT_SECRET`,
  `SSF_YT_REDIRECT_URI`, `SSF_YT_WEB_URL`, `SSF_YT_TOKEN_KEY`,
  `SSF_YT_DEFAULT_PRIVACY`, `SSF_YT_DEFAULT_CATEGORY_ID`,
  `SSF_YT_DEFAULT_LANGUAGE`, `SSF_YT_UPLOAD_CHUNK_BYTES`,
  `SSF_YT_TOKEN_REFRESH_SKEW_S`, `SSF_YT_OAUTH_STATE_TTL_S`.
- Opt-in real smoke test (DISABLED by default); 109 automated tests;
  3 E2E scenarios (28/28 FAKE steps).

Changed:
- `model.py` `api_body`: `selfDeclaredMadeForKids` moved from snippet to status
  block (snippet properties are read-only; videos.insert rejects unknown fields).
- `service.py` + `model.py`: `datetime.utcnow()` → `datetime.now(datetime.UTC)`.

Limits: no scheduling, no OpenShorts, no analytics, no multi-channel.

## Phase 7 — Review, Approval & Short Editing Workflow (2026-10-29)

Added:
- `review/` module (ADR-019): frozen `extra="forbid"` `ShortReview` /
  `ReviewChecklist` / `ReviewNote` models; explicit
  `REVIEW_TRANSITIONS` table + `apply_transition()` (illegal moves raise
  `ReviewError`, never silent no-op); `initial_review()`; server-side gates
  (`approve` requires all 8 `CRITICAL_CHECKS`, `reject` a `reason`,
  `request_changes` the requested edits); typed note categories
  (hook/narration/timing/captions/framing/thumbnail/overall) + optional 0–5
  rating; 11-item deterministic quality checklist (human is the authority,
  the checklist only makes the judgement auditable)
- `review/service.is_publishable(short, versions)` — the single authoritative
  publishability gate (`completed` AND newest version for its `candidate_id`
  AND `review.status == "approved"` AND the MP4 exists on disk), returning
  every unmet gate as a reason. `ready_for_publish` is computed, never stored
- Review lives in `shorts.meta_json.review` — **no new `ShortStatus`**,
  `completed` stays terminal. `_h_validate` stamps `ready_for_review` only
  when no review record exists yet (a validate retry never clobbers an
  in-flight review)
- Versioning = one new `shorts` row per version:
  `ShortRepository.create_version()` (`meta.version` =
  `version_number`/`parent_short_id`/`lineage`) + `list_for_candidate()`
  (oldest→newest history); history is never mutated or overwritten
- Pipeline helpers: `enqueue_short_from()` (start at a specific stage),
  `regenerate_short()` (feedback folded into `requirements.custom_instruction`
  → existing AI path, no new provider/prompt), `build_edited_script()` +
  `edit_script()` (beats/roles preserved, word counts recomputed, timings
  reset → pre-seeded row starts at `time`, narrate skipped)
- API (typed request/response models, no `Any` in public signatures):
  `GET /shorts/{id}/review`, `POST …/review/start|approve|reject|request-changes|notes`,
  `GET …/versions`, `POST …/regenerate`, `POST …/edit-script`,
  `GET …/publishable`, `GET …/media/video`, `GET …/media/thumbnail`;
  `ShortResponse` now carries typed `review` + `version`; illegal state → 409,
  missing required field → 422, unknown short → 404. Media routes resolve the
  DB path and require it to stay inside `media_root` (honest 404 on traversal)
- Review dashboard UI `apps/web/src/app/shorts/[id]/` (native
  `<video controls>` preview — no player dependency): APPROVED / READY FOR
  PUBLISH / NOT APPROVED badge from `/publishable`, source moment, script,
  captions + thumbnail, provenance, editable checklist, structured notes,
  Approve / Request Changes / Reject / Edit Script / Regenerate / Re-render /
  Regenerate Captions / Regenerate Thumbnail actions, version history with
  lineage; Shorts list gains Review + Version columns
- Schema **migration v5**: rebuilds `candidate_runs` with a widened status
  CHECK so the Phase 5 `status="visualizing"` write persists (latent bug,
  now RESOLVED in `KNOWN_ISSUES.md`); fresh DBs land on v5, v4 DBs migrate
  with rows, child candidates and indexes preserved
- `POST /shorts/{id}/thumbnail` — thumbnail sidecar re-trigger, symmetric with
  the Phase 6 captions endpoint (409 while thumbnails are disabled or nothing
  has rendered; same idempotency key as the pipeline, so it can never
  double-queue)
- 115 tests (`test_phase5_db_v5.py` 5, `test_phase7_review_units.py` 66,
  `test_phase7_api.py` 33, `test_phase7_pipeline.py` 11) — suite
  **517 passed, 1 skipped** (baseline 402 + 1, no regressions); ruff clean,
  mypy --strict clean (77 files), `tsc --noEmit` clean
- Real E2E `tests/phase7_scenarios.py` (REAL ffmpeg + real SQLite migrations,
  MOCK AI/TTS labelled honestly): approve flow 18/18 steps, reject flow 7/7,
  edit-script flow 9/9 — v2 publishable / superseded v1 not, lineage
  traceable, v1's narration and rendered MP4 untouched after v2

## Phase 6 — Subtitles, Thumbnails & Captioned Rendering (2026-10-09)

Added:
- `subtitles/` module (ADR-018): frozen pydantic `CaptionWord`/`Caption`/
  `CaptionDocument`/`CaptionStyle`/`CaptionGroupingConfig` models; typed
  timing-origin (`narration` / `source-word` / `source-segment`) — never
  LLM-invented; deterministic `group_timed_words` (max-words, max-chars,
  min+max-duration, sentence-break preference); `render_srt`/`write_srt`
  (LF, UTF-8, deterministic); `render_ass`/`write_ass` (centisecond
  timestamps, WrapStyle 2, ScaledBorderAndShadow, MarginV for
  lower-middle/lower-third, escape policy strips `{}`/`\`/control chars —
  callers never pass raw ASS text); `validate_caption_document`
  (defense-in-depth: sorted, no overlap, start≥0, end≤duration, end>start,
  non-empty, word timings inside window, safe-area limits);
  `ensure_caption_document` (fingerprint-keyed, idempotent, never
  overwrites previous versions)
- `thumbnails/` module (ADR-018): `select_thumbnail_timestamp` —
  evidence-ranked, no AI: `visual-peak` (largest tracked-subject area from
  Phase 5 `VisionAnalysis.tracks`, early-short weighted) → `narration-hook`
  (midpoint of first timed segment) → `midpoint` (honest last resort);
  every choice records its evidence. `extract_thumbnail` (FFmpeg argv,
  single-frame JPEG, Python-computed integer centre crop, no `shell=True`);
  `validate_thumbnail_file` (ffprobe dims + JPEG SOI magic + size cap);
  `ensure_thumbnail` (fingerprint-keyed, idempotent)
- Two sidecar job types (`caption`, `thumbnail`) in `SHORT_JOB_TYPES`; no
  new `ShortStatus`, no DB migration. `caption` runs between `time` and
  `tts` when `captions_enabled=true` (never regenerates TTS); `thumbnail`
  runs after `validate` (never regenerates video). Thumbnail failure fails
  the JOB, never the short (`completed` is terminal)
- Caption-aware renderer: `render_vertical()` gains optional
  `subtitle_ass_path` + `subtitle_font_dir`; when non-`None` the `ass`
  libass filter is appended after overlay before `format=yuv420p` (path
  escaped with `escape_filter_path`); when `None` the filter graph is the
  exact Phase 5 graph
- `render_fingerprint` includes caption config only when
  `captions_enabled=true`; with the default (`false`) Phase 5 output is
  byte-identical (`TestCaptionsOffPhase5Compat` + E2E A/B SHA check)
- API: `GET /shorts/{id}/captions`, `POST /shorts/{id}/captions` (optional
  re-trigger), `GET /shorts/{id}/thumbnail`; Shorts page UI: Captions column
  (ON/OFF, source, count, ASS filename) and Thumbnail column
  (dimensions, strategy, filename)
- Provenance extended: `captions_fingerprint`, `thumbnail strategy`,
  framing provenance recorded in short metadata without secrets
- 15 config knobs (`SSF_CAPTIONS_*`, `SSF_THUMBNAILS_*`) in `.env.example`,
  all defaulting to Phase 5 behaviour (`captions_enabled=false`)
- 81 tests (70 units + 11 pipeline incl. A/B, caption reuse, crash
  scenarios, thumbnail real-ffmpeg) — suite 402 passed (1 skipped); ruff +
  mypy strict (74 files) + tsc clean
- Real synthetic 10-scenario E2E (real vision+plan+ffmpeg): 9/10 visual-peak
  thumbnails, 1/10 narration-hook (no-subject fallback correct); SHA
  differs captions-off vs captions-on for all 10; avg render overhead
  ~40 ms/scenario; all ASS/SRT valid; all thumbnails valid JPEG

## Phase 5 — Visual Intelligence + Smart Reframing (2026-10-06)

Added:
- `vision/` module (ADR-017): frame sampling with scene-boundary resets,
  CPU-only detectors (`basic` = deterministic frame-differencing motion;
  `haar` = bundled OpenCV face/upper-body cascades, presence only — no
  recognition, no embeddings, no biometric data; cv2 lazily imported),
  IoU tracking with gap fill + per-scene reset, evidence-backed visual
  signals (`visual_interest` computed or honestly null — never fabricated),
  subject-aware `ReframingPlan` (typed geometry: normalized centers, integer
  pixel crop coords, timestamps, scene ids, fingerprint — never commands),
  plan validation, and fingerprint-keyed artifact reuse
  (`vision-analysis`, `reframing-plan` kinds)
- Smart reframing in the renderer: `render_framing=smart` validates the
  plan, re-derives crop x/y expressions with the renderer's own
  piecewise-linear string builder (validated integers only), and embeds
  them in its own FFmpeg argv array (no `shell=True`, no command strings or
  paths from AI); any invalid/missing plan degrades to the exact Phase 4
  centered graph — proven byte-identical
- Optional `visualize` candidate stage (chained evaluate→visualize→score,
  only when `vision_enabled=true`); deterministic-only runs also visualize
  when enabled; `visual_interest` merged into candidate signals with source
  attribution in `score_breakdown_json`
- 14 config knobs (`SSF_VISION_*`, `SSF_REFRAMING_*`,
  `SSF_RENDER_FRAMING`), all defaulting to Phase 4 behaviour
  (`vision_enabled=false`, `vision_detector=none`, `render_framing=centered`)
- 61 tests (49 vision units + 12 pipeline incl. crash recovery and
  zero-new-file artifact reuse) — suite 321 passed (1 skipped); ruff +
  mypy strict (62 files) + tsc clean

Verified (REAL FFmpeg, synthetic 6-scenario e2e — details
`PHASE_5_REPORT.md`):
- 6 synthetic sources (oscillating/left→right/right→left/two-subjects/
  scene-cut/no-subject; animated testsrc2 overlays) → real scene detection,
  real vision analysis, real plans, real 1080x1920 renders: 5/6 plans
  generated, 5/6 smart renders differ from centered (sha-compare), and the
  no-subject smart render is byte-IDENTICAL to centered (correct fallback)
- Scene-aware tracking: 2 scenes detected at threshold 27, plan keyframes
  carry scene ids, post-cut first sample honestly reports zero motion
- Visual frame inspection: smart crop follows the subject with EMA +
  velocity-clamp lag, clamping at source edges without overshoot
- Artifact reuse across reruns: 83 files stable, zero new files, no
  duplicate rows
- Phase 4 compatibility: centered filter graph and fingerprints unchanged;
  `vision_enabled=false` skips `visualize` entirely
- FFmpeg findings (documented): `drawbox` x/y `t`-expressions evaluate only
  at init in this build (moving subjects need `overlay`); overlay
  `eof_action=pass` required with `-shortest` concat; ContentDetector
  scores gray→black cuts far under threshold 27 (gray→white works)

## Phase 4A — Real LLM Narration Validation (2026-10-05)

Changed:
- `OpenAICompatibleProvider` now requests streamed SSE
  (`"stream": true`, delta concatenation) — the validated gateway's
  non-streaming chat-completions path returns HTTP 500 upstream while
  streaming is reliable; wire-compatible with any OpenAI-style server
- Explicit `User-Agent` header on provider HTTP requests (CDNs reject the
  default Python-urllib UA: Cloudflare error 1010)

Verified (manual, real LLM — details `PHASE_4A_REAL_LLM_REPORT.md`):
- Provider smoke test through the existing abstraction (openai-compatible,
  model `coder`, gateway base URL from env — no hard-coded endpoints, no
  new providers, no mock fallback)
- Full production path on a 40 s piper-speech clip: real whisper analysis →
  mock-evaluator candidate (honest shortage) → REAL LLM narration (attempt
  1; 5 segments, 109 words ≤ 127 budget, witty tone, custom instruction and
  exclusions honored, no timestamps, claims grounded in transcript
  evidence) → deterministic timing (190 wpm ceiling path, reproducible) →
  REAL piper → mix → 1080x1920@30 h264/aac faststart render → ffprobe
  validated; per stage narrate 19.5 s / tts 4.6 s / render 49.9 s
- Re-request of the completed short: all six stages `reused: true`, zero
  new files; invalid-model test: bounded 3 attempts, sanitized 404 error,
  no artifacts, no secrets in logs/DB (byte-scanned)
- 6 new streaming-provider unit tests (aggregation, headers, malformed
  event, empty content, redacted HTTP errors) — suite 260 passed (1
  skipped); ruff + mypy strict + tsc clean

## Phase 4 — Narration, TTS and Rendering (2026-10-07)

Added:
- ADR-016 (shorts table: `candidate_id` RESTRICT FK keeps the source
  window immutable; strict sequential status machine
  `pending → narrating → timing → tts → composing → rendering →
  validating → completed`) in `docs/adr/`
- DB migration v4: `shorts` table (requirements, narration script +
  per-stage fingerprints, output path, meta) + indexes
- `narration/` package: frozen/`extra="forbid"` `NarrationScript` /
  `NarrationSegment` models (word counts recomputed — AI output is
  untrusted), `generate` (deterministic word budget from candidate
  duration × max WPM; provider/model/prompt provenance; honest
  `origin="disabled"` empty script when `narration_preference=
  original_audio`), `timing` (deterministic segment timing from word
  counts at configurable WPM — gap tightening then rate ceiling;
  `TimingError` when narration cannot fit the window)
- Prompt `moment-narration/generate` v1 (original commentary only, no
  timestamps, no quoting the source, `max_words` honored; roles
  hook/context/commentary/payoff/ending) — registered in
  `PROMPT_REGISTRY.md`
- `tts/` package: `TTSAdapter` protocol + piper/mock/none factory;
  `PiperTTS` shells the piper CLI via argv lists (never `shell=True`),
  atomic `.part`→rename, fingerprint over text hash + voice + params;
  `MockTTS` silent WAVs at estimated durations
- `audio/mix.py`: FFmpeg amix of narration + low-volume source bed,
  configurable volumes, `MixConfig` fingerprint, honest silent path
- `render/`: 9:16 vertical renderer — blurred-enlarged background +
  sharp centered 16:9 foreground, H.264 (reference 1080x1920@30 CRF18
  preset slow), AAC 192k, `+faststart`, `RenderConfig.fingerprint()`;
  post-render ffprobe validation (codec/dimensions/fps/duration/audio
  codec) gates the `completed` status
- `pipeline/shorts.py`: six chained jobs keyed `short:{short_id}:{stage}`
  with fingerprint-keyed artifact reuse (crash resume at the dead stage,
  cross-short TTS WAV sharing), one status step per handler
- API: `POST /shorts/` (202, idempotent re-request returns existing
  short/job), `GET /shorts/{id}`, `GET /shorts/?project_id=`,
  `GET /shorts/{id}/artifacts`, `GET /shorts/{id}/provenance`
- UI: "Render short" button per selected/ranked candidate; Shorts page
  lists shorts with live status polling
- 68 tests (254 total, 1 SSF_E2E-gated): 44 unit, 15 pipeline (chain,
  reuse guards, crash boundaries after narration/TTS/render, cross-short
  TTS sharing), 9 API
- `.env.example`: narration WPM/gap, `SSF_TTS_*`/`SSF_PIPER_*`, mix
  volumes, `SSF_RENDER_*` reference defaults
- Verified real e2e (2026-10-07): REAL piper 1.8.0
  (en_US-lessac-medium) + MOCK AI provider, 6 s clip → 1080x1920@30
  h264/aac CRF18/slow MP4 (~2,794 KB, faststart confirmed), full chain
  7.36 s wall (tts 1.67 s, render 5.43 s) on CPU-only hardware;
  cross-process crash recovery (worker killed mid-compose, restarted
  worker requeued + resumed in 0.14 s, TTS WAV not regenerated) and
  zero-new-file artifact reuse (third identical short reused
  tts+mix+render in 0.21 s) verified on real media; piper voice under
  `runtime/` (gitignored)

## Phase 3 — Candidate Engine + Moment Selection (2026-10-05)

Added:
- ADR-015 (deterministic candidate pipeline, AI confined to `evaluate`
  stage and judges candidates by ID — never supplies timestamps) in
  `docs/adr/`
- `backend/src/shorts_factory/candidates/`: `requirements` (typed
  `ShortRequirements`, extensible content_type slugs, min≥max rejected),
  `model` (typed `Candidate` + signals, status enum, never dropped without
  a reason), `windows` (deterministic semantic windows on transcript-segment
  boundaries with configurable target/min/max/overlap + scene snapping —
  no blind N-second splits), `chunking` (overlapping transcript chunks
  with absolute segment IDs), `boundary` (segment-ID/word-index resolution,
  clamped, invalid refs raise), `signals` (raw deterministic evidence,
  None for unmeasurable; minimal prefilter), `dedup` (temporal IoU 0.6 /
  containment 0.85, strongest survives, reason stored, no LLM), `scoring`
  (`weighted_mean(available) − duplicate_penalty`, missing signals'
  weights renormalised never fabricated, breakdown stored), `ranking`
  (top-N, losers retained, shortage reported honestly)
- `backend/src/shorts_factory/ai/`: `providers` (`LLMProvider` protocol +
  factory: none/mock/ollama/openai-compatible (Qwen/Webelight)/gemini;
  keys `SecretStr`, never logged), `evaluation` (LLM → JSON extract →
  Pydantic → business validation → normalization → persistence; bounded
  retries carry validation errors), `registry` (versioned markdown prompts
  with frontmatter, packaged at `ai/prompts/` — deviation from top-level
  `prompts/`, documented in PROMPT_REGISTRY.md), `schemas` (validated AI
  output; `visual_interest` recorded null, never faked)
- `pipeline/candidates.py`: five chained queue jobs
  (`generate → deduplicate → evaluate → score → rank`) keyed
  `candidate:{run_id}:{stage}`; `CandidateRunner`; `enqueue_candidate_run`
  with idempotent join (`requirements_fingerprint`)
- DB migration v3: `candidate_runs` (9-state machine), `candidates`
  (CHECK: duplicate/rejected require `rejection_reason`), `ai_jobs`
  (provider/model/prompt version/attempts/chars per call) + indexes
- API: `POST /candidate-runs/` (409 until analysis complete; idempotent
  join), `GET /candidate-runs/{id}` + `/candidates` + `/provenance`,
  `GET /sources/{id}/candidate-runs`
- Projects UI: candidate-results table on project detail (rank, score,
  range, status, rejection reason)
- 74 new backend tests (186 total, 1 SSF_E2E-gated). Full Phase 1+2 suite
  green. ruff + mypy strict (43 files) + tsc clean
- Real local e2e: 32 s 4-scene multi-moment clip — 10 stages COMPLETED
  (11.3 s analysis + 0.2 s candidate pipeline, mock provider); crash test:
  worker SIGKILLed mid-transcribe, restarted worker recovered the stage
  (attempt 2) and completed a cross-process candidate run — see
  `PHASE_3_REPORT.md`

## Phase 2 verification fix — transcript timestamp invariants (2026-10-05)

Fixed:
- Real-e2e transcript contained a segment ending at 8.00 s on a 5.952 s audio
  (faster-whisper final-segment overshoot; verified not a media or
  normalization bug via ffprobe of container/video/audio streams + WAV).
- Transcript schema v2: persisted timestamps must stay within
  `source_duration_s`; overshoots clamp with the adjustment count recorded
  in `timestamps_clamped`; segments starting past audio end are dropped;
  ordering violations still raise. 3 regression tests (suite now 112).

## Phase 2 — Source Ingestion + Media Intelligence (2026-10-05)

Added:
- ADR-013 (five-stage chained pipeline, idempotency-keyed stages, artifact
  reuse via SHA-256 + config fingerprint), ADR-014 (CPU-only media stack:
  faster-whisper int8, PySceneDetect, `av>=12,<15` pin) in `docs/adr/`
- `backend/src/shorts_factory/media/`: `ingest` (path-traversal guard,
  full-file SHA-256, duplicate detection by content, immutable copy with
  rollback — video bytes never stored in SQLite), `hashing` (`sha256_file`,
  `stable_fingerprint`), `ffmpeg` (`FFmpegService`: argument-array
  subprocesses only, `from_settings`/`is_available`/`probe`/`extract_audio`
  → 16 kHz mono PCM WAV with atomic `.part` writes; never trusts extensions),
  `transcribe` (`Transcriber` protocol, lazy faster-whisper, CPU int8),
  `transcript` (normalized schema v1, pydantic-validated before persistence),
  `scenes` (`SceneDetector` protocol, PySceneDetect ContentDetector,
  deterministic, schema v1)
- `pipeline/stages.py`: five resumable queue jobs
  (`source.validate → source.metadata → audio.extract → transcribe →
  scene.detect`) chained with idempotency key `pipeline:{source_id}:{stage}`;
  corrupt artifacts detected (checksum) and rebuilt; config-fingerprint
  reuse skips unchanged work; stage-weighted progress 0..1
- DB migration v2: `source_videos.size_bytes`, sha256 index, `jobs.source_id`,
  `artifacts.source_id` + `meta_json`
- API: `POST /sources/import` (404/409/415 errors), `GET /sources/{id}`,
  `POST /sources/{id}/analyze` (202, idempotent), `GET /sources/{id}/analysis`
  (per-stage status + artifacts), `/health` `ffmpeg_available`
- Projects UI wired: project list/create, source import, media info,
  Start Analysis, live stage status table (2s polling)
- 49 new backend tests (109 total) incl. synthetic-media fixtures; full
  Phase 1 suite re-run green
- Real local e2e test on 6 s CPU pipeline: 5/5 stages COMPLETED in 3.1 s
  (whisper base int8), correct transcript — see `PHASE_2_REPORT.md`

## Phase 1 — Foundation + Persistent State (2026-10-05)

Added:
- Monorepo: `apps/web` (Next.js UI shell) + `backend` (Python 3.12, FastAPI API + worker)
- ADR-010 (Python FastAPI backend, NestJS rejected), ADR-011 (SQLite-first), ADR-012 (own job queue) in `docs/adr/`
- Typed config (`SSF_` env prefix, `SecretStr` API keys, `.env.example` placeholders)
- Structured JSON logging with component/project/job context
- SQLite database with ordered migrations, WAL mode, foreign keys, CHECK-constrained job states
- Tables: `projects`, `source_videos`, `jobs`, `job_attempts`, `artifacts`, `schema_version`
- Persistent job queue: PENDING/RUNNING/COMPLETED/FAILED/CANCELLED/RETRYING state machine,
  claim/complete/fail, retries with attempt budget, cross-process cancellation, idempotency
  keys, stale-RUNNING recovery at worker startup, poll+event worker loop
- Worker entrypoint (`ssf-worker`) with cooperative test handlers (`test.echo`, `test.fail`, `test.sleep`)
- Filesystem storage layout: deterministic per-project directory tree, path-traversal-safe ids
- REST API (`ssf-api`, default 127.0.0.1:8750): health, projects CRUD-lite, source registration,
  job enqueue/list/get/cancel, queue status
- Next.js placeholder routes: Dashboard, Projects, Project detail, Jobs, Shorts, Settings
- 60 backend tests (config, db, storage, queue incl. crash recovery, API)
- Dev commands documented in `README.md`

## Initial specification

Added:
- local-first Shorts Factory
- full local mode
- OpenShorts-assisted mode
- offline AI computer
- persistent AI-agent memory
- job queue/recovery requirements
- full provenance
- prompt versioning
- AI response validation
- quality scoring model
- human approval gates
- source hashing
- reproducibility metadata
- storage cleanup
- reference repositories
# Duration range correction (2026-11-05)

- Restore saved wizard duration settings, submit each selected candidate with its original run bounds, and enforce requested bounds on newly generated candidate windows.
# Editorial transition picker (in progress, 2026-11-05)

- Add a multi-select transition picker to Create, store selections for generation, constrain automatic transition assignment, and protect referenced uploaded transitions from deletion.
# Editorial effects (2026-11-05)

- Add shared overlay upload and effect selection to Create, zoom/color controls, validated AI-assisted overlay placement with deterministic fallback, and effect compositing for single- and multi-shot renders.
# Transparent WebM compatibility (2026-11-05)

- Accept WebM alpha metadata and use alpha-capable VP8/VP9 decoding for visual overlays and transitions.
# Local starter overlays (2026-11-05)

- Added two creator-approved Mixkit ink overlays to the local media library with opt-in automatic placement and provenance; verified Create-screen previews in a browser.
# Moment types and transition previews (2026-11-06)

- Added selectable highlight/series moment types, evidence-grounded tags, preference-aware ranking, and five-star quality indicators.
- Added new FFmpeg transitions, real video previews, and validated AI-assisted selection with deterministic fallback.
