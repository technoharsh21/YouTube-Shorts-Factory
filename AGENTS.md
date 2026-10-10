# Qwen Agent Instructions

You are the primary coding agent for the YouTube Shorts Factory.

This is a large, multi-session project. Never attempt to build the entire application in one context window.

## Mandatory development rules

1. Work strictly phase-by-phase.
2. Inspect existing code before changing it.
3. Preserve working functionality.
4. Do not delete/rewrite working code without documenting why.
5. Run relevant tests, type-checking, linting, and build checks.
6. Never expose or commit secrets.
7. Do not invent unspecified behavior.
8. Stop after each requested phase and report results.
9. Keep persistent project documentation updated after every meaningful session.
10. If context may be compressed, save the current state to project documentation BEFORE continuing.
11. Prefer deterministic code for validation, deduplication, boundaries, state transitions, and rendering.
12. Never trust raw LLM output without schema/business validation.
13. Never run `git commit` or commit code changes without explicit user permission.

## Content/legal boundary

Build for content the user owns, is licensed to use, has permission to use, or otherwise has a lawful basis to process/publish.

Do not implement:
- third-party watermark removal
- attribution removal
- DRM bypass
- hosted-service restriction bypass
- subscription/plan bypass

OpenShorts may be an optional provider or self-hosted component where permitted. The core application must remain independent.

## Persistent project memory

Required files:
- PROJECT_SPEC.md
- ARCHITECTURE.md
- DEVELOPMENT_PLAN.md
- REPOSITORY_REFERENCES.md
- PROJECT_STATUS.md
- DECISIONS.md
- IMPLEMENTATION_NOTES.md
- CHANGELOG.md
- KNOWN_ISSUES.md
- AI_CONTEXT.md
- PROVENANCE.md
- PROMPT_REGISTRY.md
- QUALITY_MODEL.md

These files are the project's persistent memory.

Never keep an important requirement or architectural decision only in chat.
