"""YouTube OAuth + upload API routes (Phase 8, ADR-020 §8).

All routes live under /youtube/ (connection) and /shorts/{id}/youtube/
(uploads). Tokens never appear in any response body or log line.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, status
from fastapi.responses import RedirectResponse

from ..config import Settings
from ..db.database import Database
from ..db.repos import ShortRepository, YouTubeConnectionRepository, YouTubeUploadRepository
from ..jobs.queue import JobQueue
from ..youtube import (
    ScheduleConflictError,
    UploadNotAllowed,
    UploadPreconditionError,
    YouTubeApiError,
    YouTubeUploadService,
)
from ..youtube.keystore import TokenKeyStore
from ..youtube.metadata_builder import build_youtube_upload_metadata
from ..youtube.model import PrivacyStatus
from .schemas import (
    YouTubeAddToPlaylistRequest,
    YouTubeCommentCreate,
    YouTubeScheduleCreate,
    YouTubeScheduleCreateResponse,
    YouTubeScheduleResponse,
    YouTubeUploadCreate,
)

_youtube: YouTubeUploadService | None = None


def _yt_service() -> YouTubeUploadService:
    if _youtube is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="YouTube service not initialised",
        )
    return _youtube


def init_youtube_service(
    db: Database,
    queue: JobQueue,
    settings: Settings,
) -> None:
    """Called once from the API lifespan after the queue is created."""
    global _youtube
    from ..youtube.fake import make_youtube_client

    YouTubeConnectionRepository(db).ensure_singleton()
    _youtube = YouTubeUploadService(
        db=db,
        queue=queue,
        settings=settings,
        client=make_youtube_client(settings),
        upload_repo=YouTubeUploadRepository(db),
        conn_repo=YouTubeConnectionRepository(db),
        keystore=TokenKeyStore(settings, settings.resolved_db_path().parent / "secrets"),
    )


# ---------------------------------------------------------------------------
# Connection
# ---------------------------------------------------------------------------

_yt_conn = APIRouter(prefix="/youtube", tags=["youtube"])


@_yt_conn.get("/status")
def youtube_status() -> dict[str, Any]:
    """Connected/disconnected state + which client is wired.

    ``client_mode`` is honesty-critical: ``fake`` means NOTHING reaches
    YouTube (in-package simulator), ``google`` is the real Data API. A
    'connected' state under ``fake`` proves only the simulator accepted
    the flow. No token material in any response."""
    svc = _yt_service()
    conn = svc.get_connection()
    mode = svc.settings.yt_client
    if conn:
        return {**conn, "client_mode": mode}
    return {"status": "disconnected", "client_mode": mode}


@_yt_conn.get("/connect")
def youtube_connect() -> dict[str, Any]:
    """Return the Google consent URL for the frontend to redirect to."""
    svc = _yt_service()
    url = svc.connect_url()
    return {"auth_url": url}


@_yt_conn.get("/callback")
def youtube_callback(
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
) -> RedirectResponse:
    """Handle Google's redirect after consent. Tokens never leave the server.
    Redirects to the web UI with ?result=ok or ?result=error."""
    svc = _yt_service()
    web_url = svc.settings.yt_web_url
    if error:
        return RedirectResponse(
            f"{web_url}/youtube?youtube=error&reason={_safe_reason(error)}",
            status_code=status.HTTP_302_FOUND,
        )
    if not code or not state:
        return RedirectResponse(
            f"{web_url}/youtube?youtube=error&reason=missing_code_or_state",
            status_code=status.HTTP_302_FOUND,
        )
    try:
        svc.complete_connect(code, state)
        return RedirectResponse(f"{web_url}/youtube?youtube=ok", status_code=status.HTTP_302_FOUND)
    except YouTubeApiError as exc:
        return RedirectResponse(
            f"{web_url}/youtube?youtube=error&reason={_safe_reason(str(exc))}",
            status_code=status.HTTP_302_FOUND,
        )
    except Exception as exc:
        return RedirectResponse(
            f"{web_url}/youtube?youtube=error&reason={_safe_reason(str(exc))}",
            status_code=status.HTTP_302_FOUND,
        )


@_yt_conn.post("/disconnect")
def youtube_disconnect() -> dict[str, Any]:
    """Revoke tokens and clear connection. Idempotent."""
    svc = _yt_service()
    svc.disconnect()
    return {"status": "disconnected"}


@_yt_conn.get("/channel")
def youtube_channel() -> dict[str, Any]:
    """Channel info only when connected."""
    svc = _yt_service()
    conn = svc.get_connection()
    if not conn:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="not connected")
    return {
        "channel_id": conn.get("channel_id"),
        "channel_title": conn.get("channel_title"),
        "channel_thumbnail_url": conn.get("channel_thumbnail_url"),
        "connected_at": conn.get("connected_at"),
    }


@_yt_conn.get("/playlists")
def youtube_playlists() -> list[dict[str, Any]]:
    """Return authenticated channel's YouTube playlists."""
    svc = _yt_service()
    try:
        return svc.list_playlists()
    except YouTubeApiError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


