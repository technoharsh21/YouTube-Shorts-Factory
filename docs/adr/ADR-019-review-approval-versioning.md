# ADR-019 — Review state in `meta_json`, one row per version, single publishability gate

Status: Accepted (Phase 7, 2026-10-29)

## Context

From Phase 4 onward a Short's lifecycle ends at pipeline status `completed`,
and nothing between "rendered" and "published" existed. ADR-009 requires
explicit human approval before YouTube publishing, so Phase 7 must add a
review/approval layer plus the editing loop a reviewer actually needs
(request changes → regenerate or edit the script → re-render → approve) —
without breaking anything Phases 1–6 guarantee:

* `completed` must stay terminal in `SHORT_TRANSITIONS`. The Phase 6
  thumbnail sidecar depends on that (a thumbnail failure fails the JOB, not
  the short), and the stage reuse guards rank statuses by
  `pending(0) … completed(7)`.
* The job queue's idempotency key is `short:{short_id}:{stage}`. For a
  `completed` short every one of those keys is already `completed`, so
  re-running a stage for the same row is structurally impossible without
  either weakening idempotency or deleting history.
* Provenance (ADR-007) requires every generated artifact to stay traceable,
  which rules out mutating an approved Short in place.

Review also must not become a second source of truth for "ready to publish",
and approval must not be a client-side claim.

## Decision

### 1. Review is domain state in `shorts.meta_json.review` — not a `ShortStatus`

A new `review/` module owns the review model and service. `ReviewStatus` is
`ready_for_review | reviewing | needs_changes | approved | rejected`, with an
explicit transition table:

| current          | action                                   | next            |
|------------------|------------------------------------------|-----------------|
| `ready_for_review` | `start`                                | `reviewing`     |
| `reviewing`      | `request_changes` / `approve` / `reject` | `needs_changes` / `approved` / `rejected` |
| `needs_changes`  | `start` (re-open after fixing)           | `reviewing`     |
| `approved`       | — terminal for this version              | —               |
| `rejected`       | — terminal for this version              | —               |

`apply_transition()` raises `ReviewError` on any illegal move (same
discipline as `SHORT_TRANSITIONS`: illegal is loud, never silent).
`approve` additionally requires every `CRITICAL_CHECKS` item true; `reject`
requires a `reason`; `request_changes` requires `requested_changes` — all
enforced server-side, never trusted from a client.

`_h_validate` stamps `initial_review()` when a short first reaches
`completed`, and only when `"review" not in meta` — a validate retry on a
short already in review never resets the reviewer's in-flight state.

The review record is `frozen` and `extra="forbid"`; the service builds a NEW
`ShortReview` on every change (never mutates in place) and persists it
through `ShortRepository.set_stage_output(meta=…)`, which merges
`meta_json` so sibling keys (`captions`, `thumbnail`, `version`) survive.

Why not a new status or table: a new `ShortStatus` would break
`completed`-terminality and the reuse ranking; a new table would buy nothing
— review is 1:1 with a short row, `list_for_project` already parses
`meta_json`, and no migration is needed. `ready_for_publish` is deliberately
NOT a stored status: it is computed, so it can never disagree with the gate.

### 2. Versioning = one new `shorts` row per version

`ShortRepository.create_version(parent, *, requirements=None, narration=None,
narration_fingerprint=None)` inserts a sibling row (same project / source /
candidate / run / requirements) with
`meta.version = {version_number: parent+1, parent_short_id, lineage:
parent.lineage + [parent.id]}`. Versions group by `candidate_id`
(`ix_shorts_candidate` already exists); `list_for_candidate(candidate_id)`
returns them oldest → newest.

Nothing is ever overwritten: v1's row, script, fingerprints, and rendered MP4
all remain readable after v2 exists. A new row is also the *only* clean way to
re-run the pipeline, because the new id makes every
`short:{id}:{stage}` key fresh while the queue semantics stay untouched.

`completed` still means "the pipeline for THIS row finished"; review state
then decides what may be published. `is_publishable` refuses a non-newest
version, so approval can never be inherited by, or shadowed onto, another
version.

### 3. Regeneration reuses the existing AI path; edits skip `narrate`

* **Regenerate** (`regenerate_short`) folds the reviewer's `requested_changes`
  into the new row's `requirements.custom_instruction` and enqueues from
  `narrate`. No new provider, prompt, or pipeline stage — the existing
  `generate_narration` already honours `custom_instruction`.
* **Edit script** (`build_edited_script` + `edit_script`) rebuilds the
  `NarrationScript` positionally from the parent's beats (segment ids, roles,
  language, provenance preserved; word counts recomputed, timings and the
  duration estimate reset to 0), pre-seeds it on the new row
  (status `narrating`), and enqueues at `time` via
  `enqueue_short_from(queue, short, "time")`. Narrate is skipped, so only
  timing → (caption) → tts → compose → render → validate recompute.

Invalidation is downstream-only by construction: source ingestion, transcript,
scene/vision analysis and the candidate window are not in the short pipeline
and are never recomputed. Shared artifacts are reused through the existing
fingerprint keys, so a regenerate whose narration text comes out unchanged
re-derives identical `tts` / `audio` / `render` fingerprints and produces no
new media (proven in `test_phase7_pipeline.py`).

### 4. One authoritative gate

```python
is_publishable(short, all_candidate_shorts) -> (bool, list[str])
```
True only when pipeline `status == "completed"` AND no newer row exists for
the `candidate_id` AND `meta.review.status == "approved"` AND the output MP4
exists on disk. Every unmet gate is returned as a human-readable reason, and
this is the only function that may answer "may this be published" — the API
(`GET /shorts/{id}/publishable`), the UI badge, and future Phase 8 YouTube
code all read the same function.

### 5. Media serving is confined to the media root

`GET /shorts/{id}/media/video` and `/media/thumbnail` resolve the DB-recorded
path and require it to be `is_relative_to(media_root.resolve())` and a real
file — otherwise an honest 404. Paths are never taken from a request, and a
tampered row pointing at `/etc/passwd` is not served.

## Consequences

* Schema v5 (bundled with this phase, unrelated to review): rebuilds
  `candidate_runs` to widen its status CHECK so the Phase 5
  `visualizing` write persists (see `KNOWN_ISSUES.md`).
* A `shorts` list can now contain several rows per candidate; every consumer
  that means "the current Short" must go through `list_for_candidate` and
  take the newest, or ask `is_publishable`.
* After `approve`/`reject` the only way forward is a new version — which is
  exactly what keeps the approval audit trail honest.
* `requirements.custom_instruction` now carries reviewer feedback for
  regenerations, so provenance reads include the reviewer's words as an input.
* No new `ShortStatus`, no new tables, no queue changes: Phase 1–6 behavior
  is preserved (full suite green, captions-off byte-identical path untouched).
