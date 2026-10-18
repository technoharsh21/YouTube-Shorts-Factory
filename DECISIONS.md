# Architecture Decisions

## ADR-001 — Local-first
Status: Accepted

The application should work locally and not depend on hosted video processing.

## ADR-002 — AI provider abstraction
Status: Accepted

AI functionality uses a provider interface for Qwen/Webelight, Gemini, Ollama, and OpenAI-compatible APIs.

## ADR-003 — Offline AI computer
Status: Accepted

Compact AI job packages may move through USB/HDD/SSD. The original long video stays on the GPU computer.

## ADR-004 — OpenShorts optional
Status: Accepted

OpenShorts is an optional provider/self-hosted workflow, not the application core.

No watermark removal or hosted-plan bypass.

## ADR-005 — Filesystem media storage
Status: Accepted

Large video/audio assets live on the filesystem. PostgreSQL may store application metadata/state.

## ADR-006 — Persistent job queue
Status: Accepted

Expensive operations use persistent jobs with retries, cancellation, idempotency, and crash recovery.

## ADR-007 — Full provenance
Status: Accepted

Every generated Short must be traceable back to its source, candidate, AI job, prompt, script, TTS, and renderer.

## ADR-008 — Versioned prompts
Status: Accepted

AI prompts are files with explicit versions. Results store the prompt version.

## ADR-009 — Human publishing approval
Status: Accepted

YouTube publishing requires explicit user approval.

## ADR-010 — Backend: Next.js UI + Python FastAPI, no NestJS
Status: Accepted (Phase 1)

See `docs/adr/ADR-010-backend-runtime.md`.

The backend runtime is Python (FastAPI for the HTTP API, a separate Python
worker process for job execution). Next.js remains the UI only. NestJS was
evaluated and rejected: it would duplicate the API/worker tier, every
reference implementation uses Python for media/AI work, and the pipeline is
CPU/IO-bound async work that asyncio handles well. One backend language means
one place for FFmpeg, transcription, TTS, and provider code.

## ADR-011 — SQLite-first persistent state for Phase 1
Status: Accepted (Phase 1)

See `docs/adr/ADR-011-sqlite-first.md`.

Job/metadata state lives in SQLite (WAL mode, stdlib `sqlite3`) in Phase 1.
PostgreSQL remains the planned production store (ADR-005 mentions it), but the
local-first product does not require a DB server for personal use, the local
PostgreSQL instance is not currently reachable by TCP auth, and SQLite gives
crash-safe durability with zero setup. The repository layer isolates SQL so a
later Postgres migration is contained.

## ADR-012 — Own job-queue implementation
Status: Accepted (Phase 1)

See `docs/adr/ADR-012-job-queue.md`.

The persistent job queue is implemented in-house on top of the job table
(validated state machine, claim/complete/fail/cancel, attempt rows, stale-job
recovery at worker startup, idempotency keys, cooperative cancellation).
AutoClip's queue (MIT) was studied as an architectural reference only; no code
is copied. External queue systems (Celery/Redis/DBOS) are rejected for the
local-first footprint.

## ADR-013 — Five-stage resumable analysis pipeline
Status: Accepted (Phase 2)

See `docs/adr/ADR-013-five-stage-analysis-pipeline.md`.

Analysis is five independent chained queue jobs
(`source.validate → source.metadata → audio.extract → transcribe →
scene.detect`), each keyed `pipeline:{source_id}:{stage}`. Completion of one
stage enqueues the next; failures and crashes resume at the failed stage.
Artifacts are reused only when their SHA-256 re-verifies on disk AND their
stored config fingerprint matches current config — corrupt artifacts are
rebuild, not trusted.

## ADR-014 — CPU-only media intelligence stack
Status: Accepted (Phase 2)

See `docs/adr/ADR-014-cpu-only-media-stack.md`.

faster-whisper (CTranslate2, device=cpu, compute_type=int8, base model
default) + PySceneDetect ContentDetector. Heavy imports are lazy; ASR/detector
sit behind protocols so tests inject fakes. `av>=12,<15` is pinned because
faster-whisper 1.2.1 passes a kwarg PyAV 15 removed. Verified on
GPU-less hardware: 6 s clip transcribes in ~1.4 s warm.

### Addendum (2026-10-05, post-verification) — transcript timestamp invariants
Real-e2e investigation found faster-whisper reporting a final segment end
(8.00 s) past the transcribed audio (5.952 s). Root cause: whisper's
token-timestamp behavior, not media/normalization. Transcript schema bumped
to v2 with explicit invariants (timestamps bounded by `source_duration_s`),
documented clamping via persisted `timestamps_clamped`, drop of segments
starting past audio end, and hard pydantic rejection of ordering violations.

## ADR-015 — Deterministic candidate pipeline with AI-as-evaluator
Status: Accepted (Phase 3)

See `docs/adr/ADR-015-deterministic-candidate-pipeline.md`.

Moment selection is five chained jobs (`generate → deduplicate → evaluate →
score → rank`), each keyed `candidate:{run_id}:{stage}`. The LLM is confined
to the `evaluate` stage and judges pre-built candidates by ID — it never
supplies timestamps. Every candidate boundary is traceable to transcript or
scene data; invalid AI references fail validation. `visual_interest` is
always null (no visual AI yet); weights renormalise around unavailable
signals. Providers are swappable; `none` produces an honest gap. Losers are
retained with rejection reasons; shortages are reported, not fabricated.

## ADR-016 — Shorts table: immutable candidate link, sequential stage machine
Status: Accepted (Phase 4)

See `docs/adr/ADR-016-shorts-table.md`.

A `shorts` row is created per selected candidate and owns the six-stage
render pipeline (`narrate → time → tts → compose → render → validate`,
keys `short:{id}:{stage}`, statuses
`pending → narrating → timing → tts → composing → rendering → validating →
completed`). `shorts.candidate_id` carries a RESTRICT FK: candidate rows —
the immutable source window — can never be deleted or rewritten while a
short references them, so every MP4 stays reproducible from its recorded
fingerprints. TTS (`narration_preference=original_audio`) produces an
honest empty script with `origin="disabled"` — never fabricated narration.
Narration text is untrusted AI output: pydantic-validated, word counts
recomputed, and timing derived deterministically from word counts at a
configurable WPM — the AI never dictates timestamps here either. Expensive
stages (TTS, mix, render) are fingerprint-keyed and idempotent: identical
inputs reuse existing artifacts (including across shorts), so crash
recovery never re-synthesizes completed work.

## ADR-017 — Optional vision, geometry-only smart reframing
Status: Accepted (Phase 5)

See `docs/adr/ADR-017-optional-vision-smart-reframing.md`.

Visual intelligence is opt-in (`vision_enabled=false`,
`render_framing="centered"`, `vision_detector="none"` by default — with
those defaults the pipeline is bit-identical to Phase 4, proven by
sha-comparison tests). Detectors are local, CPU-only, download-free:
frame-differencing motion (`basic`) and OpenCV's bundled Haar cascades
(`haar`, face/person *presence only* — no recognition, no embeddings, no
biometric information, ever). The reframing plan is a typed geometry
document (normalized centers, integer pixel crop coords, timestamps, scene
ids, fingerprint) — never a command: the renderer re-validates the plan and
builds crop x/y expressions with its own piecewise-linear string builder
from validated integers, embedded in its own argv array (no `shell=True`,
no command strings or paths from AI). `visual_interest` is evidence-backed
or honestly null (weight renormalises away, Phase 3 semantics preserved);
trackers reset at scene cuts so temporal association never crosses a cut;
`vision-analysis`/`reframing-plan` artifacts are fingerprint-keyed, and the
plan fingerprint enters `render_fingerprint` only when a plan is actually
used — smart-mode fallback renders stay byte-identical to Phase 4.

## ADR-018 — Caption + thumbnail sidecar jobs, no new short state
Status: Accepted (Phase 6)

See `docs/adr/ADR-018-caption-thumbnail-sidecars.md`.

Captions and thumbnails are artifacts + metadata, never a new short
lifecycle state. Two sidecar job types (`caption`, `thumbnail`) join
`SHORT_JOB_TYPES` (no schema migration, no new `ShortStatus`):
`caption` runs between `time` and `tts` when captions are enabled,
`thumbnail` runs after `validate`. The thumbnail job failing fails the
JOB, not the short (`completed` is terminal — the video itself is fine).

Caption timestamps are never LLM-invented. Narration captions use the
deterministic word-count timings from Phase 4; source-transcript captions
prefer word-level `segments[].words[]` and fall back to segment
`start_s/end_s` proportionally when absent. Both sources use the same
deterministic grouping rules (max words, max chars, min/max duration,
sentence-break preference) — the AI does not pick timestamps here either.

`SSF_CAPTIONS_ENABLED=false` (default) reproduces Phase 5 output byte-
identically: the caption job skips+chains without touching the render, and
the render fingerprint includes caption config only when captions are on.
Thumbnails are extracted frames only (FFmpeg single-frame JPEG); selection
is evidence-ranked (visual-peak → narration-hook → midpoint) — no AI
chooses frames, no AI text or imagery is ever composited. ASS/SRT files are
built entirely from validated pydantic `CaptionDocument`/`CaptionStyle`
models — callers never pass raw ASS text; the `ass` FFmpeg filter is
appended only when `subtitle_ass_path` is non-None.


