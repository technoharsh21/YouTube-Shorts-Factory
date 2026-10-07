"""OpenShorts provider client (Phase 9 Part A, ADR-021).

The endpoint surface below was verified against the local reference
checkout (``references/openshorts-main/app.py``) — NOT assumed:

* ``GET  /health``               → ``{"status": "ok"}``
* ``POST /api/process``          multipart form: ``file`` (video),
                                 ``acknowledged`` (must be truthy — the
                                 provider's content-rights confirmation
                                 gate), ``output_format``
                                 (auto|vertical|horizontal|square);
                                 JSON variant accepts ``{"url": ...}``
                                 instead of an upload.
                                 → ``{"job_id", "status": "queued"}`` or
                                 ``{"needs_confirmation": true, ...}``
                                 when the quality gate triggers.
* ``GET  /api/status/{job_id}``  → ``{"status": queued|processing|
                                 completed|failed, "logs": [...],
                                 "result": {"clips": [{start, end,
                                 video_title_for_youtube_short,
                                 viral_hook_text, video_url}]}}``
* clip files are served from ``/videos/...`` (self-hosted: StaticFiles,
  the job-id UUID is the only capability). Results are DELETED after the
  server's retention window (default 3600 s) → download promptly.

Credential rules: an optional API key (hosted offering) is sent as
``Authorization: Bearer …``; self-hosted instances need nothing. The key
is never logged and never included in an error message — messages carry
only method + redacted path.

Watermark/licensing rule (spec): this client never strips, edits, or
re-encodes provider output; what comes back is imported byte-identical.
"""

from __future__ import annotations

import json
import mimetypes
import secrets
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Protocol, cast

from ..youtube.errors import sanitize_error_message

USER_AGENT = "ssf-backend/1.0"

#: Provider-side fixed upload cap (config.MAX_FILE_SIZE_MB in the reference
#: app — self-hosted deployments do NOT make it configurable, so exceeding
#: it is a deterministic provider rejection, not a retryable error).
PROVIDER_MAX_FILE_BYTES = 2048 * 1024 * 1024

ProviderState = Literal["queued", "processing", "completed", "failed"]


class OpenShortsError(Exception):
    """Provider call failure. ``retryable`` drives the bounded-retry
    policy: network/5xx yes, rejections/no such job no."""

    def __init__(self, message: str, *, kind: str = "unknown",
                 retryable: bool = False) -> None:
        self.kind = kind
        self.retryable = retryable
        super().__init__(message)


@dataclass(frozen=True)
class HealthResult:
    ok: bool
    detail: str


@dataclass(frozen=True)
class SubmitResult:
    """Either a queued job id, or the provider's confirmation request."""

    job_id: str | None = None
    needs_confirmation: bool = False
    detail: str = ""


@dataclass(frozen=True)
class ClipInfo:
    index: int
    url_path: str            # server-relative, e.g. /videos/<job>/<file>
    start_s: float | None
    end_s: float | None
    title: str
    hook: str


@dataclass(frozen=True)
class ExternalStatus:
    state: ProviderState
    error: str | None = None
    clips: list[ClipInfo] = field(default_factory=list)


class OpenShortsClient(Protocol):
    """Typed boundary to the processing provider. ``FakeOpenShortsClient``
    implements the same protocol so no test touches the network."""

    def health(self) -> HealthResult: ...

    def submit_file(self, file_path: Path, *, output_format: str) -> SubmitResult: ...

    def status(self, job_id: str) -> ExternalStatus: ...

    def download_clip(self, clip: ClipInfo, dest_dir: Path) -> Path: ...


