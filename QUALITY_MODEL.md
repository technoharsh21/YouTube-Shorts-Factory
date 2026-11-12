# Quality Model

## Transition quality (2026-10-26)

- **Evidence before effect** - VLM action intensity is used when available;
  local motion, purpose and source discontinuity are deterministic fallback.
- **Balanced pacing** - at most half of eligible boundaries transition and no
  two selected boundaries are adjacent; single-shot output is unchanged.
- **Typed allowlist** - only fade, dissolve, smooth-left and circle-open reach
  FFmpeg. Raw AI strings and filter expressions are rejected by construction.
- **Asset validation** - custom overlays must decode, contain alpha, fit byte,
  duration and count bounds, and remain confined to global media storage.
- **Honest goal** - transitions support comprehension and pacing; no quality
  claim is made about algorithmic distribution or copyright matching.

## Editorial guidance for the three wizard styles (2026-10-23)

- Highlights: prefer an opening viewers can understand without the episode,
  and a complete spoken joke/reaction or reveal; avoid narration over the joke.
- Story recaps: one causal through-line with a payoff and natural-sounding
  narration; use 175–205 WPM as the shared direct/routed script/timing budget
  and a 0.95 Piper length scale. Actual speech pace must be judged on a render.
- Series: every part offers a distinct payoff and complete speech; tease a next
  part only when the next excerpt supports it. The last part must close.
- These are review criteria, not algorithmic guarantees. Compare swiped-away
  rate, watch duration and completions for actual uploads before tuning again.

## Generation correctness gates (2026-10-21)

Separate editorial quality from verified mechanics. Require schema-validated hook
options with provenance, nonduplicate pack allocation with explicit shortages,
atomic pack/queue writes, cut-safe montage windows, speed-scaled caption timing,
isolated artifact versions and ordered grounded series context. `match-scene-v1`
avoids mandatory roasting/loop endings. Passing tests does not establish voice
naturalness, perfect semantic shot matching or retention performance; review
representative output separately. See `docs/AUDIT_FIX_PROGRESS.md` for evidence.

Quality must not be represented by one unexplained LLM score.

## Signals

- hook_strength
- visual_interest
- audio_clarity
- context_completeness
- novelty
- narration_fit
- duration_fit
- duplicate_penalty

Keep three separate concepts:

1. AI confidence
2. deterministic application signals
3. final ranking score

Example:

```text
final_score =
  weighted_quality_signals
  - duplicate_penalty
```

Weights must be configurable and documented.

## Why this matters

The system should be able to answer:
- Why was this selected?
- Why was another candidate rejected?
- Which signal caused the ranking?
- Did it match the user's instruction?

Do not present internal scores as objective truth or a guarantee of performance.

## Implemented model (Phase 3, 2026-10-05)

`candidates/scoring.py` + `ScoringWeights` (configurable,
`config_fingerprint()` recorded for provenance):

| Signal | Default weight | Source |
|---|---|---|
| hook_strength | 0.25 | AI evaluation |
| visual_interest | 0.10 | **Phase 5**: evidence-backed when `vision_enabled` + eligible tracks (see below); **null otherwise** (Phase 3/4 behaviour) — weight renormalised away, never fabricated |
| audio_clarity | 0.10 | deterministic proxy: 1.0 if audio extracted and candidate has words, else 0.0 |
| context_completeness | 0.15 | AI evaluation (a deterministic boundary-alignment partial is stored in signals for reference) |
| novelty | 0.10 | AI evaluation |
| narration_fit | 0.05 | AI evaluation |
| duration_fit | 0.25 | deterministic: 1.0 inside [min,max], linear falloff outside |
| duplicate_penalty | 0.20 | subtracted, not averaged: `0.20 × overlap_ratio` (max temporal overlap, filled by dedup) |

```text
final_score = clamp( weighted_mean(available signals)
                     − duplicate_penalty × overlap_ratio, 0, 1 )
```

- Missing/unavailable signals **drop their weight** and the remaining
  weights renormalise; `score_breakdown_json` records the exact missing
  list so any score is recomputable from the DB.
- The three concepts stay separate: `ai_evaluation.confidence` (AI's own
  certainty), `signals` (deterministic evidence), `final_score`
  (ranking). None is presented as objective truth.
- Prefilter is deterministic only (zero duration_fit or zero word count);
  nothing is filtered by AI opinion at signal stage.

## Visual interest (Phase 5, 2026-10-06)

When `vision_enabled=true` the `visualize` candidate stage computes
`visual_interest` from detector evidence (`vision/signals.py`): weighted
mean over available components — subject_presence (0.30), subject_size
(0.20), motion (0.20), face presence (0.10), framing (0.20) — weights
renormalise over components with evidence; missing components never
contribute fabricated values (configurable `SSF_VISION_WEIGHT_*`). Face
component comes from bundled Haar cascades: presence only, binary pass
confidence, no recognition, no biometric data. Deterministic OpenCV
evidence takes scoring precedence over the AI's own `visual_interest`
opinion (`visual_interest_source` recorded in `score_breakdown_json`).
With vision off or no eligible detections the signal stays null — the
Phase 3 renormalisation path is unchanged, so rankings with vision
disabled are identical to Phase 4.

