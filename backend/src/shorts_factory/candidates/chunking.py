"""Transcript chunking for long videos (AI context windows).

Long transcripts cannot be sent to an LLM whole. Chunks are built over
*segment indices* with a configurable overlap, and every chunk carries the
absolute segment IDs + absolute timestamps of its content, so the AI can
reference segments and we resolve back without arithmetic on its output.

Defaults (documented per spec §5):
- ``max_segments=40`` segments per chunk — at ~2 s/segment ≈ 80 s of speech,
  comfortably inside small-model context.
- ``overlap_segments=5`` — ≈12 s of shared speech so a moment near a chunk
  border is visible whole in at least one chunk.
- Chunks whose overlap would cover >50% of the previous chunk are merged
  instead of emitted (avoids degenerate re-sends near the tail).
"""

from __future__ import annotations

from dataclasses import dataclass

from pydantic import BaseModel, Field

from ..media.hashing import stable_fingerprint
from ..media.transcript import TranscriptDocument


class ChunkConfig(BaseModel):
    max_segments: int = Field(default=40, ge=2, le=500)
    overlap_segments: int = Field(default=5, ge=0, le=100)

    def config_fingerprint(self) -> str:
        return stable_fingerprint(self.model_dump())


@dataclass(frozen=True)
class TranscriptChunk:
    chunk_index: int
    #: Absolute segment IDs, in transcript order.
    segment_ids: tuple[str, ...]
    #: Absolute timestamps — from the transcript, never from AI output.
    start_s: float
    end_s: float
    text: str


def chunk_transcript(
    transcript: TranscriptDocument,
    config: ChunkConfig,
) -> list[TranscriptChunk]:
    """Split a transcript into overlapping chunks with absolute refs."""
    segments = transcript.segments
    if not segments:
        return []

    chunks: list[TranscriptChunk] = []
    start = 0
    while start < len(segments):
        end = min(start + config.max_segments, len(segments))
        # Suppress degenerate tail chunks (overlap covers most of prior).
        if chunks:
            prior = chunks[-1]
            overlap = len(set(prior.segment_ids) & {s.id for s in segments[start:end]})
            if overlap > len(prior.segment_ids) * 0.5 and end == len(segments):
                # merge tail into previous chunk
                ids = set(prior.segment_ids) | {s.id for s in segments[start:end]}
                segs = sorted(
                    (s for s in segments if s.id in ids),
                    key=lambda s: s.start)
                chunks[-1] = TranscriptChunk(
                    chunk_index=prior.chunk_index,
                    segment_ids=tuple(s.id for s in segs),
                    start_s=segs[0].start,
                    end_s=segs[-1].end,
                    text="\n".join(f"[{s.id}] {s.text.strip()}" for s in segs),
                )
                break
        part = segments[start:end]
        chunks.append(
            TranscriptChunk(
                chunk_index=len(chunks),
                segment_ids=tuple(s.id for s in part),
                start_s=part[0].start,
                end_s=part[-1].end,
                text="\n".join(f"[{s.id}] {s.text.strip()}" for s in part),
            )
        )
        if end == len(segments):
            break
        start = end - config.overlap_segments
    return chunks
