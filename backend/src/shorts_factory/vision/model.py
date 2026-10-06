"""Phase 5 vision data model: detections, tracks, signals, reframing plans.

Everything here is *evidence about pixels* derived deterministically from
sampled frames — never identity information, never AI-narrated visuals.
All persisted floats are finite (``allow_inf_nan=False``): NaN/inf can never
be persisted or reach the renderer.

Coordinate convention: detection boxes are **normalized** (0..1) relative to
the analyzed frame, so they survive frame rescaling and are trivially
convertible to source pixels by the reframing planner.
"""

from __future__ import annotations

from typing import Any, Final

from pydantic import BaseModel, ConfigDict, Field, model_validator

SCHEMA_VERSION: Final[int] = 1


class VisionError(RuntimeError):
    """Vision analysis could not be performed."""


class ReframingUnavailable(VisionError):
    """No reframing plan could be built (e.g. no subject detected).

    Callers fall back to the deterministic centered layout — never to a
    fabricated plan.
    """


class ReframingPlanError(VisionError):
    """A reframing plan failed validation. Never rendered as-is."""


class Box(BaseModel):
    """Normalized bounding box (x1<x2, y1<y2, all within 0..1)."""

    model_config = ConfigDict(frozen=True, allow_inf_nan=False)

    x1: float = Field(ge=0.0, le=1.0)
    y1: float = Field(ge=0.0, le=1.0)
    x2: float = Field(ge=0.0, le=1.0)
    y2: float = Field(ge=0.0, le=1.0)

    @model_validator(mode="after")
    def _ordered(self) -> Box:
        if self.x2 <= self.x1 or self.y2 <= self.y1:
            raise ValueError(f"degenerate box {self.model_dump()}")
        return self

    @property
    def area(self) -> float:
        return (self.x2 - self.x1) * (self.y2 - self.y1)

    @property
    def center(self) -> tuple[float, float]:
        return ((self.x1 + self.x2) / 2.0, (self.y1 + self.y2) / 2.0)


def iou(a: Box, b: Box) -> float:
    """Intersection-over-union of two normalized boxes."""
    ix1, iy1 = max(a.x1, b.x1), max(a.y1, b.y1)
    ix2, iy2 = min(a.x2, b.x2), min(a.y2, b.y2)
    if ix2 <= ix1 or iy2 <= iy1:
        return 0.0
    inter = (ix2 - ix1) * (iy2 - iy1)
    union = a.area + b.area - inter
    return inter / union if union > 0 else 0.0


class Detection(BaseModel):
    """One detector hit on one sampled frame."""

    model_config = ConfigDict(frozen=True, allow_inf_nan=False)

    frame_id: str = Field(min_length=1)
    timestamp_s: float = Field(ge=0)
    class_name: str = Field(min_length=1)
    #: Detector-reported score. Haar cascades are binary detectors — they
    #: report a fixed pass value (1.0), documented, not a calibrated
    #: probability. Motion regions report a computed activity score.
    confidence: float = Field(ge=0.0, le=1.0)
    box: Box
    detector: str = Field(min_length=1)
    model: str = Field(min_length=1)


class FrameSample(BaseModel):
    """A deterministically-extracted, checksummed analysis frame."""

    model_config = ConfigDict(frozen=True, allow_inf_nan=False)

    frame_id: str = Field(min_length=1)
    timestamp_s: float = Field(ge=0)
    path: str = Field(min_length=1)
    width: int = Field(gt=0)
    height: int = Field(gt=0)
    checksum_sha256: str = Field(min_length=64, max_length=64)


class TrackPoint(BaseModel):
    """One point of a local track. Track IDs are *local association IDs* —
    they never carry identity across scene cuts or sources."""

    model_config = ConfigDict(frozen=True, allow_inf_nan=False)

    track_id: str = Field(min_length=1)
    frame_id: str = Field(min_length=1)
    timestamp_s: float = Field(ge=0)
    class_name: str = Field(min_length=1)
    confidence: float = Field(ge=0.0, le=1.0)
    box: Box
    scene_id: str | None = None


class VisualSignalsDoc(BaseModel):
    """Evidence-backed visual signals for one candidate window.

    ``None`` means *not measurable* (no frames analyzed); it is never
    silently replaced by 0. Each component documents its formula in
    ``vision/signals.py``.
    """

    model_config = ConfigDict(allow_inf_nan=False)

    #: Frames with >=1 subject detection / frames analyzed.
    subject_presence: float | None = Field(default=None, ge=0, le=1)
    #: Frames with >=1 face detection / frames analyzed. Presence only —
    #: no recognition, no biometrics, ever.
    face_presence: float | None = Field(default=None, ge=0, le=1)
    #: Mean inter-sample pixel activity, normalized (see signals.py).
    motion_score: float | None = Field(default=None, ge=0, le=1)
    #: Median largest-subject frame area, piecewise-normalized (signals.py).
    subject_size: float | None = Field(default=None, ge=0, le=1)
    #: Median subject centering score (signals.py).
    framing_quality: float | None = Field(default=None, ge=0, le=1)
    #: Weighted mean of available components; None when nothing measurable.
    #: NEVER assigned by an LLM.
    visual_interest: float | None = Field(default=None, ge=0, le=1)
    subject_count_max: int | None = Field(default=None, ge=0)

    frames_analyzed: int = Field(ge=0)
    subject_frames: int = Field(ge=0)
    face_frames: int = Field(ge=0)
    detector: str = ""
    weights: dict[str, float] = Field(default_factory=dict)