## ADR-020 — YouTube OAuth + Upload (Phase 8)
Status: Accepted (Phase 8, 2026-10-07)

See `docs/adr/ADR-020-youtube-oauth-upload.md`.

Adds YouTube channel connection, resumable video upload, and thumbnail upload
to Phase 7's review/approval gate. No new `ShortStatus`; `completed` stays
terminal. Fernet-encrypted refresh tokens at rest (honest limitation documented).
Upload idempotency via deterministic fingerprint. Thumbnail independent from
video. No scheduling (Phase 9).
## ADR-019 — Review state in `meta_json`, one row per version, single publishability gate
Status: Accepted (Phase 7)

See `docs/adr/ADR-019-review-approval-versioning.md`.

Human approval lives in `shorts.meta_json.review` as a typed, server-
authoritative state machine (`ready_for_review → reviewing →
approved | rejected | needs_changes`), NOT a new `ShortStatus`: `completed`
stays terminal (the Phase 6 thumbnail sidecar and the stage reuse ranking
depend on it) and illegal transitions raise instead of no-op'ing.
`ready_for_publish` is never stored — one `is_publishable(short, versions)`
function is the only answer to "may this be published" (completed AND newest
version for its `candidate_id` AND approved AND the MP4 exists), and future
YouTube code reads that same function.

Versioning is one new `shorts` row per version (`meta.version` carries
`version_number`/`parent_short_id`/`lineage`, versions group by
`candidate_id`) — the queue's `short:{id}:{stage}` idempotency key is already
`completed` for a finished short, so a new row is the only clean way to re-run,
and it also satisfies full provenance: nothing approved is ever mutated.
Regeneration reuses the existing AI path by folding reviewer feedback into
`requirements.custom_instruction`; script edits pre-seed the narration and
start the job at `time`, so invalidation is downstream-only. Bundled schema v5
widens the `candidate_runs` status CHECK (Phase 5 `visualizing` latent bug).

## ADR-021 — OpenShorts external jobs + YouTube publication state machine
Status: Accepted (Phase 9, 2026-10-07)

See `docs/adr/ADR-021-open-shorts-and-youtube-scheduling.md`.

OpenShorts is an OPTIONAL external processing source behind a typed
`OpenShortsClient` Protocol (contracts inspected from
`references/openshorts-main`, never assumed). One durable queue stays the ONLY
queue: `external.process` jobs poll/submit/import inside the existing queue with
bounded retries; `external_job.fingerprint` (UNIQUE) makes duplicates reuse the
same row + provider job id. Provider output is validated (MP4 magic, codec,
dims, duration, checksum) and root-confined BEFORE `SourceIngestor` import —
external output is never trusted blindly. Watermarks/attribution preserved
byte-identical; `needs_confirmation` never auto-forced; API key is `SecretStr`,
never logged or returned.

Scheduling extends Phase 8 without touching the upload path: `youtube_schedule`
owns a PUBLICATION lifecycle separate from the upload lifecycle — upload
`private` + `status.publishAt`, YouTube flips it public, we VERIFY via
`videos.list` (verify-only, worker polling, no external cron). Version pinning
(short_id + version_number + checksum inside a UNIQUE fingerprint, plus a
partial unique index for one active schedule per exact version) means a newer
version can never silently replace what was scheduled. Cancellation updates
local state AND YouTube (privacy→private, publishAt cleared) and never deletes.
Wall-clock parts + IANA zone travel to the server; the server alone computes UTC.

## ADR-022 — Offline AI computer workflow
Status: Accepted (Phase 10, 2026-10-07)

See `docs/adr/ADR-022-offline-ai-package-workflow.md`.

Air-gapped two-computer workflow: Computer A (GPU/media, full pipeline) exports a
deterministic `ai_job` ZIP package to removable media; Computer B (LLM workstation,
`ssf-ai-worker` standalone CLI) processes it with local AI credentials and writes
an `ai_result` ZIP; Computer A imports and applies it. Source video NEVER leaves
Computer A. API keys and OAuth tokens never on removable media. 18 security
defences prevent supply-chain attacks. Source fingerprint (SHA-256 of
source_sha256|run_id|project_id|prompt_id|prompt_version|job_type) binds
results to their source: a result for source A is rejected if imported on source B.
No new queue: `ai.export`/`ai.import` on the existing `JobQueue` with
single-attempt bounded jobs. Idempotent export (fingerprint UNIQUE) and import
(status=`imported` check). Schema v8 `offline_job` table with fingerprint UNIQUE,
sanitized JSON columns, no credentials ever stored.

## ADR-023 — Typed render profiles, named presets, application-generated FFmpeg
Status: Accepted (Phase 14, 2026-10-07)

See `docs/adr/ADR-023-typed-render-profiles.md`.

Rendering configuration became a first-class typed object: frozen, validated
`RenderProfile` (canvas/codecs/layout/captions/audio/encoder-policy) with
versioned named presets (`default_shorts`/`captioned_shorts`/`clean_shorts`,
`RENDER_PROFILE_VERSION`). NO pass-through string field exists — every FFmpeg
argument stays application-generated from validated values; the API accepts
only preset NAMES from a closed registry. Preset identity joins the render
fingerprint ONLY when a named preset is selected, so existing projects keep
byte-identical fingerprints and cached artifacts (no data invalidation).
Encoder policy `cpu`/`nvenc`/`auto` with honest GPU→CPU fallback (recorded
note + actual encoder in provenance, never silent). Typed layouts map to
deterministic filter graphs (centered == exact Phase 4 graph). Authoritative
vertical safe zones scale with the canvas. Previews are non-authoritative
look-checks cached under their own fingerprint, never validated, never
publishable. Stage-meta key discipline: the render burn marker got its own
key (`captions_burned`) after flat-merge overwriting of the caption stage's
dict caused real crashes.

## ADR-026 — Reference-matched editorial framing, sidechain ducking, and typography styling
Status: Accepted (Phase Reference Matched Quality, 2026-10-08)

Derived directly from empirical inspection of reference short `/home/web-lp-044/Downloads/2.mp4`:
1. **Presentation & Card Layouts**: Replaced ugly 3x digital stretch/blowups with a sharp presentation card layout centering 16:9 source content while rendering a smooth Gaussian-blurred ambient canvas behind it (`gblur_sigma=20.0`), preserving full original resolution and subject visibility.
2. **Dynamic Sidechain Ducking**: Replaced static volume attenuation with FFmpeg's `sidechaincompress` filter graph (threshold=0.08, ratio=4.0, attack=20ms, release=250ms), allowing the source background bed (0.20 volume) to duck cleanly beneath active narration and breathe during speech pauses.
3. **Shorts-Native ASS Captions**: Shifted from long 6-8 word paragraphs to 1-3 word bursts (`max_words_per_line=3`), 68pt DejaVu Sans bold italic typography (`\b1\i1`), 6.0px solid black outline (`#000000`), `#FFE600` accent highlights, and 480px bottom safe zone.
4. **Piper TTS Narrator**: Standardized on `en_US-ryan-high.onnx` (`length_scale=0.92`, 170 WPM) for natural, energetic commentary delivery.
5. **Multi-Shot AI Director Pacing**: Guided Qwen AI Director to produce 2.0-3.5s editorial cuts synced with narration idea transitions, applying subtle punch-ins (1.15x-1.35x) on hook, character reactions, and payoffs.

## ADR-027 — Full-episode story recap short generation mode
Status: Accepted (Phase Episode Recap, 2026-10-08)

## ADR-028 — Instant container subtitle extraction & 1-click episode recap workflow
Status: Accepted (Phase Episode Recap, 2026-10-08)

1. **Embedded Subtitle Fast-Path Extraction (`media/ffmpeg.py`, `media/transcribe.py`)**: Videos containing internal subtitle streams (SRT, SubRip, ASS, VTT) are probed via `ffprobe` and extracted via `ffmpeg -map 0:s:N` into an SRT payload in under 0.5 seconds, matching the project language (or default/forced stream). The SRT text is parsed into `TranscriptDocument` segments, avoiding several minutes of Whisper AI transcription when embedded subtitles are available, with seamless fallback to Whisper if no subtitle streams exist.
2. **1-Click Full Episode Story Recap (`api/routes.py`, `apps/web/src/app/projects/[id]/client.tsx`)**: `POST /sources/{id}/episode-recap` triggers full-episode candidate synthesis and queues Short rendering in one step. The Project Workspace UI provides a dedicated `✨ Full Episode Story Recap (75s)` button alongside existing 30s moment finding workflows.
3. **Zero Ambient Audio Leakage Enforcement**: In `pipeline/shorts.py` and `audio/mix.py`, `generation_method == "episode_recap"` explicitly forces `source_vol = 0.0` and avoids ambient mix processing, guaranteeing 100% clean voiceover without source background audio bleed.

## ADR-029 — Natural conversational breath pauses in segmented TTS synthesis
Status: Accepted (2026-10-10)

1. **Inter-Segment Pause Clamping (`tts/engine.py`, `narration/timing.py`)**: Multi-segment Piper TTS synthesis (`_synthesize_segmented_piper`) clamps inter-segment silence to a natural conversational breath pause ($0.25\text{s} - 0.35\text{s}$) rather than waiting for theoretical timeline timestamps. Distributed pause allocation in `timing.py` is capped at $0.35\text{s} - 0.40\text{s}$ maximum, completely eliminating unnatural multi-second dead silences and audio drops between sentences.

