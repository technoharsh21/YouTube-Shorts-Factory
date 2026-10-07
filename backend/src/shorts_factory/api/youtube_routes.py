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
    UploadNotAllowed,
    UploadPreconditionError,
    YouTubeApiError,
    YouTubeUploadService,
)
from ..youtube.keystore import TokenKeyStore
from ..youtube.model import PrivacyStatus, UploadMetadata

_youtube: YouTubeUploadService | None = None


def _yt_service() -> YouTubeUploadService:
    if _youtube is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="YouTube service not initialised")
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
        keystore=TokenKeyStore(
            settings, settings.resolved_db_path().parent / "secrets"),
    )


# ---------------------------------------------------------------------------
# Connection
# ---------------------------------------------------------------------------

_yt_conn = APIRouter(prefix="/youtube", tags=["youtube"])


@_yt_conn.get("/status")
def youtube_status() -> dict[str, Any]:
    """Connected/disconnected state. No token material in response."""
    svc = _yt_service()
    conn = svc.get_connection()
    return conn if conn else {"status": "disconnected"}


@_yt_conn.get("/connect")
def youtube_connect() -> dict[str, Any]:
    """Return the Google consent URL for the frontend to redirect to."""
    svc = _yt_service()
    url = svc.connect_url()
    return {"auth_url": url}


@_yt_conn.get("/callback")
def youtube_callback(
    code: str,
    state: str,
) -> RedirectResponse:
    """Handle Google's redirect after consent. Tokens never leave the server.
    Redirects to the web UI with ?result=ok or ?result=error."""
    svc = _yt_service()
    web_url = svc.settings.yt_web_url
    try:
        svc.complete_connect(code, state)
        return RedirectResponse(
            f"{web_url}/settings?youtube=ok#youtube",
            status_code=status.HTTP_302_FOUND)
    except YouTubeApiError as exc:
        return RedirectResponse(
            f"{web_url}/settings?youtube=error&reason="
            f"{_safe_reason(str(exc))}#youtube",
            status_code=status.HTTP_302_FOUND)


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
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="not connected")
    return {
        "channel_id": conn.get("channel_id"),
        "channel_title": conn.get("channel_title"),
        "channel_thumbnail_url": conn.get("channel_thumbnail_url"),
        "connected_at": conn.get("connected_at"),
    }


# ---------------------------------------------------------------------------
# Uploads
# ---------------------------------------------------------------------------

_short_yt = APIRouter(prefix="/shorts/{short_id}/youtube", tags=["youtube"])


@_short_yt.post("/upload")
def youtube_upload(
    short_id: str,
    title: str | None = None,
    description: str = "",
    tags: str = "",
    category_id: str | None = None,
    privacy_status: PrivacyStatus | None = None,
    self_declared_made_for_kids: bool | None = None,
) -> dict[str, Any]:
    """Initiate a YouTube upload for an approved short.

    Returns immediately with upload_id and status. The actual upload runs
    asynchronously in the worker.

    Raises 409 + reasons if the short is not publishable.
    Raises 400 if metadata is invalid.
    """
    svc = _yt_service()

    # Determine defaults from existing metadata
    short_repo = ShortRepository(svc.db)
    short = short_repo.get(short_id)
    if not short:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"short {short_id} not found")

    meta = (short.get("meta") or {})

    # Build metadata
    final_title = (
        title
        if title
        else (meta.get("title") or (meta.get("script") or {}).get("hook", "") or "Short").strip()
    )
    final_description = (
        description
        if description
        else (meta.get("description") or "")
    )
    final_tags = [
        t.strip()
        for t in tags.split(",")
        if t.strip()
    ] if tags else list(meta.get("tags") or [])

    try:
        metadata = UploadMetadata(
            title=final_title,
            description=final_description,
            tags=tuple(final_tags),
            category_id=category_id or svc.settings.yt_default_category_id,
            privacy_status=privacy_status or svc.settings.yt_default_privacy,
            self_declared_made_for_kids=self_declared_made_for_kids,
        )
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc)) from exc

    try:
        return svc.request_upload(
            short_id,
            metadata,
            self_declared_made_for_kids=self_declared_made_for_kids,
        )
    except UploadNotAllowed as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "not_publishable", "reasons": exc.reasons}) from exc
    except UploadPreconditionError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc)) from exc


@_short_yt.get("/uploads")
def list_uploads(short_id: str) -> list[dict[str, Any]]:
    """All upload records for one short, newest first."""
    svc = _yt_service()
    short_repo = ShortRepository(svc.db)
    if not short_repo.get(short_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"short {short_id} not found")
    records = svc.upload_repo.list_for_short(short_id)
    return [_serialize_upload(r) for r in records]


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
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"upload {upload_id} not found")
    return _serialize_upload(record)


@_yt_uploads.post("/{upload_id}/retry-thumbnail")
def retry_thumbnail(upload_id: str) -> dict[str, Any]:
    """Retry thumbnail upload for an existing video."""
    svc = _yt_service()
    try:
        svc.retry_thumbnail(upload_id)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc)) from exc
    return {"status": "enqueued"}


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
    cleaned = re.sub(r"(?i)bearer\s+\S+|[A-Za-z0-9._-]{30,}", "[redacted]",
                     msg)
    return urllib.parse.quote(cleaned[:100])


# Export the two sub-routers for inclusion in the main router.
__all__ = ["_yt_conn", "_short_yt", "_yt_uploads", "init_youtube_service"]