class VisionAnalysis(BaseModel):
    """Complete vision evidence for one candidate window (schema v1)."""

    model_config = ConfigDict(allow_inf_nan=False)

    schema_version: int = SCHEMA_VERSION
    source_id: str = Field(min_length=1)
    source_sha256: str = Field(min_length=64, max_length=64)
    candidate_id: str = Field(min_length=1)
    start_s: float = Field(ge=0)
    end_s: float = Field(gt=0)

    sampling: dict[str, Any] = Field(default_factory=dict)
    detector: dict[str, Any] = Field(default_factory=dict)
    tracking: dict[str, Any] = Field(default_factory=dict)

    frames: list[FrameSample] = Field(default_factory=list)
    detections: list[Detection] = Field(default_factory=list)
    tracks: list[TrackPoint] = Field(default_factory=list)
    signals: VisualSignalsDoc

    #: stable_fingerprint over source sha + range + sampling + detector +
    #: tracking + signal weights. Never reused across sources or configs.
    fingerprint: str = Field(min_length=1)
    created_at: str = ""

    def detections_for(self, frame_id: str) -> list[Detection]:
        return [d for d in self.detections if d.frame_id == frame_id]

    def tracks_for(self, frame_id: str) -> list[TrackPoint]:
        return [t for t in self.tracks if t.frame_id == frame_id]


class ReframeKeyframe(BaseModel):
    """One planned crop position. crop_* are source PIXELS."""

    model_config = ConfigDict(frozen=True, allow_inf_nan=False)

    timestamp_s: float = Field(ge=0)
    #: Normalized smoothed crop center in source coordinates (0..1).
    center_x: float = Field(ge=0.0, le=1.0)
    center_y: float = Field(ge=0.0, le=1.0)
    crop_x: int = Field(ge=0)
    crop_y: int = Field(ge=0)
    crop_w: int = Field(gt=0)
    crop_h: int = Field(gt=0)
    scene_id: str | None = None


class ReframingPlan(BaseModel):
    """Deterministic subject-aware crop plan for one candidate window.

    Carries *geometry only* — never FFmpeg commands, never executable
    paths. The renderer validates (``plan_problems``) and builds its own
    argument array.
    """

    model_config = ConfigDict(frozen=True, allow_inf_nan=False)

    schema_version: int = SCHEMA_VERSION
    mode: str = "tracked"  # tracked | centered (fallback inside segments)
    source_width: int = Field(gt=0)
    source_height: int = Field(gt=0)
    output_width: int = Field(gt=0)
    output_height: int = Field(gt=0)
    crop_width: int = Field(gt=0)
    crop_height: int = Field(gt=0)
    start_s: float = Field(ge=0)
    end_s: float = Field(gt=0)
    #: Absolute source timestamps, strictly increasing.
    keyframes: list[ReframeKeyframe] = Field(min_length=1)
    smoothing: dict[str, Any] = Field(default_factory=dict)
    detector: str = ""
    fingerprint: str = Field(min_length=1)


def plan_problems(plan: ReframingPlan) -> list[str]:
    """Full pre-render geometry validation (spec Part 20). [] == valid."""
    problems: list[str] = []
    W, H = plan.source_width, plan.source_height
    cw, ch = plan.crop_width, plan.crop_height
    if cw <= 0 or ch <= 0:
        problems.append(f"non-positive crop size {cw}x{ch}")
    else:
        if cw % 2 or ch % 2:
            problems.append(f"odd crop size {cw}x{ch}")
        if cw > W or ch > H:
            problems.append(f"crop {cw}x{ch} larger than source {W}x{H}")
        if cw * plan.output_height != ch * plan.output_width:
            problems.append(
                f"crop {cw}x{ch} aspect != output "
                f"{plan.output_width}x{plan.output_height} (would distort)")
    prev_t: float | None = None
    for i, k in enumerate(plan.keyframes):
        if k.crop_w != cw or k.crop_h != ch:
            problems.append(
                f"keyframe {i}: size {k.crop_w}x{k.crop_h} != plan "
                f"{cw}x{ch}")
        if k.crop_x < 0 or k.crop_y < 0:
            problems.append(f"keyframe {i}: negative crop origin")
        if k.crop_x + k.crop_w > W or k.crop_y + k.crop_h > H:
            problems.append(
                f"keyframe {i}: crop {k.crop_x}+{k.crop_w},"
                f"{k.crop_y}+{k.crop_h} exceeds source {W}x{H}")
        if prev_t is not None and k.timestamp_s <= prev_t:
            problems.append(
                f"keyframe {i}: timestamp {k.timestamp_s} not strictly "
                f"after {prev_t}")
        if k.timestamp_s < plan.start_s - 1e-3 or (
                k.timestamp_s > plan.end_s + 1e-3):
            problems.append(
                f"keyframe {i}: timestamp {k.timestamp_s} outside "
                f"[{plan.start_s}, {plan.end_s}]")
        prev_t = k.timestamp_s
    return problems


def validate_plan(plan: ReframingPlan) -> None:
    """Raise ``ReframingPlanError`` listing every geometry problem found."""
    problems = plan_problems(plan)
    if problems:
        raise ReframingPlanError(
            "invalid reframing plan: " + "; ".join(problems))
