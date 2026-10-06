"""Vision analysis service: orchestrates sample → detect → track → signals → plan.

Public entry: ``run_vision_analysis`` + ``build_reframing_plan``. All steps are
deterministic and fingerprint-keyed — a second call with identical arguments
reuses existing artifacts without re-doing any work.

Artifact registry (via ArtifactRepository):
  vision-analysis   — VisionAnalysis JSON
  reframing-plan    — ReframingPlan JSON (if smart framing is requested)

``run_vision_analysis`` expects the caller to compute and pass ``art_dir``.
Typical layout::

    art_dir / frames/       (extracted frame JPGs)
    art_dir / vision_analysis.json
    art_dir / reframing_plan.json

Provenance in the VisionAnalysis doc: source sha + range, sampling cfg,
detector identity, tracking cfg, per-frame checksums, signal weights.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ..config import Settings
from ..db.repos import ArtifactRepository
from ..logging_setup import get_logger
from ..media.ffmpeg import FFmpegService
from ..media.hashing import sha256_file, stable_fingerprint
from ..media.scenes import ScenesDocument
from .detectors import make_detector
from .model import (
    ReframingPlan,
    ReframingUnavailable,
    VisionAnalysis,
)
from .reframing import ReframingConfig, plan_from_analysis
from .sampling import SamplingConfig, extract_frames
from .signals import SignalWeights, compute_visual_signals
from .tracking import track_all

log = get_logger("vision.service")


def _inter_frame_activity(samples: list[Any]) -> list[float]:
    """Normalized mean |Δgray| between consecutive samples.

    Uses the same downscaled frames the detector processes.
    Runs on every analysis regardless of detector type.

    Absolute difference (a signed diff averages to ~0); values are
    mean |Δgray| over pixels, divided by 255 → 0..1.
    """
    import cv2  # noqa: PLC0415 — lazy (ADR-014)

    grays: list[Any] = []
    for s in samples:
        img = cv2.imread(str(s.path))
        if img is None:
            continue
        grays.append(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY))
    if len(grays) < 2:
        return []
    diffs: list[float] = []
    for a, b in zip(grays[:-1], grays[1:], strict=True):
        # absdiff on uint8 is exact (no signed-cancellation, no overflow).
        diffs.append(float(cv2.absdiff(a, b).mean()) / 255.0)
    return [round(min(1.0, d), 4) for d in diffs]


def run_vision_analysis(
    ffmpeg: FFmpegService,
    *,
    video_path: Path,
    source_id: str,
    source_sha256: str,
    candidate_id: str,
    start_s: float,
    end_s: float,
    settings: Settings,
    scenes: ScenesDocument | None,
    project_id: str,
    job_id: str,
    artifact_repo: ArtifactRepository,
    analysis_meta: dict[str, Any],
    art_dir: Path,
) -> VisionAnalysis:
    """Run the full vision pipeline for one candidate window.

    Returns the persisted VisionAnalysis. On any error raises VisionError;
    callers handle gracefully (vision is optional, errors never crash the
    candidate pipeline).

    Artifact reuse: before doing any work, scans ``artifact_repo`` for any
    vision-analysis with matching source+range+fingerprint (Part 26).
    """
    detector_name = settings.vision_detector
    sample_cfg = SamplingConfig(
        sample_fps=settings.vision_sample_fps,
        max_frames=settings.vision_max_frames,
        frame_width=settings.vision_frame_width,
        jpeg_quality=settings.vision_jpeg_quality,
    )
    signal_weights = SignalWeights(
        subject_presence=settings.vision_weight_subject_presence,
        subject_size=settings.vision_weight_subject_size,
        motion=settings.vision_weight_motion,
        face=settings.vision_weight_face,
        framing=settings.vision_weight_framing,
    )
    tracking_cfg = dict(
        iou_threshold=settings.vision_track_iou_threshold,
        max_gap_frames=max(
            1,
            round(settings.vision_track_max_gap_s * settings.vision_sample_fps),
        ),
    )
    # Fingerprint for reuse checking and provenance.
    analysis_fp = stable_fingerprint({
        "source_sha": source_sha256,
        "range": [start_s, end_s],
        "sampling": sample_cfg.fingerprint(),
        "detector": detector_name,
        "tracking": tracking_cfg,
        "signal_weights": signal_weights.as_dict(),
        "schema_version": 1,
    })

    # Reuse: scan ALL vision-analysis artifacts for this source, match fp.
    for existing in artifact_repo.list_for_source(source_id, "vision-analysis"):
        if (
            existing.meta.get("fingerprint") == analysis_fp
            and existing.storage_path
            and Path(existing.storage_path).is_file()
        ):
            log.info("vision analysis reused", extra={"context": {
                "candidate": candidate_id,
                "path": existing.storage_path}})
            return VisionAnalysis.model_validate(
                json.loads(Path(existing.storage_path).read_text()))

    import cv2  # noqa: PLC0415 — lazy (ADR-014)

    detector = make_detector(detector_name, sample_fps=sample_cfg.sample_fps)

    # Extract frames into art_dir/frames/.
    frame_dir = art_dir / "frames"
    frame_dir.mkdir(parents=True, exist_ok=True)
    samples = extract_frames(
        ffmpeg,
        video_path=video_path,
        start_s=start_s,
        end_s=end_s,
        cfg=sample_cfg,
        out_dir=frame_dir,
    )

    # Detect per frame; reset detector state BEFORE processing a new scene.
    detections_by_frame: dict[str, list[Any]] = {}
    prev_scene_id: str | None = None
    for s in samples:
        # Detect at this frame's scene boundary (before, not after).
        if scenes:
            cur_scene_id: str | None = None
            for sc in scenes.scenes:
                if abs(s.timestamp_s - sc.start) < 1e-3:
                    cur_scene_id = sc.id
                    break
            if cur_scene_id != prev_scene_id:
                if detector is not None:
                    detector.on_scene_change()
                prev_scene_id = cur_scene_id

        img = cv2.imread(str(s.path))
        if img is None:
            detections_by_frame[s.frame_id] = []
            continue

        if detector is not None:
            dets = detector.detect(img, s.timestamp_s, s.frame_id)
            # Apply min confidence threshold (Part 20 / spec).
            min_conf = settings.vision_min_confidence
            dets = [d for d in dets if d.confidence >= min_conf]
            detections_by_frame[s.frame_id] = dets
        else:
            detections_by_frame[s.frame_id] = []

    # Build scene segments for tracking.
    segments: list[tuple[str | None, list[Any], dict[str, list[Any]]]] = []
    if scenes and scenes.scenes:
        for sc in scenes.scenes:
            seg_frames = [
                s for s in samples
                if sc.start - 1e-6 <= s.timestamp_s < sc.end - 1e-6
            ]
            seg_dets = {
                fid: detections_by_frame.get(fid, [])
                for fid in [s.frame_id for s in seg_frames]
            }
            segments.append((sc.id, seg_frames, seg_dets))
        # Post-last-scene tail (frames at or after last scene end).
        last = scenes.scenes[-1]
        tail = [s for s in samples if s.timestamp_s >= last.end - 1e-6]
        if tail:
            segments.append(
                (None, tail,
                 {fid: detections_by_frame.get(fid, [])
                  for fid in [s.frame_id for s in tail]}))
    else:
        segments.append(
            (None, samples,
             {fid: detections_by_frame.get(fid, [])
              for fid in [s.frame_id for s in samples]}))

    tracks = track_all(
        segments,
        iou_threshold=tracking_cfg["iou_threshold"],
        max_gap_frames=int(tracking_cfg["max_gap_frames"]),
    )

    # Inter-frame activity + signals.
    ia = _inter_frame_activity(samples)
    signals = compute_visual_signals(
        detections_by_frame,
        [s.frame_id for s in samples],
        ia,
        weights=signal_weights,
        detector_name=detector_name,
        motion_norm=settings.vision_motion_norm,
    )

    # Build and persist VisionAnalysis.
    analysis = VisionAnalysis(
        source_id=source_id,
        source_sha256=source_sha256,
        candidate_id=candidate_id,
        start_s=start_s,
        end_s=end_s,
        sampling={
            "config": sample_cfg.fingerprint(),
            "expected_fps": settings.vision_sample_fps,
        },
        detector={
            "name": detector_name,
            "info": (
                detector.info.as_dict()
                if detector is not None
                else {"name": "none", "model": "none", "version": "none"}
            ),
        },
        tracking={"config": tracking_cfg},
        frames=samples,
        detections=[
            d for dl in detections_by_frame.values() for d in dl],
        tracks=tracks,
        signals=signals,
        fingerprint=analysis_fp,
        created_at=analysis_meta.get("created_at", ""),
    )

    art_path = art_dir / "vision_analysis.json"
    art_path.write_text(analysis.model_dump_json(indent=2))
    artifact_repo.record(
        kind="vision-analysis",
        storage_path=str(art_path),
        project_id=project_id,
        job_id=job_id,
        checksum_sha256=sha256_file(art_path),
        size_bytes=art_path.stat().st_size,
        source_id=source_id,
        meta={
            "fingerprint": analysis_fp,
            "candidate_id": candidate_id,
            "detector": detector_name,
            "sampling": sample_cfg.fingerprint(),
        },
    )
    log.info("vision analysis written", extra={"context": {
        "candidate": candidate_id,
        "frames": len(samples),
        "detections": len(analysis.detections),
        "tracks": len(analysis.tracks),
        "visual_interest": signals.visual_interest}})
    return analysis


def build_reframing_plan(
    analysis: VisionAnalysis,
    *,
    source_width: int,
    source_height: int,
    output_width: int,
    output_height: int,
    scenes: ScenesDocument | None,
    cfg: ReframingConfig,
    project_id: str,
    job_id: str,
    source_id: str,
    source_sha256: str,
    artifact_repo: ArtifactRepository,
    plan_dir: Path,
) -> ReframingPlan | None:
    """Build (and persist) a reframing plan for the analyzed candidate.

    Returns None when no eligible track exists (caller uses centered fallback).
    Artifact reuse by plan fingerprint.
    """
    scene_bounds: list[tuple[float, float, str]] = []
    if scenes:
        for sc in scenes.scenes:
            scene_bounds.append((sc.start, sc.end, sc.id))

    try:
        plan = plan_from_analysis(
            analysis,
            source_width=source_width,
            source_height=source_height,
            output_width=output_width,
            output_height=output_height,
            scene_bounds=scene_bounds,
            cfg=cfg,
        )
    except ReframingUnavailable:
        return None

    # Reuse: plan computation is cheap pure math, so recompute-then-match.
    for existing in artifact_repo.list_for_source(source_id, "reframing-plan"):
        if (
            existing.meta.get("fingerprint") == plan.fingerprint
            and existing.storage_path
            and Path(existing.storage_path).is_file()
        ):
            log.info("reframing plan reused", extra={"context": {
                "candidate": analysis.candidate_id,
                "path": existing.storage_path}})
            return ReframingPlan.model_validate(
                json.loads(Path(existing.storage_path).read_text()))

    # Persist.
    plan_path = plan_dir / "reframing_plan.json"
    plan_path.parent.mkdir(parents=True, exist_ok=True)
    plan_path.write_text(plan.model_dump_json())
    artifact_repo.record(
        kind="reframing-plan",
        storage_path=str(plan_path),
        project_id=project_id,
        job_id=job_id,
        checksum_sha256=sha256_file(plan_path),
        size_bytes=plan_path.stat().st_size,
        source_id=source_id,
        meta={
            "fingerprint": plan.fingerprint,
            "mode": plan.mode,
            "detector": plan.detector,
            "candidate_id": analysis.candidate_id,
        },
    )
    log.info("reframing plan written", extra={"context": {
        "candidate": analysis.candidate_id,
        "keyframes": len(plan.keyframes),
        "crop": f"{plan.crop_width}x{plan.crop_height}",
        "fp": plan.fingerprint[:12]}})
    return plan
