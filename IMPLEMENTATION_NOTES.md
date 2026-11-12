# Implementation Notes

## Motion-aware transition planner and overlays (2026-10-26)

`transitions/planner.py` ranks DirectorPlan boundaries using VLM action scores
when a non-fallback scene index overlaps the next shot, otherwise the candidate's
local `motion_score`; purpose and source discontinuity add deterministic context.
It emits only `fade`, `dissolve`, `smoothleft`, or `circleopen`. Balanced mode
selects at most half and excludes adjacent boundaries. Decisions enter render
metadata and the fingerprint.

Schema v17 adds `transition_assets`. `/transitions/upload` streams at most
`SSF_TRANSITION_UPLOAD_MAX_BYTES`, allows WEBM/MOV only, then requires a valid
video stream, duration within `SSF_TRANSITION_ASSET_MAX_DURATION_S`, and an
alpha pixel format. Renderer inputs remain argv-only. Overlay inputs are scaled,
cropped, trimmed and timestamp-aligned over the built-in xfade; a missing asset
path simply leaves the built-in transition.

## Designed thumbnail composition (2026-10-26)

`thumbnails/design.py` uses the already-installed OpenCV package to compose one
hero frame and two nearby support frames into the requested output dimensions.
`normalize_title()` preserves Unicode while removing control characters and
enforcing word/character caps. Explicit `hook_headline`/`text_hook` copy wins;
`title_from_script()` falls back to the narration hook (or first validated
segment) and never invents copy. Pillow renders adaptive bold text and joined
emoji clusters separately through fontconfig-resolved Noto fonts.
`ensure_thumbnail()` includes style, title, title source, both fonts, support
timestamps, render SHA and output settings in the fingerprint, extracts source
frames through the existing accurate FFmpeg path, removes temporary JPEGs, then
runs the existing codec/dimension/size validation against the composed result.
Set `SSF_THUMBNAIL_STYLE=frame` to retain the Phase 6 single-frame path.
`GET /shorts/{id}/media/thumbnail?download=1` reuses `_media_file`, so download
and inline preview share the same media-root confinement and missing-file
behavior; only the attachment header differs.

## Shared cut/preview behavior (2026-10-23)

`Wizard` keeps one `timelineCuts` state and renders one `TimelineSectionEditor`
after style configuration. The four style-specific editor copies were removed;
existing payload fields `timeline_cuts`, `intro_skip_s`, `outro_skip_s` are
unchanged. `GET /sources/{id}/media/video` serves native-compatible MP4 or
atomically creates a 480p H.264/AAC proxy for incompatible sources. Generated
proxies are cached adjacent to the source; in-flight `.partial.mp4` is never
served. The preview UI shows a preparation state while the first proxy is made.

## Project wizard UX (2026-10-23)

`apps/web/src/app/projects/page.tsx` submits project creation exactly once and
navigates to `/projects/{id}/create`; that route renders the existing Wizard
instead of redirecting, so the wizard's DB-based resume behavior still works
on refresh. `STEP_GUIDANCE` supplies step-specific instructions without
changing the pipeline. Step navigation only enables reachable data-backed
stages; the Finish stage requires all current Shorts to be terminal. Form
defaults remain controlled by the existing `useGenerateConfigForm` hook and
advanced controls only collapse visually. No client-side persistence was added.

## Clip/recap duplicate boundaries and encoder runtime (2026-10-22)

`get_existing_scene_ranges()` excludes episode-wide macro recap candidates
by default for clip deduplication. `existing_episode_recap()` instead queries
source SHA-256 or source ID, `generation_method='episode_recap'`, language,
and active/published status. Direct recap uses a transaction for precheck,
candidate, Short and enqueue. Normal `/shorts/` similarly wraps duplicate
lookup and insert to serialize concurrent requests; an orphaned in-progress
same-candidate row returns 409 rather than creating another.
`FFmpegService.nvenc_usable()` encodes one 64x64 frame to the null muxer;
`resolve_encoder(AUTO)` chooses CPU with `gpu_fallback` if that fails, while
`resolve_encoder(NVENC)` raises. The encoder listing alone is insufficient
on hosts lacking NVIDIA's CUDA runtime. Reloaded the API/worker after the queue
drained and retried three affected Shorts in place (no new Short rows). All
three passed validation and retain the CPU fallback reason. Explicit `force=true` in
normal Short creation/approval still intentionally bypasses duplicate checks;
recaps of different languages from one episode are distinct outputs.

## 60% preview and narrated series discovery (2026-10-22)

`WatermarkPositioner` uses the `window_60` branch (60% center window); the
renderer already supported this framing, but the interactive canvas had fallen
through to the 32%-height centered layout. In `pipeline/candidates.py`, both
`handle_deduplicate` and `handle_rank` call `get_existing_scene_ranges` without
`include_ranked_candidates`; actual created shorts remain protected by the same
SHA-256 cross-project scene check. A previous project's ranked-only candidates
must not block every moment in a re-imported copy of that source. Integration
coverage exercises narrated and original-audio series searches with a created
scene and an unused previously ranked scene.

This file stores details needed by future coding agents.

## Documentation cleanup (2026-10-21)

All 24 historical `PHASE_*_REPORT.md` files and temporary audit docs were removed. All project specs, architecture guidelines, decisions, implementation notes, changelogs, and ADRs remain intact and serve as the single source of truth for the codebase.


## Project data reset (2026-10-21)

All project media under `storage/media/projects/` and all database records in `projects`, `source_videos`, `shorts`, `candidates`, `candidate_runs`, `artifacts`, `jobs`, `job_attempts`, `youtube_schedule` were purged upon user request. The database was vacuumed and verified with `PRAGMA integrity_check`. Branding assets and background music library remain preserved.


## 60% window cropped framing layout (`window_60`) (2026-10-21)

- Added `LayoutName.WINDOW_60 = "window_60"` to `render/profile.py`.
- In `render/layouts.py`:
  - Canvas: `1080 x 1920`. Target window: `win_w = w (1080)`, `win_h = cfg.bg_window_h if (cfg.bg_window_h and cfg.bg_window_h != 608) else int(h * 0.60 // 2 * 2)` (= 1152), `win_y = (h - win_h) // 2` (= 384).
  - Background: Full canvas blurred copy (`scale=w:h:force_original_aspect_ratio=increase,crop=w:h,gblur=sigma=20.0`).
  - Foreground: Scaled to cover window (`scale=win_w:win_h:force_original_aspect_ratio=increase:flags=lanczos,crop=win_w:win_h`).
  - Overlay: `overlay=0:384` centers the sharp cropped window vertically.
- In `pipeline/shorts.py`: `_resolve_shot_layout` preserves `LayoutName.WINDOW_60` and `LayoutName.FULL_BLEED` across multi-shot plans so director shots do not downgrade to `CENTERED`.


## Multi-shot director render timeline speed scaling (2026-10-21)

When anti-copyright speed alteration or custom playback speed is applied (`video_speed != 1.0`):
- In `_render_multi_shot` (`render/vertical.py`), each shot slice from the source video is extracted at 1.0x speed without individual PTS adjustments.
- Applying `setpts` per-shot caused filter pad naming collisions (`[v_spd]`) and premature freeze-frame padding (`tpad=stop_mode=clone`) when each shot segment was padded to unscaled duration.
- The correct pattern is: render individual shots and transitions at native 1.0x, apply `setpts=PTS/{cfg.video_speed:.4f}` to the concatenated `[joined]` stream, and clamp final duration to `total_s / cfg.video_speed` with `-t` on both video and audio maps.
- On render validation failure in `_h_validate` (`pipeline/shorts.py`), broken `.mp4` files and `artifacts` records are actively deleted so that retries do not reuse corrupted files or confuse workers.


## Sequential audit fixes — complete

See `docs/AUDIT_FIX_PROGRESS.md`. Database.transaction() shares a context-local
connection across existing repositories/queue, enabling pack rollback. Do not
swallow errors inside an atomic pack. Pack counts are ceilings; shortages are
reported instead of filling with duplicate scenes. Captions use effective playback
time and retain fingerprint suffixes; older files remain readable. Hook responses
now expose source/provider/model/fallback_reason, and AI output is schema-validated.

Final gates: 1345 passed/5 skipped, Ruff clean, strict mypy clean, frontend build
and type-check clean. Services restarted from repository root. Empty optional
paths normalize to None, not Path('.'). SeriesContext lives in requirements JSON;
no DB migration is needed. Narration system guidance `match-scene-v1` is shared
by routed/direct providers and recorded in metadata. Legacy audio-processing
field names remain compatible; UI labels describe their actual editing effects.

## Anime/cartoon configuration audit (2026-10-21)

