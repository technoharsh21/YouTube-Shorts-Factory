"""Review/approval domain model (Phase 7).

The review state machine is deliberately **separate** from the pipeline
status (``shorts.status``). A short reaching ``completed`` is a *pipeline*
fact and stays terminal (the thumbnail sidecar and the render-reuse guards
rely on that); whether a human has *approved* the finished Short is an
independent, server-authoritative fact stored in ``shorts.meta_json.review``.

Design decisions (ADR-019):
* ``ready_for_publish`` is **never stored** — it is *computed* by
  :func:`shorts_factory.review.service.is_publishable` so there is exactly
  one source of truth for "may this be published".
* Transitions are explicit and total: every illegal move raises
  :class:`ReviewError` rather than silently no-op'ing (mirrors the
  ``SHORT_TRANSITIONS`` discipline in :mod:`shorts_factory.db.repos`).
* ``approved`` and ``rejected`` are terminal *for a given version*: a change
  after approval means a new version (new ``shorts`` row), never a mutation
  of an approved record. That is what keeps the approval audit trail honest.
"""

from __future__ import annotations

from typing import Final, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

#: Every state a Short's review can be in. ``ready_for_publish`` is NOT here:
#: it is a computed gate, not a stored state (see module docstring).
ReviewStatus = Literal[
    "ready_for_review", "reviewing", "needs_changes", "approved", "rejected"
]

REVIEW_STATUSES: Final[tuple[str, ...]] = (
    "ready_for_review", "reviewing", "needs_changes", "approved", "rejected",
)

#: The explicit, named transitions a reviewer can take. Notes are edited
#: independently and never change status, so they are not an action here.
ReviewAction = Literal["start", "approve", "reject", "request_changes"]

REVIEW_ACTIONS: Final[tuple[str, ...]] = (
    "start", "approve", "reject", "request_changes",
)

#: Legal target states per current state. Empty set = terminal for this
#: version (only a NEW version may proceed after approve/reject).
REVIEW_TRANSITIONS: Final[dict[str, set[str]]] = {
    "ready_for_review": {"reviewing"},
    "reviewing": {"needs_changes", "approved", "rejected"},
    "needs_changes": {"reviewing"},
    "approved": set(),
    "rejected": set(),
}

#: Which action produces which transition. Used to drive the service and to
#: reject an action that does not move the state machine legally.
ACTION_TARGET: Final[dict[ReviewAction, ReviewStatus]] = {
    "start": "reviewing",
    "approve": "approved",
    "reject": "rejected",
    "request_changes": "needs_changes",
}

REVIEW_REVIEWER_MAX_LEN: Final[int] = 100
REVIEW_TEXT_MAX_LEN: Final[int] = 4000


class ReviewError(ValueError):
    """Illegal review transition or unmet approval precondition."""


#: Structured note categories (spec §"review notes"). Every note carries one
#: category + required free-form text, so feedback is machine-triageable but
#: never reduced to a bare checkbox.
NoteCategory = Literal[
    "hook", "narration", "timing", "captions", "framing", "thumbnail", "overall"
]

NOTE_CATEGORIES: Final[tuple[str, ...]] = (
    "hook", "narration", "timing", "captions", "framing", "thumbnail", "overall",
)


class ReviewNote(BaseModel):
    """One structured piece of reviewer feedback (typed category + text)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    category: NoteCategory
    text: str = Field(min_length=1, max_length=REVIEW_TEXT_MAX_LEN)

    @field_validator("text")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("note text must not be blank")
        return v


class ReviewChecklist(BaseModel):
    """Deterministic quality checklist (spec §"quality checklist").

    Every item is a plain boolean — the *human* is the authority on
    judgement, the checklist only makes the judgement explicit and
    auditable. Items in :data:`CRITICAL_CHECKS` must all be true before an
    approval is accepted (server-enforced, not UI-enforced).
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    narration_clear: bool = False
    narration_matches_moment: bool = False
    hook_strong: bool = False
    captions_readable: bool = False
    captions_safe_area: bool = False
    framing_ok: bool = False
    thumbnail_ok: bool = False
    audio_balanced: bool = False
    no_render_errors: bool = False
    duration_ok: bool = False
    requirements_met: bool = False

    def missing_critical(self) -> list[str]:
        """Names of the critical items still unchecked (empty = ready)."""
        return [
            name for name in CRITICAL_CHECKS
            if not getattr(self, name)
        ]


