"""Phase 7 review service unit tests.

Tests cover:
* Every legal + illegal state transition, with ReviewError on illegal moves.
* Checklist enforcement (approve requires all CRITICAL_CHECKS; missing_critical).
* is_publishable matrix: approved + latest + completed + file = True;
  each other condition individually blocks.
* Version numbering and lineage from ShortRepository.create_version.
* Artifact reuse vs invalidation via fingerprint keys.
* Notes-update is status-independent.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from shorts_factory.review.model import (
    CRITICAL_CHECKS,
    REVIEW_ACTIONS,
    REVIEW_TRANSITIONS,
    ReviewChecklist,
    ReviewError,
    ReviewNote,
    ShortReview,
    apply_transition,
    initial_review,
)
from shorts_factory.review.service import (
    approve,
    is_publishable,
    reject,
    request_changes,
    start_review,
    update_notes,
)

NOW = "2024-06-01T12:00:00+00:00"
REVIEWER = "test-reviewer"

#: ``is_publishable`` requires the output MP4 to exist on disk, so the
#: "publishable == True" cases need a real (stub) file. Created once per module.
_V1_FILE = ""
_V2_FILE = ""


@pytest.fixture(scope="module", autouse=True)
def _output_files(tmp_path_factory) -> None:
    global _V1_FILE, _V2_FILE
    root = tmp_path_factory.mktemp("phase7_units_media")
    v1 = root / "short-v1.mp4"
    v2 = root / "short-v2.mp4"
    v1.write_bytes(b"stub mp4 payload")
    v2.write_bytes(b"stub mp4 payload v2")
    _V1_FILE, _V2_FILE = str(v1), str(v2)


def _mk(short: dict | None = None, **kw) -> dict:
    """A minimal short dict; override meta via kw or the 'meta' key."""
    base = {
        "id": "short-001",
        "status": "completed",
        "output_path": "/tmp/short.mp4",
        "meta": {"version": {"version_number": 1}},
    }
    if short is not None:
        base.update(short)
    base.update(kw)
    return base


def _saves() -> tuple[list[tuple[str, dict]], MagicMock]:
    """MetaWriter spy. Returns (calls, mock_set_meta)."""
    spy: list[tuple[str, dict]] = []
    mock = MagicMock()

    def writer(short_id: str, *, meta: dict) -> None:
        spy.append((short_id, meta))

    mock.side_effect = writer
    return spy, mock


# ---------------------------------------------------------------------------
# Model-level: apply_transition
# ---------------------------------------------------------------------------

def _rev(status: str) -> ShortReview:
    """A VALID ShortReview in ``status`` (each terminal state carries the
    fields its own validators demand — otherwise pydantic, not the state
    machine, would be what rejects the move)."""
    return ShortReview(
        status=status,                      # type: ignore[arg-type]
        reviewer=REVIEWER,
        created_at=NOW,
        updated_at=NOW,
        approved_at=NOW if status == "approved" else None,
        reason="too quiet" if status == "rejected" else "",
        requested_changes="tighten the hook" if status == "needs_changes" else "",
    )


class TestApplyTransition:
    @pytest.mark.parametrize("current,action,expected", [
        ("ready_for_review", "start", "reviewing"),
        ("reviewing",         "reject",          "rejected"),
        ("reviewing",         "request_changes",  "needs_changes"),
        ("reviewing",         "approve",          "approved"),
        ("needs_changes",     "start",           "reviewing"),
    ])
    def test_legal(self, current, action, expected) -> None:
        assert apply_transition(_rev(current), action) == expected

    @pytest.mark.parametrize("current,action", [
        ("ready_for_review", "approve"),          # not yet reviewing
        ("ready_for_review", "reject"),
        ("ready_for_review", "request_changes"),
        ("approved",         "start"),
        ("approved",         "approve"),
        ("approved",         "reject"),
        ("approved",         "request_changes"),
        ("rejected",         "start"),
        ("rejected",         "approve"),
        ("needs_changes",    "approve"),          # must go through start first
        ("needs_changes",    "reject"),
        ("needs_changes",    "request_changes"),
    ])
    def test_illegal(self, current, action) -> None:
        with pytest.raises(ReviewError, match="illegal review transition"):
            apply_transition(_rev(current), action)

    def test_terminal_states_have_no_exits(self) -> None:
        """approved/rejected are terminal FOR THIS VERSION — every action from
        them is illegal (only a NEW version may proceed)."""
        for terminal in ("approved", "rejected"):
            assert REVIEW_TRANSITIONS[terminal] == set()
            for action in REVIEW_ACTIONS:
                with pytest.raises(ReviewError):
                    apply_transition(_rev(terminal), action)


# ---------------------------------------------------------------------------
# Model-level: ShortReview validators
# ---------------------------------------------------------------------------

class TestShortReviewValidators:
    def test_approved_requires_approved_at(self) -> None:
        with pytest.raises(ValueError, match="approved_at"):
            ShortReview(status="approved", reviewer=REVIEWER,
                        created_at=NOW, updated_at=NOW)

    def test_approved_at_only_when_approved(self) -> None:
        with pytest.raises(ValueError, match="only an approved"):
            ShortReview(status="reviewing", reviewer=REVIEWER,
                        created_at=NOW, updated_at=NOW,
                        approved_at=NOW)

    def test_rejected_requires_reason(self) -> None:
        with pytest.raises(ValueError, match="reason"):
            ShortReview(status="rejected", reviewer=REVIEWER,
                        created_at=NOW, updated_at=NOW)

    def test_needs_changes_requires_requested_changes(self) -> None:
        with pytest.raises(ValueError, match="requested_changes"):
            ShortReview(status="needs_changes", reviewer=REVIEWER,
                        created_at=NOW, updated_at=NOW)

    def test_rejected_with_reason_ok(self) -> None:
        r = ShortReview(status="rejected", reviewer=REVIEWER,
                        created_at=NOW, updated_at=NOW, reason="too dark")
        assert r.reason == "too dark"

    def test_approved_with_approved_at_ok(self) -> None:
        r = ShortReview(status="approved", reviewer=REVIEWER,
                        created_at=NOW, updated_at=NOW, approved_at=NOW)
        assert r.approved_at == NOW

    def test_needs_changes_with_requested_changes_ok(self) -> None:
        r = ShortReview(status="needs_changes", reviewer=REVIEWER,
                        created_at=NOW, updated_at=NOW,
                        requested_changes="rewrite the hook")
        assert r.requested_changes == "rewrite the hook"

    def test_is_terminal(self) -> None:
        assert ShortReview(status="approved", reviewer=REVIEWER,
                           created_at=NOW, updated_at=NOW,
                           approved_at=NOW).is_terminal is True
        assert ShortReview(status="rejected", reviewer=REVIEWER,
                           created_at=NOW, updated_at=NOW,
                           reason="x").is_terminal is True
        assert ShortReview(status="reviewing", reviewer=REVIEWER,
                           created_at=NOW, updated_at=NOW).is_terminal is False

    def test_to_mapping_roundtrip(self) -> None:
        chk = ReviewChecklist(hook_strong=True, narration_clear=True)
        note = ReviewNote(category="hook", text="Strong opening!")
        r = ShortReview(status="approved", reviewer=REVIEWER,
                        created_at=NOW, updated_at=NOW,
                        approved_at=NOW, checklist=chk, note_items=[note],
                        rating=4)
        restored = ShortReview.from_mapping(r.to_mapping())
        assert restored.status == "approved"
        assert restored.rating == 4
        assert restored.checklist.hook_strong is True
        assert restored.note_items[0].category == "hook"

    def test_approved_at_serialized_null_when_absent(self) -> None:
        r = ShortReview(status="ready_for_review", reviewer=REVIEWER,
                        created_at=NOW, updated_at=NOW)
        m = r.to_mapping()
        assert m.get("approved_at") is None


# ---------------------------------------------------------------------------
# Checklist
# ---------------------------------------------------------------------------

class TestReviewChecklist:
    def test_missing_critical_none_missing(self) -> None:
        chk = ReviewChecklist(
            narration_clear=True, narration_matches_moment=True,
            hook_strong=True, framing_ok=True, audio_balanced=True,
            no_render_errors=True, duration_ok=True, requirements_met=True,
        )
        assert chk.missing_critical() == []

    def test_missing_critical_some_missing(self) -> None:
        chk = ReviewChecklist(
            narration_clear=True,   # ✓
            # narration_matches_moment missing
            hook_strong=True,      # ✓
            # framing_ok missing
            # audio_balanced missing
            no_render_errors=True,  # ✓
            duration_ok=True,       # ✓
            requirements_met=True, # ✓
        )
        missing = chk.missing_critical()
        assert "narration_matches_moment" in missing
        assert "framing_ok" in missing
        assert "audio_balanced" in missing
        assert "narration_clear" not in missing

    def test_all_critical_items_named(self) -> None:
        chk = ReviewChecklist()
        # every critical item has a matching field
        for name in CRITICAL_CHECKS:
            assert hasattr(chk, name)


# ---------------------------------------------------------------------------
# Service: start_review
# ---------------------------------------------------------------------------

class TestStartReview:
    def test_no_record_yet(self) -> None:
        short = _mk(meta={})
        spy, set_meta = _saves()
        review = start_review(short, reviewer=REVIEWER, set_meta=set_meta)
        assert review.status == "reviewing"
        assert review.reviewer == REVIEWER
        assert review.created_at == review.updated_at
        assert spy == [("short-001", {"review": review.to_mapping()})]

    def test_ready_for_review_to_reviewing(self) -> None:
        short = _mk(meta={"review": {
            "status": "ready_for_review", "reviewer": "old",
            "created_at": NOW, "updated_at": NOW}})
        spy, set_meta = _saves()
        review = start_review(short, reviewer=REVIEWER, set_meta=set_meta)
        assert review.status == "reviewing"
        assert spy

    def test_needs_changes_to_reviewing(self) -> None:
        short = _mk(meta={"review": {
            "status": "needs_changes", "reviewer": "old",
            "created_at": NOW, "updated_at": NOW,
            "requested_changes": "fix the hook"}})

        def bad_set_meta(sid, *, meta) -> None:
            pass
        review = start_review(short, reviewer=REVIEWER, set_meta=bad_set_meta)
        assert review.status == "reviewing"


# ---------------------------------------------------------------------------
# Service: approve
# ---------------------------------------------------------------------------

class TestApprove:
    def _full_checklist(self) -> ReviewChecklist:
        return ReviewChecklist(
            narration_clear=True, narration_matches_moment=True,
            hook_strong=True, framing_ok=True, audio_balanced=True,
            no_render_errors=True, duration_ok=True, requirements_met=True,
        )

    def test_missing_critical_blocks_approval(self) -> None:
        short = _mk(meta={"review": {
            "status": "reviewing", "reviewer": REVIEWER,
            "created_at": NOW, "updated_at": NOW}})
        incomplete = ReviewChecklist(narration_clear=True)  # most critical missing
        with pytest.raises(ReviewError, match="critical"):
            approve(short, checklist=incomplete, set_meta=lambda **kw: None)

    def test_all_critical_passes(self) -> None:
        short = _mk(meta={"review": {
            "status": "reviewing", "reviewer": "old",
            "created_at": NOW, "updated_at": NOW}})
        _, set_meta = _saves()
        review = approve(short, checklist=self._full_checklist(),
                        reviewer=REVIEWER, set_meta=set_meta)
        assert review.status == "approved"
        assert review.approved_at is not None
        assert review.reviewer == REVIEWER  # new reviewer taken

    def test_reviewing_via_start_first(self) -> None:
        short = _mk(meta={"review": {
            "status": "ready_for_review", "reviewer": "old",
            "created_at": NOW, "updated_at": NOW}})
        _, set_meta = _saves()
        start_review(short, reviewer=REVIEWER, set_meta=set_meta)
        # Patch meta so approve sees the persisted "reviewing" record.
        persisted = set_meta.call_args.kwargs["meta"]["review"]
        short["meta"] = {**short["meta"], "review": persisted}
        _, set_meta2 = _saves()
        review = approve(short, checklist=self._full_checklist(),
                        reviewer=REVIEWER, set_meta=set_meta2)
        assert review.status == "approved"


# ---------------------------------------------------------------------------
# Service: reject
# ---------------------------------------------------------------------------

class TestReject:
    def test_reason_required(self) -> None:
        short = _mk(meta={"review": {
            "status": "reviewing", "reviewer": REVIEWER,
            "created_at": NOW, "updated_at": NOW}})
        with pytest.raises(ReviewError, match="reason"):
            reject(short, reason="", set_meta=lambda **kw: None)

    def test_reject_succeeds(self) -> None:
        short = _mk(meta={"review": {
            "status": "reviewing", "reviewer": REVIEWER,
            "created_at": NOW, "updated_at": NOW}})
        spy, set_meta = _saves()
        review = reject(short, reason="audio is distorted",
                       reviewer=REVIEWER, set_meta=set_meta)
        assert review.status == "rejected"
        assert review.reason == "audio is distorted"
        assert review.reviewed_at is not None


# ---------------------------------------------------------------------------
# Service: request_changes
# ---------------------------------------------------------------------------

class TestRequestChanges:
    def test_requested_changes_required(self) -> None:
        short = _mk(meta={"review": {
            "status": "reviewing", "reviewer": REVIEWER,
            "created_at": NOW, "updated_at": NOW}})
        with pytest.raises(ReviewError, match="requested_changes"):
            request_changes(short, requested_changes="",
                          set_meta=lambda **kw: None)

    def test_request_changes_succeeds(self) -> None:
        short = _mk(meta={"review": {
            "status": "reviewing", "reviewer": REVIEWER,
            "created_at": NOW, "updated_at": NOW}})
        spy, set_meta = _saves()
        review = request_changes(short,
                                requested_changes="rewrite the intro",
                                set_meta=set_meta)
        assert review.status == "needs_changes"
        assert review.requested_changes == "rewrite the intro"


# ---------------------------------------------------------------------------
# Service: update_notes (status-independent)
# ---------------------------------------------------------------------------

class TestUpdateNotes:
    def test_update_notes_does_not_change_status(self) -> None:
        short = _mk(meta={"review": {
            "status": "reviewing", "reviewer": REVIEWER,
            "created_at": NOW, "updated_at": NOW,
            "notes": "old notes"}})
        _, set_meta = _saves()
        note = ReviewNote(category="hook", text="check the opener")
        review = update_notes(short, notes="new notes",
                            note_items=[note], set_meta=set_meta)
        assert review.status == "reviewing"
        assert review.notes == "new notes"
        assert len(review.note_items) == 1

    def test_notes_on_terminal_review(self) -> None:
        short = _mk(meta={"review": {
            "status": "approved", "reviewer": REVIEWER,
            "created_at": NOW, "updated_at": NOW, "approved_at": NOW}})
        _, set_meta = _saves()
        review = update_notes(short, notes="post-approve notes",
                             set_meta=set_meta)
        assert review.status == "approved"
        assert review.notes == "post-approve notes"


# ---------------------------------------------------------------------------
# Service: is_publishable
# ---------------------------------------------------------------------------

_UNSET = object()


def _short(output_path=_UNSET,
           status: str = "completed",
           meta: dict | None = None,
           review_status: str = "approved") -> dict:
    # Unset → the stub file that DOES exist; explicit None → the
    # "no output path recorded" gate; explicit path → whatever the test needs.
    if output_path is _UNSET:
        output_path = _V1_FILE
    rev = {
        "version": {"version_number": 1, "parent_short_id": None, "lineage": []},
        "review": {
            "status": review_status,
            "reviewer": REVIEWER,
            "created_at": NOW,
            "updated_at": NOW,
            "approved_at": NOW if review_status == "approved" else None,
            "reason": "x" if review_status == "rejected" else "",
            "requested_changes": "x" if review_status == "needs_changes" else "",
        },
    }
    if meta:
        rev.update(meta)
    return {
        "id": "s-v1",
        "status": status,
        "output_path": output_path,
        "created_at": "2024-06-01T10:00:00+00:00",
        "meta": rev,
    }


class TestIsPublishable:
    def _v2(self, short: dict, review_status: str = "ready_for_review") -> dict:
        return {
            "id": "s-v2",
            "status": "completed",
            "output_path": _V2_FILE,
            "created_at": "2024-06-01T12:00:00+00:00",  # newer
            "meta": {
                "version": {
                    "version_number": 2,
                    "parent_short_id": "s-v1",
                    "lineage": ["s-v1"],
                },
                "review": {
                    "status": review_status,
                    "reviewer": REVIEWER,
                    "created_at": NOW,
                    "updated_at": NOW,
                    "approved_at": NOW if review_status == "approved" else None,
                    "reason": "x" if review_status == "rejected" else "",
                    "requested_changes": "x" if review_status == "needs_changes" else "",
                },
            },
        }

    def test_approved_latest_completed_file(self) -> None:
        short = _short()
        all_shorts = [short]
        ok, reasons = is_publishable(short, all_shorts)
        assert ok is True
        assert reasons == []

    def test_status_not_completed(self) -> None:
        short = _short(status="rendering")
        ok, reasons = is_publishable(short, [])
        assert ok is False
        assert any("rendering" in r for r in reasons)

    def test_review_not_started(self) -> None:
        short = _short(meta={"version": {"version_number": 1}},
                       review_status="ready_for_review")
        # strip review from meta
        short["meta"] = {"version": {"version_number": 1}}
        ok, reasons = is_publishable(short, [short])
        assert ok is False
        assert any("no review record" in r for r in reasons)

    def test_review_rejected(self) -> None:
        short = _short(review_status="rejected")
        ok, reasons = is_publishable(short, [short])
        assert ok is False
        assert any("rejected" in r for r in reasons)

    def test_review_needs_changes(self) -> None:
        short = _short(review_status="needs_changes")
        ok, reasons = is_publishable(short, [short])
        assert ok is False
        assert any("needs_changes" in r for r in reasons)

    def test_review_reviewing(self) -> None:
        short = _short(review_status="reviewing")
        ok, reasons = is_publishable(short, [short])
        assert ok is False
        assert any("reviewing" in r for r in reasons)

    def test_no_output_file(self, tmp_path: Path) -> None:
        short = _short(output_path=str(tmp_path / "does-not-exist.mp4"))
        ok, reasons = is_publishable(short, [short])
        assert ok is False
        assert any("not found" in r for r in reasons)

    def test_output_path_null(self) -> None:
        short = _short(output_path=None)
        ok, reasons = is_publishable(short, [short])
        assert ok is False
        assert any("no output path" in r for r in reasons)

    def test_old_version_not_publishable_when_newer_exists(self) -> None:
        v1 = _short()
        v2 = self._v2(v1, review_status="ready_for_review")
        ok, reasons = is_publishable(v1, [v1, v2])
        assert ok is False
        assert any("newer version" in r for r in reasons)

    def test_new_version_approved_is_publishable(self) -> None:
        v1 = _short(review_status="approved")
        v2 = self._v2(v1, review_status="approved")
        ok, reasons = is_publishable(v2, [v1, v2])
        assert ok is True
        assert reasons == []

    def test_approved_old_version_becomes_non_publishable_when_v2_unapproved(self) -> None:
        """The v1 approval does not apply to v2."""
        v1 = _short(review_status="approved")
        v2 = self._v2(v1, review_status="needs_changes")
        ok_v1, _ = is_publishable(v1, [v1, v2])
        ok_v2, _ = is_publishable(v2, [v1, v2])
        assert ok_v1 is False
        assert ok_v2 is False

    def test_multiple_reasons_collected(self) -> None:
        short = _short(status="rendering", output_path=None,
                       review_status="rejected")
        ok, reasons = is_publishable(short, [])
        assert ok is False
        assert len(reasons) >= 3

    def test_all_candidate_shorts_none_uses_short_directly(self) -> None:
        """When all_candidate_shorts=None, newest-row gate is skipped."""
        short = _short()
        ok, _ = is_publishable(short, None)
        assert ok is True


# ---------------------------------------------------------------------------
# Model: initial_review + model invariants used by the pipeline stamp
# ---------------------------------------------------------------------------

class TestInitialReview:
    def test_initial_review_is_ready_for_review(self) -> None:
        rec = initial_review(NOW)
        assert rec.status == "ready_for_review"
        assert rec.reviewer == "local-reviewer"  # default label
        assert rec.created_at == NOW and rec.updated_at == NOW
        assert rec.approved_at is None

    def test_initial_review_roundtrips(self) -> None:
        assert ShortReview.from_mapping(
            initial_review(NOW).to_mapping()) == initial_review(NOW)


# ---------------------------------------------------------------------------
# Script editing helpers: fingerprint reuse vs invalidation
# ---------------------------------------------------------------------------

from shorts_factory.narration.model import (  # noqa: E402
    NarrationScript,
    NarrationSegment,
    count_words,
)
from shorts_factory.pipeline.shorts import (  # noqa: E402
    _narration_fingerprint,
    build_edited_script,
)


def _script(texts: list[str]) -> dict:
    """A freshly generated (pre-timing) script, exactly as the narrate stage
    hands it over: word counts filled, timings still zero."""
    return NarrationScript(
        script_id="narr_u", candidate_id="c1", project_id="p1",
        source_id="s1", language="en",
        segments=[
            NarrationSegment(segment_id=f"s{i}", text=t, role="hook",
                             word_count=count_words(t))
            for i, t in enumerate(texts, start=1)
        ],
        candidate_duration_s=6.0,
    ).model_dump(mode="json")


class TestScriptEditing:
    def test_fingerprint_ignores_script_id(self) -> None:
        """The fingerprint is content-keyed (script_id excluded), so a version
        whose words are unchanged is recognised as the same content."""
        a = NarrationScript.model_validate(_script(["One two.", "Three four."]))
        b = a.model_copy(update={"script_id": "a_different_id"})
        assert _narration_fingerprint(a) == _narration_fingerprint(b)

    def test_fingerprint_is_deterministic(self) -> None:
        a = NarrationScript.model_validate(_script(["One two.", "Three four."]))
        assert _narration_fingerprint(a) == _narration_fingerprint(
            NarrationScript.model_validate(_script(["One two.", "Three four."])))

    def test_edited_script_invalidates_fingerprint(self) -> None:
        """Changed words → new fingerprint → downstream stages recompute."""
        base = NarrationScript.model_validate(_script(["One two.", "Three four."]))
        short = {"narration": base.model_dump(mode="json")}
        edited = build_edited_script(
            short, ["A brand new hook.", "Three four."])
        assert _narration_fingerprint(edited) != _narration_fingerprint(base)

    def test_edit_resets_timings_for_the_time_stage(self) -> None:
        """Timings/estimate reset to 0 so ``time`` recomputes deterministically."""
        base = NarrationScript.model_validate(_script(["One two.", "Three four."]))
        short = {"narration": base.model_dump(mode="json")}
        edited = build_edited_script(short, ["New words here.", "And these too."])
        assert edited.estimated_duration_s == 0.0
        for seg in edited.segments:
            assert seg.relative_start_s == 0.0
            assert seg.relative_end_s == 0.0
        assert edited.word_count == 6
        assert edited.full_text == "New words here. And these too."

    def test_edit_preserves_beat_structure(self) -> None:
        base = NarrationScript.model_validate(_script(["One two.", "Three four."]))
        short = {"narration": base.model_dump(mode="json")}
        edited = build_edited_script(short, ["Fresh.", "Also fresh."])
        assert [s.segment_id for s in edited.segments] == ["s1", "s2"]
        assert [s.role for s in edited.segments] == ["hook", "hook"]
        assert edited.candidate_duration_s == 6.0

    def test_edit_rejects_wrong_segment_count(self) -> None:
        base = NarrationScript.model_validate(_script(["One two.", "Three four."]))
        short = {"narration": base.model_dump(mode="json")}
        with pytest.raises(ValueError, match="same number of segments"):
            build_edited_script(short, ["Only one segment."])

    def test_edit_rejects_blank_text(self) -> None:
        base = NarrationScript.model_validate(_script(["One two.", "Three four."]))
        short = {"narration": base.model_dump(mode="json")}
        with pytest.raises(ValueError, match="must not be blank"):
            build_edited_script(short, ["   ", "Three four."])

    def test_edit_requires_existing_narration(self) -> None:
        with pytest.raises(ValueError, match="no narration"):
            build_edited_script({"narration": None}, ["Anything."])
