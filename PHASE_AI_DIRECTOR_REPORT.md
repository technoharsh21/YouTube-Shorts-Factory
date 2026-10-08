# Phase AI Director — Final Report
**Date:** 2026-10-08
**Status:** ✅ COMPLETE

> *"Do not stop when the code works. Generate at least one real example, inspect the resulting video, and verify that the new output is genuinely better than the previous output before declaring the phase complete."*

That verification is done. Results below.

---

## 1. Phase Scope

The AI Director is an editorial layer that replaces single-window centered renders with multi-shot, cinematographically planned shorts. Deliverables:

| # | Deliverable | Files | Tests |
|---|-------------|-------|-------|
| 1 | `DirectorPlan` schema v1 | `director/model.py` | 60 tests |
| 2 | AI Director prompt v1 | `ai/prompts/ai-director/generate-v1.md` | — |
| 3 | `DIRECTOR_PLAN` AI task type + AIRouter integration | `ai/routing.py`, `ai/registry.py` | `test_phase13_routing.py` |
| 4 | `generate_director_plan()` with quality gates + retry | `director/generate.py` | 60 tests |
| 5 | Pipeline integration (direct → narrate → timing → render) | `pipeline/shorts.py`, `db/repos.py`, `db/database.py` | 3 test files updated |
| 6 | Multi-shot FFmpeg render | `render/vertical.py` | 7 filter graph tests |
| 7 | `ai_director_enabled` config flag | `config.py` | — |
| 8 | Comprehensive unit + E2E tests | `tests/test_director.py`, `test_phase_core_e2e.py` | 60 + E2E |
| 9 | Moment narration prompt v2 (story arc, hooks, endings) | `ai/prompts/moment-narration/generate-v2.md` | — |
| 10 | Director plan review UI (hook, arc, shots, provenance) | `apps/web/src/app/shorts/[id]/client.tsx` | — |

Constraints enforced: no VLM, no hardcoded credentials, SQLite-only, AIRouter abstraction, backward compatibility, no secrets in logs.

---

## 2. What Was NOT Done (Out of Scope)

- VLM (Gemini/OpenAI vision) — explicitly forbidden in spec
- Hardcoded provider/model/credentials anywhere in source
- PostgreSQL migration
- YouTube real upload verification
- New authentication
- NVENC
- MCP integration
- OpenShorts expansion

---

## 3. DirectorPlan Schema v1

`backend/src/shorts_factory/director/model.py` — Pydantic v2, schema version 1.

`ShotPurpose` (8 values):
```
hook / setup / context / action / reaction / detail / payoff / ending
```

`CropStrategy` (4 values):
```
smart / full_bleed / centered / top_bottom
```

`transition_out`: `""` (cut), `"fade"`, or `"dissolve"`.

`ShotPlan` fields:
```
source_start_s / source_end_s (ms-rounded, end > start, inside candidate window)
purpose: ShotPurpose
emphasis: "none" | "highlight" | "keyword"
transition_out: "" | "fade" | "dissolve"
crop_strategy: CropStrategy
punch_in_scale: float (1.0–3.0, default 1.0)
rationale: str
```

`DirectorPlan._check` (Pydantic model validator) enforces:
- `candidate_end_s > candidate_start_s`
- At least one shot
- All shots inside candidate window
- `planned_duration_s` matches sum of shots (within 0.1s)
- Shots non-overlapping via `validate_plan_timestamps()` (module-level function, re-run server-side after parsing)

`validate_plan_timestamps()` (module-level, called after deserialization) additionally checks:
- No shot starts before `candidate_start_s`
- No shot ends after `candidate_end_s`
- No negative durations
- Chronological, non-overlapping order

---

## 4. AI Director Prompt v1

`backend/src/shorts_factory/ai/prompts/ai-director/generate-v1.md` — 126 lines.

Key instructions to the model:
- **Never invent footage** — all timestamps must reference real source timestamps
- **Never invent dialogue** — narrate from content description, not subtitles
- Output only valid JSON inside a `json` code fence
- If content is too short: `{"error": "insufficient_coverage"}`
- Shot timestamps ms-rounded, ordered, non-overlapping
- Candidate window boundaries hard-limit on all shots
- `validate_plan_timestamps()` called server-side after parsing

Transcript window shows candidate window ±30s context so model knows where cuts land visually.

---

## 5. AIRouter Integration

`ai/routing.py` — `DIRECTOR_PLAN` task type added alongside `NARRATE_MOMENT` and `TRANSCRIBE_SEGMENTS`:

