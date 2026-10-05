"""Original narration for selected candidates (Phase 4).

The narration script is AI-*written* text but every timestamp attached to it
is computed deterministically (``timing.py``) — the model never controls
timing. All AI output passes the validation pipeline in ``generation.py``
before any downstream stage (TTS, mixing, rendering) may consume it.
"""

from shorts_factory.narration.model import (
    NarrationScript,
    NarrationSegment,
    NarrationSegmentRole,
)
from shorts_factory.narration.timing import TimingError, apply_timing

__all__ = [
    "NarrationScript",
    "NarrationSegment",
    "NarrationSegmentRole",
    "TimingError",
    "apply_timing",
]