#: The checks that must be true to approve. Non-critical items are still
#: recorded but do not block approval (e.g. captions on an uncaptioned short).
CRITICAL_CHECKS: Final[tuple[str, ...]] = (
    "narration_clear", "narration_matches_moment", "hook_strong",
    "framing_ok", "audio_balanced", "no_render_errors", "duration_ok",
    "requirements_met",
)


class ShortReview(BaseModel):
    """The persisted review record for one short version.

    Stored as ``shorts.meta_json.review`` (a plain mapping); reconstruct with
    :meth:`from_mapping`, persist with :meth:`to_mapping`. Frozen — the
    service produces a new instance on every change, never mutates in place.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    status: ReviewStatus
    reviewer: str = Field(default="local-reviewer", max_length=REVIEW_REVIEWER_MAX_LEN)
    created_at: str
    updated_at: str
    reviewed_at: str | None = None
    #: Free-form reason (required for reject; the "why" of a rejection).
    reason: str = Field(default="", max_length=REVIEW_TEXT_MAX_LEN)
    #: What the reviewer asked to change (required for request_changes).
    requested_changes: str = Field(default="", max_length=REVIEW_TEXT_MAX_LEN)
    #: Human-readable notes (free-form summary; structured feedback in
    #: ``note_items``).
    notes: str = Field(default="", max_length=REVIEW_TEXT_MAX_LEN)
    note_items: list[ReviewNote] = Field(default_factory=list)
    checklist: ReviewChecklist = Field(default_factory=ReviewChecklist)
    #: Set exactly when status becomes ``approved`` (approval timestamp).
    approved_at: str | None = None
    #: Optional coarse reviewer rating (0-5); informational, never gates.
    rating: int | None = Field(default=None, ge=0, le=5)

    @field_validator("reviewer")
    @classmethod
    def _reviewer(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("reviewer label must not be blank")
        return v

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if self.status == "approved" and not self.approved_at:
            raise ValueError("approved review must carry an approved_at")
        if self.status != "approved" and self.approved_at:
            raise ValueError("only an approved review may carry approved_at")
        if self.status == "rejected" and not self.reason.strip():
            raise ValueError("rejected review must carry a reason")
        if self.status == "needs_changes" and not self.requested_changes.strip():
            raise ValueError("needs_changes review must carry requested_changes")
        return self

    @property
    def is_terminal(self) -> bool:
        """Terminal for this version (approve/reject) — a new version is the
        only way forward after a terminal decision."""
        return self.status in ("approved", "rejected")

    def to_mapping(self) -> dict[str, object]:
        """JSON-safe mapping for ``meta_json.review`` (drops nothing)."""
        return self.model_dump(mode="json")

    @classmethod
    def from_mapping(cls, data: dict[str, object]) -> ShortReview:
        """Reconstruct from the stored mapping; invalid data raises."""
        return cls.model_validate(data)


def initial_review(now_iso: str) -> ShortReview:
    """The review record stamped when a short first reaches ``completed``."""
    return ShortReview(
        status="ready_for_review", created_at=now_iso, updated_at=now_iso)


def apply_transition(current: ShortReview, action: ReviewAction) -> ReviewStatus:
    """Return the status ``action`` moves ``current`` to.

    Raises :class:`ReviewError` when the transition is illegal (mirrors the
    ``SHORT_TRANSITIONS`` discipline — illegal is loud, never silent).
    """
    target = ACTION_TARGET[action]
    if target not in REVIEW_TRANSITIONS[current.status]:
        raise ReviewError(
            f"illegal review transition: {current.status} --{action}--> "
            f"{target}")
    return target
