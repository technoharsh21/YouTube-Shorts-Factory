# Moment Types and Transitions Implementation Plan

**Goal:** Offer selectable highlight/series moment types, honest tags and star ratings, and richer previewable AI-selected transitions.

**Architecture:** Persist allowed moment types in candidate-run requirements; use validated model evidence to prioritize matching candidates while preserving score-based fallback. Render existing numeric quality scores as whole stars. Expand allowlisted transitions and use bounded, validated AI choices with deterministic fallback and demos generated from the actual renderer.

**Tech stack:** FastAPI/Pydantic, existing AI/VLM pipeline, FFmpeg, Next.js.

## Constraints and review focus

- Match/label only evidence-backed types; never invent visual evidence. Respect visual-analysis settings and report unavailable evidence.
- Preserve broad discovery with no selected types, fill from unmatched strong candidates, keep recap behavior and existing history unchanged.
- AI may only select user-allowed transitions and valid boundaries; malformed output falls back deterministically.
- Demos must use the actual transition implementation. Preserve user assets and existing staged changes.
- Verify malformed AI output, missing visual analysis, no matches, multi-type ties, and absent scores; run targeted tests, lint, typecheck and an isolated build.

## Phases

1. Add validated six-type run requirements, request grounded classification, rank matching results first with stable score-based fallback, and show tags/stars in highlight and series pickers. Verify old runs and failed AI remain honest.
2. Expand the application-owned transition allowlist and add real rendered demos. Use validated AI boundary/style choices from the selected set, deterministic fallback, and render/fingerprint coverage.

## Security controls

Validate user-selected enums and all LLM output server-side (`COM-036`, `LLM-GOV-003`); never pass model text into FFmpeg expressions. Prevent unbounded model input and rendering work; do not expose provider credentials. Test out-of-range scores, unknown IDs and malicious transition names.