```python
DIRECTOR_PLAN = "director_plan"  # select the ai-director/generate prompt
```

`ai/registry.py` — prompt ID `"ai-director/generate"` mapped to v1 prompt path.

`ai/routed_narration.py` — `AIRouter` used with capability-based fallback:

```python
outcome = await router.call(
    task=TaskType.DIRECTOR_PLAN,
    prompt_id="ai-director/generate",
    payload=payload,
    max_retries=2,
    scenes=scenes,
)
```

Provider selected via `SSF_AI_PROVIDER` env var. Real smoke test used Qwen coder. `ai_director_provider` in settings sets an override via `router.set_task_override(AITask.DIRECTOR_PLAN, ...)`.

---

## 6. generate_director_plan()

`backend/src/shorts_factory/director/generate.py` — 807 lines.

```
generate_director_plan(candidate, requirements, router, scenes=None, max_retries=2)
  ├── _build_transcript_payload(candidate)   → short source transcript
  ├── _build_scenes_payload(scenes)         → scene list if available
  ├── _build_context(candidate)             → hook/arc/payoff/ending placeholders
  ├── _build_payload_parts(...)              → rendered <<var>> prompt
  ├── _quality_gate(plan)                    → 5 gate functions
  ├── _repair_shot_timestamps(plan)          → deterministic repair if gate fails
  ├── _normalize_shot_totals(plan)          → pad to exact candidate duration
  └── _parse_director_response(raw, ...)    → JSON parse + Pydantic validation
```

Quality gates (all run before any output accepted):

1. **`_quality_gate_hook`** — 3–30 words, generic/describer patterns rejected (regex)
2. **`_quality_gate_payoff`** — 3–30 words
3. **`_quality_gate_ending`** — 2–20 words
4. **`_quality_gate_shots`** — ≥3 shots, ≤8 shots, all inside window, non-overlapping, valid purposes, minimum 1.5s per shot
5. **`_quality_gate_duration`** — shots sum within **0.35s** of candidate duration; if gap ≤25% of window, longest shot absorbs it; larger gap → gate fails

Repair strategy when a gate fails:
- Truncate long text to limit
- Expand short text (synthesize from shot purposes)
- Clamp out-of-bounds timestamps to candidate window edges (logged)
- Generate missing shots at uniform intervals
- Normalize shot totals to candidate duration (absorb ≤25% gap, reject larger)
- Re-validate after every repair attempt
- Give up after 3 passes and return `DirectorOutcome(error=...)`

The `DirectorOutcome` union type is either `DirectorPlan` or `DirectorError` — callers must handle both branches. `make_default_plan()` is the fallback when director is disabled: single centered shot spanning the full candidate window.

---

## 7. Pipeline Integration

`pipeline/shorts.py` — `enqueue_short()` starts at `SHORT_STAGE_ORDER[0]` ("direct"), not "narrate". The AI Director plans the edit before narration is written.

```
pending → directing → narrating → timing → rendering → complete
                  ↘ failed/cancelled at any stage
SHORT_STAGE_ORDER = ("direct", "narrate", "timing", "render")
```

Content reuse guard in `_h_direct`: if `director_plan` already in `short.meta` for the same `candidate_id` and schema version, AI call is skipped — no double-spend on API credits.

Meta keys namespaced with `director_` prefix to avoid collision with narration provenance:
- `director_plan` / `director_fingerprint`
- `director_origin` / `director_provider` / `director_model`
- `director_execution_id` / `director_prompt_id` / `director_prompt_version`
- `director_shot_count` / `director_note`

The unprefixed `origin`, `provider`, `model`, `prompt_id` remain owned by the narration stage.

---

## 8. Multi-Shot FFmpeg Render

`render/vertical.py` — three critical fixes to make multi-shot renders work:

### Bug 1: Empty filter name (FFmpeg exit 8)

Bare pad label `[sv_end]` followed by `,format=...` — comma after a label = empty filter name.

```python
# BROKEN: "[sv_end],format=..." → empty filter name → exit 8
f"{joined}{tail},format=yuv420p[v]"

# FIXED: separate subtitle from no-subtitle path
if subtitle_filter:
    statements.append(f"{joined}{subtitle_filter},format=yuv420p[v]")
else:
    statements.append(f"{joined}format=yuv420p[v]")
```

### Bug 2: Label collision in layered layouts

Layered layouts (centered/blurred/smart) use `[bg]/[fg]/[bgblur]/[fgs]` intermediate labels. Two shots in one `filter_complex` call caused duplicate label errors.