## Caption quality (Phase 6, 2026-10-09)

Caption correctness is enforced by the type system plus an explicit
validation pass before FFmpeg ever sees a file — quality is never left to
an LLM's judgement of "good enough":

- **Timestamp integrity** — `validate_caption_document` checks every
  caption: `start ≥ 0`, `end ≤ duration`, `end > start`, captions sorted,
  no overlap, non-empty lines, every word timing inside its caption
  window, safe-area limits. Any violation raises, never silently clips.
- **Timing provenance** — `Caption.timing_origin` records whether the
  window came from narration word timings (`"narration"`), transcript word
  entries (`"source-word"`), or a proportional segment window
  (`"source-segment"`). The source is never silently mixed.
- **Style is typed, not improvised** — font size, margins, outline, shadow,
  position, and colour are fields of `CaptionStyle`; the ASS writer builds
  the style line from those fields only. Callers cannot inject raw ASS.
- **Deterministic grouping** — same input words + same `CaptionGroupingConfig`
  always produce the same `CaptionDocument`; the grouping algorithm never
  consults a model.

## Thumbnail quality (Phase 6, 2026-10-09)

The thumbnail always uses real frames from the rendered video — never a
synthetic or AI-generated image. Selection is evidence-ranked:

1. **visual-peak** — largest tracked-subject area from Phase 5 analysis
   (early-half weighted 1.0× / late-half 0.5×); evidence: frame id,
   max-area ratio, analysis fingerprint.
2. **narration-hook** — midpoint of the first timed narration segment;
   evidence: segment id + window.
3. **midpoint** — `duration / 2` when neither source of evidence exists;
   evidence: `duration_s` only.

In `designed` mode the selected frame is the hero image, two bounded nearby
timestamps provide support tiles, and title copy comes only from the validated
editorial hook or narration hook after deterministic control-character,
character and word limits. Unicode text is adaptively wrapped to at most three
lines; emoji clusters are rendered separately using a color-emoji font. `frame` mode keeps
the original single-frame output. After composition the JPEG is validated:
correct dimensions and codec, JPEG boundary magic present, and size within
`thumbnail_max_bytes`. A thumbnail that fails any check fails its job, never
the short.

## Review quality gate (Phase 7, 2026-10-29)

Machine checks (Phases 2–6) prove the Short is *technically* valid —
correct dimensions, codecs, durations, no overlap, safe areas. They cannot
judge whether it is *worth publishing*. Phase 7 puts a human decision in
between, and makes that decision explicit, typed, and unskippable:

- **The human is authoritative.** A machine check can mark a Short
  `completed`; only a reviewer can mark it `approved`. `completed` alone
  never means publishable, and no automated path writes `approved`.
- **Approval is not a feeling.** `approve` requires every critical
  checklist item true server-side (narration_clear,
  narration_matches_moment, hook_strong, framing_ok, audio_balanced,
  no_render_errors, duration_ok, requirements_met). The other three
  (captions_readable, captions_safe_area, thumbnail_ok) are recorded but do
  not gate, since captions/thumbnails are optional features. A client
  cannot self-declare approval — the transition is validated server-side.
- **Negative outcomes require evidence.** `reject` requires a reason,
  `request_changes` requires the specific edits. An empty dismissal is a
  422, so history always records why a Short was not published.
- **Illegal transitions raise.** `REVIEW_TRANSITIONS` is an explicit table
  (`ready_for_review → reviewing → approved | rejected | needs_changes`,
  `approved`/`rejected` terminal per version); `ReviewError` on anything
  else. Notes can still be saved in any state.
- **One computed gate.** `is_publishable(short, versions)` is the only
  answer to "may this go out": completed AND newest version for its
  candidate AND approved AND the MP4 exists. It reports *why not* as
  reasons, so the UI badge and future publishing code cannot drift apart.


## YouTube upload gate (Phase 8)

`is_publishable(short, versions)` is the single server-authoritative gate.
Upload never trusts the frontend. A revoked approval mid-flight raises
`UploadNotAllowed` → `failed/permission`. The upload fingerprint (sha256 of
immutable inputs, no tokens) prevents accidental duplicate videos for the same
approved version.

- **Fixing is a new version, not an edit.** Regeneration and script edits
  create a new row (feedback folded into `requirements.custom_instruction`,
  or a pre-seeded human script starting at `time`), so an approval always
  refers to the exact bytes the reviewer watched — a superseded version
  stops being publishable the moment a newer one exists.


## Scheduling + external source gates (Phase 9)

- **The scheduled version is the approved version.** A schedule pins
  `short_id + version_number + video_checksum_sha256`; execution re-checks
  completed + approved + version + checksum server-side. A newer version can
  never silently replace what was scheduled — it needs its own approval and
  its own schedule.
