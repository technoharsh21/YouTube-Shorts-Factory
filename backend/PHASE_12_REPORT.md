# Phase 12: VLM Semantic Understanding — Completion Report

**Date:** 2026-10-07
**Status:** ✅ Complete

---

## Summary

Phase 12 adds Vision Language Model (VLM) semantic analysis to the YouTube Shorts Factory pipeline. VLM is **optional and disabled by default** — when disabled, the pipeline is bit-identical to Phase 11.

---

## What Was Built

### New Modules (`src/shorts_factory/vlm/`)

| File | Purpose |
|------|---------|
| `model.py` | Strict Pydantic schema: `ClaimType`, `SemanticSubjects`, `ActionClaim`, `ObjectClaim`, `SettingClaim`, `RelationshipClaim`, `SemanticTone`, `UncertaintyNote`, `VisualSemanticEvidence`, `SemanticEvidence`, `VLMFrameRef`, `VLMAnalysisResult`, `VLMAnalysis` |
| `providers.py` | VLM provider abstraction: `VLMProvider` protocol, `OpenAICompatibleVLMProvider`, `GeminiVLMProvider`, `MockVLMProvider`, `make_vlm_provider()`, capability helpers |
| `sampling.py` | Deterministic bounded frame sampling: `VLMSamplingConfig`, `sample_timestamps()`, `extract_vlm_frames()`, `_validate_image()` |
| `prompts.py` | Versioned prompt loader: `VLEvalPromptSpec`, `load_vlm_prompt()` |
| `prompts/vision-semantic/analyze-v1.md` | Versioned analysis prompt with frontmatter (id, version, capabilities) |
| `service.py` | Orchestration: `run_vlm_analysis()`, `compute_vlm_fingerprint()`, `run_batch_vlm_analysis()`, `_build_messages()`, `_extract_json_object()`, `_validate_vlm_output()` |
| `matching.py` | Requirement matching: `match_requirement()`, `match_all_requirements()` |
| `scoring.py` | Semantic scoring: `SemanticSignalName`, `compute_semantic_signals()`, `inject_semantic_signals()`, `get_semantic_score()` |
| `select.py` | Semantic diversity selection: `build_semantic_profile()`, `profile_similarity()`, `compute_semantic_diversity_bonus()`, `SemanticSelectionContext` |

### API Routes (`src/shorts_factory/api/vlm_routes.py`)
- `GET /vision/candidates/{id}` — get VLM analysis for a candidate
- `GET /vision/sources/{id}` — list VLM analyses for a source
- `GET /vision/status` — VLM configuration status

### Database Migration 10 (`vision_analysis` table)
- Stores VLM analysis results with deterministic fingerprint, sanitized JSON only
- Indexes on `candidate_id`, `source_id`, `fingerprint`

### Config Extensions (`src/shorts_factory/config.py`)
- `vlm_enabled`, `vlm_provider`, `vlm_model`, `vlm_base_url`, `vlm_api_key`
- `vlm_max_frames`, `vlm_interval_s`, `vlm_max_image_width`, `vlm_image_quality`
- `vlm_max_retries`, `vlm_timeout_s`, `vlm_batch_size`
- `vlm_prefer_semantic_diversity`, `vlm_semantic_diversity_bonus`, `vlm_semantic_redundancy_penalty`

### Candidate Model Update (`src/shorts_factory/candidates/model.py`)
- Added `visual_semantics: SemanticEvidence | None` field

---

## Key Design Decisions

### Evidence-First Claims
Every structured claim carries `evidence_frame_ids` so every claim is attributable to specific frames. `claim_type` distinguishes OBSERVED (directly visible), INFERRED (reasoned from evidence), and UNCERTAIN (model not confident).

### No Timestamps from VLM
VLM output is validated to reject any timestamp fields. Timestamps always come from transcript/scene data.

### No Biometric/Identity Data
No face recognition, no biometric embeddings, no real-world identity claims.

### VLM Disabled = Pipeline Identical
When `vlm_enabled=false` (default), `visual_semantics` is `None` on all candidates and the pipeline is unchanged from Phase 11.

### SemanticDiversity Selection
`build_semantic_profile()` creates frozenset-based profiles. `compute_semantic_diversity_bonus()` applies bonus/penalty based on Jaccard similarity against selected profiles.

---

## Test Coverage

- **773 tests pass** (68 new VLM tests)
- New test file: `tests/test_vlm.py` covering models, sampling, providers, prompts, matching, scoring, select, service, and end-to-end

---

## Verification

| Check | Result |
|-------|--------|
| `python3 -m py_compile` | ✅ |
| `pytest tests/` | ✅ 773 passed |
| `ruff check` | ✅ All checks passed |
| `mypy --strict` | ✅ No issues |

---

## Files Changed

**New files:**
- `src/shorts_factory/vlm/__init__.py`
- `src/shorts_factory/vlm/model.py`
- `src/shorts_factory/vlm/providers.py`
- `src/shorts_factory/vlm/sampling.py`
- `src/shorts_factory/vlm/prompts.py`
- `src/shorts_factory/vlm/prompts/vision-semantic/analyze-v1.md`
- `src/shorts_factory/vlm/service.py`
- `src/shorts_factory/vlm/matching.py`
- `src/shorts_factory/vlm/scoring.py`
- `src/shorts_factory/vlm/select.py`
- `src/shorts_factory/api/vlm_routes.py`
- `tests/test_vlm.py`
- `PHASE_12_REPORT.md` ← this file

**Modified files:**
- `src/shorts_factory/config.py`
- `src/shorts_factory/candidates/model.py`
- `src/shorts_factory/db/database.py` (migration 10)
- `src/shorts_factory/db/repos.py`
- `src/shorts_factory/api/routes.py`
- `src/shorts_factory/api/main.py`
- `tests/test_phase5_db_v5.py`
- `tests/test_phase9_db_v7.py`