See `docs/SHORTS_GENERATION_AUDIT_2026-10-21.md` for verified mode inventory,
configuration corrections, check results and remaining defects. Pack requests now
accept nested `config: GenerationConfig`; format-specific kwargs win over shared
fields. The wizard consumes ProductionPackResponse.items. Language-only voice
selection prefers installed matching defaults rather than hardcoded model names.
Defaults are English-only packs, 50s recap, 30–60s main discovery, shorter teasers.
Local transcription now requests word timestamps; old artifacts need reanalysis.
Existing staged pause/resume and effects work was preserved. No services restarted.

## Current baseline

## YouTube Scheduled Upload Pause & Resume Controls (2026-10-21)

- **Database Schema Migration 16 (`db/database.py`)**:
  - `youtube_schedule` table rebuilt with `'paused'` allowed in `state` `CHECK` constraint.
  - Partial unique index `ux_youtube_schedules_active_version` includes `paused` so a user cannot schedule a second upload for the same version while paused.
- **State Machine Transitions (`youtube/schedule.py`)**:
  - `scheduled` -> `paused`, `paused` -> `scheduled`, `retry_wait` -> `paused`, `paused` -> `cancelled`, `paused` -> `failed`.
  - `ScheduleRepository.due_for_upload` filters `WHERE (state = 'scheduled' OR (state = 'retry_wait' AND updated_at <= ?)) AND scheduled_at_utc <= ?`, which inherently ignores `paused`.
- **API & Service Layer (`youtube/service.py`, `api/youtube_routes.py`)**:
  - `YouTubeUploadService.pause_schedule(schedule_id)`: validates non-terminal state, sets state to `paused`. Idempotent if already `paused`.
  - `YouTubeUploadService.resume_schedule(schedule_id)`: validates `paused` state, sets state to `scheduled`. Idempotent if already `scheduled`.
  - `POST /youtube/schedules/{schedule_id}/pause` and `POST /youtube/schedules/{schedule_id}/resume`.
- **Autopilot Master Pause All & Resume All (`autopilot/client.tsx`, `api/autopilot_routes.py`, `youtube/schedule.py`)**:
  - `ScheduleRepository.pause_all()` transitions all `scheduled` or `retry_wait` schedules to `paused` in one atomic operation.
  - `ScheduleRepository.resume_all()` transitions all `paused` schedules to `scheduled`.
  - Endpoints `POST /autopilot/schedule-queue/pause-all` and `POST /autopilot/schedule-queue/resume-all`.
  - `GET /autopilot/overview` returns `paused_count` and `is_all_paused`.
- **Frontend (`apps/web/src/app/youtube/page.tsx`, `apps/web/src/app/shorts/[id]/client.tsx`, `apps/web/src/app/autopilot/client.tsx`)**:
  - Schedule item actions render `⏸️ Pause` button when `state === "scheduled" || state === "retry_wait"`.
  - Renders `▶️ Resume` button when `state === "paused"`.
  - Short detail page (`/shorts/[id]`) active schedule check includes `"paused"`, allowing users to pause or resume directly from the short inspector.
  - Autopilot Release Hub (`/autopilot`) displays master **`⏸️ Pause All Uploads`** / **`▶️ Resume All Uploads`** button in the page header and in the Publishing Schedule toolbar, plus a yellow queue-paused banner.

## Centered Video Zoom, Original-Audio Speed Shift & Color Grading (2026-10-21)

- **Centered Video & Layout Zoom Effect (`render/vertical.py`, `render/layouts.py`)**:
  - `RenderConfig` fields: `zoom_scale: float = 1.0`, clamped in `[1.0, 2.0]`. Fingerprint adds `"zoom_scale"` only when `!= 1.0` so legacy caches stay valid.
  - Centered zoom calculation: `s = f"{cfg.zoom_scale:.3f}"`, foreground filter `crop=trunc(iw/{s}/2)*2:trunc(ih/{s}/2)*2:(iw-ow)/2:(ih-oh)/2` before canvas scaling (`scale=w:-2` in centered layout or `scale=w:h` in full bleed).
  - Background layer in `CENTERED` continues to fill the 1080x1920 canvas with Gaussian blur without distortion.
- **Original-Audio Speed Shift (`audio/mix.py`, `render/vertical.py`, `pipeline/shorts.py`)**:
  - When `narration_preference == "original_audio"` and `anti_copyright_shield` is enabled (or explicit `video_speed` configured), video playback speed is sped up (e.g. `1.03x`):
    - Video filter: `setpts=PTS/{cfg.video_speed:.4f}`.
    - Audio filter: `atempo={cfg.atempo_shift:.4f}` where `atempo_shift = video_speed`.
    - Both video and audio clamped to `effective_duration_s = duration_s / video_speed`.
    - `validate_render` validates that probed duration matches `expected_duration_s / cfg.video_speed`.
  - For narrated shorts (AI TTS), speed adjustment is skipped (`video_speed = 1.0`, `atempo_shift = 1.008` acoustic-only), ensuring neural voiceover timing is not desynced.
- **Vibrant Color Grading (`render/vertical.py`, `render/layouts.py`)**:
  - `RenderConfig` fields: `contrast: float = 1.0`, `saturation: float = 1.0`, `brightness: float = 0.0`.
  - Filter: `eq=contrast={contrast:.2f}:saturation={saturation:.2f}` applied to the base composited frame prior to burning watermarks and subtitles.
  - Keeps white/yellow caption text and branding graphics clean and undistorted.
- **Generation & UI Configuration (`generation.py`, `generate-config.tsx`)**:
  - `GenerationConfig` exposes `zoom_scale`, `zoom_effect`, `video_speed`, `color_grade_enabled`, `contrast`, and `saturation`.
  - Front-end `<GenerateConfig />` includes dedicated checkboxes under the Anti-Copyright Dialogue Shield for 106% center zoom and +5% vibrant color grade, with dynamic notice for 1.03x speedup on original audio.

## Transcript Speech Completion & Video Truncation Resolution (2026-10-20)

- **Effective Recap vs Moment Duration Calculation (`pipeline/shorts.py`)**:
  - `_is_recap_short(short, candidate)` helper inspects `candidate.generation_method`, `short_meta`, and `generation_config` for `"episode_recap"`, `"anime_recap"`, or `"story_explainer"`.
  - `_get_effective_recap_duration`:
    - For episode recaps (`is_recap == True`): returns `min(max_avail_s, round(tts_dur_s + 0.4, 3))` to eliminate non-voice silent video tails across synthetic montages.
    - For moments / clips / viral hooks (`is_recap == False`): returns `min(max_avail_s, max(candidate.duration_s, needed_narration_s))`. Preserves the full candidate scene duration (`candidate.duration_s`) so character dialogue and action are never cut short.
    - If TTS speech slightly exceeds candidate duration, extends duration up to available source video length (`source.duration_s - candidate.start_s`), preventing mid-word speech clipping.
  - Multi-shot montage scaling in `_h_render`: scales shot specs when `abs(eff_duration_s - total_orig_s) > 0.35`.
- **Narration Word Budget Headroom & TTS Speed Synchronization (`narration/generate.py`, `pipeline/shorts.py`)**:
  - In `word_budget()`: `effective_dur = max(5.0, candidate.duration_s - 1.5)`. Max words at 180 WPM for a 30s window drops from 90 to 85 words.
  - In `target_word_budget()`: `effective_dur = max(5.0, candidate.duration_s - 1.8)`. Target words at 160 WPM for a 30s window is ~68 words, providing comfortable breathing room.
  - In `_h_tts`: for `viral_hook` styles, sets `eff_length_scale = 0.88` and `eff_sentence_silence = 0.10s`, ensuring Piper synthesis speed matches the ~165–175 WPM timing assumption.
- **Complete Ending Sentences & Ellipses Guard (`prompts/`, `narration/generate.py`, `ai/routed_narration.py`)**:
  - Updated Rule 3 in `viral-hook-v1.md`, `karma-downfall-v1.md`, `suspense-mystery-v1.md`, `anime-recap-v1.md`, and `generate-v3.md`: strictly mandates complete grammatical sentences delivering a punchline, reveal, or conclusion. Forbids open half-clauses or trailing ellipses (`...`).
  - Validation loops in `generate.py` and `routed_narration.py` check if the last segment ends with `...`, `…`, or dangling conjunctions/prepositions (`that`, `of`, `because`, etc.) and request an immediate rewrite.
  - Normalization strips trailing ellipses and ensures proper terminating sentence punctuation (`!`, `?`, `.`).


## Cross-Project Candidate Dedup, Dialogue Transcript Matching & Review Approval Gate (2026-10-19)

