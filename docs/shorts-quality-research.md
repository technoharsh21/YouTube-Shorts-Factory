# Shorts quality improvement inventory

**Status:** Research and discussion; no implementation approved. 2026-11-12.

## First baseline in progress

The user selected original-scene clips, confirmed a lawful basis to use an
episode, and approved the season 1 pilot. The baseline project is
`cb56973bb65f43639c046e31c7b06f69`, source
`5ec39563fcc24c01b7db74acef9bd6ba`. The original file remains in its folder;
the app imported a copy. Embedded English subtitles were extracted locally.
The user will review previews. Keep video, clips and frames local; transcript
text may be sent to an external provider, but prefer free processing and
identify any cost before running it. The configured Gemini provider's last
recorded health check was unhealthy (HTTP 403), but a fresh user-approved
health check on 2026-11-12 succeeded. Source analysis completed with 681
subtitle segments and 324 detected scenes. The Gemini account's billing tier,
remaining free quota and the exact cost of a candidate run are unverified;
the user confirmed the account is free-only. Text-only candidate run
`6ed3d9afd1e843c8893c3dbd9daf6fd3` completed with 31 ranked and five selected.
All top-five score breakdowns lack visual-interest evidence. Five local,
unedited source excerpts were extracted as `/tmp/opencode/baseline-01.mp4`
through `baseline-05.mp4`; these temporary files are raw candidate previews,
not finished application renders. User review and actual finished-output
comparison are still pending.

User feedback: all five selected raw moments are suitable. The user wants
openings/endings, background music and sound, captions/framing, and discovery
of additional moments addressed one by one. They specifically want external
background music as an option to support curiosity, alongside source audio.
Exact music sources, mixing behavior, and per-phase acceptance criteria remain
to be clarified. No conclusion about finished renders or missed moments follows
from approval of these five excerpts alone.
For the later music phase, the user wants both their own uploaded tracks and a
verified built-in library.

### Proposed first improvement: original-scene boundaries

- Keep source scenes in original order and preserve their meaning and flow.
- Automatically apply validated AI-suggested openings and endings to improve
  clarity and complete dialogue or reactions. No guarantee of viewer retention.
- Allow at most five seconds beyond the chosen maximum when needed to finish a
  line or reaction. Respect source bounds and user-excluded sections.
- If AI is unavailable or its recommendation is invalid or uncertain, retain
  the original validated boundaries and indicate refinement was unavailable.
- Keep source video and frames local; text-only external AI is permitted, with
  free-only processing preferred. The user confirmed their Gemini key is
  free-only. Measure finished clips with user review; the assistant cannot
  reliably hear audio or assess continuous playback in this environment.
- Existing `candidates/boundary.py` resolves transcript segment IDs
  deterministically; `candidates/windows.py` constructs transcript windows.
  Any design must preserve deterministic validation and old-run behavior.
- Subsequent items include external music and mixing, captions/framing, and
  finding more moments. Obtain item-specific requirements before each phase.

## Goal and scope

Improve interesting-moment discovery and produce more compelling original-scene clips and AI-narrated stories from movies, anime, cartoons and other videos. Support Hindi and English. The user wants to address the items one by one after reviewing this inventory. Use source footage and music the user owns, is licensed to use, has permission to use, or has another lawful basis to process and publish.

The aim is better viewer experience, not a promise of retention, virality or a measurable dopamine response. Real audience behavior and human review are needed to evaluate changes.

## Reference clips: what was actually observed

Four user-provided local reference files were inspected through contact sheets sampled every three seconds. This is a sparse visual inspection, not continuous playback or an audio review; exact cuts, soundtrack, dialogue, voice, and beat synchronization remain unverified.

