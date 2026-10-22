"""YouTube Data API v3 HTTP client using stdlib only (ADR-020 §4).

Official endpoints (developers.google.com/youtube/v3/docs/videos/insert,
.../upload/video-upload, .../docs/thumbnails/set):

- upload base:  https://www.googleapis.com/upload/youtube/v3
- resumable:    POST {upload}/videos?uploadType=resumable&part=snippet,status
                → 200 + ``Location:`` session URI
- chunks:       PUT <session URI>, ``Content-Range: bytes S-E/TOTAL``;
                308 = partial (``Range: bytes=0-N``), 200/201 = video JSON
- resume query: PUT <session URI> empty body, ``Content-Range: bytes */TOTAL``
- thumbnail:    POST {upload}/thumbnails/{videoId}?uploadType=media
                (Content-Type: image/jpeg) — needs the force-ssl scope
- channels:     GET https://www.googleapis.com/youtube/v3/channels
                ?part=snippet&mine=true

urllib raises HTTPError for the 308 Intermediate Response, so the raw
helper treats 308 as a successful protocol step, not an exception.

No SDK, no google-auth — stdlib urllib only (same provider pattern as
``ai.providers``). The access token is passed per call by the caller
(service layer) and is NEVER stored on this object, never logged, and
never appears in an error message (``sanitize_error_message`` guards
server-derived text).
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from email.message import Message
from typing import Any, Literal, Protocol

from .errors import ErrorKind, YouTubeApiError, sanitize_error_message
from .oauth import TokenSet

API_BASE = "https://www.googleapis.com/youtube/v3"
UPLOAD_BASE = "https://www.googleapis.com/upload/youtube/v3"
HTTP_TIMEOUT_S = 120.0
USER_AGENT = "ssf-backend/1.0"
#: Resumable-protocol chunk sizes must be multiples of 256 KiB.
CHUNK_MULTIPLE = 256 * 1024

_RANGE_RE = re.compile(r"bytes=0-(\d+)")


@dataclass(frozen=True)
class ChannelInfo:
    channel_id: str
    title: str
    thumbnail_url: str | None = None


@dataclass(frozen=True)
class ChunkResult:
    """Outcome of one chunk PUT. ``done`` True → video resource returned."""

    done: bool
    bytes_received: int
    video: dict[str, Any] | None = None


@dataclass(frozen=True)
class ResumableStatus:
    """Answer to "where is the session?" for crash recovery."""

    state: Literal["uploading", "done", "not_found"]
    bytes_received: int
    video: dict[str, Any] | None = None


@dataclass(frozen=True)
class ThumbnailResult:
    video_id: str
    thumbnail_url: str | None = None


@dataclass(frozen=True)
class VideoStatus:
    """The ``status`` part of a video resource (videos.list, 1 quota unit).

    ``upload_status`` values are documented as deleted|failed|processed|
    rejected|uploaded (there is no 'processing' uploadStatus — processing
    lives in processingDetails). We only need enough to verify publication.
    """

    privacy_status: str
    publish_at: str | None = None
    upload_status: str = ""


class YouTubeClient(Protocol):
    """The HTTP layer behind the upload service. ``FakeYouTubeClient``
    (``fake.py``) implements the same protocol so no test ever talks to
    Google. ``access_token`` is an explicit argument on every call — the
    client holds no credentials between calls."""

    def exchange_code(self, code: str, redirect_uri: str) -> TokenSet: ...

    def refresh(self, refresh_token: str) -> TokenSet: ...

    def revoke(self, token: str) -> None: ...

    def list_my_channel(self, access_token: str) -> ChannelInfo: ...

    def start_resumable_upload(
        self, access_token: str, body: dict[str, Any], total_bytes: int
    ) -> str: ...

    def upload_chunk(
        self,
        access_token: str,
        session_uri: str,
        data: bytes,
        start: int,
        total: int,
    ) -> ChunkResult: ...

    def query_resumable(
        self, access_token: str, session_uri: str, total_bytes: int
    ) -> ResumableStatus: ...

    def set_thumbnail(
        self, access_token: str, video_id: str, image_bytes: bytes
    ) -> ThumbnailResult: ...

    def update_status(
        self,
        access_token: str,
        video_id: str,
        *,
        privacy_status: str,
        publish_at: str | None = None,
    ) -> VideoStatus:
        """``videos.update`` with ``part=status`` (50 quota units).

        Official semantics: ``publishAt`` may only be set while
        ``privacyStatus`` is ``private`` (and the video was never published);
        OMITTING ``publish_at`` clears any existing scheduled time (documented
        update semantics: a property absent from the request body is deleted).
        ``privacy_status`` is always sent — omitting it would revert the video
        to the account's default privacy.
        """
        ...

    def get_video_status(self, access_token: str, video_id: str) -> VideoStatus:
        """``videos.list part=status&id=…`` (1 quota unit) — used to VERIFY
        that YouTube itself published a scheduled video."""
        ...

    def list_my_playlists(self, access_token: str) -> list[dict[str, Any]]:
        """List authenticated user's YouTube playlists."""
        ...

    def add_video_to_playlist(
        self, access_token: str, video_id: str, playlist_id: str
    ) -> dict[str, Any]:
        """Add a video to a specific playlist."""
        ...

    def post_comment_thread(self, access_token: str, video_id: str, text: str) -> dict[str, Any]:
        """Insert a top-level comment via commentThreads.insert (50 quota units)."""
        ...


