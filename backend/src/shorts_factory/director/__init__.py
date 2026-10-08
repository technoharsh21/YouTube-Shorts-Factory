"""AI Director: editorial planning for Shorts (Phase AI Director).

The AI Director receives a candidate, its transcript, scene boundaries, visual
signals, and ShortRequirements. It produces a structured *DirectorPlan* that
guides shot selection, visual pacing, 9:16 composition, narration timing, and
caption style — without ever inventing source timestamps.

The Director does NOT:
- Invent footage or timestamps outside the candidate window
- Replace VLM; it consumes only existing deterministic evidence
- Bypass copyright systems

Hard invariant: every source range in a DirectorPlan must resolve to actual
source material within [candidate.start_s, candidate.end_s].
"""

from .generate import DirectorOutcome, generate_director_plan, make_default_plan
from .model import (
    DIRECTOR_SCHEMA_VERSION,
    CropStrategy,
    DirectorPlan,
    DirectorPlanError,
    ShotPlan,
    ShotPurpose,
    validate_plan_timestamps,
)

__all__ = [
    "DIRECTOR_SCHEMA_VERSION",
    "DirectorPlan",
    "ShotPlan",
    "ShotPurpose",
    "CropStrategy",
    "DirectorPlanError",
    "validate_plan_timestamps",
    "generate_director_plan",
    "make_default_plan",
    "DirectorOutcome",
]