- [Shinchan](https://www.youtube.com/shorts/QTlQpHt-2w8): a coherent animated scene with changing reactions and action, a persistent top headline and an ending-tease label. Candidate lesson: preserve scene progression and reactions; test concise, scene-specific framing.
- [Doraemon](https://www.youtube.com/shorts/gWgi1zH9L24): emotionally expressive characters, a persistent emotional headline and visible lower text. Candidate lesson: find expressive dialogue and reaction moments and make captions readable.
- [Spider-Man](https://www.youtube.com/shorts/q3q6pNbn2Hs): dramatic faces and action images with a landscape picture inside a vertical canvas. Candidate lesson: consider action and reaction together, and protect important framing.
- [Asin](https://www.youtube.com/shorts/QzokFo7I6qE): a montage of multiple shots of the same person from different contexts. Candidate lesson: story-led visual selection and coherent montage are separate from extracting one continuous scene.

The user specifically values background music, action, emotion and suspense. The examples do not establish which soundtrack characteristics cause engagement; a listening review is still needed.

## Existing system: verified starting points

- `backend/src/shorts_factory/candidates/windows.py`: candidate windows are built from transcript segments, with optional scene-boundary snapping. This can miss visually compelling material outside speech-based windows; assess other discovery paths before deciding how much is missing.
- `backend/src/shorts_factory/candidates/scoring.py` and `QUALITY_MODEL.md`: configurable scoring already combines hook, visual-interest, speech-availability proxy, context, novelty, narration and duration; missing signals are recorded. Audio clarity is currently an extracted-audio/word-presence proxy, not measured intelligibility. The default duration-fit weight is 0.25; its practical impact needs benchmarking.
- `backend/src/shorts_factory/candidates/ranking.py`: ranks eligible candidates deterministically and reports shortages; existing work includes evidence-based moment-type prioritization.
- `backend/src/shorts_factory/narration/generate.py`: grounded, scene-appropriate narration guidance and timing budgets already exist. The user reports weak scripts; compare actual outputs before deciding which changes work.
- `backend/src/shorts_factory/tts/engine.py`: Piper and mock adapters exist with configurable timing. Actual Hindi/English voice quality, pronunciation and expressiveness must be auditioned.
- `backend/src/shorts_factory/audio/bgm_library.py` and `audio/mix.py`: mood-tagged music, uploads, synthesized fallback and ducking mechanisms exist. Multiple differently described catalog entries reference the same sample URL; verify actual audio, provenance, license and fallback behavior rather than trusting labels.
- `QUALITY_MODEL.md` already identifies human review and actual retention metrics as necessary; existing transitions, caption and visual-analysis features should be assessed and reused.

## Improvement inventory

The order below is a proposed discussion order, not a committed implementation sequence.

1. **Baseline and evaluation set.** Collect representative source videos and current outputs for original and narrated clips in Hindi and English. Label good and missed moments, preferred boundaries, action/emotional/suspense type, audio and voice issues. Compare old and new outputs blindly where practical. Decide who reviews, how many examples, and thresholds before judging a change.
2. **Multimodal moment discovery.** Investigate speech, scene changes, motion, visual events and audio evidence together so visually driven and low-dialogue moments are candidates. Keep evidence timestamps and confidence; avoid equating motion or loudness with interest. Handle missing transcripts, silent scenes and unavailable vision explicitly.
3. **Story and emotion understanding.** Identify evidenced setup, conflict, reaction and payoff, including quiet emotional beats and surprise. Preserve uncertainty and avoid invented character motivations. Assess animation and live action separately.
4. **Candidate boundaries and editing.** Find an understandable beginning and ending, preserve key speech and reactions, and remove genuinely redundant material. Explore controlled multi-shot editing where appropriate while preserving context and scene continuity.
5. **Ranking and diversity.** Benchmark existing scoring against human-selected moments. Evaluate separate signals for standalone clarity, stakes, payoff and visual interest, without treating AI scores as retention predictions; reduce near-duplicates and explain selections.
6. **Hooks and on-screen framing.** Generate concise, grounded opening text or narration based on the actual moment. Test whether it improves clarity without revealing the payoff or promising events not shown. Match language, readability and platform safe areas.
7. **Background music quality.** Audit catalog files, metadata, provenance and licensing; audition genuine distinct tracks and allow creator-supplied licensed music. Assess action, emotional and suspense matching, track start/end, clean fades and original source soundtrack conflicts. Never infer rights or audio characteristics from catalog names alone.
8. **Audio mix and timing.** Improve dialogue/narration intelligibility against source audio and music; assess ducking, loudness, clipping and transitions on actual renders. Explore beat-aware timing only when it fits the scene; do not cut meaningful speech to a beat.
9. **Narrative scripting.** Improve scene-grounded, concise Hindi/English scripts, with specific hooks, natural transitions and a supported payoff. Avoid generic filler, misrepresented events and narrating over important dialogue. Clarify desired story length, style and original-dialogue balance.
10. **Voice quality.** Audition Hindi and English voices for naturalness, pronunciation, pacing, emotion and code-switching. Compare existing Piper models and possible alternatives subject to user-approved cost, hardware, privacy and licensing; retain existing fallback behavior. Avoid imitation of a real person's voice without appropriate authorization.
11. **Captions and language.** Test actual Hindi/English transcription, punctuation, alignment and legibility on finished clips, including mixed-language names. Check translation requirements and distinguish translated captions from original speech.
12. **Framing and visual presentation.** Preserve important faces and action in vertical formats; compare crop, fit and background treatments. Evaluate headlines, overlays and transitions for readability and relevance, without relying on effects to compensate for weak content.
13. **Review and control.** Surface candidate previews, source timestamps, evidence, edit boundaries, music, script and voice controls where practical. Let the user reject or revise a result and clearly report failures or shortages.
14. **Measurement and iteration.** Track human preference and technical failures before publishing. If user chooses to supply real YouTube metrics, compare similar formats and lengths using chose-to-view versus swiped-away, average view duration/percentage and retention curves where available. Do not optimize from tiny samples or claim causality from correlation.
15. **Operational safeguards.** Bound analysis and render workload; validate uploaded media, paths, timestamps and model outputs; keep provider credentials private. Discuss what media or transcripts may be sent to external providers before choosing an architecture.

## Research and interpretation

- [YouTube: Shorts analytics](https://support.google.com/youtube/answer/12942217?hl=en&co=YOUTUBE._YTVideoType%3Dshorts): distinguishes shown-in-feed from chose-to-view versus swiped away and recommends comparing formats appropriately. Useful for evaluating openings, not proof of why an individual viewer stayed.
- [YouTube: audience retention](https://support.google.com/youtube/answer/9314415?hl=en): dips may show abandonment or skipping; spikes can indicate rewatches or unclear content. The documented key-moment highlights have eligibility conditions, including at least 60 seconds and 100 views, so they may not be available for every Short.
- [YouTube: search and discovery](https://support.google.com/youtube/answer/11914225?hl=en): describes personalization, watch behavior and satisfaction signals; no fixed editing recipe or guaranteed ranking follows from these signals.
- Existing project research and criteria: `QUALITY_MODEL.md`, `docs/superpowers/plans/2026-11-06-moments-and-transitions.md`, and code paths above. The latter plan and several code files contain ongoing user work; reassess their state when an individual item is selected.

## Open decisions before implementation

- Which inventory item should be first, and what is the exact acceptance criterion?
- Can the user provide representative source videos plus current generated clips, including a weak output and a preferred moment with timestamps?
- What source lengths, Hindi/English translation and code-switching behavior, output durations and number of clips matter?
- What balance of source dialogue, narration and music is wanted for each output style?
- What compute, processing time, provider costs and cloud-data sharing are acceptable?
- Which voices and music are available for use, and how will the user audition and select them?
- How will the user judge quality and, if applicable, provide audience metrics?

Each item needs its own focused requirements, research where needed, implementation plan and explicit approval. No changes to generation behavior are authorized by this inventory.