def _redact_url(url: str) -> str:
    """Strip query/fragment — session URIs carry a private upload id and
    OAuth redirects can carry codes; neither belongs in a log."""
    parsed = urllib.parse.urlparse(url)
    return f"{parsed.scheme}://{parsed.netloc}{parsed.path}"


def _classify_http_error(
    exc: urllib.error.HTTPError,
) -> tuple[ErrorKind, str]:
    """Map an HTTP error to a retry-policy kind with a secret-free detail."""
    detail = ""
    try:
        raw = exc.read().decode("utf-8", "replace")
        data = json.loads(raw) if raw.lstrip().startswith(("{", "[")) else {}
        err = data.get("error") if isinstance(data, dict) else None
        if isinstance(err, dict):
            detail = str(err.get("message") or err.get("status") or err)
        else:
            detail = raw
    except (OSError, ValueError):
        pass
    detail = sanitize_error_message(detail, limit=300)
    code = exc.code
    if code == 400:
        return "invalid_metadata", detail or "metadata rejected"
    if code == 401:
        return "auth", "access token rejected"
    if code == 403:
        if "quota" in detail.lower() or "rate limit" in detail.lower():
            return "quota", "quota exceeded or rate limited"
        return "permission", detail or "permission denied"
    if code == 404:
        return "invalid_metadata", "resource not found"
    if 500 <= code < 600:
        return "youtube_server", f"YouTube server error {code}"
    return "unknown", detail or f"HTTP {code}"


