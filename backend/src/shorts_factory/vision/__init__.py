"""Visual intelligence package (Phase 5).

Clean boundary between the deterministic media pipeline and optional
computer-vision analysis. Nothing here is authoritative for timestamps,
candidate boundaries, file paths, or FFmpeg commands — the package
produces *evidence* (detections, tracks, signals) and *geometry*
(reframing plans); the pipeline decides what to do with them.

Public surface:
  run_vision_analysis   — full sample→detect→track→signals pipeline
  build_reframing_plan  — subject-aware crop plan (validated geometry only)
  VisionAnalysis, ReframingPlan, ... — schema types (vision.model)
"""

from .model import (
    Box,
    Detection,
    FrameSample,
    ReframeKeyframe,
    ReframingPlan,
    ReframingPlanError,
    ReframingUnavailable,
    TrackPoint,
    VisionAnalysis,
    VisionError,
    VisualSignalsDoc,
    iou,
    plan_problems,
    validate_plan,
)
from .reframing import ReframingConfig
from .service import build_reframing_plan, run_vision_analysis

__all__ = [
    "Box",
    "Detection",
    "FrameSample",
    "ReframeKeyframe",
    "ReframingConfig",
    "ReframingPlan",
    "ReframingPlanError",
    "ReframingUnavailable",
    "TrackPoint",
    "VisionAnalysis",
    "VisionError",
    "VisualSignalsDoc",
    "build_reframing_plan",
    "iou",
    "plan_problems",
    "run_vision_analysis",
    "validate_plan",
]