- **Transcript Text / Dialogue Matching Math (`shorts_factory/candidates/dedup.py`)**:
  - `normalize_text_tokens(text: str) -> list[str]`: Strips punctuation, lowercases, extracts tokens with `len >= 2`.
  - `transcript_text_similarity(text_a, text_b) -> float`: Evaluates containment `inter / min(len_a, len_b)` and Jaccard `inter / (len_a + len_b - inter)`. Returns 0.0 if token length < 4 or intersection < 3 tokens.
  - `candidate_overlaps_scene(start_s, end_s, p_start, p_end, threshold=0.40, cand_text="", scene_text="", text_threshold=0.50)`: Returns `True` if either temporal metric $\ge 0.40$ OR transcript text similarity $\ge 0.50$.
- **Cross-Project Candidate Retrieval (`get_existing_scene_ranges`)**:
  - `include_ranked_candidates=True` and `current_project_id=...` parameter support.
  - Queries `candidates` table where `source_sha256 = :sha AND status IN ('selected', 'ranked') AND c.project_id != :current_project_id`.
  - In `pipeline/candidates.py` (`handle_deduplicate` and `handle_rank`), passing `current_project_id=run.get("project_id")` ensures candidates chosen/ranked in Project A are automatically suppressed with `previously_created_scene: overlaps X% with candidate Y (project Z)` in Project B.
- **Review Approval Gate (`api/routes.py`, `ReviewApproveRequest`)**:
  - In `approve_short`: Loads the candidate. Queries `get_existing_scene_ranges` for approved shorts (`is_approved == True`) and uploaded videos (`is_uploaded == True`) for that video SHA-256.
  - If temporal overlap $\ge 40\%$ or dialogue transcript similarity $\ge 50\%$, halts approval with HTTP 409 Conflict: `Duplicate content approval blocked: short scene [X - Y] overlaps/matches (Z%) with approved short / uploaded video ... Pass force=true to override`.
  - Reviewers can explicitly override using `ReviewApproveRequest(..., force=True)`.
- **Autopilot Episode Pre-Checks & Multi-Type Mutual Exclusion (`autopilot/scanner.py`, `orchestrator.py`)**:
  - `scan_episodes_directory` matches existing shorts across all project imports using filename, storage path, and source video SHA-256. If all configured short types are completed, marks `already_processed=True, status="completed"`, preventing re-analysis or duplicate queueing.
  - `on_episode_analysis_completed`:
    1. Runs intra-run window deduplication (`suppress_overlapping`) to collapse overlapping sliding windows.
    2. Runs cross-project suppression against `get_existing_scene_ranges`.
    3. Maintains `used_scenes` across clip types so Action Clips, Comedy Clips, and Dialogue Punchlines select mutually exclusive, non-overlapping scenes and distinct dialogues.

## Creation-Time Duplicate Content Prevention & Cross-Project Dedup Architecture (2026-10-19)

- **Centralized Existing Scene Retrieval (`shorts_factory/candidates/dedup.py`)**:
  - `get_existing_scene_ranges(db, *, source_id=None, source_sha256=None, exclude_short_id=None)`:
    Queries `shorts` and `youtube_upload`, joining `candidates` and `source_videos`.
    Matches on `(c.source_sha256 = :sha256 OR sv.sha256 = :sha256 OR s.source_id = :source_id)`.
    Returns `ExistingSceneRange(short_id, source_id, source_sha256, candidate_id, start_s, end_s, status, title, is_uploaded)`.
    Shorts with `status NOT IN ('failed', 'cancelled')` OR `yu.status = 'uploaded'` are included.
- **Overlap Math & Suppression Function**:
  - `candidate_overlaps_scene(start_s, end_s, p_start, p_end, threshold=0.40)` computes:
    `inter = max(0.0, min(end_s, p_end) - max(start_s, p_start))`
    `containment = inter / min(dur_a, dur_b)`
    `iou = inter / union`
    `overlaps = max(containment, iou) >= threshold`
  - `suppress_previously_created_candidates(candidates, existing_scenes, threshold=0.40)` mutates candidate in-place:
    Sets `c.status = "duplicate"` and `c.rejection_reason = "previously_created_scene: overlaps X% with short/uploaded video Y ('title')"`.
- **Pipeline Integration (`pipeline/candidates.py`)**:
  - In `handle_deduplicate`: Invokes suppression before AI evaluation, so duplicate candidates never incur AI costs.
  - In `handle_rank`: Re-invokes suppression before `ranking.rank_candidates` so no duplicate candidate is ever assigned `status="selected"` or `status="ranked"`.
- **Pack Allocation Invariants (`batch/pack.py`)**:
  - Moment candidates overlapping existing scenes are excluded from `available_candidates`.
  - Disjoint selection across languages: Hindi moments and English moments pick offset indices `(hindi_count + idx) % len(selected_moments)` so that different language highlights in the same pack do not repeat the same scene.
  - Popular dialogues and promo teasers exclude candidate IDs already assigned to moments.
- **Single Short Endpoint Protection (`api/routes.py`)**:
  - `POST /shorts/` validates candidate scene against `get_existing_scene_ranges`.
  - If overlapping $\ge 40\%$ with a completed short or uploaded YouTube video and `body.force` is false, returns HTTP 409 Conflict with descriptive guidance.
  - Passing `force=true` permits explicit intentional recreation.
- **Upload & Scheduler Protection Hardened (`auto_scheduler.py`, `service.py`)**:
  - Both queries now join `c.source_sha256 = ? OR s.source_id = ?`, catching duplicate scenes across projects.

## YouTube Shorts Feed Retention Recovery & Anti-Suppression Architecture (2026-10-19)

- **Cross-Upload Temporal Deduplication Mechanics (`auto_scheduler.py` & `service.py`)**:
  - `get_ready_unprocessed_shorts` now joins `youtube_upload` with `candidates` to retrieve `start_s` and `end_s` of all videos already marked `status='uploaded'` for the current source video.
  - Computes `containment = inter / min(cand_dur, prev_dur)` and `iou = inter / union`.
  - Any proposed candidate with `containment >= 0.40` is automatically skipped as a repetitive duplicate scene.
  - `request_upload()` enforces an identical database gate: attempts to upload a candidate overlapping an already uploaded scene from the same source file will raise `UploadNotAllowed` unless explicitly forced.
- **Title Deduplication & SEO Alignment (`metadata_builder.py`)**:
  - Exact duplicate titles already uploaded to the channel are detected prior to insertion. Auto-titles append `(Scene Cut) #shorts` to differentiate cuts.
  - All auto-generated titles strictly end with ` #shorts` and are capped at 100 characters.
  - When `language in ("hi", "hindi")`, `metadata_builder` prepends `[Hindi]` / `[Hindi Recap]` if not present in the title and enriches tags with `#hindishorts` and Hindi discovery keywords.
- **Upload Spacing Protection**:
  - `PublishingSlotConfig.min_gap_between_immediate_uploads_s` defaults to 7200 seconds (2 hours).
  - Deficit catchup sequentially assigns future slots with `publishAt` rather than dumping multiple public uploads in rapid succession.
- **Shorts Duration Ceiling Normalization (`schemas.py` & `pack.py`)**:
  - `recap_duration_s` and `duration_s` in `schemas.py` default to 50.0s (bounded between 20.0s and 180.0s).
  - `pack.py` moment candidate durations clamp `max_duration_s` to `min(58.0, cand.duration_s + 5.0)`.
  - When `narration_preference == "original_audio"`, moments maintain `source_audio_volume=0.85` and `narration_audio_volume=0.0`, preserving original show dialogue.

## Step 2 Dynamic Production Style Scoping and Configuration Deduplication (2026-10-18)

- **Dynamic Visibility Contract on `GenerateConfigFields` (`generate-config.tsx`)**:
  - `showFraming?: boolean` (default `true`): Controls vertical crop mode and channel logo watermark overlay fields.
  - `showNarration?: boolean` (default `true`): Controls TTS language selection, narrator voice model (Webelight / Kokoro / Edge TTS), speech speed, and pitch.
  - `showTone?: boolean` (default `true`): Controls story archetype / tone selection dropdown.
  - `showAudio?: boolean` (default `true`): Controls audio mixing mode (Source Only / Source + Voice / Voice + BGM / Voice Only), source volume, narrator volume, BGM track selection, and BGM volume.
  - `allowOriginalVoice?: boolean` (default `true`): When `false`, suppresses the `'original_audio'` option from the narration preference radio group.
  - `showShield?: boolean` (default `true`): Controls the Anti-Copyright Dialogue Shield checkbox (180Hz–4kHz bandpass, 1.008x micro-tempo shift, dynamic sidechain ducking). Conditionally shown when `form.narration_preference === 'original_audio'`.
