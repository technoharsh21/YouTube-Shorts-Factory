"""Google OAuth 2.0 endpoints — official URLs only (ADR-020 §1).

Official endpoints (developers.google.com/identity/protocols/oauth2/web-server,
developers.google.com/youtube/v3/guides/auth/server-side-web-apps):

- authorization: https://accounts.google.com/o/oauth2/v2/auth
- token:         https://oauth2.googleapis.com/token
- revocation:    https://oauth2.googleapis.com/revoke

``access_type=offline`` + ``prompt=consent`` is what makes Google issue a
refresh token (the consent screen is only re-shown for a first-time grant
unless ``prompt=consent`` forces it, and no refresh token arrives at all
without ``access_type=offline``).

Tokens returned here are secrets: they are returned to the caller for
encrypted storage only and must never be logged or placed in URLs beyond
the single ``code`` the OAuth contract itself carries through the browser.
"""

from __future__ import annotations

import contextlib
import json
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

from .errors import YouTubeApiError, sanitize_error_message

AUTH_ENDPOINT = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
REVOKE_ENDPOINT = "https://oauth2.googleapis.com/revoke"

HTTP_TIMEOUT_S = 30.0
USER_AGENT = "ssf-backend/1.0"


@dataclass(frozen=True)
class TokenSet:
    """One OAuth token response. SECRET — store encrypted, never log."""

    access_token: str
    expires_in: int                     # seconds from receipt
    refresh_token: str | None           # None on plain refreshes (Google
                                        # usually omits it → keep the old one)
    scope: str | None


def build_auth_url(
    *,
    client_id: str,
    redirect_uri: str,
    scopes: tuple[str, ...],
    state: str,
) -> str:
    """The consent-screen URL for the browser redirect. Carries ``state``
    (CSRF) and the ``code``-flow parameters — never any token."""
    params = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "scope": " ".join(scopes),
        "access_type": "offline",
        "prompt": "consent",
        "include_granted_scopes": "true",
        "state": state,
    }
    return f"{AUTH_ENDPOINT}?{urllib.parse.urlencode(params)}"


def _post_form(
    url: str, fields: dict[str, str], *, error_kind: str
) -> dict[str, object]:
    body = urllib.parse.urlencode(fields).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT_S) as resp:
            payload: dict[str, object] = json.loads(
                resp.read().decode("utf-8"))
            return payload
    except urllib.error.HTTPError as exc:
        detail = ""
        with contextlib.suppress(OSError):
            detail = exc.read().decode("utf-8", "replace")
        # A misbehaving endpoint could echo our submitted values back —
        # scrub every credential-ish field value before the message exists.
        for value in fields.values():
            if len(value) >= 8:
                detail = detail.replace(value, "[redacted]")
        raise YouTubeApiError(
            sanitize_error_message(f"OAuth endpoint {exc.code}: {detail}"),
            kind="token_refresh" if error_kind == "token_refresh" else "auth",
        ) from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise YouTubeApiError(
            f"OAuth endpoint unreachable: {type(exc).__name__}",
            kind="network",
        ) from exc


def exchange_code(
    *,
    client_id: str,
    client_secret: str | None,
    code: str,
    redirect_uri: str,
) -> TokenSet:
    """Authorization-code → tokens. The ``code`` is single-use (Google
    enforces; our OAuth ``state`` gate prevents replay before we get here).
    """
    fields = {
        "code": code,
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "grant_type": "authorization_code",
    }
    if client_secret:
        fields["client_secret"] = client_secret
    data = _post_form(TOKEN_ENDPOINT, fields, error_kind="auth")
    return _token_set(data, require_refresh=True)


def refresh(
    *,
    client_id: str,
    client_secret: str | None,
    refresh_token: str,
) -> TokenSet:
    """Refresh-token → fresh access token. A failure here usually means the
    user revoked access or the 7-day Testing-status refresh token expired —
    a human must reconnect, so this kind is NOT auto-retried."""
    fields = {
        "refresh_token": refresh_token,
        "client_id": client_id,
        "grant_type": "refresh_token",
    }
    if client_secret:
        fields["client_secret"] = client_secret
    data = _post_form(TOKEN_ENDPOINT, fields, error_kind="token_refresh")
    return _token_set(data, require_refresh=False)


def revoke(token: str) -> None:
    """Revoke one token (access or refresh — Google revokes the whole
    grant). Best-effort at the call site; failures raise, callers decide."""
    _post_form(REVOKE_ENDPOINT, {"token": token}, error_kind="auth")


def _token_set(data: dict[str, object], *, require_refresh: bool) -> TokenSet:
    access = data.get("access_token")
    expires_raw = data.get("expires_in", 3600)
    if not isinstance(access, str) or not access:
        raise YouTubeApiError(
            "OAuth token response missing access_token", kind="auth")
    refresh_token = data.get("refresh_token")
    if not isinstance(refresh_token, str):
        refresh_token = None
    if require_refresh and refresh_token is None:
        raise YouTubeApiError(
            "OAuth exchange returned no refresh token — the consent grant"
            " was not stored offline; reconnect and approve again",
            kind="auth")
    scope = data.get("scope")
    expires_int = 3600
    match expires_raw:
        case int():
            expires_int = expires_raw
        case str() if expires_raw.isdigit():
            expires_int = int(expires_raw)
    return TokenSet(
        access_token=access,
        expires_in=expires_int,
        refresh_token=refresh_token,
        scope=scope if isinstance(scope, str) else None,
    )
