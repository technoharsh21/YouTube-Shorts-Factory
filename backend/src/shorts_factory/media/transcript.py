"""Normalized transcript schema.

Later stages must NEVER depend on the raw faster-whisper response objects;
they consume :class:`TranscriptDocument` (persisted as versioned JSON).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Final, Literal

from pydantic import BaseModel, Field, model_validator

TRANSCRIPT_SCHEMA_VERSION: Final = 1


class TranscriptWord(BaseModel):
    start: float = Field(ge=0)
    end: float = Field(ge=0)
    word: str = ""

    @model_validator(mode="after")
    def _check(self) -> TranscriptWord:
        if self.end < self.start:
            raise ValueError("word end before start")
        return self


class TranscriptSegment(BaseModel):
    id: str = Field(min_length=1)
    start: float = Field(ge=0)
    end: float = Field(ge=0)
    text: str
    words: list[TranscriptWord] | None = None

    @model_validator(mode="after")
    def _check(self) -> TranscriptSegment:
        if self.end < self.start:
            raise ValueError(f"segment {self.id}: end before start")
        return self


class TranscriptDocument(BaseModel):
    """Versioned, self-describing transcript artifact."""

    schema_version: Literal[1] = TRANSCRIPT_SCHEMA_VERSION
    source_sha256: str = Field(min_length=64, max_length=64)
    language: str = ""
    language_probability: float | None = Field(default=None, ge=0.0, le=1.0)
    source_duration_s: float | None = Field(default=None, ge=0)
    # Transcription provenance (reproducibility inputs)
    model: str = ""
    device: str = ""
    compute_type: str = ""
    word_timestamps: bool = False
    configured_language: str = ""
    # Processing metadata
    created_at: datetime
    skipped: bool = False
    skip_reason: str | None = None
    segments: list[TranscriptSegment] = Field(default_factory=list)

    def to_json_dict(self) -> dict[str, Any]:
        return self.model_dump(mode="json")