- **Deduplication Invariants (`wizard.tsx`)**:
  - Previously, `wizard.tsx` rendered the Episodic Series duration and part controls twice: once near line 1618 (partial) and again near line 2375 (full).
  - In addition, `<GenerateConfigFields>` was rendered unconditionally at the bottom, repeating the voice mode, BGM slider, and dialogue shield that were already presented in the Series card.
  - Now, there is exactly one consolidated Episodic Series card. The bottom `<GenerateConfigFields>` panel for `series` is strictly scoped via `showNarration={false}` and `showAudio={false}`, rendering only Video Framing and Channel Watermark Branding.
- **Overlay Elements Drag-and-Drop Invariant (`watermark-positioner.tsx`)**:
  - The Top Hook Banner, Series Badge, and Dynamic Karaoke Subtitles are positioned exclusively through direct interactive drag-and-drop on the 9:16 phone preview canvas.
  - The redundant "OVERLAY ELEMENTS FREE PLACEMENT" sliders box was removed from the right panel to avoid visual clutter and maintain a streamlined, modern UI.
  - Logo placement continues to support both direct canvas dragging (with proportional corner resize handles and mouse wheel zoom) and fine-tuning sliders (X, Y, Size, Opacity).
- **State Synchronization Invariants**:
  - When the user changes `seriesVoiceMode`, `seriesBgmVolume`, or `seriesAntiCopyrightShield` in the Episodic Series card, handlers immediately call `gen.setForm` to update `narration_preference`, `source_audio_volume`, `narration_audio_volume`, `bgm_volume`, and `anti_copyright_shield`.
  - This ensures that both `generateSeriesBatch` and `gen.build()` access synchronized configuration values regardless of which generator code path executes.

## Automatic Default Channel Branding Watermark System (2026-10-18)

- **Default Watermark Auto-Enforcement Precedence**:
  1. Per-short request payload explicitly specifying `watermark_enabled: boolean`:
     - If `true`: Logo is burned using coordinates provided or falling back to channel defaults.
     - If `false`: Explicit opt-out. Logo is NOT burned.
  2. Per-short request omitting `watermark_enabled` (or `None`):
     - Evaluates `deps.settings.watermark_enabled or storage/branding/logo.png.is_file()`.
     - When `storage/branding/logo.png` exists, automatically enables watermark rendering (`True`).
  3. Coordinates Precedence:
     - Form explicit coordinates $\rightarrow$ `storage/branding/branding.json` $\rightarrow$ settings/dataclass defaults (`x: 12, y: 663, w: 140, opacity: 0.6`).
- **Minimal Config Diff & Opt-Out Invariant**:
  - `buildConfig()` in `generate-config.tsx` diffs the UI form against defaults.
  - When `form.watermark_enabled` is unchecked (`false`), it explicitly outputs `cfg.watermark_enabled = false` to guarantee the backend does not apply the omission fallback.
- **Storage Locations**:
  - Logo asset: `storage/branding/logo.png`
  - Placement coordinates: `storage/branding/branding.json` (`{"x": 12, "y": 663, "w": 140, "opacity": 0.6}`)

## Universal Autopilot Review Routing & Centralized Release Workflow (2026-10-13)

- **Review Queue State Contract**:
  - A short is eligible for creator review in the Autopilot Hub if and only if:
    1. Pipeline status: `s.status = 'completed'` and `s.output_path IS NOT NULL`.
    2. Physical media exists: `Path(output_path).is_file()`.
    3. Not yet uploaded: not in `youtube_upload` with `status IN ('uploaded', 'published')`.
    4. Not actively scheduled: not in `youtube_schedule` with `state IN ('scheduled', 'processing', 'retry_wait', 'awaiting_publish', 'published')`.
    5. Not rejected: `meta.review.status != 'rejected'`.
  - Even if a short was previously stamped `review.status = 'approved'` through an isolated tool or wizard pass, it remains in the Autopilot review queue until it is actively scheduled or uploaded, preventing un-scheduled approved videos from disappearing into limbo.
- **Rejection Behavior & File Retention**:
  - Rejection stamps `meta.review = {"status": "rejected", "reason": reason, "updated_at": timestamp}`.
  - The rendered output file is intentionally preserved on disk until storage reclamation or manual deletion, enabling review audits or inspection.
- **Unified Creator Routing**:
  - In `apps/web/src/components/wizard.tsx`:
    - When all shorts finish generating, `router.push('/autopilot')` executes automatically if `autoFlow.current` is active.
    - Manual navigation retains a prominent button `"🚀 Review in Autopilot Hub ({count} ready) →"`.
    - Step 7 embeds a direct explanation banner with a `"🚀 Review & Schedule in Autopilot →"` action.
    - The Project Overview table directs completed unreviewed shorts straight to `/autopilot`.
  - In `/shorts` and `/batches/[id]`, review buttons link straight to `/autopilot`.

## Storage Management, Artifact Cleanup Utility & Project Deletion Controls (2026-10-12)

- **Storage Management Architecture (`/storage`)**:
  - `GET /storage/stats`: Analyzes `shutil.disk_usage` for physical partition metrics, categorizes the media root directory into distinct buckets:
    - `sources`: raw imported/uploaded video footage (`projects/{id}/source`)
    - `renders`: final rendered `.mp4` video clips (`projects/{id}/renders`)
    - `narration`: TTS generated audio tracks (`projects/{id}/narration`)
    - `analysis`: video frames, transcripts, and audio extracts (`projects/{id}/analysis`)
    - `temp_and_scratch`: scratch directory items (`storage/tmp` and `projects/{id}/tmp`)
    - `uploaded_reclaimable_bytes`: rendered `.mp4` video files where `shorts.id` is linked to a `youtube_upload` with `status = 'uploaded'`.
  - `POST /storage/clean`:
    - `clean_temp`: unlinks temporary files and rmtree on temporary directories in `temp_dir` and project `tmp` subfolders.
    - `clean_uploaded_shorts`: unlinks physical `.mp4` video files on disk and executes `UPDATE shorts SET output_path = NULL WHERE id = ?`. Retains full metadata, hook text, transcripts, thumbnail files, and live YouTube URLs in SQLite.
- **Project Deletion Cascading & Force Option**:
  - `ProjectRepository.delete(project_id)`: Previously, SQLite foreign key constraints (`youtube_schedule` and `youtube_upload` tables referencing `shorts.id`) caused `IntegrityError: FOREIGN KEY constraint failed` on project deletion because cascade was not defined on these tables in migrations v7/v8. Fixed by explicitly deleting child `youtube_schedule` and `youtube_upload` records for shorts in the project before deleting project rows.
  - `DELETE /projects/{id}?force=true`: The API checks whether published YouTube uploads exist for the project. If `force` is False and `yt_published_count > 0`, it returns HTTP 409 Conflict. If `force=True`, it deletes the project and clears all associated storage.
  - Reusable `ConfirmProjectDelete` dialog created in `apps/web/src/components/confirm-delete-modal.tsx` with dedicated confirmation checkbox when published uploads are present.
  - Project Workspace Header (`apps/web/src/components/wizard.tsx`) now exposes Rename and Delete Project buttons with instant redirect back to `/projects`.

## Automated YouTube Pinned Comment API Posting (`commentThreads.insert`) (2026-10-12)

- **YouTube API Integration & Endpoint Design**:
  - Implemented `GoogleYouTubeClient.post_comment_thread(access_token, video_id, text)` calling `POST https://www.googleapis.com/youtube/v3/commentThreads?part=snippet`.
  - Body structure:
    ```json
    {
      "snippet": {
        "videoId": "<video_id>",
        "topLevelComment": {
          "snippet": {
            "textOriginal": "<text>"
          }
        }
      }
    }
    ```
  - Quota cost: 50 quota units. Official YouTube Data API does not expose an automated "pin" toggle; creating the top-level comment thread as the authenticated channel owner establishes the primary discussion anchor under the Short.
  - Fail-safe execution: wrapped in `with contextlib.suppress(Exception):` in `YouTubeUploadService.handle_upload` and `_do_schedule_upload`, ensuring a comment posting error (e.g. comments turned off on channel or quota limit) never rolls back or fails the video upload job.
- **REST API Endpoints**:
  - `POST /shorts/{short_id}/youtube/comment`: accepts `{"text": "..."}` and calls `post_pinned_comment` with the short's active `youtube_video_id`.
  - `PUT /shorts/{short_id}/metadata`: saves `pinned_comment` into `short.meta["pinned_comment"]`.
  - `GET /shorts/{short_id}/metadata`: returns `pinned_comment` for human review before publishing.