- **Publication is verified, never assumed.** YouTube flips private→public at
  `publishAt`; the worker only CONFIRMS via `videos.list` before marking
  `published`. Verification failures end in `failed`, never in a fake success.
- **External clips enter through the same front door as local media.**
  Provider output must pass magic/codec/dimension/duration validation and is
  registered through `SourceIngestor` (content-hash dedupe) — an external
  clip can never bypass the ingestion quality bar. Validation rejection is
  recorded per clip; local data is never corrupted by a bad provider.

## Render profile gates (Phase 14)

- **The profile is validated at construction.** Canvas bounds, codec set,
  CRF range, blur sigma and audio levels are rejected before any FFmpeg
  process starts — configuration errors surface as actionable messages, not
  corrupt video.
- **Presets are versioned, and the version is load-bearing.** A preset edit
  without a `RENDER_PROFILE_VERSION` bump is a process violation: fingerprints
  must change when effective rendering behavior changes, or cached MP4s
  silently misrepresent what "the same config" produces.
- **GPU is an optimization, never a silent variable.** `auto` falling back to
  CPU is quality-equivalent output by contract, but the downgrade is
  RECORDED (`gpu_fallback`) so a reviewer knows which encoder produced which
  file. `nvenc` requested without NVENC fails loudly.
- **Previews never count as quality evidence.** The preview endpoint is a
  low-resolution look-check: not ffprobe-validated, not an artifact, not
  publishable. Quality decisions attach only to validated render artifacts.

## Reference-Matched Production Quality Gates (Phase Reference Matched Quality)

- **Presentation Sharpness Gate**: 16:9 source content must be rendered in sharp presentation/card framing without blind 3x digital zoom upscaling. Subject heads and dialogue actions must not be clipped by arbitrary screen cropping.
- **Vertical Safe Area Gate**: Captions must respect the 480px bottom safe zone (`MarginV=480`) and 144px top safe zone, avoiding collision with YouTube Shorts title overlays, channel handles, engagement buttons, and system status bars.
- **Shorts-Native Caption Cadence Gate**: Captions must not exceed 3 words per burst (`max_words_per_line=3`), styled with bold italic typography (`\b1\i1`), 6px black outline, and high-contrast yellow accent highlighting.
- **Sidechain Ducking Quality Gate**: Audio mix must use dynamic sidechain compression (`threshold=0.08`, `ratio=4.0`, `attack=20ms`, `release=250ms`) to avoid static audio drowning while letting background audio breathe smoothly during voiceover pauses.
- **Editorial Pacing & Cut Gate**: Multi-shot render must enforce synchronized editorial cuts (2.0–3.5s target) with reaction and payoff punch-ins (1.15x–1.35x), preventing unbroken static landscape slices from passing as native Shorts.

## Full-Episode Story Recap Quality Gates (Phase Episode Recap)

- **Whole-Episode Narrative Completeness Gate**: Narration must cover the complete 6-stage narrative arc (Hook $\rightarrow$ Setup $\rightarrow$ Rising conflict/failures $\rightarrow$ Climax turning point $\rightarrow$ Resolution $\rightarrow$ Moral/Takeaway) rather than describing an isolated 30-second scene.
- **Whole-Timeline Multi-Shot Spread Gate**: AI Director must select shots distributed across the full 20-minute video duration (spanning beginning, middle, turning point, and climax) rather than clustering in a single time window.
- **Zero-Bleed Clean Audio Gate**: Full-episode recap mode must maintain `source_volume = 0.0` to ensure no background dialogue/effects from the original video bleed into the voiceover narration.
- **Montage Duration Normalization Gate**: The sum of all montage shots must strictly equal the target Short duration (`candidate.duration_s`, 60–120s), absorbing small model rounding errors into the longest shot.

## High-Retention Psychological Storytelling Gates (2026-10-12)

- **Psychological Tension & 5-Beat Arc Gate**: Narration scripts using `karma_downfall` or `suspense_mystery` must enforce the 5-beat emotional arc (Hook $\rightarrow$ Context $\rightarrow$ Escalation $\rightarrow$ Payoff $\rightarrow$ Seamless Loop Bridge).
- **Infinite Loop Continuity Gate**: The final segment (`ending`) must conclude on an open grammatical bridge that connects into the opening Hook upon video replay, driving Average Percentage Viewed (APV) > 100%.
- **Staggered Multi-Tier Punch-In Gate**: Semantic shots must stagger punch-ins (`1.25x` on Hook and Payoff beats, `1.15x` on alternating action shots, `1.05x` on ending replay loop) to reset viewer visual adaptation every 2.0–2.8 seconds.
- **Dynamic Sidechain Ducking Gate**: When dramatic audio is active, sidechain ducking must maintain a `6.0:1` compression ratio with `12ms` attack time, ensuring crisp voiceover clarity over intense orchestral/cinematic BGM beds.
