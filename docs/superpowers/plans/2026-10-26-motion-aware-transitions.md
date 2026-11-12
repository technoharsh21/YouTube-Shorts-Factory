# Motion-Aware Transitions Implementation Plan

> **Execution:** Native implementation in the primary session; no delegated agents.

**Goal:** Add balanced, motion-aware transitions and a secure global library of reusable creator-supplied transition overlays.

**Architecture:** A deterministic planner converts typed shot purpose, source discontinuity, and optional VLM action evidence into an allowlisted FFmpeg transition. Global uploaded WEBM/MOV assets are validated as short alpha-video overlays, persisted in SQLite, and may decorate selected boundaries without replacing the built-in fallback.

**Tech Stack:** Python 3.12, FastAPI, SQLite, FFmpeg/ffprobe, Next.js, React, pytest

**Spec:** User-confirmed choices: built-in plus uploads, motion-aware rules, balanced frequency, global library.

## Global Constraints

- The feature improves editorial pacing only; it MUST NOT claim or attempt Content ID/copyright-evasion behavior.
- Only content and transition assets the user owns or may lawfully use are accepted.
- AI/VLM output is untrusted evidence; only deterministic allowlisted transition names reach FFmpeg.
- Uploads are limited by extension, byte size, probed stream type, alpha support, duration, and server-generated filenames.
- Existing single-shot and transitions-disabled renders preserve their current behavior.

## Review Focus

- Corrupt, spoofed, oversized, non-alpha, or overlong uploaded media is rejected and deleted.
- Missing VLM evidence produces deterministic purpose-based transitions.
- Balanced mode applies transitions to at most half of eligible boundaries and never consecutive boundaries.
- Deleted transition assets are removed from disk and are no longer returned by the API.
- Missing uploaded assets degrade to the built-in transition without failing a completed render.

---

### Task 1: Transition Planner

**Files:** Create `backend/src/shorts_factory/transitions/planner.py`; modify `render/vertical.py`, `pipeline/shorts.py`; test in `backend/tests/test_transitions.py`.

**Interfaces:** `assign_transitions(shots, *, intensity, vlm_scenes, assets) -> (shots, decisions)` returns immutable render specs and auditable evidence.

- [x] Test balanced boundary limits, action/soft mapping, deterministic output, and disabled fallback.
- [x] Add allowlisted built-ins and typed planner decisions.
- [x] Apply planner after validated DirectorPlan parsing and include decisions in render fingerprint/provenance.

### Task 2: Global Asset Library

**Files:** Modify `db/database.py`, `db/repos.py`, `storage/layout.py`, `api/main.py`, `api/routes.py`; create `api/transition_routes.py`; test in `backend/tests/test_transition_routes.py`.

**Interfaces:** `TransitionAssetRepository` stores immutable alpha-video metadata; `/transitions` supports list/upload/file/delete.

- [x] Add schema migration 17 and repository lifecycle tests.
- [x] Implement bounded streamed upload with random server filename, FFprobe validation, alpha requirement, and cleanup on every rejection path.
- [x] Add list/file/delete API tests for extension spoofing, alpha validation, serving and orphan cleanup.

### Task 3: Overlay Rendering

**Files:** Modify `render/vertical.py`; test in `backend/tests/test_director.py` and `backend/tests/test_transitions.py`.

**Interfaces:** `ShotRenderSpec.transition_asset_id/path` adds an optional alpha overlay to an already allowlisted built-in boundary.

- [x] Add uploaded transition inputs after shot inputs with deterministic indexes.
- [x] Scale/crop alpha overlays, align them to boundary timestamps, and overlay before final speed/caption processing.
- [x] Verify generated FFmpeg argv uses no shell and missing assets fall back safely.

### Task 4: Settings UI And Documentation

**Files:** Modify `apps/web/src/app/settings/page.tsx`, `.env.example`, persistent project memory, and add ADR.

**Interfaces:** Settings UI lists built-ins and uploaded assets, uploads WEBM/MOV with a category, previews/downloads, and deletes assets.

- [x] Add accessible upload/category controls and asset table.
- [x] Document legal boundary, planner evidence, upload restrictions, configuration, and fallback behavior.
- [x] Run backend tests, strict mypy, focused Ruff, frontend typecheck/build, and `git diff --check`.

## Security Blueprint

```json
{
  "feature_summary": "Motion-aware video transitions with a global uploaded alpha-video transition library.",
  "risk_classification": "MEDIUM",
  "risk_reasoning": "The feature accepts media uploads, feeds validated metadata into AI-assisted business logic, and introduces additional FFmpeg inputs.",
  "data_sensitivity": [],
  "actors": ["Creator", "API", "Worker", "Configured VLM"],
  "assumptions": ["The deployment remains local-first without multiple authorization roles."],
  "threat_model": [
    {"threat_id":"T-01","threat":"Malicious or spoofed media upload","attack_vector":"Upload executable, malformed, oversized, or extension-mismatched content","impact":"Storage exhaustion or media parser exploitation","cia":{"confidentiality":"LOW","integrity":"HIGH","availability":"HIGH"}},
    {"threat_id":"T-02","threat":"Untrusted AI transition value reaches FFmpeg","attack_vector":"Model emits arbitrary filter syntax","impact":"Filter injection or render failure","cia":{"confidentiality":"LOW","integrity":"HIGH","availability":"MEDIUM"}}
  ],
  "security_requirements": [
    {"rule_id":"COM-017","requirement":"Replace client filenames with strict server-generated names.","source":"common/common-considerations.md","severity":"HIGH","threat_ref":"T-01","validation":"Traversal and multi-extension names cannot control stored paths."},
    {"rule_id":"COM-018","requirement":"Allowlist formats and enforce byte/count limits.","source":"common/common-considerations.md","severity":"HIGH","threat_ref":"T-01","validation":"Disallowed and oversized uploads return 400/413."},
    {"rule_id":"COM-037","requirement":"Probe actual media content and store outside executable web roots.","source":"common/common-considerations.md","severity":"HIGH","threat_ref":"T-01","validation":"Spoofed or undecodable media is rejected and deleted."},
    {"rule_id":"LLM-GOV-003","requirement":"Validate AI/VLM-derived transition decisions against a fixed allowlist.","source":"domains/ai/llm_governance_rules_baseline.md","severity":"HIGH","threat_ref":"T-02","validation":"Arbitrary model strings never enter an FFmpeg graph."}
  ],
  "compliance_requirements": [],
  "design_constraints": ["No Content ID or copyright-evasion objective.", "Uploaded assets require a lawful-use attestation in UI copy."],
  "anti_patterns": ["Shell-built FFmpeg commands", "Trusting extensions or MIME", "Raw AI filter expressions", "Unbounded uploads"],
  "required_controls": ["FFprobe validation", "Server-generated filenames", "Upload limits", "Transition allowlist", "Lifecycle deletion"],
  "acceptance_criteria": ["Invalid uploads leave no files", "Planner is deterministic", "At most half of balanced boundaries transition", "Deleted assets become inaccessible"]
}
```
