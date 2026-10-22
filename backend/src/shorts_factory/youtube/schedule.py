"""YouTube scheduling domain (Phase 9, ADR-021).

Official semantics (verified against the YouTube Data API v3 reference —
URLs in PHASE_9_REPORT.md):

* ``status.publishAt`` may only be set while ``status.privacyStatus`` is
  ``private`` and the video has never been published.
* When the scheduled time passes, YOUTUBE itself flips the video to
  ``public`` — the backend never "publishes" with a local timer; it uploads
  early (lead time) and later VERIFIES the flip via ``videos.list``.
* Setting ``publishAt`` in the PAST publishes immediately (equivalent to
  flipping private → public) — so a schedule is always created strictly in
  the future and a past-dated update is refused here.

A schedule is pinned to one exact short version (``short_id`` +
``version_number`` + video checksum). Creating a newer short version never
rewrites a schedule; the old version stays identifiable (and its upload
record/video ID stay bound).

State machine (publication lifecycle, separate from the upload lifecycle):

    scheduled  → processing          (worker picked the schedule up)
    processing → awaiting_publish    (video on YouTube, private + publishAt)
    processing → retry_wait          (retryable error; poll loop re-arms)
    processing → failed              (non-retryable error)
    retry_wait → processing          (worker re-picks)
    awaiting_publish → published     (videos.list verified the flip)
    awaiting_publish → cancelled     (cancellation confirmed on YouTube)
    awaiting_publish → failed        (verify budget exhausted / video gone)
    scheduled|retry_wait → cancelled (nothing on YouTube yet)

Illegal transitions raise ``ValueError`` (same convention as uploads).
"""

from __future__ import annotations

import datetime
import json
from typing import Any, Literal
from zoneinfo import ZoneInfo, available_timezones

from ..db.database import Database
from ..media.hashing import stable_fingerprint
from .model import UploadMetadata


def _utcnow_iso() -> str:
    return datetime.datetime.now(datetime.UTC).strftime(_UTC_FMT)


def _new_id() -> str:
    import uuid

    return uuid.uuid4().hex

ScheduleState = Literal[
    "scheduled", "paused", "processing", "retry_wait", "awaiting_publish",
    "published", "cancelled", "failed",
]

#: States in which the schedule is still live (blocks a second active
#: schedule for the same short version — mirrored by a partial UNIQUE index).
ACTIVE_SCHEDULE_STATES: frozenset[ScheduleState] = frozenset(
    {"scheduled", "paused", "processing", "retry_wait", "awaiting_publish"})

#: States from which a local-only cancellation is honest (the video is not
#: waiting on YouTube yet, so there is nothing to revoke there).
PRE_UPLOAD_CANCEL_STATES: frozenset[ScheduleState] = frozenset(
    {"scheduled", "paused", "retry_wait"})

TERMINAL_SCHEDULE_STATES: frozenset[ScheduleState] = frozenset(
    {"published", "cancelled", "failed"})

#: Allowed (current → next) publication-state edges.
SCHEDULE_TRANSITIONS: dict[ScheduleState, frozenset[ScheduleState]] = {
    "scheduled": frozenset({"paused", "processing", "cancelled", "failed"}),
    "paused": frozenset({"scheduled", "cancelled", "failed"}),
    "processing": frozenset(
        {"awaiting_publish", "published", "retry_wait", "failed", "cancelled"}),
    "retry_wait": frozenset({"paused", "processing", "cancelled", "failed"}),
    "awaiting_publish": frozenset(
        {"published", "cancelled", "failed", "awaiting_publish"}),
    "published": frozenset(),
    "cancelled": frozenset(),
    "failed": frozenset(),
}


def validate_transition(current: str, nxt: str) -> None:
    """Raise ``ValueError`` unless ``current → nxt`` is an allowed edge.

    ``awaiting_publish → awaiting_publish`` is a legal no-op re-arm (the
    verifier re-polls the same state); everything else must change state.
    """
    if current not in SCHEDULE_TRANSITIONS:
        raise ValueError(f"unknown current schedule state: {current!r}")
    allowed = SCHEDULE_TRANSITIONS[current]
    if nxt not in allowed | ({current} if current == "awaiting_publish"
                              else frozenset()):
        raise ValueError(
            f"illegal schedule transition: {current!r} → {nxt!r}")