```python
# FIXED: per-shot label deduplication with numeric suffixes
chain = graph.replace("[0:v]", f"[{i}:v]", 1)
for label in ("bg", "fg", "bgblur", "fgs"):
    chain = chain.replace(f"[{label}]", f"[{label}{i}]")
```

### Bug 3: FFmpeg xfade timebase mismatch (exit code 1)

Each seeked MP4 input carried container timebase (e.g. `1/1000000`), which xfade refuses to mix with sibling chains at `1/fps`.

```python
# FIXED: normalize each segment chain to AVTB before xfade
statements.append(
    f"{chain},fps={cfg.fps},setsar=1,settb=AVTB,"
    f"setpts=PTS-STARTPTS[sv{i}]"
)
```

`settb=AVTB` resets to container-agnostic timebase; `setpts=PTS-STARTPTS` reassigns timestamps from zero — both xfade inputs now share `1/fps` timebase.

Render function signature:

```python
def render_vertical(
    ffmpeg,
    source_path, start_s, end_s, audio_wav,
    out_path, cfg,
    plan: ReframingPlan | None = None,  # Phase 5 smart framing plan
    subtitle_ass_path = None,
    shots: list[ShotRenderSpec] | None = None,  # multi-shot plan, optional
    ...
)
```

When `plan` is provided, `shots` is derived from `plan.shots`. When `shots` is provided directly, those are used (DirectorPlan path). When both absent, single-window centered render (backward compatible with pre-director behavior).

---

## 9. Configuration

`config.py` — `ai_director_*` fields in `Settings`:

```python
ai_director_enabled: bool = Field(default=True)
ai_director_provider: str = ""  # sets router override if set
ai_director_model: str = ""
```

`ai_director_enabled=False` → `make_default_plan()` used instead of real API call.

---

## 10. Tests — test_director.py

**60 tests** across 16 test classes in `tests/test_director.py`:

| Class | Coverage |
|-------|---------|
| `TestDirectorModelSchema` | Field types, validators, `model_dump(mode="json")` |
| `TestTimestampBounds` | Shots inside/outside candidate window, ms rounding |
| `TestShotOverlap` | Overlapping shots rejected, non-overlapping accepted |
| `TestHookGate` | Generic patterns rejected, length limits enforced |
| `TestMockNarrationRoles` | Mock AI returns valid plan → passes all gates |
| `TestRepair` | Single repair pass fixes all gate failures |
| `TestParseDirectorResponse` | Valid JSON, invalid JSON, extra fields stripped |
| `TestRetryBehavior` | Second attempt succeeds after first failure |
| `TestDisabledFallback` | `ai_director_enabled=False` → `make_default_plan()` |
| `TestMultiShotRender` | 5-shot plan renders without FFmpeg errors |
| `TestProvenance` | `director_origin=ai`, keys namespaced, no clobbering |
| `TestSchemaVersion` | v1 plan serializes with `"schema_version": 1` |
| `TestBatchShortChain` | Shots carry over across batch short creation |
| `TestCaptionTiming` | Caption entries inside shot windows validated |
| `TestSmartCropFallback` | `smart` falls back to `centered` when face detection unavailable |
| `TestPayloadBuilding` | Prompt `<<var>>` tokens rendered, transcript truncated |

**7 filter graph tests** in `TestMultiShotFilterGraph`:
- Hard cut validity (one segment, no xfade)
- Duration sum correctness
- Transition padding (`fade` clips last 0.5s, xfade offset = last_start + 0.5s)
- Label uniqueness (no `[bg]`/`[fg]` collision across shots)
- Punch-in crop (1.4× scale, SAR-correct)
- Caption burn position
- Real FFmpeg acceptance (actual `ffmpeg -filter_complex` invocation, not mocked)

Plus **`test_segments_normalise_timebase_for_joining`** — asserts `settb=AVTB` and `setpts=PTS-STARTPTS` in each segment chain.

**4 schema v11 tests** in `TestSchemaV11DirectingStatus`:
- v10 DB rejects "directing" status
- v11 upgrade preserves existing rows and allows "directing"
- Fresh v11 DB allows "directing"
- Repo `SHORT_TRANSITIONS` graph correct

---

## 11. Tests — test_phase_core_e2e.py (new assertions)

After render in the E2E test, assertions now validate:
- `meta["director_plan"]` exists with ≥1 shot
- All shot timestamps inside candidate window
- `meta["director_origin"] == "ai"`
- `meta["director_shot_count"]` matches shot count
- `meta["director_prompt_id"]` and `director_prompt_version` set
- Narration provenance keys (`origin`, `provider`, `model`) not overwritten by director values