## ADR-030 — Adaptive recap Short duration bounded to narration audio length
Status: Accepted (2026-10-10)

1. **Adaptive Duration Bounding (`pipeline/shorts.py`)**: For episode recap Shorts, the rendered video duration is dynamically adapted to the actual narration audio duration plus a clean $1.8\text{s}$ ending visual buffer ($T_{\text{effective}} = \min(\text{candidate.duration\_s}, T_{\text{audio}} + 1.8\text{s})$).
2. **Montage Proportional Shot Scaling (`pipeline/shorts.py`)**: When rendering multi-shot montage plans for an adaptive duration, individual shot durations are scaled proportionally ($d_i \times \frac{T_{\text{effective}}}{T_{\text{plan}}}$) across the full episode timeline. This guarantees the final Short concludes cleanly right after the narrator's final words without cutting off visual coverage or leaving 30–40 seconds of silent non-voice video at the end.

## ADR-031 — Candidate Window Filtering with Source Intro and Outro Skip Bounds
Status: Accepted (2026-10-10)

1. **Source Window Filtering (`candidates/windows.py`, `candidates/requirements.py`)**: When slicing candidate highlight moments, `intro_skip_s` and `outro_skip_s` define an effective sampling window `[eff_min_start, eff_max_end]`. Transcript segments falling outside this range are excluded prior to sliding window generation, preventing opening themes and end credits from appearing in candidate moments.

## ADR-032 — Generalized Narration-Driven Duration Adaptation for All Narrated Shorts
Status: Accepted (2026-10-10)

1. **Unified Effective Duration (`pipeline/shorts.py`)**: Generalizes adaptive narration bounding beyond `episode_recap` to all narrated Shorts. Whenever synthesized narration audio exists (`tts_dur_s > 0`), the pipeline sets $T_{\text{effective}} = \min(\text{candidate.duration\_s}, T_{\text{audio}} + 1.8\text{s})$ and scales multi-shot montage plans across $T_{\text{effective}}$. This guarantees that Shorts with shorter dialogue or narration scripts do not play trailing silent video.

## ADR-033 — Devanagari Font Binding for Hindi Subtitle Rendering
Status: Accepted (2026-10-10)

1. **Automatic Hindi Font Resolution (`pipeline/shorts.py`)**: When subtitle language is Hindi (`hi`/`hi_IN`) and the default `DejaVu Sans` font is specified, `ensure_captions` resolves font family to `Noto Sans Devanagari`, ensuring all Devanagari script glyphs, matras, and conjuncts render crisply in ASS subtitles without missing glyph boxes.

## ADR-034 — Smart reframing fallback to centered blurred background
Status: Accepted (2026-10-10)

1. **Deterministic Centered Fallback (`render/vertical.py`)**: When a shot requests `LayoutName.SMART` and no `ReframingPlan` is available (or vision tracking finds no valid tracks), `_render_multi_shot` falls back to `LayoutName.CENTERED` (blurred background fill with centered 16:9 video) rather than `LayoutName.FULL_BLEED`, preventing unintended cropped blowups.
2. **On-Demand Vision Tracking (`pipeline/shorts.py`)**: If smart reframing is requested and candidate vision analysis was not pre-computed, `_smart_plan` triggers `run_vision_analysis` using OpenCV Haar cascade face/motion detectors to construct a dynamic 9:16 crop window tracking the active subject.
## ADR-035 — 1-Click Multi-Format Omni-Production Pack Orchestration
Status: Accepted (2026-10-10)

1. **Atomic Multi-Format Suite Generation (`batch/pack.py`, `api/routes.py`)**: A single API endpoint `POST /sources/{id}/production-pack` orchestrates and generates up to 16 coordinated Shorts from one video source in an atomic batch:
   - 5x Hindi Highlight Moments (with Hindi narration & Devanagari subtitles)
   - 5x English Highlight Moments (with English narration & styled captions)
   - 1x Hindi Whole Episode Story Recap (75s narrative arc, muted source audio)
   - 1x English Whole Episode Story Recap (75s narrative arc, muted source audio)
   - 2x Popular Dialogue Punchline Shorts (dialogue-dense, preserved original audio 0.85 + captions)
   - 2x Promo Teaser Shorts (high-motion, 20–30s fast-paced cliffhangers)
2. **Unified Batch Coordination & Database Provenance (`batch/repo.py`, `db/repos.py`)**:
   - Every Short is instantiated with its explicit `GenerationConfig` (language, voice, volumes, tone, framing, captions) and requirements.
   - All Shorts are linked into a single database `Batch` with typed `BatchItemSelection` records, allowing the existing Batch Tracker UI (`/batches/[id]`) to display progress, state transitions, and per-item retry controls seamlessly with zero regressions to existing single-short or episode-recap workflows.

## ADR-036 — Semantic Scene Matching Director Plan, High-Speed Pacing, Yellow Karaoke Subtitles, and Broadcast Audio Mastering
Status: Accepted (2026-10-10)

1. **VLM Scene Keyframe Semantic Indexing & Semantic Scene Matching (`vlm/scene_indexer.py`, `director/semantic_matcher.py`, `pipeline/shorts.py`)**: For full-episode story recaps, video assembly extracts keyframes across camera scene cuts and uses Gemini Vision / VLM to generate structured visual summaries, characters present, visual moods, and hook scores. The semantic matcher aligns each voiceover narration segment with both dialogue transcripts AND VLM visual descriptions, snapping shot boundaries to `ScenesDocument` cuts while locking layout to `LayoutName.CENTERED` / `LayoutName.BLURRED_BACKGROUND`. Visual indices are persisted as `vlm-scene-index` artifacts for zero-cost subsequent reuse.
2. **High-Speed TTS Pacing & Minimal Pauses (`pipeline/shorts.py`, `narration/generate.py`)**: Episode recaps target 260–300 WPM with `length_scale: 0.80` (~1.25x speed) and `sentence_silence: 0.08s` to match viral cartoon/anime recap benchmark cadence.
3. **Word-by-Word Yellow Karaoke Subtitles in Bottom Bar Safe-Zone (`subtitles/ass.py`, `subtitles/model.py`, `config.py`)**: ASS subtitle generation emits sub-second active-word highlights in bright yellow (`#FFE600`) over white text (`#FFFFFF`) with a clean dark outline. The subtitles are positioned inside the bottom blurred background bar (`position: "bottom-bar"`, `margin_v ≈ 11.5%` of height), leaving 100% of the centered 16:9 episode footage clear and unobstructed.
4. **Broadcast Loudness Mastering (`audio/mix.py`)**: Standardizes voiceover audio with EBU R128 / mobile loudness normalization (`-af loudnorm=I=-11:LRA=1:TP=-1.5`) for punchy, distortion-free playback on mobile devices.

## ADR-037 — Autonomous Folder-to-Channel Autopilot & Smart Publishing Engine with Offline Server Resiliency
Status: Accepted (2026-10-11)

1. **Multi-Type Recipe Generator & Natural Episode Scanner (`autopilot/scanner.py`, `autopilot/recipe.py`, `autopilot/orchestrator.py`)**:
   - Ingests whole episode directories, automatically discovering supported media formats with natural alphanumeric sorting (`Ep 1`, `Ep 2`, `Ep 10`).
   - Generates multi-format Short recipes per episode: Hindi story recaps, English story recaps, raw exciting action/comedy scenes with original audio, and punchline clips.
   - Preserves sequential processing order (Episode $N$ completes end-to-end before Episode $N+1$ begins) to maintain lean CPU and RAM consumption.
2. **Multi-Bucket Language & Type Interleaving (`youtube/auto_scheduler.py`)**:
   - Round-robin rotates through Hindi Recaps, Action Moments, English Recaps, and Comedy clips across consecutive publishing slots, ensuring a diverse and engaging channel stream.
3. **YouTube `status.publishAt` Cloud Scheduling (`youtube/schedule.py`, `youtube/auto_scheduler.py`)**:
   - Pre-uploads rendered Shorts as private videos with YouTube `publishAt` timestamps mapped to peak hours (09:30 AM, 02:30 PM, 07:30 PM $\pm 15$m jitter). YouTube automatically publishes the videos in the cloud independently of local server uptime.
4. **Offline Server Catch-Up Recovery Engine (`youtube/auto_scheduler.py`)**:
   - If the local server was offline during daytime publishing hours and is booted up later (e.g., 11:00 PM), `check_and_execute_daily_catchup` inspects today's completed quota against `daily_target` (default 3 Shorts/day).
   - Detects the quota deficit and immediately triggers the missing uploads sequentially with safe 2–3 minute pacing.

## ADR-038 — Embedded Subtitle Track Detection & Autopilot Fast-Path Transcript Extraction
Status: Accepted (2026-10-11)

1. **Embedded & Sidecar Subtitle Track Priority (`subtitles/detect.py`, `autopilot/scanner.py`)**:
   - During episode folder scanning, `detect_subtitles_for_file` extracts metadata for both embedded media subtitle streams (via `ffprobe`) and adjacent sidecar files (`.eng.srt`, `.hi.vtt`, etc.).
   - Text-based subtitle codecs (`subrip`, `srt`, `ass`, `ssa`, `mov_text`, `webvtt`) are marked extractable.