class GoogleYouTubeClient:
    """Production client. Constructor holds only OAuth CLIENT identity
    (id/secret) needed for token exchange/refresh — access tokens are
    per-call arguments and are never kept as attributes."""

    def __init__(
        self,
        client_id: str,
        client_secret: str | None = None,
    ) -> None:
        self._client_id = client_id
        self._client_secret = client_secret

    # ---- OAuth (delegates to the pure functions in oauth.py) ----

    def exchange_code(self, code: str, redirect_uri: str) -> TokenSet:
        from . import oauth

        return oauth.exchange_code(
            client_id=self._client_id,
            client_secret=self._client_secret,
            code=code,
            redirect_uri=redirect_uri,
        )

    def refresh(self, refresh_token: str) -> TokenSet:
        from . import oauth

        return oauth.refresh(
            client_id=self._client_id,
            client_secret=self._client_secret,
            refresh_token=refresh_token,
        )

    def revoke(self, token: str) -> None:
        from . import oauth

        oauth.revoke(token)

    # ---- raw HTTP ----

    def _raw(
        self,
        url: str,
        *,
        method: str,
        headers: dict[str, str],
        body: bytes | None = None,
        ok_extra: frozenset[int] = frozenset(),
    ) -> tuple[int, Message, bytes]:
        """One request; returns (status, headers, payload).

        308 is the resumable protocol's "keep going" signal — urllib raises
        it as HTTPError, so we catch and return it as a normal status.
        ``ok_extra`` adds per-endpoint acceptable codes.
        """
        req = urllib.request.Request(url, data=body, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT_S) as resp:
                return resp.status, resp.headers, resp.read()
        except urllib.error.HTTPError as exc:
            if exc.code == 308 or exc.code in ok_extra:
                return exc.code, exc.headers, exc.read()
            kind, detail = _classify_http_error(exc)
            raise YouTubeApiError(
                f"YouTube API {exc.code} {_redact_url(exc.url)}: {detail}", kind=kind
            ) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise YouTubeApiError(
                f"network error calling {_redact_url(url)}:"
                f" {type(exc).__name__}:"
                f" {sanitize_error_message(str(exc))}",
                kind="network",
            ) from exc

    @staticmethod
    def _auth_headers(access_token: str) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {access_token}",
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
        }

    # ---- API calls ----

    def list_my_channel(self, access_token: str) -> ChannelInfo:
        headers = self._auth_headers(access_token)
        status, _, payload = self._raw(
            f"{API_BASE}/channels?part=snippet&mine=true", method="GET", headers=headers
        )
        data = json.loads(payload.decode("utf-8")) if payload else {}
        items = data.get("items") or []
        if not items:
            raise YouTubeApiError(
                "No YouTube channel found for this Google account. Please open youtube.com "
                "and create a channel first, then reconnect.",
                kind="permission",
            )
        first = items[0]
        snippet = first.get("snippet", {})
        thumbs = snippet.get("thumbnails") or {}
        default = thumbs.get("default") or {}
        return ChannelInfo(
            channel_id=str(first.get("id", "")),
            title=str(snippet.get("title", "")),
            thumbnail_url=default.get("url"),
        )

    def start_resumable_upload(
        self, access_token: str, body: dict[str, Any], total_bytes: int
    ) -> str:
        headers = self._auth_headers(access_token)
        headers["Content-Type"] = "application/json; charset=UTF-8"
        headers["X-Upload-Content-Type"] = "video/mp4"
        headers["X-Upload-Content-Length"] = str(total_bytes)
        payload = json.dumps(body).encode("utf-8")
        status, resp_headers, _ = self._raw(
            f"{UPLOAD_BASE}/videos?uploadType=resumable&part=snippet,status",
            method="POST",
            headers=headers,
            body=payload,
            ok_extra=frozenset({200}),
        )
        location = resp_headers.get("Location")
        if status != 200 or not location:
            raise YouTubeApiError(
                "resumable session start returned no Location header", kind="youtube_server"
            )
        return str(location)

    def upload_chunk(
        self,
        access_token: str,
        session_uri: str,
        data: bytes,
        start: int,
        total: int,
    ) -> ChunkResult:
        headers = self._auth_headers(access_token)
        headers["Content-Type"] = "application/octet-stream"
        end = start + len(data) - 1
        headers["Content-Range"] = f"bytes {start}-{end}/{total}"
        status, resp_headers, payload = self._raw(
            session_uri,
            method="PUT",
            headers=headers,
            body=data,
            ok_extra=frozenset({200, 201, 308}),
        )
        if status in (200, 201):
            video = json.loads(payload.decode("utf-8")) if payload else {}
            return ChunkResult(done=True, bytes_received=total, video=video)
        if status == 308:
            return ChunkResult(
                done=False, bytes_received=_range_end(resp_headers.get("Range")), video=None
            )
        # Unreachable via _raw, but keep the shape honest.
        raise YouTubeApiError(
            f"unexpected status {status} on chunk upload", kind="upload_interrupted"
        )

    def query_resumable(
        self, access_token: str, session_uri: str, total_bytes: int
    ) -> ResumableStatus:
        """Ask the session URI "how much do you have?" without sending
        content (official resume step after an interrupted upload)."""
        headers = self._auth_headers(access_token)
        headers["Content-Range"] = f"bytes */{total_bytes}"
        status, resp_headers, payload = self._raw(
            session_uri,
            method="PUT",
            headers=headers,
            body=b"",
            ok_extra=frozenset({200, 201, 304, 308}),
        )
        if status in (200, 201):
            video = json.loads(payload.decode("utf-8")) if payload else {}
            return ResumableStatus(state="done", bytes_received=total_bytes, video=video)
        if status in (304, 308):
            return ResumableStatus(
                state="uploading", bytes_received=_range_end(resp_headers.get("Range")), video=None
            )
        raise YouTubeApiError(
            f"unexpected status {status} on resumable status query", kind="upload_interrupted"
        )

    def set_thumbnail(
        self, access_token: str, video_id: str, image_bytes: bytes
    ) -> ThumbnailResult:
        headers = self._auth_headers(access_token)
        headers["Content-Type"] = "image/jpeg"
        headers["Content-Length"] = str(len(image_bytes))
        status, _, payload = self._raw(
            f"{UPLOAD_BASE}/thumbnails/set?videoId={urllib.parse.quote(video_id)}&uploadType=media",
            method="POST",
            headers=headers,
            body=image_bytes,
            ok_extra=frozenset({200}),
        )
        data = json.loads(payload.decode("utf-8")) if payload else {}
        items = data.get("items") or []
        thumb_url: str | None = None
        if items:
            thumbs = (items[0].get("snippet") or {}).get("thumbnails") or {}
            for size in ("maxres", "standard", "high", "medium", "default"):
                entry = thumbs.get(size) or {}
                if entry.get("url"):
                    thumb_url = str(entry["url"])
                    break
        if status != 200:
            raise YouTubeApiError(f"thumbnails.set unexpected status {status}", kind="thumbnail")
        return ThumbnailResult(video_id=video_id, thumbnail_url=thumb_url)

    # ---- scheduling (Phase 9) ----

    def update_status(
        self,
        access_token: str,
        video_id: str,
        *,
        privacy_status: str,
        publish_at: str | None = None,
    ) -> VideoStatus:
        headers = self._auth_headers(access_token)
        headers["Content-Type"] = "application/json"
        status_body: dict[str, Any] = {"privacyStatus": privacy_status}
        if publish_at is not None:
            status_body["publishAt"] = publish_at
        body = {"id": video_id, "status": status_body}
        code, _, payload = self._raw(
            f"{API_BASE}/videos?part=status",
            method="PUT",
            headers=headers,
            body=json.dumps(body).encode("utf-8"),
            ok_extra=frozenset({200}),
        )
        data = json.loads(payload.decode("utf-8")) if payload else {}
        return _video_status_from_resource(data, video_id=video_id, code=code)

    def get_video_status(self, access_token: str, video_id: str) -> VideoStatus:
        headers = self._auth_headers(access_token)
        code, _, payload = self._raw(
            f"{API_BASE}/videos?part=status&id={urllib.parse.quote(video_id)}",
            method="GET",
            headers=headers,
            ok_extra=frozenset({200}),
        )
        data = json.loads(payload.decode("utf-8")) if payload else {}
        items = data.get("items") or []
        if code == 200 and not items:
            raise YouTubeApiError(
                f"videos.list returned no resource for {video_id}", kind="invalid_metadata"
            )
        return _video_status_from_resource(items[0], video_id=video_id, code=code)

    def list_my_playlists(self, access_token: str) -> list[dict[str, Any]]:
        headers = self._auth_headers(access_token)
        code, _, payload = self._raw(
            f"{API_BASE}/playlists?part=snippet,contentDetails&mine=true&maxResults=50",
            method="GET",
            headers=headers,
            ok_extra=frozenset({200}),
        )
        data = json.loads(payload.decode("utf-8")) if payload else {}
        items = data.get("items") or []
        results = []
        for it in items:
            snip = it.get("snippet", {})
            cd = it.get("contentDetails", {})
            results.append(
                {
                    "id": str(it.get("id", "")),
                    "title": str(snip.get("title", "")),
                    "description": str(snip.get("description", "")),
                    "item_count": int(cd.get("itemCount", 0)),
                }
            )
        return results

    def add_video_to_playlist(
        self, access_token: str, video_id: str, playlist_id: str
    ) -> dict[str, Any]:
        headers = self._auth_headers(access_token)
        headers["Content-Type"] = "application/json"
        body = json.dumps(
            {
                "snippet": {
                    "playlistId": playlist_id,
                    "resourceId": {
                        "kind": "youtube#video",
                        "videoId": video_id,
                    },
                }
            }
        ).encode("utf-8")
        code, _, payload = self._raw(
            f"{API_BASE}/playlistItems?part=snippet",
            method="POST",
            headers=headers,
            body=body,
            ok_extra=frozenset({200, 201}),
        )
        return json.loads(payload.decode("utf-8")) if payload else {}

    def post_comment_thread(self, access_token: str, video_id: str, text: str) -> dict[str, Any]:
        """Post a top-level comment thread on a video via commentThreads.insert (50 quota units)."""
        headers = self._auth_headers(access_token)
        headers["Content-Type"] = "application/json"
        body = json.dumps(
            {
                "snippet": {
                    "videoId": video_id,
                    "topLevelComment": {
                        "snippet": {
                            "textOriginal": text,
                        }
                    },
                }
            }
        ).encode("utf-8")
        code, _, payload = self._raw(
            f"{API_BASE}/commentThreads?part=snippet",
            method="POST",
            headers=headers,
            body=body,
            ok_extra=frozenset({200, 201}),
        )
        return json.loads(payload.decode("utf-8")) if payload else {}


def _video_status_from_resource(
    resource: dict[str, Any], *, video_id: str, code: int
) -> VideoStatus:
    if code != 200:
        raise YouTubeApiError(f"videos status call unexpected status {code}", kind="youtube_server")
    status = resource.get("status") or {}
    privacy = str(status.get("privacyStatus") or "")
    if not privacy:
        raise YouTubeApiError(
            f"videos status for {video_id} missing privacyStatus", kind="youtube_server"
        )
    publish_at = status.get("publishAt")
    return VideoStatus(
        privacy_status=privacy,
        publish_at=str(publish_at) if publish_at else None,
        upload_status=str(status.get("uploadStatus") or ""),
    )


def _range_end(range_header: str | None) -> int:
    """``Range: bytes=0-12287`` → 12288 bytes received (0 on absent/odd)."""
    if not range_header:
        return 0
    match = _RANGE_RE.match(range_header)
    return int(match.group(1)) + 1 if match else 0
