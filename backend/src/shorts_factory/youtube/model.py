"""Typed upload metadata + upload fingerprint (Phase 8, ADR-020).

Limits verified against the official YouTube Data API v3 reference
(developers.google.com/youtube/v3/docs/videos#snippetProperties and
/videos#status): title <= 100 chars, description <= 5000 chars, tags:
each tag <= 30 chars and the COMBINED length of all tags (including the
commas joining them) must be under 300; privacyStatus in
public|unlisted|private; categoryId is a numeric videoCategory id
(22 = People & Blogs). ``madeForKids`` is read-only (set by YouTube);
``selfDeclaredMadeForKids`` is the writable field we expose.

Validation is deterministic and happens BEFORE any API call — YouTube is
never the first to reject malformed metadata (spec §11).
"""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from ..media.hashing import stable_fingerprint

MAX_TITLE_LEN = 100
MAX_DESCRIPTION_LEN = 5000
MAX_TAGS = 30
MAX_TAG_LEN = 30
#: "the combined length of all of the tags ... must be under 300 characters"
#: — commas included.
MAX_TAGS_COMBINED_LEN = 299

PrivacyStatus = Literal["public", "unlisted", "private"]


def style_generated_title(raw_title: str) -> str:
    """Apply the channel's generated-title suffix within YouTube's limit."""
    title = " ".join(raw_title.split()).strip()
    title = re.sub(r"(?i)\s*#(?:shorts|viral)\b", "", title).strip()
    if not re.search(r"[\U00010000-\U0010ffff]", title):
        title = f"{title} 🗿🔥"
    suffix = " #shorts #viral"
    budget = MAX_TITLE_LEN - len(suffix)
    if len(title) > budget:
        title = title[:budget].rstrip(" -_|,.;:")
    return f"{title}{suffix}"


class UploadMetadata(BaseModel):
    """Validated ``videos.insert`` metadata. Frozen: an upload record is
    fingerprinted over exactly these fields, so they never change after the
    upload request was made."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    title: str = Field(min_length=1, max_length=MAX_TITLE_LEN)
    description: str = Field(default="", max_length=MAX_DESCRIPTION_LEN)
    tags: tuple[str, ...] = Field(default=(), max_length=MAX_TAGS)
    category_id: str = "24"
    privacy_status: PrivacyStatus = "private"
    #: None = leave unset (YouTube treats unset as not-made-for-kids for
    #  regular content; we never assert kids content without an explicit flag).
    self_declared_made_for_kids: bool | None = None
    #: High-engagement discussion starter for the pinned comment on YouTube.
    pinned_comment: str = ""
    #: YouTube video ID of related short/video to funnel traffic into.
    related_video_id: str | None = None

    @field_validator("title")
    @classmethod
    def _title_not_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("title must not be blank")
        return v

    @field_validator("tags")
    @classmethod
    def _tags_valid(cls, v: tuple[str, ...]) -> tuple[str, ...]:
        seen: set[str] = set()
        for tag in v:
            if not tag.strip():
                raise ValueError("tags must not be blank")
            if len(tag) > MAX_TAG_LEN:
                raise ValueError(
                    f"tag exceeds {MAX_TAG_LEN} chars: {tag[:40]!r}")
            key = tag.strip().lower()
            if key in seen:
                raise ValueError(f"duplicate tag: {tag!r}")
            seen.add(key)
        combined = sum(len(t) for t in v) + max(len(v) - 1, 0)
        if combined > MAX_TAGS_COMBINED_LEN:
            raise ValueError(
                f"combined tag length {combined} exceeds "
                f"{MAX_TAGS_COMBINED_LEN} (commas included)")
        return v

    @field_validator("category_id")
    @classmethod
    def _category_numeric(cls, v: str) -> str:
        if not v.isdigit() or not 1 <= len(v) <= 3:
            raise ValueError(
                "category_id must be a numeric videoCategory id (1-3 digits)")
        return v

    def api_body(self, *, default_language: str) -> dict[str, Any]:
        """The ``videos.insert`` JSON body, built only from validated fields.

        ``snippet``/``status`` split follows the official resource shape;
        ``part=snippet,status`` is what the upload request asks for.
        """
        snippet: dict[str, Any] = {
            "title": self.title,
            "description": self.description,
            "tags": list(self.tags),
            "categoryId": self.category_id,
            "defaultLanguage": default_language,
            "defaultAudioLanguage": default_language,
        }
        status: dict[str, Any] = {"privacyStatus": self.privacy_status}
        if self.self_declared_made_for_kids is not None:
            # status-only: snippet.selfDeclaredMadeForKids is not a writable
            # snippet property; videos.insert rejects unknown fields.
            status["selfDeclaredMadeForKids"] = (
                self.self_declared_made_for_kids)
        return {"snippet": snippet, "status": status}


def upload_fingerprint(
    *,
    short_id: str,
    version_number: int,
    video_checksum_sha256: str,
    metadata: UploadMetadata,
) -> str:
    """Deterministic idempotency key for an upload (spec §9).

    Built ONLY from immutable inputs — short identity, version, the rendered
    MP4's checksum, and the frozen metadata. Access/refresh tokens are
    structurally excluded (they are not inputs to this function at all).
    Same inputs → same fingerprint → the DB UNIQUE constraint makes a
    double-upload impossible.
    """
    return stable_fingerprint({
        "short_id": short_id,
        "version_number": version_number,
        "video_checksum_sha256": video_checksum_sha256,
        "metadata": metadata.model_dump(mode="json"),
    })
