# Quality Model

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
| visual_interest | 0.10 | **null in Phase 3** — no visual AI; weight renormalised away, never fabricated |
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
