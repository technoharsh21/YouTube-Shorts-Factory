# Original-scene Boundary Refinement Implementation Plan

**Status:** In preparation; implementation not yet started.

**Goal:** Improve original-audio clip openings and endings while preserving source order and respecting user cuts.

**Spec:** `docs/shorts-quality-research.md`, section “Proposed first improvement: original-scene boundaries”.

**Architecture:** AI may propose only transcript segment references; deterministic application code resolves and validates these against source metadata, user cuts, duration limits and the original candidate. Persist a clear refinement result and fallback reason. Existing runs and other clip styles retain their existing behavior.

**Tech stack:** Python, FastAPI, Pydantic, existing candidate pipeline and AI providers; pytest; Next.js where status is surfaced.

## Constraints

- No video, frames or clips to external providers; only transcript text may be sent.
- No source reordering. The absolute duration must not exceed the selected maximum by more than five seconds; do not exceed source or platform limits.
- Rejected, malformed, unavailable or uncertain suggestions retain original validated boundaries and report the fallback.
- Preserve user exclusions, source metadata, old run history, existing staged work and deterministic scoring/deduplication.
- All generated artifacts must describe the actual selected boundaries. Do not imply that a score predicts audience retention.

## Work to complete

1. Trace original-audio generation from candidate selection through render, including batch paths, pre-existing persisted runs, cut handling, subtitle alignment and provenance. Choose a refinement point that does not invalidate ranking, deduplication or existing user-selected candidate state. Document exact integration points and failure behavior before coding.
2. Define a small validated AI response referring only to supplied transcript segments, with an explicit uncertain result. Use bounded context and existing text provider; enforce free-tier limits and preserve provider failure information.
3. Add deterministic boundary validation: segment identity and ordering, source bounds, minimum duration, maximum plus five seconds, configured global/platform limits, excluded intervals, overlapping speech and preservation of the selected scene. Persist original and refined bounds plus clear fallback reason, and ensure retries are idempotent.
4. Integrate refinement only for new original-audio work. Ensure candidate, transcript, scenes, renderer, captions, provenance, deduplication and UI all reflect the same effective interval; leave existing runs and narrated/recap modes compatible.
5. Add meaningful tests for valid changes, malformed/unknown/reversed IDs, unavailable AI, uncertain output, cut intersections, duration caps, source ends, overlapping segments, retries, old runs, and rendered timestamp consistency. Run focused backend tests, Ruff, type checks, full relevant suite, frontend typecheck/build where changed, and an isolated real-render comparison when feasible.
6. Review the pilot's original and refined previews with the user. The assistant cannot reliably listen to audio; human assessment is necessary for flow, timing and quality. Update project memory and stop after this phase.

## Outstanding design work

CandidateRepository.update currently persists scores and evaluation but not candidate timestamps; candidate scoring and deduplication are computed before ranking. The exact refinement integration and persistence contract must be resolved before implementation to avoid inconsistent candidate and rendered boundaries.

Further tracing: `handle_generate` derives signals from the original window,
`handle_deduplicate` operates on those windows before `handle_evaluate`, and
`handle_score` uses the stored signals. Rendering, composition, captions and
other stages read candidate bounds independently in `pipeline/shorts.py`.
Simply changing candidate timestamps during evaluation would leave earlier
deduplication and computed signals stale, and `CandidateRepository.update`
would not persist those bounds. Refinement must have a single persisted
effective interval consumed consistently by downstream stages, with duplicate
and signal handling explicitly addressed.