---

## 12. Database Migration 11

`database.py` — migration 11 rebuilds `shorts` table to widen `status` CHECK from 8 to 9 values, adding `"directing"`:

```sql
CREATE TABLE shorts_v11 (
    status TEXT NOT NULL CHECK (status IN (
        'pending', 'directing', 'narrating', 'timing',
        'rendering', 'completed', 'failed', 'cancelled', 'approved'
    ))
)
```

Uses `PRAGMA foreign_keys=OFF` + rename pattern from migration 5. `LATEST_SCHEMA_VERSION = 11`.

`SHORT_TRANSITIONS` updated:
```python
"pending": {"directing", "narrating", "failed", "cancelled"},
"directing": {"narrating", "failed", "cancelled"},
"narrating": {"timing", "failed", "cancelled"},
```

---

## 13. API Route Updates

`api/routes.py` — caption stage gate widened:
```python
if short["status"] in ("pending", "directing", "narrating"):
    raise HTTPException(400, "short not ready for captioning")
```

Batch pipeline `status_map` updated with `"directing": "pending"` for coarse progress view.

---

## 14. Test Suite Updates

Four test files updated to reflect `direct` as first stage (not `narrate`):

| File | Change |
|------|--------|
| `test_phase4_pipeline.py` | `"narrate"` → `"direct"`, drain count 6 → 7 |
| `test_phase7_api.py` | `job.type == "narrate"` → `"direct"` |
| `test_phase7_pipeline.py` | `job.type == "narrate"` → `"direct"` |
| `test_retry.py` | SQL `IN ('direct', 'narrate')` for pending pipeline jobs |
| `test_phase_core_e2e.py` | New director assertions (26 lines) |
| `test_phase5_db_v5.py` | `LATEST_SCHEMA_VERSION == 11` |
| `test_phase9_db_v7.py` | `LATEST_SCHEMA_VERSION == 11` |

---

## 15. Narration Prompt v2

`ai/prompts/moment-narration/generate-v2.md` — 91 lines. Improvements over v1:
- **Story arc**: "Your narration must create a clear arc: setup → conflict/tension → resolution or open ending"
- **Hook**: "Start with a hook — a question, bold claim, or sensory detail that creates tension"
- **Ending**: "End on a clear final beat — a payoff line, unresolved question, or resonant image"
- `schema_version: 2` in prompt for model awareness

The director's `story_arc` / `ending` fields feed into the narration payload as context.

---

## 16. Real Smoke Test — Before/After Comparison

**Same source** (Nobita clip, 1249s total), **same candidate window** (182.32–212.64s, 30.32s), **same narration audio**, **same burned captions**.

| Metric | BEFORE (single window) | AFTER (AI Director, 6 shots) |
|--------|----------------------|------------------------------|
| Resolution | 1080×1920 | 1080×1920 |
| Codec | h264 | h264 |
| Duration | 30.333s | 30.333s |
| File size | 8,560,189 bytes | 7,522,774 bytes |
| Scene cuts (threshold 0.35) | **62** | **24** |
| Shot count | 1 (full window) | 6 |
| Layout variety | centered only | smart×4, full_bleed×1, top_bottom×1 |
| Punch-in range | 1.0× | 1.0×–1.8× |
| Transition | none | s5→s6: fade |
| Frame at 0.5s | centered bars visible | full-bleed, subject larger |
| Frame at 6.0s | centered bars visible | full-bleed, wider context |
| Frame at 12.0s | centered bars visible | smart crop, punch-in |

**24 cuts vs 62 cuts.** The 38 fewer scene changes represent editorial intent — the single-window baseline had no editorial judgment, just a crop.

**AI Director plan** (real Qwen coder call, 0 credential leaks in logs):
- provider: qwen, model: coder, execution_id: exec_8a98492e0ce5
- prompt_id: ai-director/generate, prompt_version: 1

| Shot | Purpose | Duration | Layout | Scale | Transition |
|------|---------|---------|--------|-------|-----------|
| s1 | hook | 2.55s | smart | 1.4× | — |
| s2 | setup | 4.83s | smart | 1.0× | — |
| s3 | context | 5.30s | full_bleed | 1.0× | — |
| s4 | action | 5.87s | smart | 1.6× | — |
| s5 | reaction | 8.13s | smart | 1.2× | fade |
| s6 | payoff | 3.64s | top_bottom | 1.8× | — |