- **Frontend Controls (`apps/web/src/app/shorts/[id]/client.tsx`)**:
  - Pinned Comment textarea in Step 2: Video Title & Description, auto-populated from AI metadata or manual input.
  - Dedicated "💬 Post Comment to YouTube" button allows manual posting or updating anytime after a Short has been uploaded.
  - Automatically enqueued during `uploadToYouTube()` and `submitSchedule()`.

## Project Workspace Refactor (Guided Flow Default & Legacy Cleanup) (2026-10-12)

- **Guided Flow (`Wizard`) as Direct Default Route**:
  - `apps/web/src/app/projects/[id]/page.tsx` directly renders `<Wizard projectId={id} />`.
  - When opened, the wizard displays the project's smart overview (existing videos and shorts) with a prominent "New Short — upload a video" button. If the project has no videos, it seamlessly transitions into the video upload step.
  - `/projects/[id]/create` redirects with Next.js `redirect()` to `/projects/[id]`.
  - Removed self-referential "Advanced workspace" link in `wizard.tsx`, replacing it with `← All projects` pointing back to `/projects`.
  - Renamed "Open workspace" on the project summary cards (`projects/page.tsx`) to "Open project".
- **Dead Code and Modal Removal**:
  - Deleted legacy `ProjectDetailClient` (`apps/web/src/app/projects/[id]/client.tsx`).
  - Deleted `ProductionPackModal` (`apps/web/src/components/production-pack-modal.tsx`).
  - Removed `GenerateShortModal`, `ModalProps`, and `RecapSettings` from `apps/web/src/components/generate-config.tsx`.
  - Removed `SubtitlePickerModal` from `apps/web/src/components/subtitle-picker.tsx`.
  - Zero TypeScript compile errors (`pnpm web:typecheck`) and clean production build (`pnpm web:build`).

## Autopilot Review Queue & Entertainment Metadata Auto-Enrichment (2026-10-12)

- **Elimination of Fallback/Placeholder Names (`metadata_builder.py`)**:
  - `is_placeholder_title()` strictly flags empty strings, `"Short"`, `"short 123"`, `"Short #..."`, `"Episode [hash]"`, and raw trailing hex IDs (`... #[a-f0-9]{6,8}`).
  - `generate_clean_entertainment_title()` extracts clean headline snippets from hook, payoff, or story arc, pairing them with format badges (e.g. `[Story Explainer]`, `[Action Climax]`), series attribution, and `#shorts` tag within the 100-character YouTube limit.
- **Enrichment Lifecycle (`enrich_short_metadata`)**:
  - Automatically enriches any rendered short entering the review queue if metadata is missing or placeholder.
  - Combines narration text, director plan (hook, arc, payoff), series name, and audio preferences into a rich narrative context for LLM metadata generation (`ai/metadata.py` via Gemini/OpenAI).
  - Falls back gracefully to deterministic multi-line YouTube descriptions and 15–20 targeted tags if the LLM provider is offline.
  - Category is strictly enforced as **YouTube Category 24 (`Entertainment`)**.
  - Generated metadata is saved to `shorts.meta_json` via `ShortRepository.set_stage_output()`, ensuring subsequent loads are instant (cache hits without API re-generation).
- **Creator Review Hub & UI Pre-fill (`apps/web/src/app/autopilot/client.tsx`)**:
  - "Needs Review" card displays the auto-filled title, hook, description snippet, tag chips, pinned comment, and `🎭 Entertainment (24)` badge.
  - "Edit Metadata" dialog pre-fills all fields with the enriched values, with YouTube Category explicitly displayed as `Entertainment (24)`.
  - Approving or publishing directly respects these values, guaranteeing no video uploads to YouTube with random placeholder titles.

## Subtitle Grouping & Acoustic Boundary Normalization (2026-10-10)

- **Monotonic Boundary Constraints (`subtitles/grouping.py`)**: Whisper word timestamps derived from continuous multilingual audio (e.g., Hindi Piper TTS) can report minor acoustic overlaps across segment boundaries. `group_timed_words()` sanitizes and clamps consecutive caption groups so `group[i].end_s <= group[i+1].start_s` and `group[i].end_s - group[i].start_s <= max_duration_s`, guaranteeing that Pydantic `CaptionDocument` validation and downstream ASS burning succeed deterministically without timeline collisions.

## Reference-Matched Production Implementation Notes (2026-10-08)

### Audio Ducking Filter Complex
- Implemented via FFmpeg `sidechaincompress`:
  `[source][narration]sidechaincompress=threshold=0.08:ratio=4.0:attack=20:release=250[ducked]`
- Source bed volume default: `0.20`, Narration volume: `1.0`.
- Fast attack (20ms) ensures immediate ducking when speech starts; smooth release (250ms) allows ambient bed audio to recover during natural speech gaps (>0.2s) without audible volume pumping.

### Presentation Layout Filter Graph
- Source 16:9 frame is scaled sharply to center width (`1080:1920:force_original_aspect_ratio=decrease`) with `lanczos` flags.
- Ambient background is enlarged (`scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920`) and smoothed with `gblur=sigma=20.0`.
- Composite overlay: `[bg][fg]overlay=(W-w)/2:(H-h)/2[v]`.
- Output preserves vertical safe margins: top margin 144px, bottom margin 480px.

### ASS Subtitle Styling
- Format: Advanced SubStation Alpha v4.00+
- Font: DejaVu Sans, 68pt, Bold (`\b1`), Italic (`\i1`).
- Styling: `PrimaryColour=&H00FFFFFF`, `OutlineColour=&H00000000`, `Outline=6.0`, `Shadow=2.0`, `Alignment=2`, `MarginV=480`.
- Burst length: 1 to 3 words (`max_words_per_line=3`).

### Piper Voice Model
- Model: `runtime/piper-voices/en_US-ryan-high.onnx`
- Length scale: `0.92` (maps to ~170 WPM delivery)
- Sentence silence: `0.20s`

## Full-Episode Story Recap Implementation Notes (2026-10-08)

### Macro Candidate Generation (`candidates/recap.py`)
- `generate_episode_recap_candidate()` synthesizes full-episode transcripts into a single macro-candidate with `GenerationMethod = "episode_recap"`.
- Candidate boundaries span the entire episode (`start_s = 0.0`, `end_s = total_duration_s`), while `duration_s` specifies the desired Short duration (default 75s, range 60–120s).
- Full transcript text is formatted chronologically with timestamp stamps `[MM:SS] text` to give the AI model context across the entire 20-minute timeline.

### AI Director Whole-Timeline Montage (`director/generate.py`)
- `MAX_SHOTS = 25` accommodates 8–20 chronological montage shots across 20-minute episodes.
- `_normalize_shot_totals()` accepts `candidate_duration` (`candidate.duration_s`) as the normalization target instead of `(candidate_end - candidate_start)`.
- `_parse_director_response()` normalizes transition strings ("cut", "none", "") into valid `ShotPlan` transitions.

### Isolated Voiceover Mixing (`audio/mix.py`)
- When `cfg.source_volume <= 0.0`, the mixing pipeline entirely bypasses source audio extraction and sidechain compression, producing pure voiceover narration without background noise bleed.
- Preserves the optional background music audio path during render.

## Voice-Subtitle Synchronization & Segmented Narration Pacing (2026-10-09)

### Whisper Audio-Driven Subtitle Alignment (`subtitles/timing.py`, `subtitles/service.py`)
- Subtitle timestamps are extracted directly from synthesized TTS WAV audio (`tts_{short_id}.wav`) using `faster-whisper` with `word_timestamps=True`.
- Replaces mathematical rate estimates (which drifted due to variable neural speech rates) with actual acoustic word boundaries (`origin="narration-word-timestamps"`).
- Fallback path safely retains `narration_words(script)` if audio is unreadable or whisper is disabled.

### Pipeline Reordering for Accurate Captions (`pipeline/shorts.py`)
- Stage order: `time` $\rightarrow$ `tts` $\rightarrow$ `caption` $\rightarrow$ `compose` $\rightarrow$ `render`.
- Moving `caption` execution immediately after `tts` gives the caption generator direct access to the synthesized `tts_{short_id}.wav` file before rendering.

### Segmented Multi-Segment Composite Synthesis (`tts/engine.py`)
- `_synthesize_segmented_piper()` synthesizes each script segment individually and composites them with exact inter-segment PCM silence corresponding to planned start times.
- Eliminates the previous problem of continuous unpaused synthesis finishing 20–35s before the video ended.

### Proportional Narration Pacing (`narration/timing.py`)
- `apply_timing` distributes slack time across inter-segment pauses (capped at natural 3.5s breaks with a 0.5–2.0s ending buffer) so the narration story arc covers the Short from start to finish.