# ---------------------------------------------------------------------------
# Uploads
# ---------------------------------------------------------------------------

_short_yt = APIRouter(prefix="/shorts/{short_id}/youtube", tags=["youtube"])


@_short_yt.post("/add-to-playlist")
def youtube_add_to_playlist(
    short_id: str,
    body: YouTubeAddToPlaylistRequest | None = None,
    playlist_id: str | None = None,
) -> dict[str, Any]:
    """Add an already uploaded Short to a YouTube playlist."""
    svc = _yt_service()
    target_playlist_id = (body.playlist_id if body else None) or playlist_id
    if not target_playlist_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="playlist_id is required"
        )
    uploads = svc.upload_repo.list_for_short(short_id)
    uploaded = next(
        (u for u in uploads if u.get("status") == "uploaded" and u.get("youtube_video_id")), None
    )
    if not uploaded:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Short has not been uploaded to YouTube yet (upload first).",
        )
    try:
        res = svc.add_to_playlist(uploaded["youtube_video_id"], target_playlist_id)
        return {
            "status": "added",
            "video_id": uploaded["youtube_video_id"],
            "playlist_id": target_playlist_id,
            "result": res,
        }
    except YouTubeApiError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@_short_yt.post("/upload")
def youtube_upload(
    short_id: str,
    body: YouTubeUploadCreate | None = None,
    title: str | None = None,
    description: str = "",
    tags: str = "",
    category_id: str | None = None,
    privacy_status: PrivacyStatus | None = None,
    self_declared_made_for_kids: bool | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """Initiate a YouTube upload for an approved short.

    Returns immediately with upload_id and status. The actual upload runs
    asynchronously in the worker.

    Raises 409 + reasons if the short is not publishable.
    Raises 400 if metadata is invalid.
    """
    svc = _yt_service()

    short_repo = ShortRepository(svc.db)
    short = short_repo.get(short_id)
    if not short:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=f"short {short_id} not found"
        )

    short.get("meta") or {}
    short.get("requirements") or {}

    # Extract inputs from JSON body or query params
    in_title = body.title if body and body.title is not None else title
    in_description = body.description if body and body.description is not None else description
    in_tags = body.tags if body and body.tags is not None else tags
    in_cat = body.category_id if body and body.category_id is not None else category_id
    in_privacy = body.privacy_status if body and body.privacy_status is not None else privacy_status
    in_mfk = (
        body.self_declared_made_for_kids
        if body and body.self_declared_made_for_kids is not None
        else self_declared_made_for_kids
    )
    in_pinned = body.pinned_comment if body and body.pinned_comment is not None else None
    in_force = body.force if body and body.force is not None else force

    try:
        metadata = build_youtube_upload_metadata(
            svc.db,
            short,
            override_title=in_title,
            override_description=in_description,
            override_tags=in_tags,
            category_id=in_cat or svc.settings.yt_default_category_id,
            privacy_status=in_privacy or svc.settings.yt_default_privacy,
            self_declared_made_for_kids=in_mfk,
            override_pinned_comment=in_pinned,
        )
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    in_playlist = body.playlist_id if body and body.playlist_id is not None else None

    try:
        return svc.request_upload(
            short_id,
            metadata,
            self_declared_made_for_kids=in_mfk,
            playlist_id=in_playlist,
            force=in_force,
        )
    except UploadNotAllowed as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "not_publishable", "reasons": exc.reasons},
        ) from exc
    except UploadPreconditionError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@_short_yt.get("/uploads")