def schedule_fingerprint(
    *,
    short_id: str,
    version_number: int,
    video_checksum_sha256: str,
    metadata: UploadMetadata,
    scheduled_at_utc: str,
) -> str:
    """Deterministic idempotency key for a schedule.

    Built ONLY from immutable inputs (short identity, version, checksum,
    frozen metadata, the canonical UTC instant). OAuth tokens are not even
    arguments here — structurally excluded. The UNIQUE constraint on
    ``youtube_schedule.fingerprint`` makes the same scheduling request
    produce at most one row.
    """
    return stable_fingerprint({
        "short_id": short_id,
        "version_number": version_number,
        "video_checksum_sha256": video_checksum_sha256,
        "metadata": metadata.model_dump(mode="json"),
        "scheduled_at_utc": scheduled_at_utc,
    })


#: Scheduling flips the video public at the given time — the pre-publish
#: privacy on YouTube is always ``private`` (docs requirement for publishAt).
SCHEDULED_FINAL_PRIVACY = "public"

_UTC_FMT = "%Y-%m-%dT%H:%M:%SZ"


def normalize_timezone(tz_name: str) -> str:
    """Validate an IANA timezone name. Raises ValueError otherwise."""
    name = (tz_name or "").strip()
    if not name or name not in available_timezones():
        raise ValueError(f"unknown IANA timezone: {tz_name!r}")
    return name


def to_utc_iso(*, date_str: str, time_str: str, timezone: str,
               ) -> str:
    """Convert a wall-clock date+time in ``timezone`` to canonical UTC ISO.

    Deterministic: zoneinfo resolves DST folds (earlier offset wins on
    ambiguous times — documented in ADR-021). Raises ValueError on bad
    inputs — a user-entered time is never silently shifted.
    """
    normalize_timezone(timezone)
    try:
        local = datetime.datetime.strptime(
            f"{date_str} {time_str}", "%Y-%m-%d %H:%M")
    except ValueError as exc:
        raise ValueError(f"invalid date/time: {date_str} {time_str}") from exc
    aware = local.replace(tzinfo=ZoneInfo(timezone))
    return utc_iso(aware.astimezone(datetime.UTC))


def utc_iso(dt: datetime.datetime) -> str:
    return dt.astimezone(datetime.UTC).strftime(_UTC_FMT)


def parse_utc(ts: str) -> datetime.datetime:
    """Parse a canonical UTC ISO-8601 timestamp (with or without Z)."""
    if not ts:
        raise ValueError("empty timestamp")
    text = ts.replace("Z", "+00:00")
    dt = datetime.datetime.fromisoformat(text)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.UTC)
    return dt.astimezone(datetime.UTC)


def now_utc() -> datetime.datetime:
    return datetime.datetime.now(datetime.UTC)


def validate_schedule_time(
    scheduled_at_utc: str, *, min_advance_s: int, now: datetime.datetime,
) -> datetime.datetime:
    """Parse + enforce the future bound. Returns the parsed instant.

    Scheduled publishing exists to publish LATER; YouTube treats a past
    publishAt as "publish now", which would silently defeat the feature —
    so past (or too-near) times are rejected outright.
    """
    dt = parse_utc(scheduled_at_utc)
    if dt < now + datetime.timedelta(seconds=min_advance_s):
        raise ValueError(
            "scheduled time must be in the future (at least "
            f"{min_advance_s}s ahead); got {scheduled_at_utc!r}")
    return dt