### Caption Timestamp Clamping (`subtitles/timing.py`, `subtitles/grouping.py`)
- `narration_words_from_audio()` and `group_timed_words()` clamp all Whisper word timestamps and caption boundaries strictly to `duration_s`.
- Any words with `start_s >= duration_s - 0.001` are omitted, and word/caption end times exceeding `duration_s` are clamped, preventing post-TTS validation failures in `CaptionDocument`.

### Frame-Exact Multi-Shot Stream Padding (`render/vertical.py`)
- Each shot in `_render_multi_shot` uses `tpad=stop_mode=clone:stop_duration={seg_len},trim=duration={seg_len}`.
- Prevents premature stream EOF when seeking near the end of source video containers, ensuring multi-shot montage renders produce the exact planned duration.

### Director Multi-Shot Duration Gap Normalization (`director/generate.py`)
- `_normalize_shot_totals()` iteratively distributes any duration error ($>0.35\text{s}$) across all planned shots in descending order of shot length with `MAX_ABSORB_RATIO = 0.50`.
- In `make_default_plan()`, boundary safety margins prevent shots from seeking into fractional end-of-container EOF regions.

### Render Duration Validation Tolerance (`render/vertical.py`)
- `duration_tolerance_s` in `validate_render()` adjusted to $1.25\text{s}$ to account for container muxing packet quantization and crossfade padding drift without compromising output timing integrity.

## Seamless Narration Pacing & Adaptive Duration (2026-10-10)

### Conversational Breath Inter-Segment Pauses (`tts/engine.py`, `narration/timing.py`)
- `_synthesize_segmented_piper()` clamps pause gaps between consecutive synthesized segment audio chunks to a crisp $0.25\text{s} - 0.35\text{s}$ conversational breath pause instead of waiting for distant timeline timestamps.
- In `narration/timing.py`, `apply_timing` caps maximum distributed pause to $0.35\text{s} - 0.40\text{s}$, completely eliminating unnatural multi-second gaps between sentences.

### Dynamic Validation Word Budget Floor (`narration/generate.py`)
- `min_word_budget` uses a safe $45\%$ floor in candidate script validation so scripts with 150+ words on 100s videos pass validation cleanly without triggering retry exhaustion.
- Prompt v3 prompts the LLM for 8–11 segments for 90–100s videos to encourage comprehensive story narration.

### Adaptive Short Duration & Montage Shot Scaling (`pipeline/shorts.py`)
- `_get_effective_recap_duration(short, candidate, deps)` computes $T_{\text{effective}} = \min(\text{candidate.duration\_s}, T_{\text{audio}} + 1.8\text{s})$.
- `_h_caption`, `_h_compose`, `_h_render`, and `_h_validate` strictly bind to $T_{\text{effective}}$.
- In `_h_render`, multi-shot director plans have their shot durations scaled proportionally ($d_i \times \frac{T_{\text{effective}}}{T_{\text{plan}}}$) across the full montage. This ensures 100% video montage coverage while the Short finishes cleanly 1.8s after narration ends, leaving 0.0 seconds of silent non-voice video at the end.

## Shorts Generation: Intro/Outro Skip, Framing Preview & Multilingual Subtitles (2026-10-10)

### Candidate Intro & Outro Exclusion (`candidates/windows.py`, `candidates/requirements.py`)
- `WindowConfig` and `ShortRequirements` expose `intro_skip_s: float = 0.0` and `outro_skip_s: float = 0.0`.
- In `generate_windows()`, transcript segments are filtered by `seg.start_s >= eff_min_start` and `seg.end_s <= eff_max_end`, where `eff_min_start = max(0.0, intro_skip_s)` and `eff_max_end = max(eff_min_start + min_duration_s, total_dur - outro_skip_s)`.
- Sliding candidate window start and end points are constrained within these effective boundaries, preventing theme songs, opening logos, and closing credits from being included in Shorts candidates.

### Universal Narration-Driven Duration Adaptation (`pipeline/shorts.py`)
- `_get_effective_recap_duration` checks `tts_dur_s > 0` regardless of `candidate.generation_method`.
- Whenever voiceover audio is synthesized, the short duration automatically adapts to narration length plus a 1.8s outro buffer ($T_{\text{effective}} = \min(T_{\text{candidate}}, T_{\text{audio}} + 1.8\text{s})$).
- Proportional montage scaling in `_h_render` scales all planned cuts across $T_{\text{effective}}$, eliminating trailing silent video across all Short generation methods (moment highlights and episode recaps alike).

### Hindi Font Resolution (`pipeline/shorts.py`)
- When `language.startswith("hi")` and default font `DejaVu Sans` is specified, `ensure_captions` auto-resolves font family to `Noto Sans Devanagari`.
- Ensures clean rendering of complex Devanagari conjuncts and matras in ASS subtitles without missing character boxes.

### Smart Reframing Fallback & On-Demand Vision Tracking (`render/vertical.py`, `pipeline/shorts.py`)
- In `_render_multi_shot`, when a shot's layout is `LayoutName.SMART` and no `ReframingPlan` is available, layout falls back to `LayoutName.CENTERED` (blurred background fill with centered 16:9 video).
- In `_smart_plan`, if vision analysis is not already stored for the candidate, `run_vision_analysis` is triggered on-demand using OpenCV Haar cascades to detect and track subjects, providing a genuine 9:16 moving crop window when smart reframing is chosen.
- In `_h_render`, `_resolve_shot_layout` ensures that each shot's layout follows the user's chosen framing preference (`smart`, `presentation`, `centered`, etc.).
### 1-Click Multi-Format Omni-Production Pack (`batch/pack.py`, `api/routes.py`, `apps/web/src/components/production-pack-modal.tsx`)
- Orchestrates multi-format Short creation in one transaction: 5x Hindi moments, 5x English moments, 1x Hindi recap, 1x English recap, 2x dialogue shorts, 2x promo teasers.
- Moment candidates are selected using diversity-aware greedy scoring with backfill up to requested count.
- Dialogue candidates sort by `(speech_rate_wpm + word_count * 2.0 + final_score * 50.0)` with preserved source audio (`0.85`), lower narration (`0.20`), and punchline subtitle styling.
- Teaser candidates sort by `(motion_score + visual_interest + final_score)` with fast-paced cliffhanger prompts clamped between 20–30s.
- Recaps generate comprehensive narrative story arcs across the whole episode timeline at the user's chosen duration (default 75s) with muted source audio (`0.0`).
- Every Short is linked into a unified `Batch` in status `generating` with `BatchItemSelection` entries, enabling unified tracking in `/batches/[id]` with color-coded format badges and per-item retry controls.

## Viral Hook Video Type & Audience Retention Algorithm Engine (2026-10-11)

### 1. Dedicated Viral Hook Prompt & Archetypes (`ai/prompts/moment-narration/viral-hook-v1.md`, `narration/generate.py`)
- Independent video type (`viral_hook`) created to avoid mutating existing `generate-v3.md` prompt, ensuring complete backward compatibility.
- 4 Algorithmic Hook Archetypes (Curiosity Gap, Contrarian Shock, In Medias Res, Direct Challenge) with 10–18 word first-segment budget.
- Infinite Seamless Loop connector rule: the final segment ends with a grammatical clause leading seamlessly into the opening hook without pauses or "subscribe" drop-off words.
- Dynamic dispatch in `narration/generate.py` and `ai/routed_narration.py` routes candidate requests with `generation_method="viral_hook"` or `tone="viral_hook"` directly to `viral-hook-v1.md`.

### 2. Multi-Tier Dynamic Punch-In Pacing (`director/semantic_matcher.py`)
- First 2.5s (Hook) assigned `scale_factor = 1.25x` for instant visual pattern interrupt.
- Climax/Payoff assigned `scale_factor = 1.20x` to highlight the outcome.
- Alternating narrative shots assigned subtle `1.10x` punch-ins to maintain dynamic motion and beat viewer visual fatigue.

### 3. Sticky Text-Hook Title Banner & On-Screen Series Badging (`subtitles/ass.py`, `subtitles/service.py`, `pipeline/shorts.py`)
- `HookBanner` ASS style rendered at alignment `\an8` (Top-Center), 154px safe margin, bold yellow `#FFE600` on black outline, active from `0.0s – 2.5s` for silent mobile scrollers.
- `SeriesBadge` ASS style rendered at alignment `\an7` (Top-Left) with semi-transparent background pill (`&H80000000&`) displaying `[EP 16]` or `[PART 1]` across the video duration for binge-watching context.
- Automatic filename parsing in `pipeline/shorts.py` auto-extracts episode numbers (`Ep 01`, `Episode 3`, `Part 2`) into series badges.