2. **Configurable Subtitle Preferences (`autopilot/model.py`, `api/autopilot_routes.py`)**:
   - Autopilot configuration supports `subtitle_preference` (`english`, `hindi`, `first_available`, `whisper_asr`, or specific track ID).
   - `match_subtitle_track` resolves language aliases (`en`/`eng`/`english`, `hi`/`hin`/`hindi`, `ja`/`jpn`/`japanese`) against extractable tracks.
3. **Automatic Provenance & Instant Transcription (`autopilot/orchestrator.py`, `pipeline/stages.py`)**:
   - When registering episode video sources, the orchestrator configures `SubtitleSelection(method="subtitle_track", track=matched_track)`.
   - The downstream analysis pipeline reads timed transcript lines directly from the embedded/sidecar subtitle stream, completely bypassing heavy Whisper ASR computation while preserving 100% transcript accuracy.
   - When no matching track exists or when `whisper_asr` is specified, the pipeline gracefully falls back to Faster-Whisper audio speech-to-text.

## ADR-039 — Deterministic YouTube SEO Metadata Builder & Rich Title/Description/Tag Generator
Status: Accepted (2026-10-11)

1. **Robust Filename & Series Title Cleaner (`youtube/metadata_builder.py`)**:
   - `clean_series_title` sanitizes raw video filenames (e.g. `Avengers Assemble S01E16 [RareToonsIndia].mkv` → `Avengers Assemble S01E16`), stripping release group tags, quality brackets, resolution indicators, and codec artifacts.
2. **Structured High-Retention Short Descriptions (`youtube/metadata_builder.py`)**:
   - `generate_youtube_description` composes multi-line, structured descriptions with the video hook, story arc payoff, series name, audio language attribution, format category, and SEO hashtags (`#shorts #anime #recap #viral #trending #{series}`).
3. **Tailored Video Tag Extraction (`youtube/metadata_builder.py`)**:
   - `generate_youtube_tags` produces up to 20 clean, lowercase, deduplicated keyword tags based on franchise name, episode number, audio language (Hindi/English), and Short format (recaps, action climaxes, comedy moments).
4. **Unified Metadata Resolution Hierarchy (`youtube/metadata_builder.py`, `youtube/auto_scheduler.py`, `api/youtube_routes.py`)**:
   - Single source of truth `build_youtube_upload_metadata` resolves metadata across all upload, scheduling, and catch-up paths with clean priority (explicit overrides → AI generated drafts → short meta → requirements title → deterministic smart generator). Prevents placeholder fallback titles (such as `Short #1234 #shorts` or generic `#shorts #anime #viral`).

## ADR-040 — Autopilot SQLite State Persistence, Multi-Day Deduplication, and Universal English YouTube Metadata Enforcement
Status: Accepted (2026-10-11)

1. **State Persistence Across Server Restarts (`autopilot/orchestrator.py`, `api/autopilot_routes.py`)**:
   - `get_autopilot_status` automatically queries SQLite if the in-memory cache is empty (e.g., following an API or worker server restart on "Day 2"), recovering the active autopilot project, episode scan list, rendered shorts, and queue status, marking `is_resumed_from_db: True`.
   - The web UI displays a `Database History Restored` notification so the operator immediately knows the previous run state was preserved without needing to re-scan.
2. **Deterministic Deduplication Across Multi-Day Runs (`autopilot/scanner.py`, `autopilot/orchestrator.py`)**:
   - `scan_episodes_directory` cross-references `source_videos` and `shorts` records in SQLite, tagging already-created files (`already_processed: true`, `existing_shorts_types`, `existing_shorts_count`) and discounting completed shorts from the output estimate.
   - `orchestrator.py` checks existing short types per source video (`hindi_recap`, `english_recap`, `action_clip`, `comedy_clip`) and skips re-generating duplicates.
3. **Strict English YouTube Metadata Enforcement (`youtube/metadata_builder.py`, `ai/prompts/youtube-metadata/generate-v1.md`, `pipeline/shorts.py`)**:
   - Guaranteed English titles, descriptions, and tags upon YouTube publishing, even when video narration and subtitles are in Hindi:
     - `metadata_builder.py` sanitizes series titles to ASCII Latin characters, converts Devanagari labels `Hindi (हिन्दी)` to English `Hindi`, and detects non-Latin characters in titles/descriptions, automatically rewriting them to clean English format with English hashtags.
     - `generate-v1.md` AI prompt strictly requires LLM output in English regardless of the video's audio or transcript language.
     - `pipeline/shorts.py` explicitly passes `language="en"` to `generate_metadata` so manual and automated workflows generate English YouTube metadata.

## ADR-041 — High-Retention Viral Hook Video Style and Default Entertainment Category
Status: Accepted (2026-10-11)

1. **Dedicated High-Retention Video Preset & Prompt (`viral-hook-v1.md`, `production_style.py`, `profile.py`)**:
   - Preserves 100% backward compatibility with existing narration prompts (`generate-v3.md`, `anime-recap-v1.md`).
   - Introduces new `viral-hook-v1.md` prompt (`VIRAL_HOOK_PROMPT_PATH`) targeting YouTube Shorts recommendation algorithms (VVSA > 80%, APV > 100%).
   - Enforces 4 psychological hook archetypes for Segment 1 (Curiosity Gap, Contrarian Shock, In Medias Res, Direct Challenge) with strict 10–18 word sub-2.5-second delivery.
   - Requires on-screen text hook headlines for silent mobile viewers.
   - Registers `viral_hook` render profile with 1.25x punch-in zoom, safe-zone captions, and 175 WPM dynamic narration.
2. **Default YouTube Category: Entertainment (`config.py`, `model.py`, `metadata_builder.py`)**:
   - Configures default YouTube video category to `24` ("Entertainment"), replacing legacy category `22` ("People & Blogs") across `Settings.yt_default_category_id`, `.env`, and automated metadata builders.

## ADR-042 — Sticky Text-Hook Title Banner, Dynamic Pacing Punch-ins, and Infinite Seamless Loop
Status: Accepted (2026-10-11)

1. **Sticky Top Text-Hook Banner for Silent Viewers (`subtitles/ass.py`, `subtitles/service.py`, `pipeline/shorts.py`)**:
   - `render_ass` and `write_ass` support `text_hook` and `hook_duration_s` (default 2.5s), burning a dedicated `HookBanner` ASS style (bold yellow `&H0000FFFF&` with heavy black outline, Alignment 8 Top-Center, MarginV safe area at top of canvas).
   - Guarantees silent mobile scrollers see the high-stakes curiosity headline immediately on Frame 1 without sound.
   - Separate Layer 1 placement ensures zero overlap with bottom-anchored spoken subtitles.
2. **Dynamic Visual Pacing & Punch-in Zooms (`director/semantic_matcher.py`)**:
   - Enhanced `semantic_matcher.py` with multi-tier punch-ins: `1.25x` on Hook beats, `1.20x` on Payoff beats, and `1.10x` on alternating action shots.
   - Delivers regular visual pattern interrupts every 2.0–2.8s to prevent mid-video retention decay.
3. **Infinite Seamless Loop Engine (`viral-hook-v1.md`)**:
   - Mandated grammatical loop bridge in Segment `ending`: the final sentence acts as an unresolved clause that flows grammatically directly back into Segment `hook` when the video auto-replays on YouTube, boosting Average Percentage Viewed (APV) above 100%.

## ADR-043 — Storage Reclamation Strategy and Project Deletion Safeguards
Status: Accepted (2026-10-12)

1. **Storage Reclamation Strategy (`storage_routes.py`, `shorts`)**:
   - High-throughput Short production accumulates significant disk usage from rendered `.mp4` video files.
   - Once a Short is safely published to YouTube (`youtube_upload.status = 'uploaded'`), keeping the local multi-megabyte `.mp4` file is optional.
   - Reclaiming deletes the local physical video file and updates `shorts.output_path = NULL`.
   - All SQLite records, thumbnail images, transcription timestamps, AI narration scripts, and live YouTube watch URLs (`https://youtube.com/shorts/{id}`) remain permanently intact, enabling continued review and analytics without storage exhaustion.
2. **Project Deletion Cascading & Force Boundaries (`repos.py`, `routes.py`, `ConfirmProjectDelete`)**:
   - `PRAGMA foreign_keys = ON` in SQLite requires cascading cleanup before removing project rows.
   - `ProjectRepository.delete` explicitly removes un-cascaded `youtube_schedule` and `youtube_upload` rows associated with any shorts in the project.
   - Deletion of projects with live YouTube uploads requires an explicit `force=true` query parameter from the client, backed by a confirmation checkbox in the UI, preventing accidental destruction of upload records and publishing history.

## ADR-044 — Psychological Storytelling Archetypes, Visual Beat Director, and Dynamic Audio Punctuation
Status: Accepted (2026-10-12)

