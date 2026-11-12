# Designed Thumbnail Generation Implementation Plan

> **Execution:** Implemented natively in the primary session. Steps use checkbox syntax for tracking.

**Goal:** Replace plain frame screenshots with truthful, locally composed thumbnails containing a narration-derived title and supporting video imagery.

**Architecture:** Keep the existing evidence-backed primary-frame selection and artifact lifecycle. Add a small OpenCV compositor that extracts three frames from the completed render, builds a full-canvas collage, and draws validated title text derived from the narration hook; retain the old frame extractor behind configuration.

**Tech Stack:** Python 3.12, OpenCV, FFmpeg/ffprobe, Pydantic, pytest

**Spec:** User request in the 2026-10-26 session; existing constraints in `docs/adr/ADR-018-caption-thumbnail-sidecars.md`.

## Global Constraints

- Generated imagery must only use frames from content the user may lawfully process.
- Raw model output must never be rendered without deterministic length and character validation.
- Thumbnail generation must remain local, idempotent, fingerprinted, validated, and optional.
- Existing `frame` behavior must remain available as a configured fallback.
- No commits are created without explicit user permission.

## Review Focus

- Missing narration must produce a designed image without invented title text.
- Very short videos must yield bounded, distinct support timestamps where possible.
- Tiny configured thumbnail sizes must not cause invalid text geometry.
- Non-ASCII or control-heavy narration must be sanitized before OpenCV rendering.
- A compositor failure must fail only the thumbnail job, not the completed short.

---

### Task 1: Local Thumbnail Design

**Files:**
- Create: `backend/src/shorts_factory/thumbnails/design.py`
- Test: `backend/tests/test_phase6_units.py`

**Interfaces:**
- Consumes: `NarrationScript`, extracted JPEG paths, output dimensions.
- Produces: `title_from_script(...)`, `support_timestamps(...)`, and `compose_designed_thumbnail(...)`.

- [x] Add tests proving hook title selection, title bounds, timestamp bounds, and JPEG composition.
- [x] Run `pytest tests/test_phase6_units.py -q` and confirm the new tests initially fail.
- [x] Implement title sanitization, support-frame selection, cover crops, panels, contrast treatment, and outlined title rendering using OpenCV.
- [x] Re-run `pytest tests/test_phase6_units.py -q` and confirm it passes.

### Task 2: Pipeline Integration

**Files:**
- Modify: `backend/src/shorts_factory/config.py`
- Modify: `backend/src/shorts_factory/thumbnails/service.py`
- Modify: `backend/src/shorts_factory/thumbnails/__init__.py`
- Modify: `backend/src/shorts_factory/pipeline/shorts.py`
- Modify: `.env.example`
- Test: `backend/tests/test_phase6_pipeline.py`

**Interfaces:**
- Consumes: Task 1 compositor and current selected timestamp.
- Produces: configured `designed` or `frame` thumbnail artifacts with style/title/support-frame provenance.

- [x] Add `thumbnail_style`, `thumbnail_title_max_words`, and `thumbnail_title_max_chars` validated settings.
- [x] Include all visual inputs in the artifact fingerprint.
- [x] Extract temporary frames atomically, compose the designed JPEG, clean temporary files, and validate the final result.
- [x] Persist style, title source, and support timestamps in thumbnail metadata.
- [x] Pass settings through `_h_thumbnail` and verify the existing pipeline test still produces a valid JPEG.

### Task 3: Documentation And Verification

**Files:**
- Modify: `README.md`
- Modify: `PROJECT_STATUS.md`
- Modify: `IMPLEMENTATION_NOTES.md`
- Modify: `CHANGELOG.md`
- Modify: `AI_CONTEXT.md`

**Interfaces:**
- Consumes: Completed Tasks 1-2 behavior and configuration.
- Produces: Persistent handoff documentation and reproducible verification commands.

- [x] Document that vision/narration can inform selection and copy while pixel generation stays local and source-backed.
- [x] Run targeted thumbnail unit and pipeline tests.
- [x] Run Ruff and mypy on the changed backend files.
- [x] Run backend regression checks; no web code or API schema changed.
