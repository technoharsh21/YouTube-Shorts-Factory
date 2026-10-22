"""YouTube upload service (Phase 8, ADR-020 §4).

Exposes typed exceptions so callers can surface specific errors.
Never logs or returns raw access/refresh tokens.

Upload flow:
  1. API receives upload request → request_upload() validates, creates
     upload record, enqueues youtube.upload job.
  2. Worker runs handle_upload() → resumable upload with progress.
  3. On success, handle_upload() enqueues youtube.thumbnail independently.
  4. Worker runs handle_thumbnail() → thumbnails.set on YouTube.
  5. Video and thumbnail steps may fail/retry independently.
"""

from __future__ import annotations

import contextlib
import datetime
import hashlib
import json
import secrets
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..config import Settings
from ..db.database import Database
from ..db.repos import ShortRepository, YouTubeConnectionRepository, YouTubeUploadRepository
from ..jobs.queue import JobQueue
from ..logging_setup import get_logger
from ..media.hashing import sha256_file, stable_fingerprint
from ..review.service import get_review, is_publishable
from .errors import RETRYABLE_KINDS, YouTubeApiError
from .keystore import TokenKeyStore, TokenStoreError
from .model import UploadMetadata, upload_fingerprint
from .schedule import (
    SCHEDULED_FINAL_PRIVACY,
    TERMINAL_SCHEDULE_STATES,
    ScheduleRepository,
    normalize_timezone,
    now_utc,
    parse_utc,
    schedule_fingerprint,
    serialize_schedule,
    to_utc_iso,
    validate_schedule_time,
)

if TYPE_CHECKING:
    from .client import YouTubeClient

# Minimum MP4 header bytes to read for ftyp validation.
FTYP_CHECK_BYTES = 12
log = get_logger("youtube.service")


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


class UploadNotAllowed(Exception):
    """The short failed the publishability gate."""

    def __init__(self, reasons: list[str]) -> None:
        self.reasons = reasons
        super().__init__("; ".join(reasons))


class UploadPreconditionError(Exception):
    """Failed a precondition before upload (invalid MP4, etc.)."""


class ScheduleConflictError(Exception):
    """The schedule REQUEST conflicts with current state (an active
    schedule exists, the schedule is terminal / mid-upload / already
    published). Maps to HTTP 409 — distinct from bad user input (400)."""


# ---------------------------------------------------------------------------
# OAuth state repository
# ---------------------------------------------------------------------------


class OAuthStateRepository:
    """Single-use CSRF state stored server-side with TTL.

    Raw value goes to the browser; only the SHA-256 hash is stored.
    State is consumed atomically on callback.
    """

    def __init__(self, db: Database) -> None:
        self._db = db

    def create(self, ttl_seconds: int) -> str:
        raw = secrets.token_urlsafe(32)
        expires = datetime.datetime.now(datetime.UTC) + datetime.timedelta(seconds=ttl_seconds)
        with self._db.connect() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO youtube_oauth_state"
                " (state_hash, created_at, expires_at)"
                " VALUES (?, ?, ?)",
                (_hash_state(raw), _utcnow_iso(), expires.strftime("%Y-%m-%dT%H:%M:%SZ")),
            )
        return raw

    def consume(self, raw_state: str) -> bool:
        """Atomically consume one state. Returns True iff the state was
        present, unused, and not expired."""
        with self._db.connect() as conn:
            cur = conn.execute(
                "UPDATE youtube_oauth_state"
                " SET used_at=?"
                " WHERE state_hash=? AND used_at IS NULL AND expires_at>?",
                (_utcnow_iso(), _hash_state(raw_state), _utcnow_iso()),
            )
            return cur.rowcount == 1

    def purge_expired(self) -> int:
        with self._db.connect() as conn:
            cur = conn.execute(
                "DELETE FROM youtube_oauth_state WHERE expires_at < ?", (_utcnow_iso(),)
            )
            return cur.rowcount


