# Editorial Effects and Transitions Implementation Plan

**Goal:** Let creators preview and select editorial effects and transitions in the second Create step, then apply suitable choices automatically to new videos.

**Architecture:** Extend the existing generation configuration and transition planner, preserving existing behavior for omitted selections. Store chosen asset IDs with each Short; resolve and validate those IDs server-side and protect referenced shared-library assets from deletion. Overlay effects and AI-assisted placement are separate phases, built on the same persisted selection and deterministic validation.

**Tech stack:** Next.js/React, FastAPI/Pydantic, SQLite, FFmpeg, configured AI provider.

## Confirmed requirements

- Support recap, highlights, and series; preview built-in and uploaded transitions and effects; allow multiple selections.
- Existing zoom/color controls remain available; uploaded effects are video overlays. Keep an untouched form backward compatible.
- Automatically select suitable boundaries and effect moments; use the configured AI provider for effect placement and deterministic fallback when unavailable or invalid.
- Keep shared assets in application storage and prevent deletion while referenced by a video. Apply selections only to newly created videos.
- Research external starter assets individually, including source, compatibility, license and redistribution terms; obtain approval before downloading. No source or asset has yet been approved.

## Implementation phases

1. **Selection and transitions:** Add typed, validated transition selection to `backend/src/shorts_factory/generation.py`; extend `transitions/planner.py` to constrain automatic selection to chosen built-ins and uploaded assets; persist requirements for each creation mode; expose preview and multi-select controls in `apps/web/src/components/wizard.tsx` / `generate-config.tsx`. Preserve current behavior when selection is omitted. Validate missing or unknown IDs before queueing, prevent deletion of assets referenced by Shorts, and test planner, API, persistence, deletion protection and the three wizard modes.
2. **Overlay effects:** Extend the shared asset model/API/storage for effect overlays with bounded file size, duration, format and safe paths; add preview, upload and multi-select UI in step 2. Apply selected overlays in the rendering pipeline with reproducible decisions and test real FFmpeg renders, missing assets, and deletion protection.
3. **AI-assisted placement:** Define a bounded structured placement schema containing only selected effect IDs and timestamps within the video; validate all model output before rendering. Use deterministic placement if the provider fails or returns invalid data, and persist decisions and provenance. Test both provider and fallback paths.
4. **Approved starter assets:** Identify specific compatible assets and verify their license, provenance, redistribution and source terms; present them for approval before adding anything to storage or distribution.

## Review and verification

- Selections must survive asynchronous analysis and reload before generation, and be preserved on retry and regeneration.
- Handle a single-shot video, insufficient suitable boundaries, unknown IDs, removed/corrupt files, and invalid AI output without silently selecting unchosen effects.
- Ensure uploads cannot escape the media directory or introduce arbitrary FFmpeg expressions; keep resource limits and use validated local files.
- Run targeted backend tests and lint, web typecheck, and a production build **without running it against the active development server's `.next` directory**. Exercise representative renders and the second-step UI.

## Security blueprint

```json
{
  "feature_summary": "Creator-selected editorial transitions and uploaded effect overlays for rendered Shorts.",
  "risk_classification": "MEDIUM",
  "risk_reasoning": "Media uploads and untrusted AI placement are processed by a local rendering pipeline.",
  "threat_model": [
    {"threat_id":"T-01","threat":"Unsafe uploaded media or asset identifier","attack_vector":"Submit malformed media, paths, or oversized files","impact":"Resource exhaustion or unintended file access","cia":{"confidentiality":"MEDIUM","integrity":"MEDIUM","availability":"MEDIUM"}},
    {"threat_id":"T-02","threat":"Untrusted AI placement","attack_vector":"Return unselected IDs or invalid timestamps","impact":"Incorrect render or invalid filter input","cia":{"confidentiality":"NONE","integrity":"MEDIUM","availability":"MEDIUM"}}
  ],
  "security_requirements": [
    {"rule_id":"COM-036","requirement":"Validate asset identifiers, media metadata and bounds on the server independently of UI validation.","source":"common/slim_core.md","severity":"CRITICAL","validation":"Direct invalid API requests are rejected."},
    {"rule_id":"LLM-GOV-003","requirement":"Treat AI inputs and outputs as untrusted; validate selected IDs and timestamps before use.","source":"domains/ai/llm_governance_rules_baseline.md","severity":"HIGH","validation":"Invalid AI output triggers deterministic fallback."}
  ],
  "design_constraints": ["No unrestricted user-supplied URLs or FFmpeg expressions.","Reuse the application's local-first access model and validated storage boundaries."],
  "anti_patterns": ["Trust client-supplied filesystem paths.","Execute model-provided filter expressions."],
  "acceptance_criteria": ["Invalid identifiers and oversized or malformed uploads are rejected.","Out-of-range AI output cannot reach the renderer."]
}
```