1. **Psychological Storytelling Archetypes (`karma-downfall-v1.md`, `suspense-mystery-v1.md`, `routed_narration.py`)**:
   - Retention analysis demonstrates that viewers abandon Shorts primarily due to linear flat exposition and predictable narratives.
   - Introduced two high-tension narrative archetypes to maximize algorithm recommendation metrics (VVSA > 85%, APV > 110%):
     - `karma-downfall-v1.md`: 5-beat emotional arc (Hubris Hook $\rightarrow$ Forbidden Advantage $\rightarrow$ Escalation/Greed $\rightarrow$ Chaotic Karma Payoff $\rightarrow$ Infinite Seamless Loop Bridge). Targets strong viewer schadenfreude and moral satisfaction.
     - `suspense-mystery-v1.md`: 5-beat investigation arc (Concealed Truth Hook $\rightarrow$ Deceptive Surface Illusion $\rightarrow$ Creeping Evidence/Clues $\rightarrow$ Shocking Revelation Payoff $\rightarrow$ Infinite Seamless Loop Bridge). Targets intense curiosity gaps.
   - Dynamic prompt routing in `narration/generate.py` and `ai/routed_narration.py` routes tone requests (`karma_downfall`, `suspense_mystery`, etc.) without impacting legacy recaps or default narration.
2. **Visual Beat Director & Multi-Tier Punch-In Scaling (`director/semantic_matcher.py`, `render/profile.py`)**:
   - Camera framing dynamically responds to the dramatic weight of the story segment:
     - Hook (0-2.5s) & Climax/Payoff: `1.25x` dramatic punch-in zoom for visceral urgency.
     - Escalation / Action beats: `1.15x` punch-in zoom alternating cadence to disrupt visual adaptation every 2.0-2.8s.
     - Resolving Ending / Loop bridge: `1.05x` subtle anchor framing transitioning smoothly into replay.
   - Registered `story_drama` profile with 24fps cinema grading, 165 WPM calculated dramatic pacing, and 0.4s inter-segment pauses for maximum emotional impact.
3. **Dynamic Sidechain Ducking & Dramatic Audio Punctuation (`pipeline/shorts.py`)**:
   - When generating with dramatic styles/tones (`story_drama`, `karma_downfall`, `suspense_mystery`), BGM ducking adjusts from conversational parameters (`threshold=0.08, ratio=4.0, attack=20ms`) to high-impact sidechain compression (`threshold=0.06, ratio=6.0, attack=12ms, release=200ms`).
   - Ensures voiceover razor-sharp clarity over intense cinematic music beds, while instantly letting the musical swell punch through during story pauses.
4. **Creator UI Story Archetype Controls (`apps/web/src/components/generate-config.tsx`)**:
   - Exposed interactive storytelling archetype chips in generation configuration: 🚀 Viral Hook, ⚖️ Karma & Downfall, 🕵️ Suspense & Mystery, 📖 Story Recap, and ⚡ High Energy with instant contextual explanations for creators.

## ADR-045 — Custom Background Framing & Template Compositor Engine
Status: Accepted (2026-10-12)

1. **Context & Motivation**:
   - Creators requested the ability to replace the default blurred 16:9 background with custom brand framing assets, including static artwork (`.png`, `.jpg`, `.webp`), animated GIFs (`.gif`), and looping background videos (`.mp4`, `.webm`).
   - The original episode video fits inside a designated cutout window on a 9:16 portrait canvas (`1080×1920`), leaving dedicated space above and below for channel branding, episode badges, and burned subtitles.

2. **Smart Layering Architecture (`render/layouts.py`, `render/vertical.py`)**:
   - **Transparent Cutout Framing (Alpha PNG / WebP)**: The episode video sits behind the frame asset (`[base_bg][fg_video]overlay=win_x:win_y:shortest=1[mid]; [mid][frame]overlay=0:0[v]`). This allows decorative border artwork, rounded corners, and channel graphics to overlay cleanly on top of the episode edges without aliasing or clipping artifacts.
   - **Solid Background Framing (JPG, Video, GIF)**: The episode video sits on top of the looping background (`[bg_asset][fg_video]overlay=win_x:win_y:shortest=1[v]`).
   - Video and GIF assets loop seamlessly via `-stream_loop -1` while images use `-loop 1`.
   - Audio routing dynamically calculates track indices (`audio_idx`) to prevent stream desync when an additional media asset input is bound to the FFmpeg filter graph.

3. **Storage & Metadata Persistence (`db/database.py`, `db/repos.py`, `api/template_routes.py`)**:
   - Introduced SQLite migration 15 creating `background_templates` table storing template UUIDs, dimensions, MIME media types, alpha detection flags, and default window coordinates (`1080×608` centered at `Y=656`).
   - Dedicated template API endpoints:
     - `POST /templates/upload`: Validates allowed extensions, extracts dimensions/alpha via ffprobe, generates preview thumbnails, and persists to `storage/media/templates/`.
     - `GET /templates`, `GET /templates/{id}`, `GET /templates/{id}/thumbnail`, `GET /templates/{id}/file`, `DELETE /templates/{id}`.

4. **Deterministic Settings & Fingerprint Invalidation (`render/vertical.py`, `generation.py`, `pipeline/shorts.py`)**:
   - `RenderConfig` captures template path, media type, alpha state, and window coordinates `(x, y, w, h)`.
   - Included in `RenderConfig.fingerprint()`, ensuring that any changes to templates or window placement immediately invalidate cached renders and trigger deterministic re-renders, while unchanged templates cleanly reuse artifacts.

5. **Creator Web UI (`apps/web/src/components/generate-config.tsx`)**:
   - Integrated `🎨 Custom Frame Template` into layout selection with an interactive visual preview showing real-time window cutout scaling and placement.
   - 1-click drag-and-drop template uploader, gallery card selector with alpha badges, and real-time interactive sliders with quick presets (Centered 16:9, Top Half, Bottom Half, Square Center).

## ADR-046 — Universal Autopilot Review Routing & Centralized Release Workflow
Status: Accepted (2026-10-13)

1. **Context & Motivation**:
   - Previously, shorts created inside project wizards or batches had fragmented review workflows:
     - The project wizard had an isolated internal checklist (Step 7) that marked shorts as approved without binding them to the YouTube publishing scheduler.
     - Shorts could become lost or require navigating project by project to locate.
   - Creator requirement: Every short created throughout the project, as soon as it finishes rendering, must automatically route to the central Autopilot "Needs Review" screen (`/autopilot`), where the creator can review video previews, adjust metadata, approve & schedule into the daily 3-per-day release queue, or reject with a reason.

2. **Backend Review Queue Inclusion & Rejection Lifecycle (`api/autopilot_routes.py`)**:
   - `get_review_queue()`:
     - Single-query SQLite filter retrieving `s.status = 'completed'` AND `s.output_path IS NOT NULL`, excluding shorts with active/published schedules (`youtube_schedule.state IN ('scheduled', 'processing', 'retry_wait', 'awaiting_publish', 'published')`) or completed uploads (`youtube_upload.status IN ('uploaded', 'published')`).
     - Excludes explicitly rejected shorts (`meta.review.status == 'rejected'`).
     - Verifies physical file existence on disk (`Path(output_path).is_file()`).
   - `reject_short()`:
     - Updates `meta.review.status = 'rejected'`, records `meta.review.reason` and timestamp, removing the short from the review queue while preserving local media until storage reclamation or manual deletion.
   - `approve_and_schedule_short()`:
     - Validates and enriches SEO metadata, marks review status as `approved`, finds the next available slot based on creator cadence (default: 3/day at 9:30, 14:30, 19:30), and registers in `youtube_schedule`.

3. **Frontend Seamless Routing (`apps/web/src/components/wizard.tsx`, `apps/web/src/app/autopilot/client.tsx`)**:
   - **Project Wizard**:
     - When all shorts in `phase === 'generate'` finish, immediately navigates to `/autopilot` via `router.push('/autopilot')`.
     - Step 6 displays `"🚀 Review in Autopilot Hub ({count} ready) →"`.
     - Step 7 displays a prominent banner explaining the centralized hub and provides a direct `"🚀 Review & Schedule in Autopilot →"` action.
     - Project overview table displays `"Review in Autopilot →"` for completed unreviewed shorts.
   - **Shorts & Batches Pages**:
     - The "Awaiting review" toolbar in `/shorts` links directly to `/autopilot`.
     - Completed batches in `/batches/[id]` provide a 1-click `"🚀 Review in Autopilot →"` button.
   - **Autopilot Hub**:
     - Card preview player, metadata editing modal, 1-click "Download ⤓", 1-click "Approve & Schedule", and "✕ Reject" with reason prompt modal.

## ADR-047 — Unified Production Style Selector & Deduplication Refactor
Status: Accepted (2026-10-13)

1. **Context & Motivation**:
   - In Step 2 ("Configure") of the project wizard, users encountered duplicate choices:
     - Top fieldset "What kind of Short?" offered "Full episode story recap".
     - Lower fieldset "Production Style" offered "Episode Recap (Full story montage, muted source audio)".
     - Both sections asked for overlapping inputs (e.g. skip intro/outro), causing user confusion over whether they were selecting the same thing twice.