def list_uploads(short_id: str) -> list[dict[str, Any]]:
    """All upload records for one short, newest first."""
    svc = _yt_service()
    short_repo = ShortRepository(svc.db)
    if not short_repo.get(short_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=f"short {short_id} not found"
        )
    records = svc.upload_repo.list_for_short(short_id)
    return [_serialize_upload(r) for r in records]


@_short_yt.post("/comment")
def post_youtube_comment(short_id: str, body: YouTubeCommentCreate) -> dict[str, Any]:
    """Post a discussion / pinned comment thread on this short's active YouTube video."""
    svc = _yt_service()
    uploads = svc.upload_repo.list_for_short(short_id)
    uploaded = next(
        (u for u in uploads if u.get("status") == "uploaded" and u.get("youtube_video_id")), None
    )
    if not uploaded or not uploaded.get("youtube_video_id"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Short has not been uploaded to YouTube yet",
        )
    try:
        res = svc.post_pinned_comment(str(uploaded["youtube_video_id"]), body.text)
        return {"ok": True, "comment": res}
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Failed to post comment to YouTube: {exc}",
        ) from exc


@_short_yt.post("/sync")
def sync_short_youtube(short_id: str) -> list[dict[str, Any]]:
    """Verify live YouTube uploads and record remotely deleted videos locally."""
    svc = _yt_service()
    uploads = svc.upload_repo.list_for_short(short_id)
    synced = []
    for u in uploads:
        try:
            res = svc.sync_upload_status(u["id"])
            synced.append(_serialize_upload(res))
        except Exception:
            synced.append(_serialize_upload(u))
    return synced


# ---------------------------------------------------------------------------
# Upload detail
# ---------------------------------------------------------------------------

_yt_uploads = APIRouter(prefix="/youtube/uploads", tags=["youtube"])


@_yt_uploads.get("/{upload_id}")
def get_upload(upload_id: str) -> dict[str, Any]:
    """Full upload record."""
    svc = _yt_service()
    record = svc.upload_repo.get(upload_id)
    if not record:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=f"upload {upload_id} not found"
        )
    return _serialize_upload(record)


@_yt_uploads.post("/{upload_id}/retry-thumbnail")
def retry_thumbnail(upload_id: str) -> dict[str, Any]:
    """Retry thumbnail upload for an existing video."""
    svc = _yt_service()
    try:
        svc.retry_thumbnail(upload_id)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return {"status": "enqueued"}


@_yt_uploads.post("/{upload_id}/sync")
def sync_upload(upload_id: str) -> dict[str, Any]:
    """Verify live YouTube status for an upload. If deleted on YouTube, update local DB."""
    svc = _yt_service()
    try:
        updated = svc.sync_upload_status(upload_id)
        return _serialize_upload(updated)
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY, detail=f"Failed to check YouTube status: {exc}"
        ) from exc


# ---------------------------------------------------------------------------
# Scheduling (Phase 9, ADR-021)
# ---------------------------------------------------------------------------


@_short_yt.post("/schedule", response_model=YouTubeScheduleCreateResponse)
def youtube_schedule(short_id: str, body: YouTubeScheduleCreate) -> YouTubeScheduleCreateResponse:
    """Schedule a future public release of the CURRENT approved version.

    The exact approved version is validated SERVER-SIDE (``is_publishable``
    inside the service) — the frontend's opinion is never consulted. The
    schedule pins (short id, version, checksum); creating a newer version
    later never silently replaces it.
    """
    svc = _yt_service()
    short_repo = ShortRepository(svc.db)
    short = short_repo.get(short_id)
    if not short:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=f"short {short_id} not found"
        )

    try:
        metadata = build_youtube_upload_metadata(
            svc.db,
            short,
            override_title=body.title,
            override_description=body.description,
            override_tags=body.tags,
            category_id=body.category_id or svc.settings.yt_default_category_id,
            privacy_status="public",  # enforced by the service too
            self_declared_made_for_kids=body.self_declared_made_for_kids,
            override_pinned_comment=body.pinned_comment,
        )
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    try:
        result = svc.request_schedule(
            short_id, metadata, date_str=body.date, time_str=body.time, timezone=body.timezone
        )
    except UploadNotAllowed as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "not_publishable", "reasons": exc.reasons},
        ) from exc
    except ScheduleConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except UploadPreconditionError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except ValueError as exc:
        # Bad timezone / bad wall-clock / not-far-enough-future input.
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return YouTubeScheduleCreateResponse.model_validate(result)