def _hash_state(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def _utcnow_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


# ---------------------------------------------------------------------------
# Upload service
# ---------------------------------------------------------------------------


@dataclass
class YouTubeUploadService:
    """High-level service wiring all YouTube operations."""

    db: Database
    queue: JobQueue
    settings: Settings
    client: YouTubeClient
    upload_repo: YouTubeUploadRepository
    conn_repo: YouTubeConnectionRepository
    keystore: TokenKeyStore
    #: Phase 9. Constructed from ``db`` — not a constructor argument, so
    #: every existing call site keeps working unchanged.
    schedule_repo: ScheduleRepository = field(init=False)

    def __post_init__(self) -> None:
        self.schedule_repo = ScheduleRepository(self.db)

    # ------------------------------------------------------------------
    # Connection management
    # ------------------------------------------------------------------

    def connect_url(self) -> str:
        """URL for the browser to redirect to Google's consent screen.
        In fake mode, redirects to the internal callback directly."""
        from . import oauth

        # A fresh single-use state is created for BOTH modes — fake mode
        # exercises the exact same consume-on-callback path as real mode.
        state_repo = OAuthStateRepository(self.db)
        raw_state = state_repo.create(self.settings.yt_oauth_state_ttl_s)
        state_repo.purge_expired()
        if self.settings.yt_client == "fake":
            return (
                f"http://{self.settings.api_host}:{self.settings.api_port}"
                f"/youtube/callback?code=FAKE_AUTH_CODE&state={raw_state}"
            )
        return oauth.build_auth_url(
            client_id=self.settings.yt_client_id,
            redirect_uri=self.settings.yt_redirect_uri,
            scopes=self.settings.yt_oauth_scopes,
            state=raw_state,
        )

    def complete_connect(self, code: str, raw_state: str) -> dict[str, Any]:
        """Exchange auth code, verify channel, persist encrypted tokens."""
        conn = self.conn_repo.get()
        if conn and conn.get("status") == "connected":
            raise YouTubeApiError(
                "already connected; disconnect first to reconnect", kind="unknown"
            )

        state_repo = OAuthStateRepository(self.db)
        if not state_repo.consume(raw_state):
            raise YouTubeApiError("invalid or expired OAuth state", kind="auth")

        try:
            # The client owns OAuth in BOTH modes — the fake client accepts
            # FAKE_AUTH_CODE, the real one calls oauth.exchange_code with
            # the configured client id/secret.
            tokens = self.client.exchange_code(code, self.settings.yt_redirect_uri)
        except YouTubeApiError as exc:
            if exc.kind in ("auth", "token_refresh"):
                raise
            raise YouTubeApiError(f"token exchange failed: {exc}", kind="token_refresh") from exc

        if not tokens.refresh_token:
            raise YouTubeApiError(
                "no refresh token returned — consent grant incomplete", kind="auth"
            )

        expires_at = _iso_offset(seconds=tokens.expires_in)
        try:
            channel = self.client.list_my_channel(tokens.access_token)
        except YouTubeApiError as exc:
            if exc.kind == "auth":
                raise YouTubeApiError(
                    "connected but channel lookup failed (token may be stale)", kind="auth"
                ) from exc
            raise

        cred = {
            "access_token": tokens.access_token,
            "refresh_token": tokens.refresh_token,
            "expires_at": expires_at,
        }
        blob = self.keystore.encrypt(cred)
        self.conn_repo.set_connected(
            credential_blob=blob,
            key_source=self.keystore.key_source,
            scopes=list(self.settings.yt_oauth_scopes),
            access_token_expires_at=expires_at,
            channel_id=channel.channel_id,
            channel_title=channel.title,
            channel_thumbnail_url=channel.thumbnail_url,
        )
        return self._connection_dict()

    def disconnect(self) -> None:
        conn = self.conn_repo.get()
        if conn and conn.get("status") == "connected":
            try:
                cred = self.keystore.decrypt(conn["credential_blob"])
                rt = cred.get("refresh_token")
                if rt:
                    with contextlib.suppress(YouTubeApiError):
                        self.client.revoke(rt)
            except TokenStoreError:
                pass
        self.conn_repo.set_disconnected()

    def get_connection(self) -> dict[str, Any] | None:
        conn = self.conn_repo.get()
        if not conn or conn.get("status") != "connected":
            return None
        return self._connection_dict()

    def get_access_token(self) -> str:
        """Decrypt tokens, refresh proactively, return valid access token."""
        conn = self.conn_repo.get()
        if not conn or conn.get("status") != "connected":
            raise YouTubeApiError("not connected", kind="auth")
        try:
            cred = self.keystore.decrypt(conn["credential_blob"])
        except TokenStoreError as exc:
            raise YouTubeApiError(f"credential store error: {exc}", kind="auth") from exc

        now_ts = _parse_ts(_utcnow_iso())
        expires_ts = _parse_ts(conn.get("access_token_expires_at", ""))
        if now_ts >= expires_ts - self.settings.yt_token_refresh_skew_s:
            try:
                tokens = self.client.refresh(cred["refresh_token"])
            except YouTubeApiError as exc:
                if exc.kind in ("auth", "token_refresh"):
                    self.conn_repo.set_disconnected()
                    raise YouTubeApiError(
                        f"token refresh failed: {exc}", kind="token_refresh"
                    ) from exc
                # For network or server errors, preserve the original kind so it remains retryable
                raise YouTubeApiError(f"token refresh failed: {exc}", kind=exc.kind) from exc
            expires_at = _iso_offset(seconds=tokens.expires_in)
            new_cred = {
                "access_token": tokens.access_token,
                "refresh_token": (
                    tokens.refresh_token if tokens.refresh_token else cred["refresh_token"]
                ),
                "expires_at": expires_at,
            }
            blob = self.keystore.encrypt(new_cred)
            self.conn_repo.set_credential(
                credential_blob=blob,
                access_token_expires_at=expires_at,
            )
            return tokens.access_token
        return str(cred["access_token"])

    def _connection_dict(self) -> dict[str, Any]:
        conn = self.conn_repo.get()
        if not conn:
            return {"status": "disconnected"}
        return {
            "status": conn.get("status"),
            "channel_id": conn.get("channel_id"),
            "channel_title": conn.get("channel_title"),
            "channel_thumbnail_url": conn.get("channel_thumbnail_url"),
            "connected_at": conn.get("connected_at"),
        }

    def list_playlists(self) -> list[dict[str, Any]]:
        """Return the authenticated user's YouTube playlists."""
        conn = self.get_connection()
        if not conn or conn.get("status") != "connected":
            raise YouTubeApiError("not connected to YouTube", kind="auth")
        token = self.get_access_token()
        return self.client.list_my_playlists(token)

    def add_to_playlist(self, video_id: str, playlist_id: str) -> dict[str, Any]:
        """Add a published video to a playlist."""
        token = self.get_access_token()
        return self.client.add_video_to_playlist(token, video_id, playlist_id)

    def post_pinned_comment(self, video_id: str, text: str) -> dict[str, Any]:
        """Post a comment thread via commentThreads.insert after upload."""
        if not text or not str(text).strip():
            return {}
        token = self.get_access_token()
        return self.client.post_comment_thread(token, video_id, str(text).strip())

    def sync_upload_status(self, upload_id: str) -> dict[str, Any]:
        """Check live YouTube status for an upload. If the video was deleted on YouTube,
        update the local database status so the local UI stays synchronized."""
        record = self.upload_repo.get(upload_id)
        if not record:
            raise KeyError(f"upload {upload_id} not found")
        vid = record.get("youtube_video_id")
        if not vid or record.get("status") != "uploaded":
            return self.upload_repo.get(upload_id) or record

        token = self.get_access_token()
        try:
            status = self.client.get_video_status(token, vid)
            if getattr(status, "upload_status", None) == "deleted":
                self.upload_repo.set_status(
                    upload_id,
                    "failed",
                    failure_reason="Video was deleted on YouTube",
                    error_kind="deleted",
                )
        except Exception as exc:
            err_msg = str(exc).lower()
            if (
                "no resource" in err_msg
                or "not found" in err_msg
                or "notfound" in err_msg
                or "unknown video" in err_msg
            ):
                self.upload_repo.set_status(
                    upload_id,
                    "failed",
                    failure_reason="Video was deleted on YouTube",
                    error_kind="deleted",
                )
            else:
                raise
        return self.upload_repo.get(upload_id) or record

    # ------------------------------------------------------------------
    # Upload request (API → queue)
    # ------------------------------------------------------------------

    def request_upload(
        self,
        short_id: str,
        metadata: UploadMetadata,
        *,
        self_declared_made_for_kids: bool | None = None,
        playlist_id: str | None = None,
        force: bool = False,
    ) -> dict[str, Any]:
        """Gate: is_publishable → MP4 check → fingerprint → idempotent record
        → enqueue youtube.upload. Returns upload record info."""
        import time

        short_repo = ShortRepository(self.db)
        short = short_repo.get(short_id)
        if not short:
            raise ValueError(f"short {short_id} not found")

        all_for_candidate = short_repo.list_for_candidate(short.get("candidate_id", ""))
        pub, reasons = is_publishable(short, all_for_candidate)
        if not pub:
            raise UploadNotAllowed(reasons)

        video_path = short.get("output_path", "")
        _validate_video(video_path)

        checksum = sha256_file(Path(video_path))
        version_meta = (short.get("meta") or {}).get("version") or {}
        version_number = version_meta.get("version_number", 1)
        fingerprint = upload_fingerprint(
            short_id=short_id,
            version_number=version_number,
            video_checksum_sha256=checksum,
            metadata=metadata,
        )

        existing = self.upload_repo.get_by_fingerprint(fingerprint)
        if existing:
            if existing["status"] == "uploaded" and not force:
                return {
                    "upload_id": existing["id"],
                    "youtube_video_id": existing["youtube_video_id"],
                    "status": "already_uploaded",
                    "fingerprint": fingerprint,
                }
            if existing["status"] in ("pending", "uploading") and not force:
                return {
                    "upload_id": existing["id"],
                    "status": existing["status"],
                    "fingerprint": fingerprint,
                }
            # failed or force re-upload: reset session state and re-enqueue
            with self.db.connect() as conn:
                conn.execute(
                    "UPDATE youtube_upload SET status = 'pending', title = ?, description = ?,"
                    " tags_json = ?, category_id = ?, privacy_status = ?,"
                    " resumable_uri = NULL, bytes_sent = 0, "
                    "failure_reason = NULL, error_kind = NULL,"
                    " thumbnail_status = 'none', thumbnail_error = NULL, updated_at = ?"
                    " WHERE id = ?",
                    (
                        metadata.title,
                        metadata.description,
                        json.dumps(list(metadata.tags)),
                        metadata.category_id,
                        metadata.privacy_status,
                        _utcnow_iso(),
                        existing["id"],
                    ),
                )
            with contextlib.suppress(ValueError):
                self.queue.enqueue(
                    "youtube.upload",
                    {
                        "upload_id": existing["id"],
                        "short_id": short_id,
                        "playlist_id": playlist_id,
                        "pinned_comment": metadata.pinned_comment,
                    },
                    idempotency_key=f"youtube:{existing['id']}:video:{int(time.time())}",
                    max_attempts=2,
                )
            return {
                "upload_id": existing["id"],
                "status": "pending",
                "fingerprint": fingerprint,
            }

        # Guard against duplicate scene or duplicate title from suppressing channel reach
        if not force:
            cand_id = short.get("candidate_id")
            source_id = short.get("source_id")
            if cand_id and source_id:
                from ..db.repos import CandidateRepository

                cand = CandidateRepository(self.db).get(cand_id)
                if cand:
                    with self.db.connect() as conn:
                        prev_scenes = conn.execute(
                            """
                            SELECT yu.id, yu.title, c.start_s, c.end_s
                            FROM youtube_upload yu
                            JOIN shorts s ON s.id = yu.short_id
                            JOIN candidates c ON c.id = s.candidate_id
                            WHERE yu.status = 'uploaded'
                              AND (c.source_sha256 = ? OR s.source_id = ?) AND s.id != ?
                            """,
                            (cand.source_sha256, source_id, short_id),
                        ).fetchall()
                        for prev in prev_scenes:
                            p_start = prev["start_s"]
                            p_end = prev["end_s"]
                            inter = max(0.0, min(cand.end_s, p_end) - max(cand.start_s, p_start))
                            smaller = min(cand.end_s - cand.start_s, p_end - p_start)
                            if smaller > 0 and (inter / smaller) >= 0.40:
                                raise UploadNotAllowed(
                                    [
                                        f"Scene overlap ({int((inter / smaller) * 100)}%) "
                                        f"with already uploaded YouTube video '{prev['title']}'. "
                                        "Repetitive scenes are suppressed by YouTube."
                                    ]
                                )

            with self.db.connect() as conn:
                dup_title = conn.execute(
                    "SELECT yu.title FROM youtube_upload yu JOIN shorts s ON s.id = yu.short_id"
                    " WHERE yu.status = 'uploaded' AND s.id != ? "
                    "AND lower(trim(yu.title)) = lower(trim(?))",
                    (short_id, metadata.title),
                ).fetchone()
                if dup_title:
                    raise UploadNotAllowed(
                        [
                            f"Title '{metadata.title}' has already been uploaded to YouTube. "
                            "Duplicate titles are suppressed by YouTube."
                        ]
                    )

        effective_made_for_kids = (
            self_declared_made_for_kids
            if self_declared_made_for_kids is not None
            else metadata.self_declared_made_for_kids
        )
        record = self.upload_repo.create(
            short_id=short_id,
            fingerprint=fingerprint,
            title=metadata.title,
            description=metadata.description,
            tags=list(metadata.tags),
            category_id=metadata.category_id,
            privacy_status=metadata.privacy_status,
            self_declared_made_for_kids=effective_made_for_kids,
            video_checksum_sha256=checksum,
        )

        # Auto-cancel any active schedule for this short to prevent duplicate publication
        with contextlib.suppress(Exception):
            active_sched = self.schedule_repo.find_active_for_short(short_id)
            if active_sched:
                self.schedule_repo.set_state(active_sched["id"], "cancelled")
                log.info(
                    "auto-cancelled active schedule %s for short %s "
                    "because direct upload was requested",
                    active_sched["id"],
                    short_id,
                )

        job_key = f"youtube:{record['id']}:video"
        with contextlib.suppress(ValueError):
            self.queue.enqueue(
                "youtube.upload",
                {
                    "upload_id": record["id"],
                    "short_id": short_id,
                    "playlist_id": playlist_id,
                    "pinned_comment": metadata.pinned_comment,
                },
                idempotency_key=job_key,
                max_attempts=2,
            )
        return {
            "upload_id": record["id"],
            "status": "pending",
            "fingerprint": fingerprint,
        }

    # ------------------------------------------------------------------
    # Scheduling: API-side entry points (Phase 9, ADR-021)
    # ------------------------------------------------------------------

    def request_schedule(
        self,
        short_id: str,
        metadata: UploadMetadata,
        *,
        date_str: str,
        time_str: str,
        timezone: str,
    ) -> dict[str, Any]:
        """Create a scheduled-publish plan for the EXACT approved version.

        Server-side validation order (never trust the frontend): timezone +
        wall-clock → canonical UTC, future-bound, publishability gate, MP4
        check, version pin, fingerprint idempotency. NO job is enqueued —
        the worker poller picks the schedule up when its upload window
        opens (no external cron; ADR-021 §Scheduling cadence).

        The schedule is pinned to (short row id, version_number, checksum);
        a later version can never silently replace it, and cancelling or
        publishing never deletes local records.
        """
        tz = normalize_timezone(timezone)
        scheduled_at_utc = to_utc_iso(date_str=date_str, time_str=time_str, timezone=tz)
        validate_schedule_time(
            scheduled_at_utc, min_advance_s=self.settings.yt_schedule_min_advance_s, now=now_utc()
        )

        short_repo = ShortRepository(self.db)
        short = short_repo.get(short_id)
        if not short:
            raise ValueError(f"short {short_id} not found")
        all_for_candidate = short_repo.list_for_candidate(short.get("candidate_id", ""))
        pub, reasons = is_publishable(short, all_for_candidate)
        if not pub:
            raise UploadNotAllowed(reasons)

        video_path = short.get("output_path", "")
        _validate_video(video_path)
        checksum = sha256_file(Path(video_path))
        version_meta = (short.get("meta") or {}).get("version") or {}
        version_number = version_meta.get("version_number", 1)

        # A schedule publishes at its time: final privacy is public (the
        # only semantics documented for scheduled publishing — ADR-021).
        metadata = metadata.model_copy(update={"privacy_status": SCHEDULED_FINAL_PRIVACY})

        fingerprint = schedule_fingerprint(
            short_id=short_id,
            version_number=version_number,
            video_checksum_sha256=checksum,
            metadata=metadata,
            scheduled_at_utc=scheduled_at_utc,
        )
        existing = self.schedule_repo.get_by_fingerprint(fingerprint)
        if existing:
            return {"schedule": serialize_schedule(existing), "created": False}

        active = self.schedule_repo.find_active_for_short(short_id)
        if active:
            raise ScheduleConflictError(
                f"short already has an active schedule "
                f"(id {active['id']}, state {active['state']!r});"
                f" cancel it before scheduling again"
            )

        # Deduplication guard: reject scheduling if already uploaded to YouTube
        uploads = self.upload_repo.list_for_short(short_id)
        if any(u.get("status") == "uploaded" and u.get("youtube_video_id") for u in uploads):
            raise ScheduleConflictError(
                "short has already been uploaded to YouTube; "
                "cannot schedule an already uploaded short"
            )

        schedule = self.schedule_repo.create(
            short_id=short_id,
            version_number=version_number,
            fingerprint=fingerprint,
            scheduled_at_utc=scheduled_at_utc,
            timezone=tz,
            privacy_status=SCHEDULED_FINAL_PRIVACY,
            metadata=metadata,
            video_checksum_sha256=checksum,
        )
        return {"schedule": serialize_schedule(schedule), "created": True}

    def cancel_schedule(self, schedule_id: str) -> dict[str, Any]:
        """Cancel a schedule locally AND on YouTube (documented recipe:
        videos.update part=status with privacyStatus=private and publishAt
        OMITTED — omission clears the scheduled time).

        Refused while the upload is mid-flight (``processing``) so the
        worker never races the cancel. If YouTube reports the video already
        public, the local record is corrected to ``published`` and the
        cancel is refused — a published video cannot be un-published.
        Local records are never deleted (provenance preserved)."""
        schedule = self.schedule_repo.get(schedule_id)
        if schedule is None:
            raise KeyError(f"youtube schedule {schedule_id} not found")
        state = str(schedule["state"])
        if state in TERMINAL_SCHEDULE_STATES:
            raise ScheduleConflictError(f"schedule already {state}; nothing to cancel")
        if state == "processing":
            raise ScheduleConflictError("schedule upload in progress; try cancelling again shortly")

        if state == "awaiting_publish":
            vid = schedule.get("youtube_video_id")
            if not vid:
                raise ValueError("internal error: awaiting_publish without a video id")
            token = self.get_access_token()
            current = self.client.get_video_status(token, str(vid))
            if current.privacy_status == "public":
                # Record what YouTube actually did, then refuse.
                self.schedule_repo.set_published(schedule_id)
                raise ScheduleConflictError("video is already published on YouTube; cannot cancel")
            # Omitting publishAt clears it (documented update semantics);
            # privacy is always resent so nothing reverts to the default.
            self.client.update_status(token, str(vid), privacy_status="private")

        updated = self.schedule_repo.set_state(schedule_id, "cancelled")
        return serialize_schedule(updated)

    def pause_schedule(self, schedule_id: str) -> dict[str, Any]:
        """Pause a scheduled upload before it is processed.

        A paused schedule is skipped by the worker and upload scheduler.
        Local records are preserved and can be resumed at any time.
        """
        schedule = self.schedule_repo.get(schedule_id)
        if schedule is None:
            raise KeyError(f"youtube schedule {schedule_id} not found")
        state = str(schedule["state"])
        if state == "paused":
            return serialize_schedule(schedule)
        if state in TERMINAL_SCHEDULE_STATES:
            raise ScheduleConflictError(f"schedule already {state}; cannot pause")
        if state == "processing":
            raise ScheduleConflictError(
                "schedule upload in progress; cannot pause while processing"
            )
        if state == "awaiting_publish":
            raise ScheduleConflictError(
                "video already uploaded to YouTube awaiting release; use cancel instead"
            )
        if state not in ("scheduled", "retry_wait"):
            raise ScheduleConflictError(f"cannot pause schedule in state '{state}'")

        updated = self.schedule_repo.set_state(schedule_id, "paused")
        return serialize_schedule(updated)

    def resume_schedule(self, schedule_id: str) -> dict[str, Any]:
        """Resume a paused upload so it will be worked when due."""
        schedule = self.schedule_repo.get(schedule_id)
        if schedule is None:
            raise KeyError(f"youtube schedule {schedule_id} not found")
        state = str(schedule["state"])
        if state == "scheduled":
            return serialize_schedule(schedule)
        if state != "paused":
            raise ScheduleConflictError(
                f"schedule is in state '{state}', not 'paused'; cannot resume"
            )

        updated = self.schedule_repo.set_state(schedule_id, "scheduled")
        return serialize_schedule(updated)

    # ------------------------------------------------------------------
    # Worker: video upload
    # ------------------------------------------------------------------

    def handle_upload(self, job: Any, queue: JobQueue) -> None:
        """Execute one youtube.upload job. Calls queue.complete on success,
        raises on retryable errors so the runner requeues."""
        upload_id: str = job.input["upload_id"]
        short_id: str = job.input["short_id"]

        record = self.upload_repo.get(upload_id)
        if not record:
            raise ValueError(f"upload record {upload_id} not found")

        # ---- state machine entry ----
        if record["status"] == "uploaded":
            # Already done (duplicate job): complete idempotently.
            queue.complete(
                job.id,
                {
                    "status": "uploaded",
                    "youtube_video_id": record["youtube_video_id"],
                    "deduplicated": True,
                },
            )
            return
        if record["status"] == "failed":
            if record.get("error_kind") not in RETRYABLE_KINDS:
                raise YouTubeApiError(
                    f"upload previously failed with non-retryable error"
                    f" ({record.get('error_kind')}):"
                    f" {record.get('failure_reason')}",
                    kind=record.get("error_kind") or "unknown",
                )
            self.upload_repo.set_status(upload_id, "pending")

        # ---- defense-in-depth gate: publishability + checksum ----
        short_repo = ShortRepository(self.db)
        short = short_repo.get(short_id)
        if not short:
            raise ValueError(f"short {short_id} not found")
        all_for_candidate = short_repo.list_for_candidate(short.get("candidate_id", ""))
        pub, reasons = is_publishable(short, all_for_candidate)
        if not pub:
            reason = "publishability gate failed: " + "; ".join(reasons)
            self.upload_repo.set_status(
                upload_id, "failed", failure_reason=reason, error_kind="permission"
            )
            raise UploadNotAllowed(reasons)

        video_path = short.get("output_path", "")
        if not video_path or not Path(video_path).is_file():
            self.upload_repo.set_status(
                upload_id, "failed", failure_reason="output file not found", error_kind="unknown"
            )
            raise UploadPreconditionError(f"output file not found: {video_path}")

        current_checksum = sha256_file(Path(video_path))
        if current_checksum != record["video_checksum_sha256"]:
            reason = "video checksum mismatch — file changed since upload request"
            self.upload_repo.set_status(
                upload_id, "failed", failure_reason=reason, error_kind="invalid_metadata"
            )
            raise UploadPreconditionError(reason)

        # ---- start or resume ----
        token = self.get_access_token()
        video = self._perform_upload(
            record, short_id=short_id, token=token, job=job, queue=queue, video_path=video_path
        )
        self._commit_upload(upload_id, job.id, queue, video)
        playlist_id = job.input.get("playlist_id")
        if playlist_id and video and video.get("id"):
            with contextlib.suppress(Exception):
                self.add_to_playlist(video["id"], playlist_id)

        # Post discussion/pinned comment thread if configured
        pinned_comment = (
            job.input.get("pinned_comment")
            or (short.get("meta") or {}).get("pinned_comment")
            or ((short.get("meta") or {}).get("metadata") or {}).get("pinned_comment")
            or (short.get("requirements") or {}).get("pinned_comment")
        )
        if pinned_comment and video and video.get("id"):
            with contextlib.suppress(Exception):
                self.post_pinned_comment(str(video["id"]), str(pinned_comment))

    def _perform_upload(
        self,
        record: dict[str, Any],
        *,
        short_id: str,
        token: str,
        job: Any,
        queue: JobQueue,
        video_path: str,
        publish_at: str | None = None,
    ) -> dict[str, Any]:
        """Resumable-transfer the MP4 for an upload record and return the
        YouTube video resource. Shared by the immediate-upload job and the
        scheduled-publish job (ADR-021) — one protocol implementation, two
        entry points. ``publish_at`` (``YYYY-MM-DDThh:mm:ssZ``) is added to
        the insert body so YouTube itself flips the video public later.

        ``job``/``queue`` are only used for progress + cancellation; the
        scheduled path passes its own job — the resumable session URI and
        byte offsets still live on the UPLOAD record, so crash recovery is
        identical for both flows.
        """
        upload_id = str(record["id"])
        video_bytes = Path(video_path).read_bytes()
        total = len(video_bytes)

        short_repo = ShortRepository(self.db)
        short = short_repo.get(short_id)
        short_req = (short.get("requirements") or {}) if short else {}
        short_lang = (
            short_req.get("output_language")
            or short_req.get("language")
            or self.settings.yt_default_language
            or "en"
        )
        body = _build_body(record, short_lang, publish_at=publish_at)

        if record.get("resumable_uri"):
            # A persisted session URI means a previous attempt got at least
            # started: resume it (the official interrupted-upload procedure)
            # instead of restarting from zero. Retryable failures leave the
            # record at "pending" with the URI intact, so status is not the
            # resume trigger — the URI is.
            if record.get("status") != "uploading":
                self.upload_repo.set_status(upload_id, "uploading")
            uri = record["resumable_uri"]
            status = self.client.query_resumable(token, uri, total)
            if status.state == "done":
                assert status.video is not None
                return status.video
            if status.state == "not_found":
                # Session expired — start fresh.
                uri = self.client.start_resumable_upload(token, body, total)
                self.upload_repo.set_resumable(upload_id, resumable_uri=uri, total_bytes=total)
                pos = 0
            else:
                pos = status.bytes_received
        else:
            # New upload
            self.upload_repo.set_status(upload_id, "uploading")
            uri = self.client.start_resumable_upload(token, body, total)
            self.upload_repo.set_resumable(upload_id, resumable_uri=uri, total_bytes=total)
            pos = 0

        # ---- chunked transfer ----
        video = self._upload_chunk_phase(job, queue, upload_id, token, uri, video_bytes, total, pos)
        assert video is not None
        return video

    def _upload_chunk_phase(
        self,
        job: Any,
        queue: JobQueue,
        upload_id: str,
        token: str,
        uri: str,
        video_bytes: bytes,
        total: int,
        pos: int,
    ) -> dict[str, Any] | None:
        """Send chunks; persist progress after each one. Raises after
        recording the failure kind so the next attempt can resume."""
        from ..jobs.runner import JobCancelledError

        chunk_size = max(self.settings.yt_upload_chunk_bytes, 256 * 1024)
        video: dict[str, Any] | None = None
        try:
            while pos < total:
                if queue.is_cancelled(job.id):
                    raise JobCancelledError(f"upload job {job.id} cancelled at {pos}/{total}")
                chunk = video_bytes[pos : pos + chunk_size]
                result = self.client.upload_chunk(token, uri, chunk, pos, total)
                pos = max(pos, result.bytes_received)
                queue.update_progress(job.id, pos / total)
                self.upload_repo.set_bytes_sent(upload_id, pos)
                if result.done:
                    video = result.video
                    break
            if video is None:
                # File fully sent but no 2xx resource yet — ask the session.
                status = self.client.query_resumable(token, uri, total)
                if status.state == "done":
                    video = status.video
                else:
                    raise YouTubeApiError(
                        f"upload incomplete at {pos}/{total}", kind="upload_interrupted"
                    )
        except YouTubeApiError as exc:
            if exc.retryable:
                # Resume on the next attempt: session URI and bytes_sent
                # are already persisted — nothing restarts from zero.
                self.upload_repo.set_status(
                    upload_id, "pending", failure_reason=str(exc)[:300], error_kind=exc.kind
                )
            else:
                self.upload_repo.set_status(
                    upload_id, "failed", failure_reason=str(exc)[:300], error_kind=exc.kind
                )
            raise
        return video

    def _commit_upload(
        self,
        upload_id: str,
        job_id: str,
        queue: JobQueue,
        video: dict[str, Any] | None,
    ) -> None:
        yt_id = str((video.get("id") if video else None) or "")
        self.upload_repo.set_uploaded(
            upload_id,
            youtube_video_id=yt_id,
            youtube_response=_safe_response(video),
        )
        queue.complete(
            job_id,
            {
                "status": "uploaded",
                "youtube_video_id": yt_id,
            },
        )

        # Auto-cancel any active schedule for this short once upload is committed
        record = self.upload_repo.get(upload_id)
        if record and record.get("short_id"):
            with contextlib.suppress(Exception):
                active_sched = self.schedule_repo.find_active_for_short(record["short_id"])
                if active_sched:
                    self.schedule_repo.set_state(active_sched["id"], "cancelled")
                    log.info(
                        "auto-cancelled active schedule %s for short %s "
                        "after direct upload %s succeeded",
                        active_sched["id"],
                        record["short_id"],
                        upload_id,
                    )

        self._enqueue_thumbnail(upload_id)

    # ------------------------------------------------------------------
    # Worker: thumbnail
    # ------------------------------------------------------------------

    def handle_thumbnail(self, job: Any, queue: JobQueue) -> None:
        """Upload thumbnail for a completed video. Independent of video status."""
        upload_id: str = job.input["upload_id"]
        record = self.upload_repo.get(upload_id)
        if not record:
            queue.complete(job.id, {"status": "skipped", "reason": "not_found"})
            return
        thumb_status = record.get("thumbnail_status") or "none"
        if thumb_status == "uploaded":
            # Already done (duplicate/replayed job) — no second API call.
            queue.complete(job.id, {"status": "uploaded", "deduplicated": True})
            return
        if record.get("status") != "uploaded" or not record.get("youtube_video_id"):
            self._fail_thumbnail(upload_id, record, "video not yet uploaded")
            queue.complete(job.id, {"status": "skipped", "reason": "not_uploaded"})
            return

        short_repo = ShortRepository(self.db)
        short = short_repo.get(record["short_id"])
        thumb_meta = (short.get("meta") or {}).get("thumbnail") if short else {}
        if not thumb_meta or not thumb_meta.get("path"):
            self._fail_thumbnail(upload_id, record, "no thumbnail on short")
            queue.complete(job.id, {"status": "skipped", "reason": "no_thumbnail"})
            return

        thumb_path = Path(thumb_meta["path"])
        if not thumb_path.is_file():
            self._fail_thumbnail(upload_id, record, f"thumbnail file not found: {thumb_path}")
            queue.complete(job.id, {"status": "skipped", "reason": "no_thumbnail_file"})
            return

        # Follow THUMBNAIL_TRANSITIONS: none/failed → pending → uploading →
        # uploaded|failed. A crash mid-upload left us at "uploading" — the
        # thumbnails.set call is idempotent (replacing the image), so
        # continuing from "uploading" is safe.
        if thumb_status in ("none", "failed"):
            self.upload_repo.set_thumbnail_status(upload_id, "pending")
        if thumb_status != "uploading":
            self.upload_repo.set_thumbnail_status(upload_id, "uploading")
        try:
            token = self.get_access_token()
            thumb_bytes = thumb_path.read_bytes()
            self.client.set_thumbnail(token, record["youtube_video_id"], thumb_bytes)
            self.upload_repo.set_thumbnail_status(upload_id, "uploaded")
            queue.complete(job.id, {"status": "uploaded"})
        except YouTubeApiError as exc:
            self.upload_repo.set_thumbnail_status(
                upload_id, "failed", thumbnail_error=str(exc)[:300]
            )
            if exc.kind in {"auth", "token_refresh"}:
                self.conn_repo.set_disconnected()
            raise

    def _fail_thumbnail(self, upload_id: str, record: dict[str, Any], message: str) -> None:
        """Record a thumbnail failure, routing through 'pending' when the
        current state is 'none' (none → failed is not a legal transition)."""
        current = record.get("thumbnail_status") or "none"
        if current == "uploaded":
            return
        if current == "none":
            self.upload_repo.set_thumbnail_status(upload_id, "pending")
        self.upload_repo.set_thumbnail_status(upload_id, "failed", thumbnail_error=message[:300])

    def retry_thumbnail(self, upload_id: str) -> None:
        """Enqueue a new thumbnail job for an existing uploaded video."""
        record = self.upload_repo.get(upload_id)
        if not record or record.get("status") != "uploaded":
            raise ValueError("can only retry thumbnail for uploaded videos")
        job_key = f"youtube:{upload_id}:thumbnail"
        with contextlib.suppress(ValueError):
            self.queue.enqueue(
                "youtube.thumbnail",
                {"upload_id": upload_id},
                idempotency_key=job_key,
                max_attempts=2,
            )

    def _enqueue_thumbnail(self, upload_id: str) -> None:
        """Enqueue thumbnail job if short has a thumbnail."""
        record = self.upload_repo.get(upload_id)
        if not record:
            return
        short_repo = ShortRepository(self.db)
        short = short_repo.get(record["short_id"])
        if not short:
            return
        thumb_meta = (short.get("meta") or {}).get("thumbnail")
        if not thumb_meta or not thumb_meta.get("path"):
            return
        job_key = f"youtube:{upload_id}:thumbnail"
        with contextlib.suppress(ValueError):
            self.queue.enqueue(
                "youtube.thumbnail",
                {"upload_id": upload_id},
                idempotency_key=job_key,
                max_attempts=2,
            )

    # ------------------------------------------------------------------
    # Scheduling: worker entry points (called by schedule job handlers via
    # the composite runner — these are async-safe and called from the
    # worker's asyncio.to_thread wrapper in the same process as the queue).
    # ------------------------------------------------------------------

    def handle_schedule_upload(self, job: Any, queue: JobQueue) -> None:
        """Worker: pick a due schedule, upload as private+publishAt, then
        verify in the background. Shared transfer logic with handle_upload
        via _perform_upload; the only differences are the privacy/status
        and the publication lifecycle."""
        from ..jobs.runner import JobCancelledError

        schedule_id: str = job.input["schedule_id"]
        schedule = self.schedule_repo.get(schedule_id)
        if schedule is None:
            queue.fail(job.id, f"schedule {schedule_id} not found")
            return
        if schedule["state"] not in {"scheduled", "retry_wait", "processing"}:
            queue.complete(
                job.id,
                {
                    "schedule_id": schedule_id,
                    "skipped": True,
                    "reason": f"schedule already in state {schedule['state']!r}",
                },
            )
            return

        # ---- state: processing ----
        if schedule["state"] != "processing":
            try:
                self.schedule_repo.set_state(schedule_id, "processing")
            except (KeyError, ValueError) as exc:
                queue.fail(job.id, f"transition error: {exc}")
                return

        try:
            self._do_schedule_upload(schedule, job, queue)
        except JobCancelledError:
            self._recover_schedule_cancelled(schedule_id)
            raise
        except Exception as exc:
            if not self._record_schedule_error(schedule_id, exc):
                # Terminal: re-raise so the JOB is marked FAILED too.
                raise
            # Transient: schedule waits in retry_wait, the worker poller
            # re-arms it; this job attempt is done — complete cleanly.
            queue.complete(
                job.id,
                {
                    "schedule_id": schedule_id,
                    "retrying_via_scheduler": True,
                },
            )

    def _do_schedule_upload(
        self,
        schedule: dict[str, Any],
        job: Any,
        queue: JobQueue,
    ) -> None:
        """Upload the scheduled video as private with publishAt set."""
        short_repo = ShortRepository(self.db)
        short = short_repo.get(schedule["short_id"])
        if not short:
            raise ValueError(f"short {schedule['short_id']} not found")

        # Deduplication guard: verify short has not already been uploaded directly
        short_uploads = self.upload_repo.list_for_short(schedule["short_id"])
        already_uploaded = next(
            (
                u
                for u in short_uploads
                if u.get("status") == "uploaded" and u.get("youtube_video_id")
            ),
            None,
        )
        if already_uploaded:
            log.warning(
                "schedule upload %s skipped: short %s was already uploaded to YouTube as %s",
                schedule["id"],
                schedule["short_id"],
                already_uploaded["youtube_video_id"],
            )
            with contextlib.suppress(Exception):
                self.schedule_repo.set_state(schedule["id"], "cancelled")
            queue.complete(
                job.id,
                {
                    "schedule_id": schedule["id"],
                    "skipped": True,
                    "reason": ("short already uploaded directly as "
                               f"{already_uploaded['youtube_video_id']}"),
                },
            )
            return

        # Version lock: reject if the scheduled version is no longer current.
        version_meta = (short.get("meta") or {}).get("version") or {}
        current_version = version_meta.get("version_number", 1)
        if current_version != schedule["version_number"]:
            raise ValueError(
                f"schedule targets version {schedule['version_number']},"
                f" but current version is {current_version}"
            )

        # Exact-version gate (ADR-021 §Version pinning):
        # schedule is for ONE version — do NOT use is_publishable which would
        # reject because a newer version exists.  Check directly:
        # completed + approved (this exact version) + file exists + checksum ok.
        if short["status"] != "completed":
            raise UploadNotAllowed([f"pipeline status is {short['status']!r}, not completed"])
        review = get_review(short)
        if review is None:
            raise UploadNotAllowed(["no review record yet"])
        if review.status != "approved":
            raise UploadNotAllowed([f"review status is {review.status!r}, not approved"])

        video_path = short.get("output_path", "")
        _validate_video(video_path)
        current_checksum = sha256_file(Path(video_path))
        if current_checksum != schedule["video_checksum_sha256"]:
            raise UploadPreconditionError(
                "video checksum mismatch — file changed since schedule request"
            )

        token = self.get_access_token()

        now_dt = now_utc()
        scheduled_dt = parse_utc(schedule["scheduled_at_utc"])
        is_past_due = now_dt >= scheduled_dt

        # If schedule is in the future, upload as private with publishAt set.
        # If schedule is overdue (e.g. system was powered off during scheduled time),
        # upload with target privacy status and NO publishAt (YouTube rejects past publishAt).
        if is_past_due:
            upload_publish_at = None
            upload_privacy = schedule.get("privacy_status") or "public"
        else:
            upload_publish_at = schedule["scheduled_at_utc"]
            upload_privacy = "private"

        # ---- create-or-reuse upload record (idempotent per schedule) ----
        upload_record = self.upload_repo.get_by_fingerprint(
            self._schedule_upload_fingerprint(schedule)
        )
        if upload_record and upload_record["status"] == "uploaded":
            # Crash after commit, before the state flip — finish idempotently.
            self._finish_schedule_awaiting(schedule, upload_record)
            return

        if not upload_record:
            upload_record = self.upload_repo.create(
                short_id=schedule["short_id"],
                fingerprint=self._schedule_upload_fingerprint(schedule),
                title=schedule["title"],
                description=schedule["description"],
                tags=list(schedule["tags"]) if schedule["tags"] else [],
                category_id=schedule["category_id"],
                privacy_status=upload_privacy,
                self_declared_made_for_kids=schedule.get("self_declared_made_for_kids"),
                video_checksum_sha256=current_checksum,
            )
        self._bind_schedule_to_upload(schedule, upload_record)

        # ---- perform_upload with publishAt ----
        video = self._perform_upload(
            upload_record,
            short_id=schedule["short_id"],
            token=token,
            job=job,
            queue=queue,
            video_path=video_path,
            publish_at=upload_publish_at,
        )

        # ---- commit ----
        yt_id = str((video.get("id") if video else None) or "")
        self.upload_repo.set_uploaded(
            str(upload_record["id"]),
            youtube_video_id=yt_id,
            youtube_response=_safe_response(video),
        )
        committed = self.upload_repo.get(str(upload_record["id"]))
        if committed is None:  # we just wrote the row
            raise RuntimeError(f"upload record {upload_record['id']} vanished after commit")
        self._finish_schedule_awaiting(schedule, committed)

        # Post discussion/pinned comment thread if configured
        pinned_comment = (
            (short.get("meta") or {}).get("pinned_comment")
            or ((short.get("meta") or {}).get("metadata") or {}).get("pinned_comment")
            or (short.get("requirements") or {}).get("pinned_comment")
            or schedule.get("pinned_comment")
        )
        if pinned_comment and yt_id:
            with contextlib.suppress(Exception):
                self.post_pinned_comment(yt_id, str(pinned_comment))

    @staticmethod
    def _schedule_upload_fingerprint(schedule: dict[str, Any]) -> str:
        """Fingerprint for the schedule's upload record — phase-8 style
        inputs PLUS the schedule identity and scheduled instant, so each
        schedule deterministically owns exactly one upload record (and one
        YouTube video). Immutable inputs only; tokens structurally absent."""
        return stable_fingerprint(
            {
                "kind": "schedule-upload",
                "schedule_id": schedule["id"],
                "short_id": schedule["short_id"],
                "version_number": schedule["version_number"],
                "video_checksum_sha256": schedule["video_checksum_sha256"],
                "scheduled_at_utc": schedule["scheduled_at_utc"],
                "title": schedule["title"],
                "description": schedule["description"],
                "tags": list(schedule["tags"] or []),
                "category_id": schedule["category_id"],
            }
        )

    def handle_schedule_verify(self, job: Any, queue: JobQueue) -> None:
        """Worker: ONE verification of an awaiting-publish schedule against
        YouTube (videos.list, 1 quota unit).

        The schedule STAYS in ``awaiting_publish`` between checks — the
        publication state machine has no "waiting for verification" state
        because the waiting IS awaiting_publish. Re-polling is the worker
        poller's job (``due_for_verify`` throttles by ``updated_at``, bounds
        by ``verify_attempts``); this handler therefore never transitions
        back and never re-enqueues its own successor.
        """
        from ..jobs.runner import JobCancelledError

        schedule_id: str = job.input["schedule_id"]
        schedule = self.schedule_repo.get(schedule_id)
        if schedule is None or schedule["state"] != "awaiting_publish":
            queue.complete(job.id, {"schedule_id": schedule_id, "skipped": True})
            return

        if queue.is_cancelled(job.id):
            raise JobCancelledError(f"schedule verify {schedule_id} cancelled")

        vid = schedule.get("youtube_video_id")
        if not vid:
            self.schedule_repo.set_state(
                schedule_id,
                "failed",
                failure_reason="no youtube_video_id to verify",
                error_kind="unknown",
            )
            queue.complete(job.id, {"schedule_id": schedule_id, "failed": "no_video_id"})
            return

        # Not due yet (spurious/early job): verification only makes sense at
        # or after the scheduled instant — do NOT burn budget; the poller
        # re-arms this schedule when it is actually due.
        if now_utc() < parse_utc(schedule["scheduled_at_utc"]):
            queue.complete(job.id, {"schedule_id": schedule_id, "not_due_yet": True})
            return

        # One attempt consumed (also bumps updated_at → poller throttle).
        attempts = self.schedule_repo.bump_verify_attempts(schedule_id)
        max_attempts = self.settings.yt_schedule_verify_max_attempts

        try:
            token = self.get_access_token()
            status = self.client.get_video_status(token, vid)
        except YouTubeApiError as exc:
            if exc.kind in {"auth", "token_refresh"}:
                self.conn_repo.set_disconnected()
            if exc.retryable and attempts < max_attempts:
                # Stay awaiting_publish; the poller re-arms after the
                # verify interval. Record the transient error for display.
                self.schedule_repo.set_state(
                    schedule_id,
                    "awaiting_publish",
                    failure_reason=str(exc)[:300],
                    error_kind=exc.kind,
                )
                queue.complete(job.id, {"schedule_id": schedule_id, "verify_error": exc.kind})
                return
            self.schedule_repo.set_state(
                schedule_id, "failed", failure_reason=str(exc)[:300], error_kind=exc.kind
            )
            queue.complete(job.id, {"schedule_id": schedule_id, "failed": exc.kind})
            return

        if status.privacy_status == "public":
            # YouTube performed the publish itself — we only VERIFY it.
            self.schedule_repo.set_published(schedule_id)
            queue.complete(job.id, {"schedule_id": schedule_id, "published": True})
            return

        if attempts >= max_attempts:
            self.schedule_repo.set_state(
                schedule_id,
                "failed",
                failure_reason=(
                    f"video still {status.privacy_status!r} after {attempts} verification attempts"
                ),
                error_kind="unknown",
            )
            queue.complete(job.id, {"schedule_id": schedule_id, "failed": "verify_budget"})
            return

        queue.complete(job.id, {"schedule_id": schedule_id, "still_scheduled": True})

    def _finish_schedule_awaiting(
        self,
        schedule: dict[str, Any],
        upload_record: dict[str, Any],
    ) -> None:
        """Successful scheduled upload: bind the records, flip to
        ``awaiting_publish``, kick the (independent) thumbnail job.

        No verification job is enqueued here — the video must not be checked
        before its scheduled instant; the worker poller re-arms verification
        via ``due_for_verify`` (interval-throttled, attempt-bounded)."""
        self._bind_schedule_to_upload(schedule, upload_record)
        video_id = upload_record.get("youtube_video_id")
        if video_id:
            self.schedule_repo.set_video_id(schedule["id"], str(video_id))

        now_dt = now_utc()
        scheduled_dt = parse_utc(schedule["scheduled_at_utc"])
        if now_dt >= scheduled_dt:
            # Overdue catch-up upload: was uploaded directly as public, mark published
            self.schedule_repo.set_published(schedule["id"])
        else:
            self.schedule_repo.set_state(
                schedule["id"], "awaiting_publish", failure_reason=None, error_kind=None
            )
        self._enqueue_thumbnail(str(upload_record["id"]))

    def _bind_schedule_to_upload(
        self,
        schedule: dict[str, Any],
        upload_record: dict[str, Any],
    ) -> None:
        self.schedule_repo.bind_upload(
            schedule["id"],
            upload_id=str(upload_record["id"]),
            youtube_video_id=upload_record.get("youtube_video_id"),
        )

    def _recover_schedule_cancelled(self, schedule_id: str) -> None:
        with contextlib.suppress(KeyError, ValueError):
            self.schedule_repo.set_state(schedule_id, "cancelled")

    def _record_schedule_error(self, schedule_id: str, exc: BaseException) -> bool:
        """Record a schedule failure. Returns True for TRANSIENT failures
        (retryable YouTube errors): the schedule waits in ``retry_wait`` and
        the worker poller re-arms it — the job attempt itself is finished.
        False for terminal failures (recorded as ``failed``); the caller
        re-raises so the job row also shows FAILED."""
        kind: str | None = None
        if isinstance(exc, YouTubeApiError):
            kind = exc.kind
        elif isinstance(exc, UploadNotAllowed):
            kind = "permission"
        elif isinstance(exc, UploadPreconditionError):
            kind = "invalid_metadata"
        retryable = isinstance(exc, YouTubeApiError) and exc.retryable
        self.schedule_repo.set_state(
            schedule_id,
            "retry_wait" if retryable else "failed",
            failure_reason=str(exc)[:300],
            error_kind=kind,
        )
        return retryable


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _validate_video(video_path: str) -> None:
    """Raise UploadPreconditionError if video is missing/invalid."""
    if not video_path:
        raise UploadPreconditionError("output path not set on short")
    p = Path(video_path)
    if not p.is_file():
        raise UploadPreconditionError(f"output file not found: {video_path}")
    size = p.stat().st_size
    if size == 0:
        raise UploadPreconditionError("output file is empty")
    with p.open("rb") as f:
        header = f.read(FTYP_CHECK_BYTES)
    if len(header) < 8:
        raise UploadPreconditionError("output file too small to be MP4")
    if header[4:8] != b"ftyp":
        raise UploadPreconditionError("output file is not a valid MP4 (missing ftyp box)")


def _build_body(
    record: dict[str, Any],
    default_language: str = "en",
    *,
    publish_at: str | None = None,
) -> dict[str, Any]:
    tags = record.get("tags", [])
    if isinstance(tags, list):
        tags = tuple(tags)
    meta = UploadMetadata(
        title=record.get("title", "Untitled"),
        description=record.get("description", ""),
        tags=tuple(tags),
        category_id=record.get("category_id", "22"),
        privacy_status=record.get("privacy_status", "private"),
        self_declared_made_for_kids=record.get("self_declared_made_for_kids"),
    )
    body = meta.api_body(default_language=default_language)
    if publish_at:
        # Official videos.insert supports ``status.publishAt`` — but ONLY
        # together with privacyStatus=private (docs); the scheduled-publish
        # path always creates its upload record as private.
        body["status"]["publishAt"] = publish_at
    return body


def _safe_response(video: dict[str, Any] | None) -> dict[str, Any]:
    """Strip tokens/secrets from the YouTube video resource before storing."""
    if not video or not isinstance(video, dict):
        return {}
    return {
        k: v
        for k, v in video.items()
        if k
        in {
            "kind",
            "id",
            "etag",
            "snippet",
            "status",
            "contentDetails",
            "statistics",
        }
    }


def _iso_offset(*, seconds: int) -> str:
    dt = datetime.datetime.now(datetime.UTC) + datetime.timedelta(seconds=seconds)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_ts(ts: str) -> float:
    try:
        return datetime.datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").timestamp()
    except (ValueError, TypeError):
        return 0.0