class ScheduleRepository:
    """Persistence for ``youtube_schedule`` (schema v7).

    Token-free by schema: no column could hold one. Every state change goes
    through :func:`validate_transition` — illegal moves raise ``ValueError``
    exactly like the upload state machine.
    """

    def __init__(self, db: Database) -> None:
        self._db = db

    def create(
        self,
        *,
        short_id: str,
        version_number: int,
        fingerprint: str,
        scheduled_at_utc: str,
        timezone: str,
        privacy_status: str,
        metadata: UploadMetadata,
        video_checksum_sha256: str,
    ) -> dict[str, Any]:
        schedule_id = _new_id()
        now = _utcnow_iso()
        with self._db.connect() as conn:
            conn.execute(
                "INSERT INTO youtube_schedule (id, short_id, version_number,"
                " fingerprint, state, scheduled_at_utc, timezone,"
                " privacy_status, title, description, tags_json,"
                " category_id, self_declared_made_for_kids,"
                " video_checksum_sha256, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, 'scheduled', ?, ?, ?, ?, ?, ?, ?, ?, ?,"
                " ?, ?)",
                (schedule_id, short_id, version_number, fingerprint,
                 scheduled_at_utc, timezone, privacy_status,
                 metadata.title, metadata.description,
                 json.dumps(list(metadata.tags)), metadata.category_id,
                 (None if metadata.self_declared_made_for_kids is None
                  else int(metadata.self_declared_made_for_kids)),
                 video_checksum_sha256, now, now),
            )
        schedule = self.get(schedule_id)
        assert schedule is not None
        return schedule

    def get(self, schedule_id: str) -> dict[str, Any] | None:
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM youtube_schedule WHERE id = ?",
                (schedule_id,),
            ).fetchone()
        if row is None:
            return None
        return {
            "id": row["id"],
            "short_id": row["short_id"],
            "version_number": row["version_number"],
            "upload_id": row["upload_id"],
            "youtube_video_id": row["youtube_video_id"],
            "fingerprint": row["fingerprint"],
            "state": row["state"],
            "scheduled_at_utc": row["scheduled_at_utc"],
            "timezone": row["timezone"],
            "privacy_status": row["privacy_status"],
            "title": row["title"],
            "description": row["description"],
            "tags": json.loads(row["tags_json"]),
            "category_id": row["category_id"],
            "self_declared_made_for_kids": (
                None if row["self_declared_made_for_kids"] is None
                else bool(row["self_declared_made_for_kids"])),
            "video_checksum_sha256": row["video_checksum_sha256"],
            "verify_attempts": row["verify_attempts"],
            "failure_reason": row["failure_reason"],
            "error_kind": row["error_kind"],
            "published_at": row["published_at"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def get_by_fingerprint(self, fingerprint: str) -> dict[str, Any] | None:
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT id FROM youtube_schedule WHERE fingerprint = ?",
                (fingerprint,),
            ).fetchone()
        return self.get(row["id"]) if row else None

    def find_active_for_short(self, short_id: str) -> dict[str, Any] | None:
        """The live schedule for a short, if any (partial UNIQUE makes at
        most one per version; this returns the first active for the short)."""
        with self._db.connect() as conn:
            placeholders = ",".join("?" for _ in ACTIVE_SCHEDULE_STATES)
            row = conn.execute(
                "SELECT id FROM youtube_schedule WHERE short_id = ?"
                f" AND state IN ({placeholders})"
                " ORDER BY scheduled_at_utc, id LIMIT 1",
                (short_id, *sorted(ACTIVE_SCHEDULE_STATES)),
            ).fetchone()
        return self.get(row["id"]) if row else None

    def list_for_short(self, short_id: str) -> list[dict[str, Any]]:
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT id FROM youtube_schedule WHERE short_id = ?"
                " ORDER BY created_at, id",
                (short_id,),
            ).fetchall()
        return [s for r in rows
                if (s := self.get(r["id"])) is not None]

    def recover_stale_processing(
        self, now: datetime.datetime, *, stale_after_s: float = 60.0
    ) -> int:
        """Recover schedules left in 'processing' by an unclean shutdown or crash.

        Transitions them to 'retry_wait' so due_for_upload can re-arm them."""
        cutoff = utc_iso(now - datetime.timedelta(seconds=stale_after_s))
        with self._db.connect() as conn:
            cur = conn.execute(
                "UPDATE youtube_schedule SET state = 'retry_wait', updated_at = ?"
                " WHERE state = 'processing' AND updated_at <= ?",
                (utc_iso(now), cutoff),
            )
            return cur.rowcount

    def recover_transient_failures(
        self, now: datetime.datetime, *, connection_active: bool = False
    ) -> int:
        """Recover schedules that failed due to transient offline or network errors.

        Transitions them to 'retry_wait' (or 'awaiting_publish' if already uploaded)
        so due_for_upload or due_for_verify can re-arm them once network connectivity
        and YouTube authentication are restored."""
        with self._db.connect() as conn:
            if connection_active:
                cur1 = conn.execute(
                    "UPDATE youtube_schedule SET state = 'awaiting_publish',"
                    " verify_attempts = 0, updated_at = ?"
                    " WHERE state = 'failed' AND youtube_video_id IS NOT NULL"
                    "   AND (error_kind IN ('network', 'youtube_server', 'auth')"
                    "        OR failure_reason LIKE '%unreachable%'"
                    "        OR failure_reason LIKE '%URLError%'"
                    "        OR failure_reason LIKE '%Temporary failure in name resolution%'"
                    "        OR failure_reason LIKE '%not connected%')"
                    "   AND NOT EXISTS ("
                    "       SELECT 1 FROM youtube_schedule ys2"
                    "       WHERE ys2.short_id = youtube_schedule.short_id"
                    "         AND ys2.version_number = youtube_schedule.version_number"
                    "         AND ys2.state IN ('scheduled', 'processing', 'retry_wait',"
                    "                           'awaiting_publish')"
                    "   )",
                    (utc_iso(now),),
                )
                cur2 = conn.execute(
                    "UPDATE youtube_schedule SET state = 'retry_wait', updated_at = ?"
                    " WHERE state = 'failed'"
                    "   AND (youtube_video_id IS NULL OR youtube_video_id = '')"
                    "   AND (error_kind IN ('network', 'youtube_server', 'auth')"
                    "        OR failure_reason LIKE '%unreachable%'"
                    "        OR failure_reason LIKE '%URLError%'"
                    "        OR failure_reason LIKE '%Temporary failure in name resolution%'"
                    "        OR failure_reason LIKE '%not connected%')"
                    "   AND NOT EXISTS ("
                    "       SELECT 1 FROM youtube_schedule ys2"
                    "       WHERE ys2.short_id = youtube_schedule.short_id"
                    "         AND ys2.version_number = youtube_schedule.version_number"
                    "         AND ys2.state IN ('scheduled', 'processing', 'retry_wait',"
                    "                           'awaiting_publish')"
                    "   )",
                    (utc_iso(now),),
                )
                return cur1.rowcount + cur2.rowcount
            else:
                cur = conn.execute(
                    "UPDATE youtube_schedule SET state = 'retry_wait', updated_at = ?"
                    " WHERE state = 'failed' AND (error_kind IN ('network', 'youtube_server')"
                    "        OR failure_reason LIKE '%unreachable%'"
                    "        OR failure_reason LIKE '%URLError%'"
                    "        OR failure_reason LIKE '%Temporary failure in name resolution%')"
                    "   AND NOT EXISTS ("
                    "       SELECT 1 FROM youtube_schedule ys2"
                    "       WHERE ys2.short_id = youtube_schedule.short_id"
                    "         AND ys2.version_number = youtube_schedule.version_number"
                    "         AND ys2.state IN ('scheduled', 'processing', 'retry_wait',"
                    "                           'awaiting_publish')"
                    "   )",
                    (utc_iso(now),),
                )
                return cur.rowcount

    def reset_exhausted_overdue_verifications(
        self, now: datetime.datetime, max_attempts: int
    ) -> int:
        """Reset verify_attempts for awaiting_publish schedules whose scheduled time has passed."""
        with self._db.connect() as conn:
            cur = conn.execute(
                "UPDATE youtube_schedule SET verify_attempts = 0, updated_at = ?"
                " WHERE state = 'awaiting_publish' AND scheduled_at_utc <= ?"
                "   AND verify_attempts >= ?",
                (utc_iso(now), utc_iso(now), max_attempts),
            )
            return cur.rowcount

    def due_for_upload(
        self, now: datetime.datetime, lead_s: int, *,
        retry_throttle_s: float = 60.0, limit: int = 20,
    ) -> list[dict[str, Any]]:
        """Schedules whose upload window has opened: still waiting on us and
        the lead time before publish (``scheduled_at <= now + lead``) has
        been reached, so the video is private on YouTube well BEFORE it must
        go public.

        ``retry_wait`` rows re-enter only once ``retry_throttle_s`` has
        passed since their last update — a persistently broken provider
        retries at poll cadence, not every poll. Deterministic,
        index-backed (state, scheduled_at_utc)."""
        cutoff = utc_iso(now + datetime.timedelta(seconds=lead_s))
        retry_floor = utc_iso(
            now - datetime.timedelta(seconds=retry_throttle_s))
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT id FROM youtube_schedule"
                " WHERE (state = 'scheduled'"
                "        OR (state = 'retry_wait' AND updated_at <= ?))"
                " AND scheduled_at_utc <= ?"
                " ORDER BY scheduled_at_utc, id LIMIT ?",
                (retry_floor, cutoff, limit),
            ).fetchall()
        return [s for r in rows if (s := self.get(r["id"])) is not None]

    def due_for_verify(
        self, now: datetime.datetime, interval_s: float, max_attempts: int,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """Awaiting-publish schedules that must be verified against YouTube
        now: scheduled_at passed (or re-poll interval elapsed) and the
        verify budget is not exhausted."""
        floor_iso = utc_iso(now - datetime.timedelta(seconds=interval_s))
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT id FROM youtube_schedule"
                " WHERE state = 'awaiting_publish'"
                " AND verify_attempts < ?"
                " AND scheduled_at_utc <= ? AND (verify_attempts = 0 OR updated_at <= ?)"
                " ORDER BY scheduled_at_utc, id LIMIT ?",
                (max_attempts, utc_iso(now), floor_iso, limit),
            ).fetchall()
        return [s for r in rows if (s := self.get(r["id"])) is not None]

    def set_state(
        self,
        schedule_id: str,
        state: str,
        *,
        failure_reason: str | None = None,
        error_kind: str | None = None,
    ) -> dict[str, Any]:
        schedule = self.get(schedule_id)
        if schedule is None:
            raise KeyError(f"youtube schedule {schedule_id} not found")
        validate_transition(schedule["state"], state)
        with self._db.connect() as conn:
            conn.execute(
                "UPDATE youtube_schedule SET state = ?, failure_reason = ?,"
                " error_kind = ?, updated_at = ? WHERE id = ?",
                (state, failure_reason, error_kind, _utcnow_iso(),
                 schedule_id),
            )
        updated = self.get(schedule_id)
        assert updated is not None
        return updated

    def pause(self, schedule_id: str) -> dict[str, Any]:
        """Pause a scheduled upload so it is not processed while paused."""
        schedule = self.get(schedule_id)
        if schedule is None:
            raise KeyError(f"youtube schedule {schedule_id} not found")
        if schedule["state"] == "paused":
            return schedule
        return self.set_state(schedule_id, "paused")

    def resume(self, schedule_id: str) -> dict[str, Any]:
        """Resume a paused upload so it can be processed when due."""
        schedule = self.get(schedule_id)
        if schedule is None:
            raise KeyError(f"youtube schedule {schedule_id} not found")
        if schedule["state"] == "scheduled":
            return schedule
        return self.set_state(schedule_id, "scheduled")

    def pause_all(self) -> int:
        """Pause all currently scheduled or retry_wait uploads in a single update."""
        now = _utcnow_iso()
        with self._db.connect() as conn:
            cur = conn.execute(
                "UPDATE youtube_schedule SET state = 'paused', updated_at = ?"
                " WHERE state IN ('scheduled', 'retry_wait')",
                (now,),
            )
            return cur.rowcount

    def resume_all(self) -> int:
        """Resume all paused uploads back to 'scheduled' state."""
        now = _utcnow_iso()
        with self._db.connect() as conn:
            cur = conn.execute(
                "UPDATE youtube_schedule SET state = 'scheduled', updated_at = ?"
                " WHERE state = 'paused'",
                (now,),
            )
            return cur.rowcount

    def bind_upload(
        self, schedule_id: str, *, upload_id: str,
        youtube_video_id: str | None = None,
    ) -> None:
        with self._db.connect() as conn:
            conn.execute(
                "UPDATE youtube_schedule SET upload_id = ?,"
                " youtube_video_id = COALESCE(?, youtube_video_id),"
                " updated_at = ? WHERE id = ?",
                (upload_id, youtube_video_id, _utcnow_iso(), schedule_id),
            )

    def set_video_id(self, schedule_id: str, youtube_video_id: str) -> None:
        with self._db.connect() as conn:
            conn.execute(
                "UPDATE youtube_schedule SET youtube_video_id = ?,"
                " updated_at = ? WHERE id = ?",
                (youtube_video_id, _utcnow_iso(), schedule_id),
            )

    def bump_verify_attempts(self, schedule_id: str) -> int:
        with self._db.connect() as conn:
            conn.execute(
                "UPDATE youtube_schedule SET"
                " verify_attempts = verify_attempts + 1,"
                " updated_at = ? WHERE id = ?",
                (_utcnow_iso(), schedule_id),
            )
        schedule = self.get(schedule_id)
        return int(schedule["verify_attempts"]) if schedule else 0

    def set_published(self, schedule_id: str) -> dict[str, Any]:
        now = _utcnow_iso()
        with self._db.connect() as conn:
            conn.execute(
                "UPDATE youtube_schedule SET state = 'published',"
                " published_at = ?, failure_reason = NULL,"
                " error_kind = NULL, updated_at = ? WHERE id = ?",
                (now, now, schedule_id),
            )
        updated = self.get(schedule_id)
        assert updated is not None
        return updated


def serialize_schedule(row: dict[str, Any]) -> dict[str, Any]:
    """API-safe schedule view. Never contains tokens (schedules never store
    any) — explicit allow-list keeps it that way structurally."""
    return {
        "id": row["id"],
        "short_id": row["short_id"],
        "version_number": row["version_number"],
        "upload_id": row.get("upload_id"),
        "youtube_video_id": row.get("youtube_video_id"),
        "state": row["state"],
        "scheduled_at_utc": row["scheduled_at_utc"],
        "timezone": row["timezone"],
        "privacy_status": row["privacy_status"],
        "title": row.get("title"),
        "description": row.get("description"),
        "tags": row.get("tags"),
        "category_id": row.get("category_id"),
        "failure_reason": row.get("failure_reason"),
        "error_kind": row.get("error_kind"),
        "published_at": row.get("published_at"),
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
    }
