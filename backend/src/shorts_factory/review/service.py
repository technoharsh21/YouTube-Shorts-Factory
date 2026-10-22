"""Review service: state transitions and the publishability gate (Phase 7).

Every review mutation goes through this module. The single
:func:`is_publishable` function is the authoritative gate for "may this short
be published" — nothing else may make that determination (ADR-019).

Persistence is injected as a :data:`MetaWriter` callable rather than importing
the repository, so this module stays free of the DB layer: the API route wires
it to ``ShortRepository.set_stage_output(..., meta=...)``, which merges
``meta_json`` (never clobbers sibling keys like ``captions``/``thumbnail``).
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .model import (
    ReviewAction,
    ReviewChecklist,
    ReviewError,
    ReviewNote,
    ShortReview,
    apply_transition,
)

#: Signature for the injected meta-writer: persists ``{"review": ...}`` into a
#: short's ``meta_json``. ``ShortRepository.set_stage_output`` satisfies it.
MetaWriter = Callable[..., None]


def _iso() -> str:
    return datetime.now(UTC).isoformat()


# ---------------------------------------------------------------------------
# Read
# ---------------------------------------------------------------------------


def get_review(short: dict[str, Any]) -> ShortReview | None:
    """Return the current review record, or None if none is set yet."""
    meta = short.get("meta") or {}
    review_data = meta.get("review")
    if not review_data:
        return None
    try:
        return ShortReview.from_mapping(dict(review_data))
    except Exception:
        return None


def require_review(short: dict[str, Any]) -> ShortReview:
    """Return the review record; raise if it does not exist yet."""
    review = get_review(short)
    if review is None:
        raise ReviewError(
            f"short {short.get('id', '?')} has no review record yet "
            "(pipeline may not have reached completed)"
        )
    return review


# ---------------------------------------------------------------------------
# Transitions
# ---------------------------------------------------------------------------


def _save_review(short_id: str, review: ShortReview, set_meta: MetaWriter) -> ShortReview:
    """Persist the updated review record into ``short.meta_json.review``."""
    set_meta(short_id, meta={"review": review.to_mapping()})
    return review


def _build_review(  # noqa: C901 - the action switch is intentionally explicit
    current: ShortReview | None,
    action: ReviewAction,
    *,
    reviewer: str,
    reason: str = "",
    requested_changes: str = "",
    notes: str = "",
    note_items: list[ReviewNote] | None = None,
    checklist: ReviewChecklist | None = None,
    rating: int | None = None,
) -> ShortReview:
    """Build the next :class:`ShortReview` from ``current`` + ``action``.

    Enforces the server-side gates: reject needs a reason, request_changes
    needs requested_changes, approve needs every critical check true. Illegal
    transitions raise from :func:`apply_transition`.
    """
    now = _iso()

    if current is None:
        # No prior review record: only "start" may begin one.
        if action != "start":
            raise ReviewError(
                "short has no review record; action "
                f"{action!r} illegal before review begins — use 'start' first"
            )
        return ShortReview(
            status="reviewing",
            reviewer=reviewer,
            created_at=now,
            updated_at=now,
            notes=notes,
            note_items=note_items or [],
            checklist=checklist or ReviewChecklist(),
            rating=rating,
        )

    target = apply_transition(current, action)

    if action == "reject" and not reason.strip():
        raise ReviewError("rejection requires a reason")
    if action == "request_changes" and not requested_changes.strip():
        raise ReviewError("request_changes requires the 'requested_changes' field")

    chk = checklist if checklist is not None else current.checklist
    if action == "approve":
        missing = chk.missing_critical()
        if missing:
            raise ReviewError(f"approval requires all critical checks; missing: {missing}")

    approved_at: str | None = now if action == "approve" else current.approved_at

    # Immutability: build a NEW record; never mutate ``current`` in place.
    return ShortReview(
        status=target,
        reviewer=reviewer,
        created_at=current.created_at,
        updated_at=now,
        reviewed_at=now if action in ("approve", "reject") else current.reviewed_at,
        reason=reason if action == "reject" else current.reason,
        requested_changes=(
            requested_changes if action == "request_changes" else current.requested_changes
        ),
        notes=notes if notes else current.notes,
        note_items=note_items if note_items is not None else current.note_items,
        checklist=chk,
        approved_at=approved_at,
        rating=rating if rating is not None else current.rating,
    )


def start_review(
    short: dict[str, Any],
    *,
    reviewer: str = "local-reviewer",
    set_meta: MetaWriter,
) -> ShortReview:
    """ready_for_review → reviewing (or begin review if none exists yet)."""
    current = get_review(short)
    review = _build_review(current, "start", reviewer=reviewer)
    return _save_review(short["id"], review, set_meta)


def approve(
    short: dict[str, Any],
    *,
    checklist: ReviewChecklist,
    reviewer: str = "local-reviewer",
    notes: str = "",
    note_items: list[ReviewNote] | None = None,
    rating: int | None = None,
    set_meta: MetaWriter,
) -> ShortReview:
    """reviewing → approved. Gate: all critical checks true. After a
    request-changes the reviewer re-opens with ``start`` first (needs_changes
    is not a direct approve source)."""
    current = require_review(short)
    review = _build_review(
        current,
        "approve",
        reviewer=reviewer,
        notes=notes,
        note_items=note_items,
        checklist=checklist,
        rating=rating,
    )
    return _save_review(short["id"], review, set_meta)


def reject(
    short: dict[str, Any],
    *,
    reason: str,
    reviewer: str = "local-reviewer",
    notes: str = "",
    note_items: list[ReviewNote] | None = None,
    rating: int | None = None,
    set_meta: MetaWriter,
) -> ShortReview:
    """reviewing → rejected. Gate: reason required."""
    current = require_review(short)
    review = _build_review(
        current,
        "reject",
        reviewer=reviewer,
        reason=reason,
        notes=notes,
        note_items=note_items,
        rating=rating,
    )
    return _save_review(short["id"], review, set_meta)


def request_changes(
    short: dict[str, Any],
    *,
    requested_changes: str,
    reviewer: str = "local-reviewer",
    notes: str = "",
    note_items: list[ReviewNote] | None = None,
    set_meta: MetaWriter,
) -> ShortReview:
    """reviewing → needs_changes. Gate: requested_changes required."""
    current = require_review(short)
    review = _build_review(
        current,
        "request_changes",
        reviewer=reviewer,
        requested_changes=requested_changes,
        notes=notes,
        note_items=note_items,
    )
    return _save_review(short["id"], review, set_meta)


def update_notes(
    short: dict[str, Any],
    *,
    notes: str,
    note_items: list[ReviewNote] | None = None,
    set_meta: MetaWriter,
) -> ShortReview:
    """Update notes/checklist-independent; never changes status."""
    current = require_review(short)
    now = _iso()
    review = ShortReview(
        status=current.status,
        reviewer=current.reviewer,
        created_at=current.created_at,
        updated_at=now,
        reviewed_at=current.reviewed_at,
        reason=current.reason,
        requested_changes=current.requested_changes,
        notes=notes,
        note_items=note_items if note_items is not None else current.note_items,
        checklist=current.checklist,
        approved_at=current.approved_at,
        rating=current.rating,
    )
    return _save_review(short["id"], review, set_meta)


# ---------------------------------------------------------------------------
# Publishability gate (the single source of truth)
# ---------------------------------------------------------------------------


def is_publishable(
    short: dict[str, Any],
    all_candidate_shorts: list[dict[str, Any]] | None = None,
) -> tuple[bool, list[str]]:
    """The authoritative publishability check.

    ``(True, [])`` only when ALL hold:
      1. pipeline ``status == 'completed'``
      2. no newer ``shorts`` row exists for this ``candidate_id``
      3. ``meta.review.status == 'approved'``
      4. the output MP4 exists on disk

    All failure reasons are collected so the caller sees every gate at once.

    Args:
        short: the short row to check.
        all_candidate_shorts: every short sharing this ``candidate_id``
            (version set). When omitted, the newest-version gate cannot run,
            so it is assumed this row is newest (callers MUST pass it from the
            API/pipeline to keep the gate honest).
    """
    reasons: list[str] = []

    if short["status"] != "completed":
        reasons.append(f"pipeline status is {short['status']!r}, not completed")

    if all_candidate_shorts:
        req = short.get("requirements") or {}
        cat = req.get("category")
        lang = req.get("output_language") or req.get("language")
        same_kind = [
            s
            for s in all_candidate_shorts
            if (s.get("requirements") or {}).get("category") == cat
            and (
                (s.get("requirements") or {}).get("output_language")
                or (s.get("requirements") or {}).get("language")
            )
            == lang
        ]
        if same_kind:
            newest = max(same_kind, key=lambda s: s.get("created_at", ""))
            if newest["id"] != short["id"]:
                reasons.append(
                    f"a newer version exists ({newest['id']}); approval applies "
                    f"only to the latest version"
                )

    review = get_review(short)
    if review is None:
        reasons.append("no review record yet")
    elif review.status != "approved":
        reasons.append(f"review status is {review.status!r}, not approved")

    output_path = short.get("output_path")
    if not output_path:
        reasons.append("no output path recorded")
    elif not Path(output_path).is_file():
        reasons.append(f"output file not found: {output_path}")

    return (len(reasons) == 0, reasons)