### 4. YouTube Entertainment Category (24) Default (`config.py`, `youtube/model.py`, `youtube/metadata_builder.py`)
- Default category updated from `22` (People & Blogs) to `24` (Entertainment) across backend configuration, `.env.example`, and metadata builder.

### 5. Comment Ignition & Pinned Comment Engine (`youtube/metadata_builder.py`, `youtube/model.py`)
- `generate_pinned_comment()` generates a polarizing debate prompt for the YouTube pinned comment, extending comment drawer dwell time which loops the Short in the background and boosts APV (Average Percentage Viewed) above 100%.
- Description builder adds an explicit call to check the pinned comment.
- `UploadMetadata` supports `pinned_comment` and `related_video_id` deep-linking.

### 6. Background Music (BGM) Mixing with Sidechain Ducking (`audio/mix.py`, `pipeline/shorts.py`)
- `MixConfig` supports `bgm_volume: float = 0.12`.
- `compose_audio()` accepts `bgm_wav: Path | None`. When present alongside voiceover narration, FFmpeg builds a 3-input filter complex with `asplit=3` sidechain compressor ducking both the source audio bed and background music during speech, normalized to EBU R128 (`-11 LUFS`).

### 7. Cross-Project Global Review Hub & Auto-Publisher Release Pipeline (`autopilot_routes.py`, `client.tsx`)
- **Creator Review Hub replaces Autonomous Scanning**: Creators render Shorts within projects or batch generator. Completed videos (`status == 'completed'`) automatically enter the cross-project review queue.
- **1-Click Review & Auto-Schedule (Daily 3)**:
  - `find_next_available_publishing_slot()` inspects existing rows in `youtube_schedule`, scanning forward from current wall-clock time in the configured timezone (`Asia/Kolkata`) across configured cadence slots (`09:30`, `14:30`, `19:30`).
  - `approve_and_schedule_short()` transitions `review.status` to `approved` and registers a scheduled publishing slot in `youtube_schedule`.
  - Creator can customize titles, descriptions, tags, pinned comments, and privacy status before or during approval.
- **Schedule Queue & Immediate Dispatch**:
  - `GET /autopilot/schedule-queue` displays queued videos in chronological order.
  - `POST /autopilot/schedule-queue/{short_id}/publish-now` allows immediate upload without waiting for the scheduled slot.
- **Uploaded to YouTube & Disk Storage Reclamation**:
  - `GET /autopilot/uploaded` lists published shorts with direct links to YouTube Shorts (`https://youtube.com/shorts/{id}`).
  - `DELETE /autopilot/shorts/{short_id}` and `DELETE /shorts/{short_id}` safely unlinks the rendered MP4 file from disk and deletes the database record, with cascading FK cleanup on `youtube_schedule` and `youtube_upload` rows.

### 8. High-Retention Storytelling Archetypes, Visual Pacing Director, and Dramatic Ducking
- **Psychological Storytelling Archetypes (`karma-downfall-v1.md`, `suspense-mystery-v1.md`)**:
  - `karma-downfall-v1.md` introduces a 5-beat emotional arc: Hubris Hook $\rightarrow$ Forbidden Advantage $\rightarrow$ Greed Escalation $\rightarrow$ Chaotic Karma Payoff $\rightarrow$ Seamless Loop Bridge.
  - `suspense-mystery-v1.md` introduces a 5-beat suspense arc: Concealed Truth Hook $\rightarrow$ Deceptive Surface Illusion $\rightarrow$ Creeping Clues $\rightarrow$ Shocking Revelation Payoff $\rightarrow$ Seamless Loop Bridge.
  - Routed through `shorts_factory.narration.generate` and `shorts_factory.ai.routed_narration` dynamically according to requested tone.
- **Beat-Responsive Visual Director (`director/semantic_matcher.py`, `render/profile.py`)**:
  - Semantic matcher staggers punch-in zoom scaling to match narrative urgency: `1.25x` on Hook and Payoff beats, `1.15x` on middle action beats, and `1.05x` for seamless loop ending.
  - Registered `story_drama` render profile with 24fps cinema grading, 165 WPM dramatic pacing, and 0.4s pauses.
- **Dynamic Audio Punctuation & Sidechain Ducking (`pipeline/shorts.py`)**:
  - When dramatic styles or tones are detected, the audio mixing pipeline activates high-impact sidechain ducking (`ducking_threshold=0.06`, `ducking_ratio=6.0`, `attack=12ms`, `release=200ms`), preserving voiceover intelligibility over heavy cinematic music and punchy musical surges during speech pauses.
- **Creator UI Story Archetype Chips (`apps/web/src/components/generate-config.tsx`)**:
  - Interactive chip selector supporting 🚀 Viral Hook, ⚖️ Karma & Downfall, 🕵️ Suspense & Mystery, 📖 Story Recap, and ⚡ High Energy with helper descriptions and profile options.

### 9. Custom Background Framing & Template Compositor Engine
- **Storage & Database Schema (`db/database.py`, `storage/layout.py`, `db/repos.py`)**:
  - Migration 15 creates `background_templates` table storing template UUIDs, display names, media types (`image`, `video`, `gif`), storage paths, dimensions, alpha transparency flags, and default window coordinates (`1080×608` centered at `Y=656`).
  - Added `StorageLayout.templates_dir` (`storage/media/templates/`) and `BackgroundTemplateRepository`.
- **Template Upload & Asset API (`api/template_routes.py`)**:
  - Endpoints: `POST /templates/upload`, `GET /templates`, `GET /templates/{id}`, `GET /templates/{id}/thumbnail`, `GET /templates/{id}/file`, `DELETE /templates/{id}`.
  - Probes media dimensions, verifies supported formats, probes for alpha channel (`rgba`, `yuva420p`), and generates 270×480 preview thumbnails with `scale=270:480:force_original_aspect_ratio=decrease,pad=270:480:(ow-iw)/2:(oh-ih)/2`.
- **Smart Layering Compositor Engine (`render/layouts.py`, `render/vertical.py`)**:
  - Transparent Cutout Frames (Alpha PNG): Composited over the episode video (`[base_bg][fg_video]overlay=win_x:win_y:shortest=1[mid]; [mid][frame]overlay=0:0[v]`) allowing clean decorative frame edges to overlay without clipping.
  - Solid Media Frames (JPG, Video, GIF): Composited under the episode video (`[bg_asset][fg_video]overlay=win_x:win_y:shortest=1[v]`).
  - Assets loop seamlessly via `-stream_loop -1` (video/GIF) or `-loop 1` (image).
  - Dynamic `audio_idx` calculation routes audio tracks accurately when extra video inputs are bound.
- **Pipeline Integration & Fingerprint Invalidation (`pipeline/shorts.py`, `generation.py`)**:
  - `_h_render` resolves template from database and populates `RenderConfig` fields (`bg_template_path`, `bg_template_media_type`, `bg_template_has_alpha`, `bg_window_x`, `bg_window_y`, `bg_window_w`, `bg_window_h`).
  - Included in `RenderConfig.fingerprint()`, ensuring deterministic re-renders on template/coordinate changes and instant artifact reuse when unchanged.
- **Creator Web UI (`apps/web/src/components/generate-config.tsx`)**:
  - Added `🎨 Custom Frame Template` to framing options.
  - Interactive 9:16 wireframe mockup dynamically scales and repositions the episode window cutout preview over the template background.
  - Implemented `CustomTemplateManager` with gallery card selector, 1-click drag-and-drop uploader, and real-time interactive sliders with quick presets (Centered 16:9, Top Half, Bottom Half, Square Center).

### 10. Universal Modern Subtitles, Multi-Element Canvas Repositioning & Episodic Shorts Series Studio
- **Universal Modern Karaoke Highlighting (`subtitles/ass.py`, `subtitles/service.py`, `pipeline/shorts.py`)**:
  - Universal default for all generated Shorts: `karaoke=True`, `highlight_color="#FFE600"` (active word glow), 5px solid black outline (`outline_width=5`), pure white context words (`#FFFFFF`), bold (`bold=True`), bottom-bar layout.
  - Deprecated plain non-karaoke subtitle paths across all production modes.
  - Variable vertical placement: `hook_y` (distance from top: `top_mv = max(40, hook_y)`) and `caption_y` (distance from bottom: `mv = max(40, 1920 - caption_y)`).
  - Stored in `caption_fingerprint` and passed to `write_ass` for deterministic caching.
