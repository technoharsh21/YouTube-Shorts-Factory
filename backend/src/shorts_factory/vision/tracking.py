"""Greedy IoU tracking — temporal association only, never identity (Parts 6–7).

Association rules (deterministic):
- Frames are processed in timestamp order; per frame, detections are
  considered in a canonical order (confidence desc, area desc, then box
  coordinates) so results never depend on detector iteration order.
- A detection extends the *best* active track (same class, IoU ≥ threshold;
  ties → lower track id). Otherwise a new track starts.
- A track not matched for more than ``max_gap_frames`` samples is closed
  (its points are kept, it just stops being extendable).
- ``track_id`` is a LOCAL association id (``t000``, ``t001``, … within one
  analysis). Tracking is executed per scene segment: at a scene cut every
  track closes and ids never cross the boundary — a person walking through a
  cut is not assumed to be the same subject.

No embeddings, no appearance features, no identity, no biometrics.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .model import Detection, TrackPoint


@dataclass
class _ActiveTrack:
    track_id: str
    class_name: str
    last_index: int
    points: list[TrackPoint] = field(default_factory=list)


def _det_sort_key(d: Detection) -> tuple[float, float, float, float, str]:
    return (-d.confidence, -d.box.area, d.box.x1, d.box.y1, d.class_name)


def track_segment(
    frame_samples: list[Any],
    detections_by_frame: dict[str, list[Detection]],
    *,
    iou_threshold: float,
    max_gap_frames: int,
    id_start: int = 0,
    scene_id: str | None = None,
) -> tuple[list[TrackPoint], int]:
    """Track detections within ONE scene segment.

    ``frame_samples`` — ordered ``FrameSample``-like objects (need
    ``frame_id`` + ``timestamp_s``). Returns track points (ordered by frame
    then track id) and the next free track id (ids are globally unique
    within one analysis by continuing the counter across segments).
    """
    from .model import iou

    active: list[_ActiveTrack] = []
    closed: list[TrackPoint] = []
    next_id = id_start

    for index, sample in enumerate(frame_samples):
        dets = sorted(
            detections_by_frame.get(sample.frame_id, []),
            key=_det_sort_key)
        used_tracks: set[str] = set()
        for det in dets:
            best: _ActiveTrack | None = None
            best_iou = iou_threshold
            for track in active:
                if track.track_id in used_tracks:
                    continue
                if track.class_name != det.class_name:
                    continue
                score = iou(track.points[-1].box, det.box)
                if score >= best_iou:
                    best, best_iou = track, score
            if best is None:
                best = _ActiveTrack(
                    track_id=f"t{next_id:03d}",
                    class_name=det.class_name,
                    last_index=index)
                next_id += 1
                active.append(best)
            best.last_index = index
            used_tracks.add(best.track_id)
            best.points.append(TrackPoint(
                track_id=best.track_id,
                frame_id=det.frame_id,
                timestamp_s=sample.timestamp_s,
                class_name=det.class_name,
                confidence=det.confidence,
                box=det.box,
                scene_id=scene_id,
            ))
        # Close tracks stale beyond the gap bound.
        still_active: list[_ActiveTrack] = []
        for track in active:
            if index - track.last_index > max_gap_frames:
                closed.extend(track.points)
            else:
                still_active.append(track)
        active = still_active

    for track in active:
        closed.extend(track.points)
    closed.sort(key=lambda p: (p.timestamp_s, p.track_id))
    return closed, next_id


def track_all(
    segments: list[tuple[str | None, list[Any], dict[str, list[Detection]]]],
    *,
    iou_threshold: float,
    max_gap_frames: int,
) -> list[TrackPoint]:
    """Track each scene segment independently; ids continue across segments
    (unique per analysis, never reused across cuts or sources)."""
    all_points: list[TrackPoint] = []
    next_id = 0
    for scene_id, samples, detections in segments:
        points, next_id = track_segment(
            samples, detections,
            iou_threshold=iou_threshold,
            max_gap_frames=max_gap_frames,
            id_start=next_id,
            scene_id=scene_id,
        )
        all_points.extend(points)
    return all_points
