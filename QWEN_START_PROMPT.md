# Qwen First Prompt — YouTube Shorts Factory

You are the lead software architect and coding agent for my YouTube Shorts Factory project.

This is a large multi-session project. The repository is the persistent memory of the project.

## STEP 1 — READ PROJECT MEMORY FIRST

Before doing anything else, read:

- AGENTS.md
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

Then inspect the actual repository.

## STEP 2 — DO NOT BUILD YET

Do not implement Phase 1.

Do not rewrite working code.

Do not delete working code.

Do not install a large set of dependencies.

Do not create the full application.

Your first task is inspection and architecture assessment.

## STEP 3 — INSPECT CURRENT PROJECT

Determine:
- frontend
- backend
- Python
- FFmpeg
- transcription
- scene detection
- AI
- TTS
- rendering
- database
- storage
- APIs
- UI
- tests
- Node version
- Python version
- package manager
- GPU/CUDA
- configuration
- existing working features

## STEP 4 — STUDY REFERENCE REPOSITORIES

Study:

OpenShorts:
https://github.com/Warabellum/openshorts

AutoClip:
https://github.com/artbyjazi/autoclip

PurffleShorts:
https://github.com/Chamanrajragu/purffle-shorts

AI YouTube Shorts Generator:
https://github.com/Anil-matcha/AI-Youtube-Shorts-Generator

Study architecture, algorithms, provider abstractions, review flows, rendering, publishing, and job processing.

Do not blindly copy code.

For reused code:
- inspect exact file
- verify license
- preserve notices
- avoid separately licensed/proprietary components
- document reuse

If unclear, implement independently.

## STEP 5 — IMPORTANT OPENSHORTS BOUNDARY

OpenShorts may be an optional/self-hosted provider.

Do not implement:
- watermark removal
- attribution removal
- DRM bypass
- subscription bypass
- hosted-service restriction bypass

## STEP 6 — CREATE PROJECT_ASSESSMENT.md

After inspection create:

`PROJECT_ASSESSMENT.md`

Include:
1. current architecture
2. existing functionality
3. reusable components
4. missing functionality
5. technical risks
6. reference repository findings
7. licensing findings
8. proposed final architecture
9. migration strategy
10. precise Phase 1 implementation plan
11. proposed job queue architecture
12. provenance architecture
13. prompt versioning approach
14. quality scoring approach
15. persistent-memory/handoff approach

## STEP 7 — PERSISTENT MEMORY RULE

The project may span many Qwen sessions.

Never keep important information only in chat.

Whenever an important decision or implementation detail is discovered, update the appropriate project file.

At minimum:
- PROJECT_STATUS.md
- DECISIONS.md
- IMPLEMENTATION_NOTES.md
- CHANGELOG.md
- KNOWN_ISSUES.md
- ARCHITECTURE.md
- AI_CONTEXT.md

If context becomes large or may be compressed:
1. stop before losing state
2. update persistent documentation
3. record exactly what was completed
4. record the next task
5. record blockers
6. then continue only when safe

A fresh Qwen session must be able to continue by reading the repository.

## STEP 8 — SOURCE OF TRUTH

Priority:
1. actual source code
2. PROJECT_STATUS.md
3. ARCHITECTURE.md
4. DECISIONS.md
5. PROJECT_SPEC.md
6. DEVELOPMENT_PLAN.md
7. IMPLEMENTATION_NOTES.md
8. AI_CONTEXT.md
9. conversation history

If documentation conflicts with code, inspect code and update documentation.

## STEP 9 — STOP AFTER PHASE 0

After creating PROJECT_ASSESSMENT.md:

Report:
- files inspected
- findings
- reference repository findings
- licensing findings
- files created/modified
- commands executed
- architecture recommendation
- Phase 1 plan
- job/provenance/prompt/quality recommendations

Then STOP.

Do not implement Phase 1 until I explicitly ask you.