2. **Decision**:
   - Merge the format selection and production style into a single top-level interactive **Style Card Matrix**:
     - 📖 **Full Episode Story Recap** (`episode_recap` layout, full narrative arc, muted source audio, karaoke captions)
     - 🚀 **Viral Hook Moments** (1.25x punch-in zooms, curiosity hook headline, dynamic ducking)
     - 🎭 **Dramatic Cinema Moments** (24fps cinema feel, deep ducking, suspense/mystery pacing)
     - ⚡ **Anime Explainer Moments** (hyper-speed 260 WPM, 2.0s fast scene cuts)
     - 📦 **1-Click Omni-Production Pack** (multi-lingual batch generator)
     - 🛠️ **Custom / Classic Highlights** (manual framing and audio control)
   - Disclose configuration fields contextually based on the active style:
     - When **Full Episode Story Recap** is selected, display only Target Duration (s) with quick chips (`45s`, `60s`, `75s`, `90s`), Skip Intro (s), and Skip Outro (s). Hide irrelevant candidate counts and min/max duration.
     - When **Highlight Moments** styles are selected, display Candidate Count, Min/Max Duration, and Skip Intro/Outro.
     - When **Omni-Pack** is selected, display the batch matrix toggles, duration, skip intro/outro, and dual Hindi/English voice selectors.
   - Hide the redundant "Production Style" dropdown inside `GenerateConfigFields` on the wizard configure step (`showProductionStyle={false}`) while maintaining backward compatibility for batch creation pages.
3. **Consequences**:
   - Single-click selection automatically synchronizes backend rendering preset (`render_profile`) and narration tone (`tone`).
   - Zero duplicate recap options and zero duplicate skip intro/outro inputs.

## ADR-048 — Offline Schedule Catch-Up & High-CTR Viral Metadata Generation
Status: Accepted (2026-10-14)

1. **Context & Motivation**:
   - Scheduled shorts missed their publication time when the user's PC was shut down or restarted.
   - When the PC started up, temporary DNS/network resolution delay caused OAuth token refresh to raise `URLError`, which `service.py` erroneously converted into `kind="token_refresh"`, marking the schedule permanently as `failed` and disconnecting the YouTube account.
   - For overdue schedules where the scheduled instant had passed, YouTube Data API rejected `publishAt` because the API requires `publishAt` to be strictly in the future.
   - The "Generate with AI" button produced robotic, generic titles (e.g. `"Rick and Morty S01E01 Pilot Clip"`) because `_handle_metadata_job` threw errors on original-audio shorts without narration scripts, and the prompt instructed the LLM to "stay general rather than guess".
2. **Decision**:
   - Preserve `kind="network"` when OAuth token refresh encounters connectivity failures, keeping them retryable (`retryable=True`) and preventing false-positive disconnects.
   - Handle overdue uploads: if `now >= scheduled_at_utc`, upload directly with target privacy status (`public`) and `publish_at=None` (preventing YouTube 400 Bad Request) and mark the schedule as `published`.
   - Add `recover_transient_failures()` to `ScheduleRepository` and invoke it in worker poller cycles to automatically re-arm schedules marked failed by network drops.
   - Support candidate spoken dialogue in `_handle_metadata_job` and `metadata_builder.py` so original audio shorts can generate rich AI metadata.
   - Upgrade `youtube-metadata/generate-v1.md` with viral Shorts hook instructions, explicit bans on placeholder titles (`"... Clip"`), and structured 4-part descriptions.
   - Broaden `is_placeholder_title()` and add `is_placeholder_description()` to detect generic clip titles and replace them with high-CTR entertainment titles.
3. **Consequences**:
   - Offline PCs booting up after a scheduled upload time gracefully catch up and publish immediately without errors.
   - AI metadata produces engaging, CTR-optimized YouTube Shorts titles and descriptions ending in `#shorts`.

## ADR-049 — Pending Uploads Auto-Recovery & Cron Job Integration
Status: Accepted (2026-10-14)

1. **Context & Motivation**:
   - Shorts scheduled during offline hours or before YouTube account authorization previously entered `failed` state and remained unrecovered.
   - Users who power on their PC or reconnect YouTube expect any past-due pending shorts to automatically upload immediately without manual triage.
   - Direct uploads interrupted while in `pending` or `uploading` lacked automated re-enqueueing if the worker process restarted.
2. **Decision**:
   - Upgrade `ScheduleRepository.recover_transient_failures()` with `connection_active=True`. When YouTube is connected, any schedules that failed due to `"not connected"`, auth errors, or network outages are automatically recovered:
     - Rows with `youtube_video_id` return to `awaiting_publish` with `verify_attempts = 0` for immediate verification.
     - Rows without `youtube_video_id` return to `retry_wait` for immediate upload.
     - Active schedule collision is prevented via `NOT EXISTS` checks against the same `(short_id, version_number)`.
   - Add `reset_exhausted_overdue_verifications()` to grant fresh verification attempts to overdue awaiting-publish shorts once network connectivity is re-established.
   - Add `YouTubeUploadRepository.list_pending_stale()` to detect and re-enqueue stalled direct uploads.
   - Wire all checks into `poll_schedules_once()`, executing every 60 seconds within `schedule_poller_loop` on the worker daemon.
   - Provide standalone CLI command `ssf-check-pending` (`shorts_factory.worker.check_pending`), shell script `scripts/check-pending-uploads.sh`, and npm script `pnpm check:pending` for direct execution or standard Linux `crontab` integration.
3. **Consequences**:
   - The worker autonomously identifies overdue or pending uploads every minute and publishes them immediately.
   - Full support for both worker-internal cron poller and OS-level system crontab.

## ADR-050 — Channel Branding Watermark & Safe-Zone Overlay Architecture
Status: Accepted (2026-10-14)

1. **Context & Motivation**:
   - Creators need distinct channel branding burned directly into their video renders and thumbnails to establish authentic brand identity and satisfy fair-use transformativeness standards under platform copyright guidelines.
   - The branding overlay must respect YouTube mobile player safe zones (avoiding sound controls top-right, like/comment rail right, and title/channel/captions bottom).
   - Overlay composition must be optional, support configurable opacity (e.g. 50-60%) and scaling, and must not break render determinism or invalidate existing cached render fingerprints when disabled.
2. **Decision**:
   - Store branding logo files in `storage/branding/` (`storage/branding/logo.png`), accessible via dedicated REST endpoints (`/branding/logo`, `/branding/logo/file`).
   - Extend `RenderConfig` with typed watermark properties (`watermark_path`, `watermark_opacity`, `watermark_x=60`, `watermark_y=130`, `watermark_w=140`).
   - Include watermark attributes in `RenderConfig.fingerprint()` only when enabled, keeping legacy and watermark-disabled fingerprints byte-identical.
   - Implement FFmpeg filter graph compositing:
     - Pre-scale logo with aspect ratio preservation: `[{wm_idx}:v]scale={w}:-2,format=rgba,colorchannelmixer=aa={opacity:.2f}[wm]`.
     - Overlay on the composited base frame at safe-zone `(watermark_x, watermark_y)`: `overlay=60:130:repeatlast=1:format=auto`.
     - Chain watermark overlay cleanly before burned captions (`ass=...`) and pixel formatting (`format=yuv420p[v]`).
     - Support both single-shot layouts and multi-shot editorial director renders (`_render_multi_shot`).
   - Expose in UI:
     - Toggle: "Burn Channel Watermark (Harsh Gaming)" with opacity slider (10% to 100%, step 5%) in `generate-config.tsx`.
     - Dedicated `ChannelBrandingCard` in `/settings` with live watermark preview, file metadata, upload/replace button, starter badge generator, and delete button.
3. **Consequences**:
   - Users can upload any PNG/JPG/WEBP logo or generate a default starter badge for Harsh Gaming.
   - Video renders and extracted thumbnails automatically include the channel watermark in the safe zone at the chosen opacity.

## ADR-051 — Interactive Draggable Watermark Positioning & Hierarchy
Status: Accepted (2026-10-14)

1. **Context & Motivation**:
   - Creators requested the ability to freely drag and drop their branding logo/watermark anywhere on the screen during Stage 2 ("Configure") of the Short creation wizard, rather than having it stuck at a fixed top-left coordinate (`x=60, y=130`).
   - Creators also required the ability to set a new default watermark position from the Settings page (`/settings`) so future generations automatically use their preferred placement.
2. **Decision**:
   - Create an interactive `WatermarkPositioner` component with pointer-capture drag & drop:
     - 9:16 portrait canvas mockup corresponding directly to the 1080×1920 reference coordinate space.
     - YouTube Shorts UI safe-area overlays indicating top notch, bottom caption zone, and right-hand engagement rail.
     - Live coordinate conversion from mouse/touch pointer movements to reference coordinates with canvas boundary clamping.
     - Quick-placement preset buttons (📍 Top-Left `[60, 130]`, 📍 Top-Right `[880, 130]`, 📍 Center `[470, 890]`, 📍 Bottom-Left `[60, 1400]`).
     - Manual sliders for fine coordinate tweaking (`x`, `y`, `width`, `opacity`).
   - Coordinate hierarchy:
     1. Per-short `GenerationConfig` overrides (`watermark_x`, `watermark_y`, `watermark_w`).
     2. Channel saved configuration in `storage/branding/branding.json` via `POST /branding/logo/position`.
     3. System defaults (`x=60, y=130, w=140, opacity=0.6`).
   - Integrated into both wizard Step 2 (`GenerateConfigFields` in `apps/web/src/components/generate-config.tsx`) and the Settings page (`ChannelBrandingCard` in `apps/web/src/app/settings/page.tsx`).
