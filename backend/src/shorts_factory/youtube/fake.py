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


def reset_fake_youtube() -> None:
    """Clear all module-level fake state (call between tests)."""
    _SESSIONS.clear()
    REVOKED.clear()
    THUMBNAIL_CALLS.clear()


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
            raise YouTubeApiError(
                "fake network interruption during chunk upload",
                kind="network")
        if call == "set_thumbnail" and self.fail_thumbnail:
            raise YouTubeApiError(
                "fake thumbnails.set failure", kind="thumbnail")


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
                None if self.script.missing_refresh_token
                else "fake-refresh-token-stable"),
            scope=" ".join((
                "https://www.googleapis.com/auth/youtube.upload",
                "https://www.googleapis.com/auth/youtube.readonly",
                "https://www.googleapis.com/auth/youtube.force-ssl",
            )),
        )

    def refresh(self, refresh_token: str) -> TokenSet:
        self.script._maybe_fail("refresh")
        if refresh_token != "fake-refresh-token-stable":
            raise YouTubeApiError(
                "fake: unknown refresh token", kind="token_refresh")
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
            raise YouTubeApiError(
                "fake: account owns no channel", kind="permission")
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
            "body": body, "total": total_bytes, "received": 0, "video": None,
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
            raise YouTubeApiError(
                "fake: resumable session expired", kind="upload_interrupted")
        if start != session["received"]:
            raise YouTubeApiError(
                f"fake: expected offset {session['received']}, got {start}",
                kind="upload_interrupted")
        session["received"] = start + len(data)
        if session["received"] >= session["total"]:
            body = session["body"]
            video_id = f"fk{next(_counters):09d}"
            video: dict[str, Any] = {
                "kind": "youtube#video",
                "id": video_id,
                "snippet": body.get("snippet", {}),
                "status": {
                    "privacyStatus": (
                        body.get("status", {}).get(
                            "privacyStatus", "private")),
                    "uploadStatus": "uploaded",
                },
            }
            session["video"] = video
            return ChunkResult(done=True, bytes_received=total, video=video)
        return ChunkResult(
            done=False, bytes_received=session["received"], video=None)

    def query_resumable(
        self, access_token: str, session_uri: str, total_bytes: int
    ) -> ResumableStatus:
        self.script._maybe_fail("query_resumable")
        session = _SESSIONS.get(session_uri)
        if session is None:
            return ResumableStatus(
                state="not_found", bytes_received=0, video=None)
        if session["video"] is not None:
            return ResumableStatus(
                state="done",
                bytes_received=session["total"],
                video=session["video"])
        return ResumableStatus(
            state="uploading", bytes_received=session["received"], video=None)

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


def make_youtube_client(settings: Any) -> GoogleYouTubeClient | FakeYouTubeClient:
    """Factory used by worker/API wiring: fake by default, real only when
    ``SSF_YT_CLIENT=google`` with a client id configured (spec §24: never
    any real upload automatically)."""
    if settings.yt_client == "google":
        secret = (
            settings.yt_client_secret.get_secret_value()
            if settings.yt_client_secret
            else None)
        return GoogleYouTubeClient(settings.yt_client_id, secret)
    return FakeYouTubeClient()
