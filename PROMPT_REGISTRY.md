# Prompt Registry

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
| `moment-selection/evaluate` | 1 | `backend/src/shorts_factory/ai/prompts/moment-selection/evaluate-v1.md` | candidate `evaluate` stage (all providers) |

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