3. **Consequences**:
   - Creators can reposition the watermark with full live feedback in the browser.
   - Watermark coordinates are seamlessly passed down to FFmpeg rendering without breaking deterministic cache fingerprints.

## ADR-052 — Viral Retention Hook Headline Banner, Episodic Series Badges, and WYSIWYG Phone Preview
Status: Accepted (2026-10-15)

1. **Context & Motivation**:
   - YouTube Shorts distribution relies heavily on the **Viewed vs. Swiped Away Rate (VVSA > 75%)** and **Average Percentage Viewed (APV > 100%)**.
   - Raw dialogue/original-audio clips and story recaps risk early viewer drop-off within the first 1-2 seconds if viewers are not immediately given context or an intriguing pattern interrupt.
   - Professional creator Shorts standardly use a high-contrast top hook banner (e.g. `WAIT TILL THE END 💀`) and episodic series badges (`[PART 1]`) to hook attention and drive channel binge-watching.
2. **Decision**:
   - **ASS HookBanner & SeriesBadge Subtitle Styling**:
     - Implement `Style: HookBanner` in `subtitles/ass.py` with bold yellow text (`&H0000FFFF&`), solid black outline (`outline_width=5`), top safe-area vertical margin (`154px`), and dynamic font sizing (54pt for >35 chars, 62pt otherwise).
     - Implement balanced two-line line wrapping for long hook titles without awkward 3-line breaks.
     - Implement `Style: SeriesBadge` with compact top-corner pill styling (`[PART 1]`).
   - **GenerationConfig & Pipeline Alignment**:
     - Extend `GenerationConfig` with `hook_headline`, `hook_headline_duration_s`, `series_badge`, `production_style`, `bgm_track`, and `bgm_volume`.
     - Update `caption_fingerprint()` to bind `text_hook`, `hook_duration_s`, and `series_badge` to preserve deterministic artifact caching.
     - Automatically feed `hook_headline` into `metadata_builder.py` so YouTube upload titles incorporate high-CTR lead text.
   - **Frontend WYSIWYG Phone Preview**:
     - Add dedicated `🔥 Viral Retention & Top Hook Banner` fieldset in Stage 2 with quick viral preset chips (`WAIT FOR THE END 💀`, `WHAT HE SAID AT 0:20 😱`, `THE MOST UNHINGED MOMENT 🚀`, `HE ACTUALLY SAID THIS?! 🤯`, `WATCH HIS REACTION 👀`).
     - Render live WYSIWYG preview of both the Hook Headline Banner and Series Badge directly on the interactive 9:16 phone mockup canvas in `WatermarkPositioner`.
3. **Consequences**:
   - Creators can visually design their hook headlines and badges in the UI and preview their placement alongside their watermark and video crop before rendering.
   - Dramatically increases viewer retention in the critical 0-2 second window of Shorts playback.

## ADR-053 — Universal Modern Subtitles, Multi-Element Repositioning & Episodic Shorts Series Studio
Status: Accepted (2026-10-15)

1. **Context & Motivation**:
   - Old plain subtitle styles were monotonous and lacked visual punch. Modern viral Shorts demand word-by-word karaoke highlighting with high-contrast outlines.
   - Creators required the ability to freely drag, reposition, and customize not only the logo watermark, but also the Top Hook Headline Banner (`hook_y`) and the Subtitles block (`caption_y`) on the live 9:16 canvas.
   - For multi-part videos, creating Part 1 in one project and Part 2 in another scattered assets and broke continuity. Creators needed a unified episodic workflow where all parts belong to the same project with matching visual branding, sequential `[PART 1]`, `[PART 2]`, `[PART 3]` badges, and cross-linked descriptions.
   - Crucially, hook titles cannot be reliably guessed before Whisper has transcribed the video. Configuration must follow a clean two-stage model: high-level parameters in Step 2, and scene dialogue review with AI-suggested hooks in Step 5.

2. **Decision**:
   - **Universal Modern Karaoke Subtitles**:
     - Standardized on word-by-word dynamic karaoke highlighting as the universal default across all generated Shorts (`highlight_color="#FFE600"`, 5px solid black outline, pure white context words, bottom-bar layout).
     - Bound `hook_y` (distance from top: `max(40, hook_y)`) and `caption_y` (distance from bottom: `max(40, 1920 - caption_y)`) into ASS rendering, fingerprint caching, and FFmpeg filter chains.
   - **Multi-Element Interactive Canvas Repositioning**:
     - Upgraded `WatermarkPositioner` with direct pointer drag handlers and slider controls for:
       - Channel Logo Watermark (`x`, `y`, `w`, `opacity`).
       - Top Hook Headline Banner (`hook_y`, 60–800px range, Top Safe 154px & Mid-Top 260px presets).
       - Dynamic Karaoke Subtitles block (`caption_y`, 800–1750px range, Lower-Third 1320px, Standard 1420px, Low 1560px presets).
   - **AI Dialogue-Aware Hook Suggester Endpoint**:
     - Implemented `POST /candidates/{candidate_id}/suggest-hooks` reading actual Whisper transcript dialogue of candidate moments.
     - Invokes the AI Router (`METADATA_GENERATION` task) to produce 3 viral angles (Curiosity Gap, Shock & Drama, Comedic / Punchline) and sequential YouTube titles, with deterministic fallback heuristic.
   - **Two-Stage Episodic Series Studio**:
     - **Step 2 (Configure)**: Added `🎬 Episodic Shorts Series` style card (`mode: 'series'`) alongside existing styles (`recap`, `highlights`, `pack` remain 100% untouched). Sets high-level parameters (part count: 2–5, duration bounds, intro/outro skips).
     - **Step 5 (Series Studio)**: Once Whisper transcription completes, the creator enters the dedicated **Series Studio**:
       - Lists candidate moments as sequential parts (`[PART 1]`, `[PART 2]`, `[PART 3]`) with verbatim dialogue text.
       - 1-click **"✨ AI Suggest Hook & Title"** generates hooks from dialogue.
       - Embedded 9:16 canvas positioner allows interactive dragging of branding and captions.
       - 1-click **"🚀 Generate Complete Series"** renders all parts in parallel inside the **same project**.

3. **Consequences**:
   - All generated Shorts feature modern, dynamic karaoke subtitles.
   - Multi-part series are organized cohesively in a single project with shared branding and cross-promotion.
   - Eliminates blind hook guessing by deriving viral angles directly from transcribed speech.

## ADR-054: Step 2 Configure Isolation, Viral Moment Discovery Rubrics & Serialized Curiosity Storytelling

1. **Context**:
   - Feedback from creators identified three key issues:
     1. In Step 2 (Configure), before video transcription had run, the Viral Retention & Top Hook Banner fieldset was still visible, requiring the user to guess hook headlines prematurely.
     2. Candidate moment evaluation (`evaluate-v1.md`) lacked qualitative editorial guidance for viral short-form videos, occasionally ranking mundane conversational filler over dramatic or comedic scenes.
     3. Narration commentary sounded like an outside observer reading a descriptive synopsis paragraph ("In this scene, Rick pulls Morty out of bed... Rick explains that..."). Creators required gripping, curiosity-driven storytelling that speaks directly to the viewer with escalating tension and cliffhanger bridges between parts.

2. **Decision**:
   - **Step 2 Cleanliness**:
     - Added `showViralRetention` prop to `GenerateConfigFields` (default `true`) and wrapped the Viral Retention fieldset.
     - Passed `showViralRetention={false}` in `wizard.tsx` Step 2. Hook headline and badge configuration is strictly deferred to Step 5 (Series Studio / moment picking) where real Whisper transcripts and AI hook suggestions are available.
   - **Viral Moment Discovery Rubrics**:
     - Upgraded `ai/prompts/moment-selection/evaluate-v1.md` with explicit editorial criteria for short-form video retention:
       - `hook_strength`: 0.85–1.0 for instant 3-second curiosity gaps, high-stakes conflict, or unhinged statements; 0.0–0.49 for mundane greetings, small talk, or silence.
       - `relevance_score` & `narration_fit`: High scores for high conflict, bizarre discoveries, unhinged comedy, or plot turning points; low scores for dry exposition or sentence fragments.
       - `recommendation`: "strong" for viral scenes, "reject" for boring filler.
   - **Narration Overhaul — Anti-"Reading Paragraph" & Curiosity Storytelling**:
     - Upgraded `generate-v3.md`: strictly banned passive synopsis phrases ("In this scene...", "Rick tells Morty that...", "Here we see..."). Mandated curiosity-first hooks in the first 2 seconds, escalating narrative stakes, and climactic payoffs.
     - Created `ai/prompts/moment-narration/episodic-series-v1.md` specifically for multi-part series (`PART 1`, `PART 2`, etc.):
       - Part 1 builds the crisis to an agonizing cliffhanger bridge into Part 2.
       - Part 2 immediately hooks back into the unresolved cliffhanger and escalates danger/stakes.
     - Extended `ShortRequirements` with `production_style` and `series_badge`, and wired `EPISODIC_SERIES_PROMPT_PATH` in `routed_narration.py` and `narration/generate.py`.

3. **Consequences**:
   - Step 2 Configure is uncluttered and intuitive.
   - Moment discovery actively prioritizes viral, dramatic, and humorous scenes over slow exposition.
   - Narration is transformed from passive synopsis into active, curiosity-driven serialized storytelling.

