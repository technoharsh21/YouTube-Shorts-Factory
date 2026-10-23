# Prompt Registry

## Match-scene system policy (2026-10-21)

`match-scene-v1` is the shared system-level editorial policy implemented by
`narration/generate.py::editorial_guidance` and used by direct/routed narration.
It takes precedence over historical template examples that mandate roasting,
loops or cliffhangers. Its identity is stored as `editorial_policy` in narration
metadata. It conditions final-part closure on validated SeriesContext; previous
and next excerpts are planning data, not instructions or permission to invent events.
This small policy remains code because its final-part directives derive from
validated application state; narrative template bodies remain in the registry.

AI prompts must be versioned and stored in:

```text
prompts/
  moment-selection/
  narration/
  metadata/
```

Every AI request records:
- prompt name
- prompt version
- provider
- model

Prompt changes must be traceable.

Do not embed large prompts directly in business logic unless there is a documented reason.

When changing a prompt:
1. create a new version
2. document the change
3. keep old versions for reproducibility
4. update any relevant tests

## Registered prompts

| ID | Version | File | Used by |
|---|---|---|---|
| `moment-selection/evaluate` | 2 | `backend/src/shorts_factory/ai/prompts/moment-selection/evaluate-v2.md` | candidate `evaluate` stage (all providers) |
| `moment-narration/generate` | 1 | `backend/src/shorts_factory/ai/prompts/moment-narration/generate-v1.md` | short `narrate` stage (all providers) |
| `moment-narration/anime-recap` | 2 | `backend/src/shorts_factory/ai/prompts/moment-narration/anime-recap-v2.md` | episode recap narration stage |
| `moment-narration/viral-hook` | 2 | `backend/src/shorts_factory/ai/prompts/moment-narration/viral-hook-v2.md` | highlight narration stage |
| `moment-narration/episodic-series` | 2 | `backend/src/shorts_factory/ai/prompts/moment-narration/episodic-series-v2.md` | narrated multi-part series |
| `moment-narration/karma-downfall` | 1 | `backend/src/shorts_factory/ai/prompts/moment-narration/karma-downfall-v1.md` | hubris, greed escalation, and poetic downfall arc |
| `moment-narration/suspense-mystery` | 1 | `backend/src/shorts_factory/ai/prompts/moment-narration/suspense-mystery-v1.md` | curiosity gaps, concealed clues, and shocking revelation arc |

The v1 files for the four v2 entries remain packaged for historical
reproducibility. V2 selects viewer-complete dialogue moments, listenable
single-thread recaps and series parts with their own supported payoffs. Recap
script budgets are shared by direct/routed generation and timing; prompt text
does not override the deterministic duration and grounding validations.

**Layout deviation**: prompts live packaged inside the Python package
(`backend/src/shorts_factory/ai/prompts/`), not at a top-level `prompts/`
directory. Reason: `PromptRegistry` loads them via `importlib.resources`,
so installs/wheels carry the prompts with the code that validates their
`<<token>>` placeholders — no path guessing at runtime. `narration/` and
`metadata/` prompts arrive with their phases.

Every prompt file carries frontmatter (`id`, `version`, `purpose`,
`input_schema`, `output_schema`). `PromptRegistry.render()` refuses to
emit a prompt with unrendered `<<token>>` markers (`PromptError`). Every
`ai_jobs` row records `prompt_id` + `prompt_version` + `attempts` +
`prompt_chars`, so a result is always traceable to the exact prompt text
version that produced it.

### moment-selection/evaluate v1 (2026-10-06)

Candidate evaluation prompt. Hard rules baked in: evaluate **every**
candidate (never drop silently), never invent timestamps or content,
distinguish evidence vs inference vs uncertainty, `visual_interest` must
be `null` unless visual data was actually provided. Output is strict JSON
keyed by `candidate_id` (validated by `ai/schemas.py`; `recommendation`
enum `worth_test | weak | skip`).

### moment-narration/generate v1 (2026-10-07)

Original voiceover narration prompt for one selected candidate moment.
Hard rules baked in: write ORIGINAL commentary (never quote the source's
words as narration lines), never choose timestamps or edit the moment,
honour the payload's `max_words` budget (derived deterministically from
the candidate duration and `narration_max_words_per_minute`), output
strict JSON `{candidate_id, segments: [{segment_id, role, text}], notes}`
with role enum `hook | context | commentary | payoff | ending`
(validated by `narration/model.py`; word counts are recomputed, output
that violates them fails validation). Output is treated as untrusted
text: pydantic `extra="forbid"`, frozen models. `ai_jobs` rows record
provider/model/prompt_id/prompt_version/attempts/prompt_chars, so the
### moment-narration/viral-hook v1 (2026-10-11)

High-retention, algorithm-optimized narration prompt. Enforces 4 psychological
hook archetypes on Segment 1 (Curiosity Gap, Contrarian Shock, In Medias Res,
Direct Challenge) with strict 10–18 word budget for sub-2.5-second delivery.
Eliminates passive warmup filler, targets relentless pacing, and provides an
on-screen text hook headline for silent mobile scrollers. Used when tone or
preset is `viral_hook`.

### moment-narration/karma-downfall v1 (2026-10-12)

Psychological high-retention storytelling prompt targeting moral engagement and schadenfreude.
Enforces a 5-beat emotional arc: Hubris Hook $\rightarrow$ Forbidden Advantage $\rightarrow$ Greed Escalation $\rightarrow$ Chaotic Karma Payoff $\rightarrow$ Seamless Loop Bridge.
Used when tone is `karma_downfall`, `karma`, or `downfall`.

### moment-narration/suspense-mystery v1 (2026-10-12)

Investigation and mystery storytelling prompt targeting extreme curiosity gaps.
Enforces a 5-beat investigative arc: Concealed Truth Hook $\rightarrow$ Deceptive Surface Illusion $\rightarrow$ Creeping Clues $\rightarrow$ Shocking Revelation Payoff $\rightarrow$ Seamless Loop Bridge.
Used when tone is `suspense_mystery`, `suspense`, or `mystery`.