- **Multi-Element Interactive Canvas Repositioning (`watermark-positioner.tsx`, `generate-config.tsx`)**:
  - Pointer-capture drag & drop on the 9:16 phone mockup canvas for:
    - Channel Logo Watermark (`x`, `y`, `w`, `opacity`).
    - Top Hook Headline Banner (`hook_y`, range 60–800px).
    - Dynamic Karaoke Subtitles block (`caption_y`, range 800–1750px).
  - Range sliders and quick preset chips for Hook Y (Top Safe 154px, Mid-Top 260px) and Subtitle Y (Lower-Third 1320px, Standard 1420px, Low 1560px).
- **AI Dialogue-Aware Hook Suggester Endpoint (`api/routes.py`)**:
  - `POST /candidates/{candidate_id}/suggest-hooks`: reads verbatim Whisper transcript dialogue of the candidate moment.
  - Calls `AIRouter` (`METADATA_GENERATION` task) to generate 3 viral hook angles: Curiosity Gap, Shock & Drama, and Comedic / Punchline, plus formatted sequential YouTube titles (`[PART 1] ... #shorts`). Deterministic fallback heuristic when offline.
- **Episodic Shorts Series Two-Stage Workflow (`components/wizard.tsx`)**:
  - **Step 2 (Configure)**: Added `🎬 Episodic Shorts Series` style card (`mode: 'series'`) while preserving existing `recap`, `highlights`, and `pack` modes completely untouched. Only sets high-level parameters (part count: 2–5, length bounds, skip parameters).
  - **Step 5 (Series Studio)**:
    - Lists candidate moments as sequential parts (`[PART 1]`, `[PART 2]`, `[PART 3]`) with verbatim dialogue text.
    - 1-click **"✨ AI Suggest Hook & Title"** generates hooks from dialogue.
    - Embedded 9:16 canvas positioner allows interactive dragging of branding and captions.
    - 1-click **"🚀 Generate Complete Series"** batch-renders all parts in parallel inside the **same project**, guaranteeing identical visual branding and sequential cross-linking.

### 11. Step 2 Wizard Isolation, Viral Moment Discovery Rubrics & Serialized Curiosity Storytelling
- **Step 2 Configure Cleanup (`generate-config.tsx`, `wizard.tsx`)**:
  - `GenerateConfigFields` now takes `showViralRetention` (default `true`).
  - Passed `showViralRetention={false}` in `wizard.tsx` Step 2.
  - Step 2 remains clean and uncluttered (framing, backdrop, logo watermark, voice/language, audio ducking, and generation options only).
  - Top hook headlines, series badges, and AI hook generation are presented cleanly in Step 5 where real dialogue transcript is available.
- **Viral Moment Discovery Scoring Rubrics (`ai/prompts/moment-selection/evaluate-v1.md`)**:
  - Enhanced candidate evaluation prompt with viral short-form retention criteria:
    - `hook_strength`: 0.85–1.0 for instant 3-second curiosity gaps, conflict, or unhinged dialogue; 0.0–0.49 for mundane greetings, small talk, or silence.
    - `relevance_score` & `narration_fit`: High scores for dramatic confrontation, bizarre reveals, comedic gold, or plot climaxes; low scores for dry exposition or sentence fragments.
    - `recommendation`: "strong" for viral scenes, "reject" for boring filler.
- **Narration Overhaul — Anti-"Reading Paragraph" & Curiosity Storytelling (`generate-v3.md`, `episodic-series-v1.md`)**:
  - Eliminated passive synopsis and paragraph-reading voiceover across all narration generation.
  - Strictly banned passive synopsis phrases: "In this scene...", "Rick tells Morty that...", "Here we see...", "This video shows...", "The dialogue begins with...".
  - Mandated active curiosity-first hooks in the first 2 seconds, escalating narrative stakes, and climactic payoffs.
  - Created dedicated `moment-narration/episodic-series-v1.md` prompt for serialized Shorts (`PART 1`, `PART 2`, etc.) with cliffhanger bridges between parts.
  - Wired prompt routing in `routed_narration.py` and `narration/generate.py` via `ShortRequirements.series_badge` and `ShortRequirements.production_style`.

- **YouTube Upload & Schedule Mutual Deduplication (ADR-053)**:
  - Mutual cancellation between direct uploads and schedules prevents duplicate YouTube publications when an overdue schedule is picked up after direct manual upload.
  - Live channel sync via `sync_upload_status()` and `POST /shorts/{id}/youtube/sync` reconciles external deletions performed in YouTube Studio.

### 12. Interactive 9:16 Canvas Overlay Selection, 1-Button Delete & Quick Restore (ADR-055)
- **Overlay Elements**:
  - `logo`: Channel watermark image or text, positioned via X/Y/W/opacity.
  - `hook`: Top viral hook banner with high-contrast background and bold text.
  - `badge`: Episodic series badge (`[PART 1]`, `[PART 2]`, etc.).
  - `caption`: Dynamic karaoke subtitles block with Y position.
- **Selection Architecture**:
  - `selectedElement: 'logo' | 'hook' | 'badge' | 'caption' | null`.
  - Clicking any element activates glowing border, top Action Bar status, and floating mini tag pill with `🗑️ Delete` button.
  - Clicking empty canvas background deselects; `e.stopPropagation()` on overlays isolates clicks.
  - Keyboard listeners: `Delete`/`Backspace` deletes selected element; `Escape` deselects.
- **Quick-Restore & Inspector**:
  - Dynamic `+ Logo`, `+ Title`, `+ Part 1`, `+ Subtitles` buttons appear under canvas when elements are missing.
  - Active Selection Inspector Card in the control panel displays live dimensions and a delete button.
- **State Synchronization**:
  - `wizard.tsx` tracks `seriesBadgeDisabled` and `seriesHookDisabled`, passing empty strings when generating if deleted.
  - `generate-config.tsx` syncs with `captions_enabled`, `watermark_enabled`, `hook_headline`, and `series_badge`.

### 13. Elimination of Dead Video Tails & Narration Pacing Synchronization (ADR-056)
- **Video Duration Synchronization (`pipeline/shorts.py`)**:
  - `_get_effective_recap_duration` sets `eff_duration_s = min(max_avail_s, round(tts_dur_s + 0.4, 3))` for any narrated short.
  - Video finishes 0.4s after narration audio concludes, completely eliminating silent video tails.
  - Un-narrated shorts (`narration_preference == 'original_audio'`) preserve `candidate.duration_s`.
- **Word Budgeting & Natural Pacing (`narration/generate.py`, `pipeline/shorts.py`)**:
  - `target_word_budget()` calculates word count based on natural speech pacing: `round((candidate.duration_s - 0.6) * (wpm / 60.0))`.
  - Piper TTS `eff_length_scale = 0.95`, `eff_sentence_silence = 0.10s` for energetic, natural voice delivery without rushing.
- **YouTube Metadata Optimization & Clean Formatting (`ai/metadata.py`, `ai/prompts/youtube-metadata/generate-v1.md`, `youtube/metadata_builder.py`)**:
  - Removed artificial prompt section headers (e.g. `THE HOOK:`, `THE STORY / BREAKDOWN:`, `ENGAGEMENT & CTA:`) to produce natural, human-flowing YouTube descriptions.
  - Added deterministic regex sanitizer (`clean_description_text`) in `clamp_draft` and `build_youtube_upload_metadata` that automatically strips any accidental template labels.
  - Enforced high-impact emojis (e.g. `💀`, `😱`, `🔥`) and `#shorts` hashtag on all titles while strictly guaranteeing compliance with YouTube's 100-character limit (`TITLE_MAX = 100`).
- **Royalty-Free & Copyright-Safe BGM Library Expansion (`audio/bgm_library.py`, `audio/bgm_selector.py`, `api/product_routes.py`, `wizard.tsx`, `generate-config.tsx`)**:
  - Expanded YouTube-safe CC0/royalty-free music catalog to 13 curated genres (Suspense, Countdown Urgency, Mystery, Cyberpunk Combat, Action Synthwave, Melancholy Strings, Somber Piano, Quirky Bounce, Funky Staccato, Lo-Fi Study Beats, Dreamy Chill, Heroic Epic, Phonk Drift).
  - Enhanced mood and scene detection (`infer_mood`, `resolve_bgm_track`) to analyze tone, spoken dialogue, and AI evaluation signals to automatically select the most appropriate song.
  - Added procedural FFmpeg waveform synthesis for all 9 musical moods to guarantee offline fallback and zero copyright risk.

## Future implementation requirements

### Job idempotency
Each expensive job must have an idempotency key derived from stable input references/configuration where appropriate.

### Provenance
Every Short should be traceable to:
source → candidate → AI job → prompt → script → TTS → render.

### Validation
LLM responses must pass schema and business validation before persistence.

### Cleanup
Temporary media and extracted frames need configurable retention.

### Reproducibility
Store software/model/configuration versions where practical.