class HttpOpenShortsClient:
    """stdlib-urllib implementation for self-hosted or hosted instances.

    Path-confinement rule: ONLY ``/api/*`` and the ``/videos/*`` clip paths
    returned by ``status()`` are ever requested, always against the
    configured base URL. Absolute URLs or traversal in a returned clip path
    are rejected outright — external output is never trusted to pick where
    or what we fetch."""

    def __init__(
        self,
        base_url: str,
        *,
        api_key: str | None = None,
        timeout_s: float = 60.0,
    ) -> None:
        parsed = urllib.parse.urlparse(base_url.rstrip("/"))
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError("openshorts base_url must be http(s) with a host")
        if parsed.path not in ("", "/"):
            raise ValueError("openshorts base_url must not carry a path")
        self._base = f"{parsed.scheme}://{parsed.netloc}"
        self._api_key = api_key
        self._timeout_s = timeout_s

    # ---- transport ----

    def _headers(self) -> dict[str, str]:
        headers = {"Accept": "application/json", "User-Agent": USER_AGENT}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        return headers

    def _raw(
        self, path: str, *, method: str = "GET", body: bytes | None = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, bytes]:
        assert path.startswith("/"), "path-confinement: absolute URL refused"
        req = urllib.request.Request(
            f"{self._base}{path}", data=body, method=method,
            headers=headers or self._headers())
        try:
            with urllib.request.urlopen(req, timeout=self._timeout_s) as resp:
                return resp.status, resp.read()
        except urllib.error.HTTPError as exc:
            kind = ("rejected" if exc.code in (400, 401, 403, 404)
                    else "provider")
            raise OpenShortsError(
                f"openshorts {method} {path} → HTTP {exc.code}",
                kind=kind, retryable=exc.code >= 500) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise OpenShortsError(
                f"openshorts {method} {path} network error:"
                f" {type(exc).__name__}: "
                f"{sanitize_error_message(str(exc))}",
                kind="network", retryable=True) from exc

    @staticmethod
    def _json(path: str, payload: bytes) -> dict[str, Any]:
        try:
            data = json.loads(payload.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise OpenShortsError(
                f"openshorts {path} returned non-JSON body",
                kind="provider") from exc
        if not isinstance(data, dict):
            raise OpenShortsError(
                f"openshorts {path} returned non-object JSON", kind="provider")
        return data

    # ---- API surface ----

    def health(self) -> HealthResult:
        try:
            code, payload = self._raw("/health")
        except OpenShortsError as exc:
            return HealthResult(ok=False, detail=str(exc)[:200])
        if code != 200:
            return HealthResult(ok=False, detail=f"HTTP {code}")
        data = self._json("/health", payload)
        ok = str(data.get("status")) == "ok"
        return HealthResult(ok=ok, detail=str(data.get("status")))

    def submit_file(self, file_path: Path, *, output_format: str) -> SubmitResult:
        if output_format not in ("auto", "vertical", "horizontal", "square"):
            raise ValueError(f"invalid output_format: {output_format!r}")
        size = file_path.stat().st_size
        if size > PROVIDER_MAX_FILE_BYTES:
            raise OpenShortsError(
                f"source is {size} bytes; provider hard cap is"
                f" {PROVIDER_MAX_FILE_BYTES}", kind="rejected")
        content_type = mimetypes.guess_type(file_path.name)[0] or "video/mp4"
        body, boundary = _multipart(
            file_path, content_type=content_type,
            fields={"acknowledged": "true", "output_format": output_format})
        headers = self._headers()
        headers["Content-Type"] = f"multipart/form-data; boundary={boundary}"
        code, payload = self._raw("/api/process", method="POST",
                                  body=body, headers=headers)
        data = self._json("/api/process", payload)
        if code not in (200, 201, 202):
            raise OpenShortsError(
                f"/api/process unexpected status {code}", kind="provider")
        if data.get("needs_confirmation"):
            # We never auto-force the low-quality override: the user decides.
            return SubmitResult(
                needs_confirmation=True,
                detail=sanitize_error_message(
                    str(data.get("message") or "confirmation required")))
        job_id = data.get("job_id")
        if not job_id:
            raise OpenShortsError(
                "/api/process response missing job_id", kind="provider")
        return SubmitResult(job_id=str(job_id))

    def status(self, job_id: str) -> ExternalStatus:
        # job_id came from OUR database; quote it, and refuse anything
        # path-shaped (defense against a corrupted/edited row).
        if not job_id or "/" in job_id or "\\" in job_id or ".." in job_id:
            raise OpenShortsError(
                "refusing non-sane external job id", kind="rejected")
        path = f"/api/status/{job_id}"
        code, payload = self._raw(path)
        data = self._json(path, payload)
        if code != 200:
            raise OpenShortsError(
                f"{path} unexpected status {code}", kind="provider")
        state = str(data.get("status") or "")
        if state not in ("queued", "processing", "completed", "failed"):
            raise OpenShortsError(
                f"{path} unknown state {state!r}", kind="provider")
        error = data.get("error")
        clips: list[ClipInfo] = []
        result = data.get("result")
        if state == "completed" and isinstance(result, dict):
            for i, clip in enumerate(result.get("clips") or []):
                if not isinstance(clip, dict):
                    continue
                clips.append(_clip_from_raw(i, clip))
        return ExternalStatus(
            state=cast(ProviderState, state),
            error=(sanitize_error_message(str(error)) if error else None),
            clips=clips)

    def download_clip(self, clip: ClipInfo, dest_dir: Path) -> Path:
        """Fetch one clip into ``dest_dir`` under a SELF-GENERATED name
        (``clip-###.mp4``). The remote filename is never used — traversal or
        symlink games in provider-supplied paths cannot influence the local
        filesystem layout, only the (path-validated) request target."""
        _validate_clip_path(clip.url_path)
        _, payload = self._raw(clip.url_path)
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / f"clip-{clip.index:03d}.mp4"
        dest.write_bytes(payload)
        return dest


def _validate_clip_path(url_path: str) -> None:
    """Clip URLs must be server-relative ``/videos/…`` paths. Absolute
    URLs, other hosts, and traversal are rejected (spec: do not trust
    external output blindly)."""
    parsed = urllib.parse.urlparse(url_path)
    if parsed.scheme or parsed.netloc:
        raise OpenShortsError(
            "clip URL must be server-relative, got absolute URL",
            kind="rejected")
    if not url_path.startswith("/videos/"):
        raise OpenShortsError(
            "clip URL outside /videos/ refused", kind="rejected")
    # Check BOTH the raw and percent-decoded forms — %2e%2e must not slip
    # through to a server that decodes it.
    decoded = urllib.parse.unquote(url_path)
    for candidate in (url_path, decoded):
        if ".." in candidate.split("/") or "\\" in candidate:
            raise OpenShortsError("clip URL traversal refused",
                                  kind="rejected")
    if "\x00" in decoded:
        raise OpenShortsError("clip URL contains NUL", kind="rejected")


def _clip_from_raw(index: int, clip: dict[str, Any]) -> ClipInfo:
    def _num(key: str) -> float | None:
        try:
            value = clip.get(key)
            return float(value) if value is not None else None
        except (TypeError, ValueError):
            return None
    url = str(clip.get("video_url") or clip.get("output_url") or "")
    return ClipInfo(
        index=index, url_path=url, start_s=_num("start"),
        end_s=_num("end"),
        title=str(clip.get("video_title_for_youtube_short") or ""),
        hook=str(clip.get("viral_hook_text") or ""))


def _multipart(
    file_path: Path, *, content_type: str, fields: dict[str, str]
) -> tuple[bytes, str]:
    """Minimal multipart/form-data encoder (urllib has none)."""
    boundary = f"ssf----{secrets.token_hex(16)}"
    out = bytearray()
    for name, value in fields.items():
        out += (f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="{name}"\r\n\r\n'
                f"{value}\r\n").encode()
    out += (f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="file";'
            f' filename="{file_path.name}"\r\n'
            f"Content-Type: {content_type}\r\n\r\n").encode()
    out += file_path.read_bytes()
    out += f"\r\n--{boundary}--\r\n".encode()
    return bytes(out), boundary


def make_openshorts_client(settings: Any) -> OpenShortsClient | None:
    """Factory for worker/API wiring: ``None`` when the provider is not
    enabled or unconfigured — every caller treats that as 'feature off'."""
    if not settings.openshorts_enabled or not settings.openshorts_base_url:
        return None
    api_key = (settings.openshorts_api_key.get_secret_value()
               if settings.openshorts_api_key else None)
    return HttpOpenShortsClient(
        settings.openshorts_base_url,
        api_key=api_key,
        timeout_s=settings.openshorts_timeout_s,
    )