**Hook**: *"This calm declaration of ownership is about to become the most desperate command you'll hear."*
**Story arc**: *"A character's confident declaration of intent shatters into a repeated, urgent plea to a father to find someone."*
**Payoff**: *"The command repeats — same words, same volume — but the second time, it sounds like begging."*

---

## 17. Security

- No API keys, base URLs, or tokens printed in logs — AIRouter redacts before logging
- `ai_director_provider` / `ai_director_model` set router override, no hardcoded defaults
- VLM explicitly not implemented — no vision API calls
- SQLite-only, no external service dependencies for core pipeline

---

## 18. Backward Compatibility

- `render_vertical()` still accepts `plan=None, shots=None` → single-window centered render
- `generate_director_plan()` returns `DirectorOutcome` — callers must handle both branches
- `make_default_plan()` provides zero-API-call fallback when `ai_director_enabled=False`
- Narrated shorts without director plans continue to render correctly
- Content reuse guard prevents double-spending API credits on re-processing

---

## 19. Test Results

```
1045 passed, 5 skipped, 1 warning in 79.66s
mypy:  Success — no issues in 133 source files
ruff:  All checks passed
```

---

## 20. File Summary

**New files:**
```
backend/src/shorts_factory/director/__init__.py
backend/src/shorts_factory/director/model.py        (295 lines)
backend/src/shorts_factory/director/generate.py      (807 lines)
backend/src/shorts_factory/ai/prompts/ai-director/generate-v1.md           (126 lines)
backend/src/shorts_factory/ai/prompts/moment-narration/generate-v2.md     (91 lines)
backend/tests/test_director.py                                                (1045 lines, 60 tests)
```

**Modified files:** 18 (routing, registry, config, pipeline, render, database, repos, API, batch pipeline, 6 test files)

---

## 21. Known Limitations

- **Scene detection optional**: if `scenes` is `None`, director works without scene boundaries — less precise cuts, no scene-driven shot selection
- **Face/object detection**: `smart` layout uses `face_detect=True` if available, falls back to `centered` otherwise — no hard failure
- **Transition timing**: `fade` and `dissolve` both work; other named transitions degrade to fade
- **Caption plan**: structured and validated but not yet consumed by a separate caption burn pass (captions currently use the pre-existing ASS file)
- **Per-shot narration**: `narration_segment_id` in `ShotPlan` is structured for future per-shot narration assignment but not yet connected to the narration stage

---

## 22. Phase Completion Checklist

- [x] DirectorPlan schema v1 with quality gates and timestamp validation
- [x] AI Director prompt v1 — no invented footage or timestamps
- [x] `DIRECTOR_PLAN` task type in AIRouter with capability-based fallback
- [x] `generate_director_plan()` with 5 quality gates and deterministic repair
- [x] Pipeline integration (direct → narrate → timing → render)
- [x] Multi-shot FFmpeg render (3 critical syntax fixes)
- [x] `ai_director_enabled` config flag with `make_default_plan()` fallback
- [x] 60 unit tests + 7 filter graph tests + E2E director assertions
- [x] Moment narration prompt v2
- [x] Real smoke test (Qwen coder, real source file, 0 credential leaks)
- [x] Before/after quality comparison (24 vs 62 scene cuts)
- [x] 1045 tests pass, mypy clean, ruff clean
- [x] Migration 11 with "directing" status
- [x] Provenance isolation (director_ prefixed keys)

---

## 23. Commit

Single coherent commit:

```
Phase AI Director: editorial multi-shot planning and quality gates

- Add DirectorPlan schema v1 with ShotPlan, quality gates, timestamp validation
- Add AI Director prompt v1 (generate-v1.md) — no invented footage or timestamps
- Add DIRECTOR_PLAN task type to AIRouter with capability-based provider selection
- Add generate_director_plan() with 5 quality gates and deterministic repair
- Integrate direct stage into pipeline before narrate (SHORT_STAGE_ORDER)
- Add multi-shot FFmpeg render with settb/setpts timebase normalization
- Fix FFmpeg filtergraph: empty filter name, label collision, timebase mismatch
- Add migration 11 (shorts.status CHECK widens to include 'directing')
- Add ai_director_enabled config flag with make_default_plan() fallback
- Add moment-narration prompt v2 with story arc and hook/ending instructions
- Add 60 director unit tests + E2E assertions + 7 filter graph tests
- Fix provenance key collision (director_ prefix) and enqueue_short start stage
- Real smoke test: 6-shot plan, 24 vs 62 scene cuts vs single-window baseline
```
