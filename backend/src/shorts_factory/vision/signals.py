"""Evidence-backed visual signals — exact formulas documented (Parts 8–9).

Every signal is computed from analyzed frames/detections; none is assigned
by an LLM. ``None`` means *not measurable* (e.g. zero frames analyzed) —
never 0. Weights are configuration, fingerprinted.

Definitions (all frames share one candidate window):

subject_presence = subject_frames / frames_analyzed
    subject_frames: frames with >= 1 detection of any subject class.

face_presence = face_frames / frames_analyzed
    face_frames: frames with >= 1 ``face`` detection. Presence only.

motion_score = clamp(mean(inter-frame activity) / motion_norm, 0, 1)
    inter-frame activity: mean(|Δgray|) over consecutive analyzed samples,
    normalized to 0..1 (divide by 255). ``motion_norm`` (default 0.10)
    maps "sustained heavy motion" to 1.0. Requires >= 2 frames.

subject_size = piecewise_norm(median of per-frame largest subject box area)
    piecewise_norm: 0 -> 0, 0.02 -> 0.5, >= 0.08 -> 1.0 (linear between).
    Computed over subject_frames only; 0.0 when frames were analyzed and
    none contained a subject (measured absence, not missing data).

framing_quality = median over subject frames of center(best_box)
    center(box) = max(0, 1 - 2 * max(|cx - 0.5|, |cy - 0.5|)).
    1.0 = dead center, 0.0 = touching a frame edge midline. 0.0 when no
    subject frames (same measured-absence rule).

visual_interest = weighted mean of AVAILABLE components, weights
    renormalised over what was measurable; None when nothing measurable
    (zero frames analyzed). Components: subject_presence, subject_size,
    motion_score, face_presence, framing_quality.
"""

from __future__ import annotations

from dataclasses import dataclass
from statistics import median

from .model import Detection, VisualSignalsDoc

SUBJECT_CLASSES = frozenset({"motion", "face", "person"})


@dataclass(frozen=True)
class SignalWeights:
    """Relative weights for the visual_interest mix (renormalised over
    available components — need not sum to 1)."""

    subject_presence: float = 0.30
    subject_size: float = 0.20
    motion: float = 0.20
    face: float = 0.10
    framing: float = 0.20

    def as_dict(self) -> dict[str, float]:
        return {
            "subject_presence": self.subject_presence,
            "subject_size": self.subject_size,
            "motion": self.motion,
            "face": self.face,
            "framing": self.framing,
        }


def size_norm(area: float) -> float:
    """Piecewise area normalization: 0→0, 0.02→0.5, ≥0.08→1.0."""
    if area <= 0.0:
        return 0.0
    if area >= 0.08:
        return 1.0
    if area <= 0.02:
        return area / 0.02 * 0.5
    return 0.5 + (area - 0.02) / 0.06 * 0.5


def center_score(x1: float, y1: float, x2: float, y2: float) -> float:
    cx, cy = (x1 + x2) / 2.0, (y1 + y2) / 2.0
    return max(0.0, 1.0 - 2.0 * max(abs(cx - 0.5), abs(cy - 0.5)))


def compute_visual_signals(
    detections_by_frame: dict[str, list[Detection]],
    frame_ids: list[str],
    inter_frame_activity: list[float],
    *,
    weights: SignalWeights,
    detector_name: str,
    motion_norm: float = 0.10,
) -> VisualSignalsDoc:
    """Compute all visual signals for one candidate window. Pure function.

    ``inter_frame_activity``: normalized (0..1) mean |Δgray| values between
    consecutive analyzed frames (len = frames−1). Empty → motion None.
    """
    frames = len(frame_ids)
    largest_areas: list[float] = []
    best_centers: list[float] = []
    subject_frames = 0
    face_frames = 0
    count_max = 0

    for fid in frame_ids:
        dets = detections_by_frame.get(fid, [])
        subject_dets = [d for d in dets if d.class_name in SUBJECT_CLASSES]
        if any(d.class_name == "face" for d in dets):
            face_frames += 1
        count_max = max(count_max, len(subject_dets))
        if not subject_dets:
            continue
        subject_frames += 1
        largest_areas.append(max(d.box.area for d in subject_dets))
        # Best subject = largest box (deterministic tie-break by geometry).
        best = max(
            subject_dets,
            key=lambda d: (d.box.area, -d.box.x1, -d.box.y1))
        best_centers.append(
            center_score(best.box.x1, best.box.y1,
                         best.box.x2, best.box.y2))

    subject_presence = (subject_frames / frames) if frames else None
    face_presence = (face_frames / frames) if frames else None
    motion_score: float | None = None
    if inter_frame_activity:
        motion_score = min(
            1.0, (sum(inter_frame_activity) / len(inter_frame_activity))
            / motion_norm)
    subject_size = (
        size_norm(median(largest_areas)) if subject_frames and frames else
        (0.0 if frames else None))
    framing_quality = (
        median(best_centers) if subject_frames and frames else
        (0.0 if frames else None))

    components: dict[str, float | None] = {
        "subject_presence": subject_presence,
        "subject_size": subject_size,
        "motion": motion_score,
        "face": face_presence,
        "framing": framing_quality,
    }
    total_w = 0.0
    total_v = 0.0
    for key, value in components.items():
        if value is None:
            continue
        w = getattr(weights, key)
        total_w += w
        total_v += w * value
    visual_interest = (total_v / total_w) if total_w > 0 else None

    def r4(v: float | None) -> float | None:
        return round(v, 4) if v is not None else None

    return VisualSignalsDoc(
        subject_presence=r4(subject_presence),
        face_presence=r4(face_presence),
        motion_score=r4(motion_score),
        subject_size=r4(subject_size),
        framing_quality=r4(framing_quality),
        visual_interest=r4(visual_interest),
        subject_count_max=count_max if frames else None,
        frames_analyzed=frames,
        subject_frames=subject_frames,
        face_frames=face_frames,
        detector=detector_name,
        weights=weights.as_dict(),
    )
