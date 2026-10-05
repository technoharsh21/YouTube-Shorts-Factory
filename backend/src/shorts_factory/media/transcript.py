"""Normalized transcript schema.

Later stages must NEVER depend on the raw faster-whisper response objects;
they consume :class:`TranscriptDocument` (persisted as versioned JSON).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Final, Literal

from pydantic import BaseModel, Field, model_validator

TRANSCRIPT_SCHEMA_VERSION: Final = 2

# Timestamp invariants (schema v2)
# ---------------------------------------------------------------
# Whisper derives segment times from token-level predictions and can report
# a final-segment end that overshoots the end of the audio (observed in the
# real e2e run: 5.952 s of audio, final segment end 8.00 s). The model text
# is never edited, but timing must describe the physical media:
#
#   INV-1  0 <= segment.start <= segment.end <= source_duration_s
#   INV-2  same bounds apply to word timestamps within the audio
#   INV-3  source_duration_s is the duration of the audio actually
#          transcribed (faster-whisper ``info.duration``), not the container
#
# ``build_transcript_document`` enforces INV-1/INV-2 by clamping overshoots
# to ``source_duration_s`` and recording the number of adjusted timestamps
# in ``timestamps_clamped`` (the persisted reason). A segment starting at or
# past the end of the audio is hallucinated timing: dropped and counted.
# Ordering violations (end before start) are never repaired — the model
# raises. When ``source_duration_s`` is unavailable (None) no clamping is
# possible and the invariant is marked unenforceable by that None itself.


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

    schema_version: Literal[2] = TRANSCRIPT_SCHEMA_VERSION
    source_sha256: str = Field(min_length=64, max_length=64)
    language: str = ""
    language_probability: float | None = Field(default=None, ge=0.0, le=1.0)
    source_duration_s: float | None = Field(default=None, ge=0)
    # Number of segment/word timestamps clamped to source_duration_s during
    # normalization (whisper final-segment overshoot; see INV-1/INV-2 above).
    timestamps_clamped: int = Field(default=0, ge=0)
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

    @model_validator(mode="after")
    def _check_bounds(self) -> TranscriptDocument:
        """INV-1/INV-2: persisted timestamps stay inside the audio."""
        if self.source_duration_s is None:
            return self
        limit = self.source_duration_s
        for seg in self.segments:
            if seg.end > limit or seg.start > limit:
                raise ValueError(
                    f"segment {seg.id}: timestamps "
                    f"[{seg.start}, {seg.end}] exceed "
                    f"source_duration_s={limit}"
                )
            for w in seg.words or []:
                if w.end > limit or w.start > limit:
                    raise ValueError(
                        f"segment {seg.id}: word timestamp {w.end} exceeds "
                        f"source_duration_s={limit}"
                    )
        return self

    def to_json_dict(self) -> dict[str, Any]:
        return self.model_dump(mode="json")
