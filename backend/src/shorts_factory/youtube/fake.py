"""In-process fake YouTube client for tests and the ``SSF_YT_CLIENT=fake``
dev mode (ADR-020 §7). Never touches the network.

Resumable-session state lives in a MODULE-LEVEL dict keyed by session URI
so that a freshly constructed fake — simulating a worker restart — still
"remembers" how many bytes the server has, exactly like the real session
URI does. That is what makes crash/recovery and resume tests meaningful.

Failure injection is explicit via :class:`FakeScript`; nothing fails by
accident. Tokens here are obviously fake strings; they exist only to
prove the plumbing passes secrets through without echoing them.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from typing import Any

from .client import (
    ChannelInfo,
    ChunkResult,
    GoogleYouTubeClient,
    ResumableStatus,
    ThumbnailResult,
    VideoStatus,
)
from .errors import YouTubeApiError
from .oauth import TokenSet

_counters = itertools.count(1)

#: session_uri -> {"body","total","received","video"} — survives client
#: instances on purpose (see module docstring).
_SESSIONS: dict[str, dict[str, Any]] = {}

#: tokens passed to revoke(), for assertions.
REVOKED: list[str] = []

#: every thumbnail call: (video_id, byte_length).
THUMBNAIL_CALLS: list[tuple[str, int]] = []

#: every post_comment_thread call: (video_id, comment_text).
COMMENT_THREAD_CALLS: list[tuple[str, str]] = []

#: video_id -> status dict {"privacyStatus", "publishAt", "uploadStatus"}.
#: Like the resumable sessions, this survives client instances: the fake
#: simulates YouTube's OWN clock — a video with a past ``publishAt`` reads
#: back as ``public`` (exactly what videos.list will show once YouTube
#: publishes), which makes schedule verification testable without waiting.
_VIDEOS: dict[str, dict[str, str | None]] = {}

#: every videos.update call, for assertions.
UPDATE_STATUS_CALLS: list[tuple[str, str, str | None]] = []


def set_fake_video_published(video_id: str) -> None:
    """Test helper: simulate YouTube publishing the video itself."""
    if video_id not in _VIDEOS:
        raise KeyError(f"unknown fake video {video_id}")
    _VIDEOS[video_id] = {
        "privacyStatus": "public",
        "publishAt": _VIDEOS[video_id].get("publishAt"),
        "uploadStatus": "processed",
    }


def reset_fake_youtube() -> None:
    """Clear all module-level fake state (call between tests)."""
    _SESSIONS.clear()
    REVOKED.clear()
    _VIDEOS.clear()
    UPDATE_STATUS_CALLS.clear()
    THUMBNAIL_CALLS.clear()
    COMMENT_THREAD_CALLS.clear()


@dataclass
class FakeScript:
    """Failure injection knobs for one test scenario."""

    #: raise a retryable network error on the next N chunk PUTs
    fail_next_chunks: int = 0
    #: thumbnails.set always fails (video upload unaffected)
    fail_thumbnail: bool = False
    #: channels.list finds no channel (permission error)
    no_channel: bool = False
    #: code exchange returns no refresh token (must be rejected)
    missing_refresh_token: bool = False
    #: extra scripted errors keyed by call name, popped LIFO, e.g.
    #  {"upload_chunk": [YouTubeApiError(..., kind="youtube_server")]}
    errors: dict[str, list[YouTubeApiError]] = field(default_factory=dict)

    def _maybe_fail(self, call: str) -> None:
        queue = self.errors.get(call)
        if queue:
            raise queue.pop(0)
        if call == "upload_chunk" and self.fail_next_chunks > 0:
            self.fail_next_chunks -= 1
            raise YouTubeApiError("fake network interruption during chunk upload", kind="network")
        if call == "set_thumbnail" and self.fail_thumbnail:
            raise YouTubeApiError("fake thumbnails.set failure", kind="thumbnail")


class FakeYouTubeClient:
    """Same call shape as :class:`GoogleYouTubeClient` — drop-in for the
    worker and API. No credentials, no sockets."""

    def __init__(self, script: FakeScript | None = None) -> None:
        self.script = script or FakeScript()

    # ---- OAuth ----

    def exchange_code(self, code: str, redirect_uri: str) -> TokenSet:
        self.script._maybe_fail("exchange_code")
        if not code:
            raise YouTubeApiError("fake: missing auth code", kind="auth")
        return TokenSet(
            access_token=f"fake-access-{next(_counters):06d}",
            expires_in=3600,
            refresh_token=(
                None if self.script.missing_refresh_token else "fake-refresh-token-stable"
            ),
            scope=" ".join(
                (
                    "https://www.googleapis.com/auth/youtube.upload",
                    "https://www.googleapis.com/auth/youtube.readonly",
                    "https://www.googleapis.com/auth/youtube.force-ssl",
                )
            ),
        )

    def refresh(self, refresh_token: str) -> TokenSet:
        self.script._maybe_fail("refresh")
        if refresh_token != "fake-refresh-token-stable":
            raise YouTubeApiError("fake: unknown refresh token", kind="token_refresh")
        # Google omits refresh_token on refreshes — so does the fake.
        return TokenSet(
            access_token=f"fake-access-{next(_counters):06d}",
            expires_in=3600,
            refresh_token=None,
            scope=None,
        )

    def revoke(self, token: str) -> None:
        self.script._maybe_fail("revoke")
        REVOKED.append(token)

    # ---- channel ----

    def list_my_channel(self, access_token: str) -> ChannelInfo:
        self.script._maybe_fail("list_my_channel")
        if self.script.no_channel:
            raise YouTubeApiError("fake: account owns no channel", kind="permission")
        return ChannelInfo(
            channel_id="UC_FAKE_CHANNEL_1",
            title="Fake Channel",
            thumbnail_url="https://i.ytimg.com/vi/fake/channel_default.jpg",
        )

    # ---- resumable upload ----

    def start_resumable_upload(
        self, access_token: str, body: dict[str, Any], total_bytes: int
    ) -> str:
        self.script._maybe_fail("start_resumable_upload")
        uri = f"https://fake.resume/session-{next(_counters):06d}"
        _SESSIONS[uri] = {
            "body": body,
            "total": total_bytes,
            "received": 0,
            "video": None,
        }
        return uri

    def upload_chunk(
        self,
        access_token: str,
        session_uri: str,
        data: bytes,
        start: int,
        total: int,
    ) -> ChunkResult:
        self.script._maybe_fail("upload_chunk")
        session = _SESSIONS.get(session_uri)
        if session is None:
            raise YouTubeApiError("fake: resumable session expired", kind="upload_interrupted")
        if start != session["received"]:
            raise YouTubeApiError(
                f"fake: expected offset {session['received']}, got {start}",
                kind="upload_interrupted",
            )
        session["received"] = start + len(data)
        if session["received"] >= session["total"]:
            body = session["body"]
            video_id = f"fk{next(_counters):09d}"
            status_body = body.get("status", {})
            video: dict[str, Any] = {
                "kind": "youtube#video",
                "id": video_id,
                "snippet": body.get("snippet", {}),
                "status": {
                    "privacyStatus": status_body.get("privacyStatus", "private"),
                    "uploadStatus": "uploaded",
                },
            }
            if status_body.get("publishAt"):
                video["status"]["publishAt"] = status_body["publishAt"]
            _VIDEOS[video_id] = dict(video["status"])
            session["video"] = video
            return ChunkResult(done=True, bytes_received=total, video=video)
        return ChunkResult(done=False, bytes_received=session["received"], video=None)

    def query_resumable(
        self, access_token: str, session_uri: str, total_bytes: int
    ) -> ResumableStatus:
        self.script._maybe_fail("query_resumable")
        session = _SESSIONS.get(session_uri)
        if session is None:
            return ResumableStatus(state="not_found", bytes_received=0, video=None)
        if session["video"] is not None:
            return ResumableStatus(
                state="done", bytes_received=session["total"], video=session["video"]
            )
        return ResumableStatus(state="uploading", bytes_received=session["received"], video=None)

    # ---- thumbnail ----

    def set_thumbnail(
        self, access_token: str, video_id: str, image_bytes: bytes
    ) -> ThumbnailResult:
        self.script._maybe_fail("set_thumbnail")
        THUMBNAIL_CALLS.append((video_id, len(image_bytes)))
        return ThumbnailResult(
            video_id=video_id,
            thumbnail_url=f"https://i.ytimg.com/vi/{video_id}/custom.jpg",
        )

    # ---- scheduling (Phase 9) ----

    def update_status(
        self,
        access_token: str,
        video_id: str,
        *,
        privacy_status: str,
        publish_at: str | None = None,
    ) -> VideoStatus:
        self.script._maybe_fail("update_status")
        video = _VIDEOS.get(video_id)
        if video is None:
            raise YouTubeApiError(f"fake: unknown video {video_id}", kind="invalid_metadata")
        published = video["privacyStatus"] == "public"
        if publish_at is not None:
            # Official constraint the real API enforces.
            if privacy_status != "private":
                raise YouTubeApiError(
                    "fake: publishAt requires privacyStatus=private", kind="invalid_metadata"
                )
            if published:
                raise YouTubeApiError(
                    "fake: video already published, cannot (re)schedule", kind="invalid_metadata"
                )
        UPDATE_STATUS_CALLS.append((video_id, privacy_status, publish_at))
        video["privacyStatus"] = privacy_status
        # Documented update semantics: omitting a property deletes it.
        video["publishAt"] = publish_at
        # YouTube's own clock: a publish time in the past publishes now.
        if publish_at is not None and _is_past(publish_at):
            video["privacyStatus"] = "public"
            video["uploadStatus"] = "processed"
        return VideoStatus(
            privacy_status=str(video["privacyStatus"]),
            publish_at=video.get("publishAt") or None,
            upload_status=str(video.get("uploadStatus") or "uploaded"),
        )

    def get_video_status(self, access_token: str, video_id: str) -> VideoStatus:
        self.script._maybe_fail("get_video_status")
        video = _VIDEOS.get(video_id)
        if video is None:
            raise YouTubeApiError(f"fake: unknown video {video_id}", kind="invalid_metadata")
        privacy = str(video["privacyStatus"])
        publish_at = video.get("publishAt")
        # Simulate YouTube's automatic flip once publishAt passes.
        if privacy == "private" and publish_at and _is_past(publish_at):
            video["privacyStatus"] = privacy = "public"
            video["uploadStatus"] = "processed"
        return VideoStatus(
            privacy_status=privacy,
            publish_at=publish_at or None,
            upload_status=str(video.get("uploadStatus") or "uploaded"),
        )

    def list_my_playlists(self, access_token: str) -> list[dict[str, Any]]:
        self.script._maybe_fail("list_my_playlists")
        return [
            {
                "id": "PL_sample_hindi",
                "title": "Hindi Highlights",
                "description": "Top Hindi moments",
                "item_count": 5,
            },
            {
                "id": "PL_sample_english",
                "title": "English Shorts",
                "description": "Best English clips",
                "item_count": 8,
            },
            {
                "id": "PL_sample_recaps",
                "title": "Episode Recaps",
                "description": "Story recaps",
                "item_count": 2,
            },
        ]

    def add_video_to_playlist(
        self, access_token: str, video_id: str, playlist_id: str
    ) -> dict[str, Any]:
        self.script._maybe_fail("add_video_to_playlist")
        return {
            "id": f"item_{video_id}_{playlist_id}",
            "snippet": {
                "playlistId": playlist_id,
                "resourceId": {"kind": "youtube#video", "videoId": video_id},
            },
        }

    def post_comment_thread(self, access_token: str, video_id: str, text: str) -> dict[str, Any]:
        self.script._maybe_fail("post_comment_thread")
        COMMENT_THREAD_CALLS.append((video_id, text))
        return {
            "id": f"comment_{video_id}_{len(COMMENT_THREAD_CALLS)}",
            "snippet": {
                "videoId": video_id,
                "topLevelComment": {
                    "snippet": {
                        "textOriginal": text,
                    }
                },
            },
        }


def _is_past(iso_ts: str) -> bool:
    """True when a YouTube publishAt instant has passed (fake clock)."""
    import datetime

    text = iso_ts.replace("Z", "+00:00")
    try:
        dt = datetime.datetime.fromisoformat(text)
    except ValueError:
        return False
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.UTC)
    return dt <= datetime.datetime.now(datetime.UTC)


def make_youtube_client(settings: Any) -> GoogleYouTubeClient | FakeYouTubeClient:
    """Factory used by worker/API wiring: fake by default, real only when
    ``SSF_YT_CLIENT=google`` with a client id configured (spec §24: never
    any real upload automatically)."""
    if settings.yt_client == "google":
        secret = settings.yt_client_secret.get_secret_value() if settings.yt_client_secret else None
        return GoogleYouTubeClient(settings.yt_client_id, secret)
    return FakeYouTubeClient()
