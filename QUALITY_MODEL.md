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
