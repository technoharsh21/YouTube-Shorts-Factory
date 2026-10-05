# ADR-015 — Deterministic candidate pipeline with AI-as-evaluator

Date: 2026-10-05
Status: Accepted

## Context

Phase 3 must turn transcript + scene artifacts into durable candidate
moments. LLMs hallucinate timestamps: free-form "find me a funny 30 s clip
at 00:07:23" output cannot be trusted as source truth, and an unvalidated
model response would poison every later phase (narration, rendering).
Reference implementations (AutoClip, AI-Youtube-Shorts-Generator) converge on
the same shape: deterministic windows first, LLM judges pre-numbered
candidates by ID.

## Decision

Split moment selection into **five deterministic stages** with the AI
confined to one of them:

```
generate → deduplicate → evaluate → score → rank
```

- **generate** builds candidate windows from transcript segments only
  (grow-to-max on segment boundaries, configurable overlap, scene snapping
  within `scene_snap_s`). Boundaries are always original transcript/scene
  timestamps; oversized single segments are flagged, never split.
- **deduplicate** is temporal IoU + containment (thresholds 0.6 / 0.85).
  No LLM. Losers get `status=duplicate` + machine-readable reason and are
  **kept in the DB** for audit.
- **evaluate** is the only AI stage. The model receives candidate IDs +
  verbatim transcript and returns scores keyed by `candidate_id` — it never
  supplies timestamps. Responses pass JSON extract → Pydantic schema →
  business validation (every ID answered) before persistence; failures are
  retried (bounded, `SSF_AI_MAX_RETRIES`) carrying validation errors, then
  recorded in `ai_jobs` with `status=partial|failed`.
- **score** combines validated signals deterministically
  (`weighted_mean(available) − duplicate_penalty`); unavailable signals
  (e.g. `visual_interest` — no visual AI in Phase 3) are null and their
  weight is renormalised away, never fabricated.
- **rank** selects top-N, reports shortage honestly, keeps losers.

Each stage is a queue job (`candidate:{run_id}:{stage}`), chained on
success like ADR-013; `enqueue_candidate_run` returns the existing generate
job on duplicate. A `candidate_runs` row carries a 9-state status machine
mirroring the stages; `requirements_fingerprint` enables idempotent
join-at-API (same requirements + unfinished run → same run).

## Consequences

- Every timestamp in `candidates` is traceable to transcript/scene data;
  an invalid AI reference fails validation instead of shifting a boundary.
- `ai_jobs` records provider/model/prompt_id/prompt_version/attempts/
  prompt_chars per call, including failures — the evaluation half of the
  provenance chain (ADR-011 schema, migration v3).
- AI provider is swappable (`mock`/`ollama`/`openai-compatible`/`gemini`)
  and may be absent (`none` ⇒ candidates stop at `proposed` — honest gap,
  no fabricated scores).
- Five jobs per run is chattier than one job; acceptable because restart
  granularity and per-stage retry outweigh ~ms of job overhead, and dedup/
  score/rank are pure functions that must remain re-runnable independently.
- Candidates from very short sources can under-deliver the requested count;
  the run reports `reported_shortage=true` rather than padding.