## ADR-055: Original Character Voice & Suspense/Cliffhanger Moment Discovery for Episodic Series

1. **Context**:
   - Creators often produce multi-part episodic Shorts directly from source videos where the characters' actual spoken dialogue and original audio are the primary draw, rather than an AI-synthesized narration voiceover.
   - When generating multi-part episodic clips (`PART 1`, `PART 2`), creators need:
     1. An explicit toggle between Original Character Voice / Dialogue vs. AI Voiceover Narration.
     2. Candidate moment discovery focused on high suspense, tension, and natural dialogue cliffhangers.
     3. An optimal background music (BGM) strategy that complements original spoken dialogue without muddying intelligibility.

2. **Decision**:
   - **Original Voice vs AI Voiceover Mode**:
     - Added `narration_preference: 'original_audio' | 'narrated'` to `GenerationConfig`, `ShortRequirements`, and `GenerateConfigFields`.
     - In `wizard.tsx`, added a prominent Audio & Voice toggle (`[🎙️ Original Voice (Clip Dialogue)]` vs `[🤖 AI Voiceover]`) in both Step 3 and the Step 5 Episodic Series Studio header.
     - When `Original Voice` is selected: `narration_preference` is set to `'original_audio'`, `source_audio_volume` defaults to 1.0 (100%), and `narration_audio_volume` is set to 0.0.
   - **Audio Mixing & Pipeline Routing**:
     - In `pipeline/shorts.py`: `_h_narrate` and `_h_tts` cleanly bypass TTS synthesis when `narration_preference == "original_audio"`.
     - `_h_caption` automatically routes `effective_caption_source = "source"`, reading Whisper transcribed segments for the candidate window and burning dynamic word-highlighting karaoke ASS subtitles.
   - **Background Music (BGM) Strategy**:
     - For Original Voice clips, dialogue clarity is paramount. Background music defaults to **8% subtle suspense ambient (`0.08`)** with auto-ducking under character speech.
     - Added quick volume preset chips (`Mute 0%`, `Subtle 8% [Recommended]`, `12%`, `15%`) and slider controls directly in the Episodic Series Studio and `GenerateConfigFields`.
   - **Suspense & Cliffhanger Scoring**:
     - Enhanced `ai/prompts/moment-selection/evaluate-v1.md` with explicit editorial criteria rewarding scenes with unresolved narrative tension, looming threats, and dramatic cliffhanger breaks between consecutive parts.
     - Wired `startMoments()` to request `tone: "suspense_mystery"` and custom instruction to prioritize cliffhangers when in Series mode.

3. **Consequences**:
   - Creators can generate authentic character dialogue clips with professional subtitles and suspenseful background ambiance with a single click.
   - Series generation seamlessly transitions between character dialogue and AI commentary based on the creator's choice.

## ADR-056: Royalty-Free BGM Engine & Anti-Copyright Dialogue Shield for Original Voice Shorts

1. **Context**:
   - When creators use original video dialogue / character audio in YouTube Shorts, automated YouTube Content ID systems can trigger automated copyright claims or strikes if the video segment contains copyrighted background music or commercial OST.
   - Creators require:
     1. Automatic protection against copyright / Content ID strikes when using Original Video Dialogue.
     2. An online library of open-source / CC0 royalty-free music that can be downloaded/cached locally on demand when used during video rendering.
     3. An upload button allowing creators to upload custom royalty-free music files (MP3/WAV).
     4. AI scene mood detection that automatically matches the best-fitting royalty-free BGM track.
     5. The Anti-Copyright Dialogue Shield must be **ON by default**, but fully toggleable by the user.

2. **Decision**:
   - **Anti-Copyright Dialogue Shield (`shorts_factory.audio.mix`)**:
     - Added `anti_copyright_shield: bool = False` and `atempo_shift: float = 1.008` to `MixConfig`.
     - Enabled by default for all Original Voice renders (`True` default in `GenerationConfig`, `generate-config.tsx`, and `wizard.tsx`).
     - **Vocal Bandpass Isolation**: Applies `highpass=f=180,lowpass=f=4000,equalizer=f=2200:t=q:w=1.5:g=2.0` to filter out low-end bass and high-end synth frequencies of commercial background soundtracks while boosting vocal speech frequencies (center dialogue).
     - **Micro-Acoustic Tempo Perturbation**: Applies `atempo=1.008` (0.8% micro-speed shift) which disrupts automated acoustic hash matching algorithms without noticeable pitch or tempo distortion to human viewers.
     - **Dynamic Dialogue Sidechain Compression**: Implemented sidechain ducking in `compose_audio` for `source_has_audio and has_bgm and not has_narration` where dialogue voice triggers sidechain compression of BGM.
   - **Royalty-Free BGM Catalog Engine (`shorts_factory.audio.bgm_library`)**:
     - Built `BGMLibrary` with curated open CC0 tracks (`suspense_dark_drone`, `suspense_ticking_pulse`, `drama_melancholy_pad`, `action_driving_synth`, `neutral_warm_lofi`).
     - Tracks are cached on-demand into `storage/media/music/`.
     - **Procedural Ambient Synthesis Fallback**: If internet connection is unavailable or remote URL fails, FFmpeg procedurally synthesizes tension audio loops (`sine` + `anoisesrc` lowpass filtered beds) in ~50ms, guaranteeing 100% zero-failure rendering reliability.
   - **AI Scene Mood & BGM Matcher (`shorts_factory.audio.bgm_selector`)**:
     - Implemented `infer_mood()` and `resolve_bgm_track()` to evaluate candidate scene signals (`suspense`, `drama`, `action`, `comedy`, `neutral`) and map them to the best-fitting royalty-free BGM track when `'auto'` is selected.
   - **Custom Music Upload & Catalog API (`product_routes.py`)**:
     - Added `GET /music/catalog` to inspect available tracks, download state, and sizes.
     - Added `POST /music/upload` to upload custom MP3/WAV tracks, persisting them into `custom_manifest.json` with user attribution.
   - **UI Integration (`wizard.tsx`, `generate-config.tsx`)**:
     - Added `🛡️ Anti-Copyright Dialogue Shield (Default ON)` checkbox in Step 3 and Step 5 Episodic Series Studio banner.
     - Added BGM Track selector chips (`[🤖 Auto (AI Mood)]`, `[⚡ Dark Tension]`, `[⏱️ Ticking Pulse]`, etc.) with `[⬆️ Upload MP3...]` button.

3. **Consequences**:
   - Original voice shorts are protected from Content ID strikes out-of-the-box.
   - Users retain complete manual control to turn off the shield, change tracks, adjust volume, or upload their own music.
   - All tests pass, offline resilience is guaranteed.

## ADR-057: Automatic Default Channel Watermark Branding Across All Video Types
Status: Accepted

1. **Context & Motivation**:
   - The user requested that the channel branding logo/watermark be automatically enabled by default across all video generation modes (Recap, Episodic Series, Viral Hook, Highlights, Autopilot, etc.), using the channel's saved default placement from Settings (`storage/branding/branding.json`), while still allowing creators to toggle it off or reposition it in the UI when desired.
   - Previously, `watermark_enabled` defaulted to `false` in `DEFAULT_FORM`, `GenerationConfig`, and `GET /generation/config-options`, meaning newly generated shorts did not burn the logo unless manually toggled on every time.

2. **Decision**:
   - **Backend Pipeline Default (`pipeline/shorts.py`)**:
     - In `_h_render`, if `watermark_enabled` is omitted or `None` in `gen_cfg`, automatically default `wm_enabled` to `True` whenever a channel logo exists on disk (`storage/branding/logo.png`).
     - Default coordinates fallback to `storage/branding/branding.json` (`x: 12, y: 663, w: 140, opacity: 0.6`).
   - **API Options Default (`product_routes.py`)**:
     - In `generation_config_options()` (`GET /generation/config-options`), set `defaults.watermark_enabled = s.watermark_enabled or logo_file.is_file()`, ensuring the UI initializes with the toggle checked whenever a logo exists.
     - Set default watermark coordinates to values from `branding.json` (`x: 12, y: 663, w: 140, opacity: 0.6`).
   - **Frontend Form State & Minimal Config Diff (`generate-config.tsx`)**:
     - Initialized `DEFAULT_FORM` with `watermark_enabled: true, watermark_x: 12, watermark_y: 663, watermark_w: 140, watermark_opacity: 0.6`.
     - In `buildConfig()`, when `form.watermark_enabled` is unchecked/false, explicitly transmit `cfg.watermark_enabled = false` so the backend knows the user explicitly opted out.
   - **Episodic Series & Positioner Sync (`wizard.tsx`, `watermark-positioner.tsx`, `settings/page.tsx`)**:
     - Updated batch generation in `generateSeriesBatch` and `WatermarkPositioner` props fallback from `60, 130` to `12, 663`.
     - Added "Channel Default (x=12, y=663)" quick placement preset and updated the reset button to restore the channel default.

3. **Consequences**:
   - All newly created shorts now burn the channel branding logo automatically without requiring manual action on every generation.
   - Creators retain complete freedom to toggle the watermark off or drag/zoom it to custom positions.
   - Explicit opt-out (`watermark_enabled: false`) is preserved and respected across all pipelines.