@_short_yt.get("/schedules", response_model=list[YouTubeScheduleResponse])
def list_schedules(short_id: str) -> list[YouTubeScheduleResponse]:
    """All schedules for one short (any state), newest last."""
    svc = _yt_service()
    short_repo = ShortRepository(svc.db)
    if not short_repo.get(short_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=f"short {short_id} not found"
        )
    return [
        YouTubeScheduleResponse.model_validate(s)
        for s in svc.schedule_repo.list_for_short(short_id)
    ]


# ---------------------------------------------------------------------------
# Schedule detail
# ---------------------------------------------------------------------------

_yt_schedules = APIRouter(prefix="/youtube/schedules", tags=["youtube"])


@_yt_schedules.get("/{schedule_id}", response_model=YouTubeScheduleResponse)
def get_schedule(schedule_id: str) -> YouTubeScheduleResponse:
    svc = _yt_service()
    schedule = svc.schedule_repo.get(schedule_id)
    if schedule is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=f"schedule {schedule_id} not found"
        )
    return YouTubeScheduleResponse.model_validate(schedule)


@_yt_schedules.post("/{schedule_id}/cancel", response_model=YouTubeScheduleResponse)
def cancel_schedule(schedule_id: str) -> YouTubeScheduleResponse:
    """Cancel locally AND revoke the scheduled time on YouTube when the
    video is already waiting there. Never deletes local records."""
    svc = _yt_service()
    try:
        result = svc.cancel_schedule(schedule_id)
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ScheduleConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return YouTubeScheduleResponse.model_validate(result)


@_yt_schedules.post("/{schedule_id}/pause", response_model=YouTubeScheduleResponse)
def pause_schedule(schedule_id: str) -> YouTubeScheduleResponse:
    """Pause a scheduled upload locally so it is not processed while paused."""
    svc = _yt_service()
    try:
        result = svc.pause_schedule(schedule_id)
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ScheduleConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return YouTubeScheduleResponse.model_validate(result)


@_yt_schedules.post("/{schedule_id}/resume", response_model=YouTubeScheduleResponse)
def resume_schedule(schedule_id: str) -> YouTubeScheduleResponse:
    """Resume a paused upload so it will be worked when due."""
    svc = _yt_service()
    try:
        result = svc.resume_schedule(schedule_id)
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ScheduleConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return YouTubeScheduleResponse.model_validate(result)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _serialize_upload(record: dict[str, Any]) -> dict[str, Any]:
    """Serialize upload record for API response. Never includes tokens."""
    return {
        "id": record["id"],
        "short_id": record["short_id"],
        "status": record["status"],
        "youtube_video_id": record.get("youtube_video_id"),
        "title": record.get("title"),
        "description": record.get("description"),
        "tags": record.get("tags"),
        "category_id": record.get("category_id"),
        "privacy_status": record.get("privacy_status"),
        "failure_reason": record.get("failure_reason"),
        "error_kind": record.get("error_kind"),
        "thumbnail_status": record.get("thumbnail_status"),
        "thumbnail_error": record.get("thumbnail_error"),
        "created_at": record.get("created_at"),
        "updated_at": record.get("updated_at"),
        "youtube_response": record.get("youtube_response"),
    }


def _safe_reason(msg: str) -> str:
    """Strip anything token-shaped, truncate, and percent-encode before it
    can be embedded in a redirect URL (spec §3: no tokens in URLs)."""
    import re
    import urllib.parse

    cleaned = re.sub(r"(?i)bearer\s+\S+|[A-Za-z0-9._-]{30,}", "[redacted]", msg)
    return urllib.parse.quote(cleaned[:100])


# Export the two sub-routers for inclusion in the main router.
__all__ = ["_yt_conn", "_short_yt", "_yt_uploads", "_yt_schedules", "init_youtube_service"]
