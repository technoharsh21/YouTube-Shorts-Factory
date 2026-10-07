"""Typed YouTube API errors (Phase 8, ADR-020).

Every error carries a ``kind`` so retry policy is data, not string matching.
Messages must NEVER contain access/refresh tokens, client secrets, or the
Authorization header — constructors get plain text, and
:func:`sanitize_error_message` is applied to anything derived from a server
response.
"""

from __future__ import annotations

import re
from typing import Literal

#: Classified failure kinds (spec §19). ``retryable`` is derived, never set
#: by hand at call sites.
ErrorKind = Literal[
    "auth",                  # access token rejected (reconnect required)
    "token_refresh",         # refresh call failed (revoked/expired refresh)
    "permission",            # 403 without quota (channel not eligible)
    "quota",                 # quota exceeded / rate limited
    "invalid_metadata",      # 400 — YouTube rejected the payload
    "upload_interrupted",    # resumable session lost / unexpected disconnect
    "network",               # DNS/connect/timeout before any HTTP response
    "youtube_server",        # 5xx from Google
    "thumbnail",             # thumbnails.set failed (independent of video)
    "unknown",
]

#: Transient kinds — the ONLY kinds the worker's bounded retry may re-attempt
#: automatically (documented retry policy, ADR-020). Everything else needs a
#: human (reconnect, fix metadata, wait out quota) and is surfaced as a
#: terminal upload ``failed`` for this attempt chain.
RETRYABLE_KINDS: frozenset[str] = frozenset(
    {"network", "youtube_server", "upload_interrupted"})

#: Strip anything Authorization-header-shaped out of server-derived text
#: before it can ever reach a log, an error field, or an API response.
_BEARER_RE = re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._~+/-]+=*")


def sanitize_error_message(text: str, *, limit: int = 300) -> str:
    """Defensive scrub + truncation for any text that came from outside."""
    cleaned = _BEARER_RE.sub(r"\1[REDACTED]", text)
    return cleaned[:limit]


class YouTubeApiError(RuntimeError):
    """One classified YouTube/OAuth failure.

    ``message`` is operator-readable and secret-free by construction
    (callers pass sanitized text). ``kind`` drives the retry table.
    """

    def __init__(self, message: str, *, kind: ErrorKind = "unknown") -> None:
        super().__init__(message)
        self.kind: ErrorKind = kind

    @property
    def retryable(self) -> bool:
        return self.kind in RETRYABLE_KINDS
