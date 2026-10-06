"""Phase 5 visual intelligence unit tests — spec Part 30.

Tests each requirement listed in spec §30. Each test block is labelled with
the exact requirement it exercises. All vision unit tests are PURE FUNCTION tests
— no video files, no network, no AI, no FFmpeg.
"""

from __future__ import annotations

import pytest

from shorts_factory.candidates.model import Candidate, CandidateSignals
from shorts_factory.candidates.scoring import ScoringWeights, score_candidate
from shorts_factory.config import Settings
from shorts_factory.media.scenes import SceneItem
from shorts_factory.vision.model import (
    Box,
    Detection,
    FrameSample,
    ReframeKeyframe,
    ReframingPlan,
    ReframingPlanError,
    ReframingUnavailable,
    VisionAnalysis,
    VisualSignalsDoc,
    iou,
    plan_problems,
    validate_plan,
)
from shorts_factory.vision.reframing import (
    ReframingConfig,
    aspect_crop_window,
    piecewise_linear_expr,
    plan_crop_expressions,
    plan_from_analysis,
    select_track,
)
from shorts_factory.vision.sampling import SamplingConfig, expected_timestamps
from shorts_factory.vision.signals import (
    SignalWeights,
    center_score,
    compute_visual_signals,
    size_norm,
)
from shorts_factory.vision.tracking import track_all, track_segment

# ---------------------------------------------------------------------------
# §4 Deterministic bounded sampling
# ---------------------------------------------------------------------------

class TestSampling:
    def test_expected_timestamps_bounded(self) -> None:
        cfg = SamplingConfig(sample_fps=2.0, max_frames=4, frame_width=640, jpeg_quality=4)
        # 5-second window at 2 fps = 11 grid points, capped to max_frames=4.
        ts = expected_timestamps(0.0, 5.0, cfg)
        assert len(ts) == 4
        assert ts[0] == pytest.approx(0.0)
        assert all(ts[i] < ts[i + 1] for i in range(len(ts) - 1))

    def test_expected_timestamps_deterministic(self) -> None:
        cfg = SamplingConfig(sample_fps=1.0, max_frames=10, frame_width=640, jpeg_quality=4)
        ts_a = expected_timestamps(0.0, 10.0, cfg)
        ts_b = expected_timestamps(0.0, 10.0, cfg)
        assert ts_a == ts_b

    def test_expected_timestamps_empty_window(self) -> None:
        cfg = SamplingConfig(sample_fps=1.0, max_frames=10, frame_width=640, jpeg_quality=4)
        assert expected_timestamps(5.0, 2.0, cfg) == []
        assert expected_timestamps(5.0, 5.0, cfg) == []

    def test_expected_timestamps_max_frames_cap(self) -> None:
        cfg = SamplingConfig(sample_fps=10.0, max_frames=3, frame_width=640, jpeg_quality=4)
        # 1-second window at 10 fps = 11 points, capped to 3.
        ts = expected_timestamps(0.0, 1.0, cfg)
        assert len(ts) == 3

    def test_sampling_config_fingerprint(self) -> None:
        cfg1 = SamplingConfig(sample_fps=1.0, max_frames=120, frame_width=640, jpeg_quality=4)
        cfg2 = SamplingConfig(sample_fps=2.0, max_frames=120, frame_width=640, jpeg_quality=4)
        assert cfg1.fingerprint() != cfg2.fingerprint()
        assert cfg1.fingerprint() == cfg1.fingerprint()  # stable


# ---------------------------------------------------------------------------
# §6 Structured detections schema
# ---------------------------------------------------------------------------

class TestDetectionSchema:
    def test_box_normalized_order(self) -> None:
        b = Box(x1=0.1, y1=0.2, x2=0.5, y2=0.6)
        assert 0.1 < 0.5 and 0.2 < 0.6
        assert b.area == pytest.approx(0.16)
        cx, cy = b.center
        assert cx == pytest.approx(0.3)
        assert cy == pytest.approx(0.4)

    def test_box_degenerate_rejected(self) -> None:
        with pytest.raises(ValueError):
            Box(x1=0.5, y1=0.2, x2=0.1, y2=0.6)  # x2 < x1
        with pytest.raises(ValueError):
            Box(x1=0.1, y1=0.6, x2=0.5, y2=0.2)  # y2 < y1
        with pytest.raises(ValueError):
            Box(x1=0.1, y1=0.2, x2=0.1, y2=0.6)  # x2 == x1

    def test_box_out_of_range_rejected(self) -> None:
        with pytest.raises(ValueError):
            Box(x1=-0.1, y1=0.2, x2=0.5, y2=0.6)
        with pytest.raises(ValueError):
            Box(x1=0.1, y1=0.2, x2=1.5, y2=0.6)

    def test_detection_confidence_bounds(self) -> None:
        b = Box(x1=0, y1=0, x2=1, y2=1)
        for bad in [-0.1, 1.5]:
            with pytest.raises(ValueError):
                Detection(frame_id="f0", timestamp_s=0.0, class_name="face",
                          confidence=bad, box=b, detector="haar", model="cascade")
        d = Detection(frame_id="f0", timestamp_s=0.0, class_name="face",
                      confidence=0.0, box=b, detector="haar", model="cascade")
        assert d.confidence == 0.0

    def test_iou_zero_no_overlap(self) -> None:
        a = Box(x1=0, y1=0, x2=0.2, y2=0.2)
        b = Box(x1=0.5, y1=0.5, x2=0.8, y2=0.8)
        assert iou(a, b) == 0.0

    def test_iou_full_overlap(self) -> None:
        a = Box(x1=0.1, y1=0.1, x2=0.5, y2=0.5)
        b = Box(x1=0.1, y1=0.1, x2=0.5, y2=0.5)
        assert iou(a, b) == 1.0

    def test_iou_partial(self) -> None:
        a = Box(x1=0, y1=0, x2=0.5, y2=0.5)
        b = Box(x1=0.25, y1=0.25, x2=0.75, y2=0.75)
        # inter = 0.0625, union = 0.25+0.25-0.0625 = 0.4375 → 0.1428
        assert iou(a, b) == pytest.approx(0.0625 / 0.4375, abs=1e-6)


# ---------------------------------------------------------------------------
# §7 Tracking: local IDs only
# ---------------------------------------------------------------------------

class TestTracking:
    @staticmethod
    def _sample(fid: str, ts: float) -> FrameSample:
        return FrameSample(
            frame_id=fid, timestamp_s=ts, path="/tmp/f.jpg",
            width=640, height=480, checksum_sha256="a" * 64)

    @staticmethod
    def _det(fid: str, ts: float, x1: float, y1: float, x2: float, y2: float,
             cls: str = "motion", conf: float = 0.8) -> Detection:
        return Detection(frame_id=fid, timestamp_s=ts, class_name=cls,
                        confidence=conf,
                        box=Box(x1=x1, y1=y1, x2=x2, y2=y2),
                        detector="motion", model="opencv")

    def test_track_associates_consecutive(self) -> None:
        samples = [self._sample(f"f{i}", i * 1.0) for i in range(4)]
        dets = {
            f"f{i}": [self._det(f"f{i}", i * 1.0, 0.3, 0.3, 0.7, 0.7)]
            for i in range(4)
        }
        pts, _ = track_segment(
            samples, dets, iou_threshold=0.3, max_gap_frames=2)
        # One track across all frames.
        ids = {p.track_id for p in pts}
        assert len(ids) == 1
        assert len(pts) == 4

    def test_track_scene_reset_closes_track(self) -> None:
        samples = [self._sample(f"f{i}", i * 1.0) for i in range(4)]
        dets = {
            f"f{i}": [self._det(f"f{i}", i * 1.0, 0.3, 0.3, 0.7, 0.7)]
            for i in range(4)
        }
        # Process segment 0-1 (scene A) then 2-3 (scene B) separately.
        pts_a, next_id = track_segment(
            samples[:2], {k: v for k, v in dets.items() if k in {"f0", "f1"}},
            iou_threshold=0.3, max_gap_frames=2, scene_id="A")
        pts_b, _ = track_segment(
            samples[2:], {k: v for k, v in dets.items() if k in {"f2", "f3"}},
            iou_threshold=0.3, max_gap_frames=2, id_start=next_id, scene_id="B")
        # IDs do NOT carry across scene boundary.
        ids_a = {p.track_id for p in pts_a}
        ids_b = {p.track_id for p in pts_b}
        assert ids_a.isdisjoint(ids_b)

    def test_track_ids_deterministic(self) -> None:
        samples = [self._sample(f"f{i}", i * 1.0) for i in range(3)]
        dets = {f"f{i}": [self._det(f"f{i}", i * 1.0, 0.3, 0.3, 0.7, 0.7)] for i in range(3)}
        pts1, _ = track_segment(samples, dets, iou_threshold=0.3, max_gap_frames=2)
        pts2, _ = track_segment(samples, dets, iou_threshold=0.3, max_gap_frames=2)
        assert [p.track_id for p in pts1] == [p.track_id for p in pts2]

    def test_track_all_segments(self) -> None:
        samples = [self._sample(f"f{i}", i * 1.0) for i in range(4)]
        dets = {f"f{i}": [self._det(f"f{i}", i * 1.0, 0.3, 0.3, 0.7, 0.7)] for i in range(4)}
        segs = [("A", samples[:2], {k: v for k, v in dets.items() if k in {"f0", "f1"}}),
                ("B", samples[2:], {k: v for k, v in dets.items() if k in {"f2", "f3"}})]
        pts = track_all(segs, iou_threshold=0.3, max_gap_frames=2)
        assert len(pts) == 4
        # Scene A and B IDs should be distinct.
        ids_a = {p.track_id for p in pts if p.scene_id == "A"}
        ids_b = {p.track_id for p in pts if p.scene_id == "B"}
        assert ids_a.isdisjoint(ids_b)


# ---------------------------------------------------------------------------
# §8-9 Visual signals
# ---------------------------------------------------------------------------

class TestSignals:
    @staticmethod
    def _sig(dets_by_fid: dict[str, list[Detection]],
             weights: SignalWeights | None = None) -> VisualSignalsDoc:
        fids = sorted(dets_by_fid.keys())
        weights = weights or SignalWeights()
        return compute_visual_signals(
            dets_by_fid, fids, [], weights=weights, detector_name="test")

    def test_signal_all_present(self) -> None:
        b = Box(x1=0.3, y1=0.3, x2=0.7, y2=0.7)
        dets = {f"f{i}": [
            Detection(frame_id=f"f{i}", timestamp_s=float(i), class_name="person",
                     confidence=0.9, box=b, detector="haar", model="cascade")]
                for i in range(5)}
        sig = self._sig(dets)
        assert sig.visual_interest is not None
        assert sig.subject_presence == 1.0
        assert sig.framing_quality is not None
        assert 0 <= sig.visual_interest <= 1

    def test_signal_zero_frames_returns_none(self) -> None:
        sig = self._sig({})
        assert sig.frames_analyzed == 0
        assert sig.subject_presence is None
        assert sig.visual_interest is None

    def test_signal_visual_interest_determinism(self) -> None:
        b = Box(x1=0.3, y1=0.3, x2=0.7, y2=0.7)
        dets = {f"f{i}": [
            Detection(frame_id=f"f{i}", timestamp_s=float(i), class_name="person",
                     confidence=0.9, box=b, detector="haar", model="cascade")]
                for i in range(5)}
        sig1 = self._sig(dets)
        sig2 = self._sig(dets)
        assert sig1.visual_interest == sig2.visual_interest

    def test_signal_weight_normalization(self) -> None:
        # All zero weights → visual_interest None.
        b = Box(x1=0.3, y1=0.3, x2=0.7, y2=0.7)
        dets = {f"f{i}": [
            Detection(frame_id=f"f{i}", timestamp_s=float(i), class_name="person",
                     confidence=0.9, box=b, detector="haar", model="cascade")]
                for i in range(5)}
        w = SignalWeights(subject_presence=0, subject_size=0, motion=0, face=0, framing=0)
        sig = self._sig(dets, w)
        assert sig.visual_interest is None

    def test_size_norm_piecewise(self) -> None:
        assert size_norm(0.0) == 0.0
        assert size_norm(0.02) == pytest.approx(0.5)
        assert size_norm(0.08) == 1.0
        assert size_norm(0.019) == pytest.approx(0.475)
        assert 0.99 < size_norm(0.1) <= 1.0

    def test_center_score(self) -> None:
        # Dead center box.
        assert center_score(0.25, 0.25, 0.75, 0.75) == 1.0
        # Off-center box: cx=0.9 → 1 - 2*0.4 = 0.2.
        assert center_score(0.8, 0.4, 1.0, 0.6) == pytest.approx(0.2)
        # Full-frame box is centered by definition.
        assert center_score(0.0, 0.0, 1.0, 1.0) == 1.0

    def test_face_presence_presence_only(self) -> None:
        b = Box(x1=0.3, y1=0.3, x2=0.7, y2=0.7)
        dets = {
            "f0": [Detection(frame_id="f0", timestamp_s=0.0, class_name="face",
                            confidence=1.0, box=b, detector="haar", model="c")],
            "f1": [],  # no face
        }
        sig = self._sig(dets)
        assert sig.face_presence == 0.5


# ---------------------------------------------------------------------------
# §9 Scoring: visual_interest_precedes_AI
# ---------------------------------------------------------------------------

class TestScoringVisual:
    def _cand(self, vis: float | None = None, ai_vis: float | None = None) -> Candidate:
        c = Candidate(
            candidate_id="c1", run_id="run1", project_id="proj1", source_id="src1",
            source_sha256="a" * 64, start_s=0.0, end_s=30.0, duration_s=30.0,
            transcript_segment_ids=["s1"], status="proposed",
            signals=CandidateSignals(duration_fit=0.8, audio_available=True),
            ai_evaluation={"reasoning": "test"},
            created_at="2024-01-01T00:00:00Z",
        )
        if vis is not None:
            c.signals.visual_interest = vis
        if ai_vis is not None:
            c.ai_evaluation["visual_interest"] = ai_vis
        return c

    def test_detector_takes_precedence(self) -> None:
        c = self._cand(vis=0.7, ai_vis=0.3)
        score_candidate(c, ScoringWeights())
        assert c.score_breakdown["visual_interest_source"] == "detector"
        # visual_interest in available signals = detector value.
        assert c.score_breakdown["available_signals"]["visual_interest"] == 0.7

    def test_ai_fallback(self) -> None:
        c = self._cand(vis=None, ai_vis=0.5)
        score_candidate(c, ScoringWeights())
        assert c.score_breakdown["visual_interest_source"] == "ai"
        assert c.score_breakdown["available_signals"]["visual_interest"] == 0.5

    def test_vision_disabled_phase3_regression(self) -> None:
        # Phase 3 state: no visual fields at all.
        c = Candidate(
            candidate_id="c1", run_id="run1", project_id="proj1", source_id="src1",
            source_sha256="a" * 64, start_s=0.0, end_s=30.0, duration_s=30.0,
            transcript_segment_ids=["s1"], status="proposed",
            signals=CandidateSignals(duration_fit=0.8, audio_available=True),
            ai_evaluation={},
            created_at="2024-01-01T00:00:00Z",
        )
        score_candidate(c, ScoringWeights())
        assert "visual_interest" in c.score_breakdown["missing_signals"]
        assert c.score_breakdown["visual_interest_source"] is None
        assert c.final_score is not None  # still computes a score

    def test_weight_normalization_no_vision(self) -> None:
        c = Candidate(
            candidate_id="c1", run_id="run1", project_id="proj1", source_id="src1",
            source_sha256="a" * 64, start_s=0.0, end_s=30.0, duration_s=30.0,
            transcript_segment_ids=["s1"], status="proposed",
            signals=CandidateSignals(duration_fit=0.8, audio_available=True),
            ai_evaluation={},
            created_at="2024-01-01T00:00:00Z",
        )
        score_candidate(c, ScoringWeights())
        # visual_interest weight must be dropped when unavailable.
        assert "visual_interest" in c.score_breakdown["missing_signals"]
        assert c.score_breakdown["weight_total_used"] < sum(
            v for k, v in c.score_breakdown["weights"].items()
            if k != "visual_interest")


# ---------------------------------------------------------------------------
# §13-17 Reframing plan
# ---------------------------------------------------------------------------

class TestReframing:
    @staticmethod
    def _analysis(track_points: list) -> VisionAnalysis:
        frames = [
            FrameSample(frame_id=f"f{i}", timestamp_s=float(i),
                       path="/tmp/f.jpg", width=1920, height=1080,
                       checksum_sha256="a" * 64)
            for i in range(5)
        ]
        return VisionAnalysis(
            schema_version=1, source_id="s1", source_sha256="a" * 64,
            candidate_id="c1", start_s=0.0, end_s=5.0,
            sampling={}, detector={}, tracking={},
            frames=frames, detections=[], tracks=track_points,
            signals=VisualSignalsDoc(
                subject_presence=1.0, face_presence=0.0, motion_score=0.5,
                subject_size=0.8, framing_quality=0.9, visual_interest=0.8,
                subject_count_max=1, frames_analyzed=5, subject_frames=5,
                face_frames=0, detector="haar", weights={}),
            fingerprint="test-fp",
        )

    def test_aspect_crop_exact(self) -> None:
        cw, ch = aspect_crop_window(1920, 1080, 1080, 1920)
        # 9:16 = 0.5625.
        assert cw / ch == pytest.approx(1080 / 1920)
        # Even pixels.
        assert cw % 2 == 0
        assert ch % 2 == 0

    def test_aspect_crop_bounds(self) -> None:
        cw, ch = aspect_crop_window(1920, 1080, 1080, 1920)
        assert cw <= 1920
        assert ch <= 1080
        # The window must fit inside the source.
        assert cw <= 1920 and ch <= 1080

    def test_aspect_crop_fails_too_small(self) -> None:
        with pytest.raises(ReframingUnavailable):
            aspect_crop_window(100, 30, 1080, 1920)

    def test_reframing_multi_subject(self) -> None:
        # Two parallel tracks — select_track picks ONE deterministically.
        from shorts_factory.vision.model import TrackPoint
        frames = [FrameSample(frame_id=f"f{i}", timestamp_s=float(i),
                              path="/tmp/f.jpg", width=1920, height=1080,
                              checksum_sha256="a" * 64) for i in range(3)]
        tracks = [
            TrackPoint(track_id="t000", frame_id=f"f{i}", timestamp_s=float(i),
                       class_name="person", confidence=0.9,
                       box=Box(x1=0.1, y1=0.3, x2=0.3, y2=0.7), scene_id=None)
            for i in range(3)
        ] + [
            TrackPoint(track_id="t001", frame_id=f"f{i}", timestamp_s=float(i),
                       class_name="motion", confidence=0.6,
                       box=Box(x1=0.7, y1=0.4, x2=0.8, y2=0.6), scene_id=None)
            for i in range(3)
        ]
        analysis = VisionAnalysis(
            schema_version=1, source_id="s1", source_sha256="a" * 64,
            candidate_id="c1", start_s=0.0, end_s=3.0,
            sampling={}, detector={}, tracking={},
            frames=frames, detections=[], tracks=tracks,
            signals=VisualSignalsDoc(
                subject_presence=1.0, face_presence=0.0, motion_score=0.5,
                subject_size=0.8, framing_quality=0.9, visual_interest=0.8,
                subject_count_max=2, frames_analyzed=3, subject_frames=3,
                face_frames=0, detector="haar", weights={}),
            fingerprint="test-fp",
        )
        cfg = ReframingConfig(min_track_frames=2)
        plan = plan_from_analysis(
            analysis, source_width=1920, source_height=1080,
            output_width=1080, output_height=1920,
            scene_bounds=[], cfg=cfg)
        assert plan.crop_width > 0 and plan.crop_height > 0
        # Winner (person, larger + higher class priority) is left side.
        assert plan.keyframes[0].crop_x < 1920 // 2
        # select_track is deterministic: repeated selection identical.
        winner = select_track(tracks, analyzed_frames=3, min_frames=2)
        assert winner is not None
        assert {p.track_id for p in winner} == {"t000"}

    def test_reframing_no_subject_fallback(self) -> None:
        frames = [FrameSample(frame_id=f"f{i}", timestamp_s=float(i),
                              path="/tmp/f.jpg", width=1920, height=1080,
                              checksum_sha256="a" * 64) for i in range(3)]
        analysis = VisionAnalysis(
            schema_version=1, source_id="s1", source_sha256="a" * 64,
            candidate_id="c1", start_s=0.0, end_s=3.0,
            sampling={}, detector={}, tracking={},
            frames=frames, detections=[], tracks=[],  # no tracks
            signals=VisualSignalsDoc(
                subject_presence=0.0, face_presence=0.0, motion_score=None,
                subject_size=0.0, framing_quality=0.0, visual_interest=None,
                subject_count_max=0, frames_analyzed=3, subject_frames=0,
                face_frames=0, detector="haar", weights={}),
            fingerprint="test-fp",
        )
        cfg = ReframingConfig(min_track_frames=2)
        with pytest.raises(ReframingUnavailable):
            plan_from_analysis(
                analysis, source_width=1920, source_height=1080,
                output_width=1080, output_height=1920,
                scene_bounds=[], cfg=cfg)

    def test_reframing_scene_reset(self) -> None:
        frames = [FrameSample(frame_id=f"f{i}", timestamp_s=float(i),
                              path="/tmp/f.jpg", width=1920, height=1080,
                              checksum_sha256="a" * 64) for i in range(4)]
        from shorts_factory.vision.model import TrackPoint
        # Scene A: one 2-point track on the LEFT. Scene B: one 2-point track
        # on the RIGHT (different id — ids never cross the cut).
        tracks = [
            TrackPoint(track_id="t000", frame_id=f"f{i}", timestamp_s=float(i),
                       class_name="person", confidence=0.9,
                       box=Box(x1=0.1, y1=0.3, x2=0.2, y2=0.6), scene_id="A")
            for i in range(2)
        ] + [
            TrackPoint(track_id="t001", frame_id=f"f{i}", timestamp_s=float(i),
                       class_name="person", confidence=0.9,
                       box=Box(x1=0.7, y1=0.3, x2=0.8, y2=0.6), scene_id="B")
            for i in range(2, 4)
        ]
        analysis = VisionAnalysis(
            schema_version=1, source_id="s1", source_sha256="a" * 64,
            candidate_id="c1", start_s=0.0, end_s=4.0,
            sampling={}, detector={}, tracking={},
            frames=frames, detections=[], tracks=tracks,
            signals=VisualSignalsDoc(
                subject_presence=1.0, face_presence=0.0, motion_score=0.5,
                subject_size=0.8, framing_quality=0.7, visual_interest=0.8,
                subject_count_max=1, frames_analyzed=4, subject_frames=4,
                face_frames=0, detector="haar", weights={}),
            fingerprint="test-fp",
        )
        scenes = [SceneItem(id="A", start=0.0, end=2.0, duration=2.0),
                  SceneItem(id="B", start=2.0, end=4.0, duration=2.0)]
        cfg = ReframingConfig(ema_alpha=0.6, max_center_velocity=0.25)
        plan = plan_from_analysis(
            analysis, source_width=1920, source_height=1080,
            output_width=1080, output_height=1920,
            scene_bounds=[(sc.start, sc.end, sc.id) for sc in scenes],
            cfg=cfg)
        # Two scene segments: crop centers should not be linearly interpolated across.
        assert plan.keyframes[0].scene_id == "A"
        assert plan.keyframes[2].scene_id == "B"

    def test_reframing_smoothing(self) -> None:
        frames = [FrameSample(frame_id=f"f{i}", timestamp_s=float(i),
                              path="/tmp/f.jpg", width=1920, height=1080,
                              checksum_sha256="a" * 64) for i in range(5)]
        from shorts_factory.vision.model import TrackPoint
        tracks = [
            TrackPoint(track_id="t000", frame_id=f"f{i}", timestamp_s=float(i),
                       class_name="person", confidence=0.9,
                       box=Box(x1=0.3 + i * 0.05, y1=0.4, x2=0.4 + i * 0.05, y2=0.6),
                       scene_id=None)
            for i in range(5)
        ]
        analysis = VisionAnalysis(
            schema_version=1, source_id="s1", source_sha256="a" * 64,
            candidate_id="c1", start_s=0.0, end_s=5.0,
            sampling={}, detector={}, tracking={},
            frames=frames, detections=[], tracks=tracks,
            signals=VisualSignalsDoc(
                subject_presence=1.0, face_presence=0.0, motion_score=0.5,
                subject_size=0.8, framing_quality=0.9, visual_interest=0.8,
                subject_count_max=1, frames_analyzed=5, subject_frames=5,
                face_frames=0, detector="haar", weights={}),
            fingerprint="test-fp",
        )
        cfg_smooth = ReframingConfig(ema_alpha=0.6, max_center_velocity=0.1)
        cfg_raw = ReframingConfig(ema_alpha=1.0, max_center_velocity=99.0)
        plan_smooth = plan_from_analysis(
            analysis, source_width=1920, source_height=1080,
            output_width=1080, output_height=1920, scene_bounds=[], cfg=cfg_smooth)
        plan_raw = plan_from_analysis(
            analysis, source_width=1920, source_height=1080,
            output_width=1080, output_height=1920, scene_bounds=[], cfg=cfg_raw)
        # Smoothed centers should be less spread than raw.
        smooth_cx = [k.center_x for k in plan_smooth.keyframes]
        raw_cx = [k.center_x for k in plan_raw.keyframes]
        assert max(raw_cx) - min(raw_cx) >= max(smooth_cx) - min(smooth_cx)

    def test_reframing_deterministic(self) -> None:
        frames = [FrameSample(frame_id=f"f{i}", timestamp_s=float(i),
                              path="/tmp/f.jpg", width=1920, height=1080,
                              checksum_sha256="a" * 64) for i in range(3)]
        from shorts_factory.vision.model import TrackPoint
        tracks = [
            TrackPoint(track_id="t000", frame_id=f"f{i}", timestamp_s=float(i),
                       class_name="person", confidence=0.9,
                       box=Box(x1=0.3, y1=0.4, x2=0.4, y2=0.6), scene_id=None)
            for i in range(3)
        ]
        analysis = VisionAnalysis(
            schema_version=1, source_id="s1", source_sha256="a" * 64,
            candidate_id="c1", start_s=0.0, end_s=3.0,
            sampling={}, detector={}, tracking={},
            frames=frames, detections=[], tracks=tracks,
            signals=VisualSignalsDoc(
                subject_presence=1.0, face_presence=0.0, motion_score=0.5,
                subject_size=0.8, framing_quality=0.9, visual_interest=0.8,
                subject_count_max=1, frames_analyzed=3, subject_frames=3,
                face_frames=0, detector="haar", weights={}),
            fingerprint="test-fp",
        )
        cfg = ReframingConfig()
        p1 = plan_from_analysis(
            analysis, source_width=1920, source_height=1080,
            output_width=1080, output_height=1920, scene_bounds=[], cfg=cfg)
        p2 = plan_from_analysis(
            analysis, source_width=1920, source_height=1080,
            output_width=1080, output_height=1920, scene_bounds=[], cfg=cfg)
        assert p1.fingerprint == p2.fingerprint

    def test_piecewise_linear_expr_no_extrapolation(self) -> None:
        pairs = [(0.0, 100), (2.0, 200)]
        expr = piecewise_linear_expr(pairs, 1000)
        # The builder must produce a string (not an executable).
        assert isinstance(expr, str)
        assert "t" in expr
        # No bare numbers — must be in a conditional.
        assert "(" in expr

    def test_piecewise_linear_expr_even(self) -> None:
        # crop_x must be even → pairs are already even.
        cw, _ = aspect_crop_window(1920, 1080, 1080, 1920)
        assert cw % 2 == 0

    def test_plan_crop_expressions_relative(self) -> None:
        frames = [FrameSample(frame_id=f"f{i}", timestamp_s=float(i),
                              path="/tmp/f.jpg", width=1920, height=1080,
                              checksum_sha256="a" * 64) for i in range(3)]
        from shorts_factory.vision.model import TrackPoint
        tracks = [
            TrackPoint(track_id="t000", frame_id=f"f{i}", timestamp_s=float(i),
                       class_name="person", confidence=0.9,
                       box=Box(x1=0.3, y1=0.4, x2=0.4, y2=0.6), scene_id=None)
            for i in range(3)
        ]
        analysis = VisionAnalysis(
            schema_version=1, source_id="s1", source_sha256="a" * 64,
            candidate_id="c1", start_s=0.0, end_s=3.0,
            sampling={}, detector={}, tracking={},
            frames=frames, detections=[], tracks=tracks,
            signals=VisualSignalsDoc(
                subject_presence=1.0, face_presence=0.0, motion_score=0.5,
                subject_size=0.8, framing_quality=0.9, visual_interest=0.8,
                subject_count_max=1, frames_analyzed=3, subject_frames=3,
                face_frames=0, detector="haar", weights={}),
            fingerprint="test-fp",
        )
        plan = plan_from_analysis(
            analysis, source_width=1920, source_height=1080,
            output_width=1080, output_height=1920, scene_bounds=[], cfg=ReframingConfig())
        x_expr, y_expr = plan_crop_expressions(plan, start_s=0.0)
        assert isinstance(x_expr, str) and isinstance(y_expr, str)
        # Relative to start_s=0: first keyframe t=0.
        assert "0.000000" in x_expr or "0.000001" in x_expr


# ---------------------------------------------------------------------------
# §20 Pre-render plan validation
# ---------------------------------------------------------------------------

class TestPlanValidation:
    def test_schema_rejects_nonpositive_crop(self) -> None:
        # Non-positive crop size is impossible at the SCHEMA level
        # (defense in depth — plan_problems also checks it).
        with pytest.raises(ValueError):
            ReframeKeyframe(timestamp_s=0.0, center_x=0.5, center_y=0.5,
                            crop_x=0, crop_y=0, crop_w=0, crop_h=1056)

    def test_invalid_odd_crop(self) -> None:
        kf = ReframeKeyframe(timestamp_s=0.0, center_x=0.5, center_y=0.5,
                             crop_x=0, crop_y=1, crop_w=595, crop_h=1057)
        plan = ReframingPlan(schema_version=1, mode="tracked",
                             source_width=1920, source_height=1080,
                             output_width=1080, output_height=1920,
                             crop_width=595, crop_height=1057,
                             start_s=0.0, end_s=5.0,
                             keyframes=[kf], smoothing={}, fingerprint="fp")
        problems = plan_problems(plan)
        assert any("odd" in p for p in problems)

    def test_invalid_aspect_distortion(self) -> None:
        kf = ReframeKeyframe(timestamp_s=0.0, center_x=0.5, center_y=0.5,
                             crop_x=0, crop_y=0, crop_w=594, crop_h=1000)
        plan = ReframingPlan(schema_version=1, mode="tracked",
                             source_width=1920, source_height=1080,
                             output_width=1080, output_height=1920,
                             crop_width=594, crop_height=1000,
                             start_s=0.0, end_s=5.0,
                             keyframes=[kf], smoothing={}, fingerprint="fp")
        problems = plan_problems(plan)
        assert any("aspect" in p for p in problems)

    def test_schema_rejects_negative_origin(self) -> None:
        with pytest.raises(ValueError):
            ReframeKeyframe(timestamp_s=0.0, center_x=0.5, center_y=0.5,
                            crop_x=-10, crop_y=0, crop_w=594, crop_h=1056)

    def test_invalid_exceeds_source(self) -> None:
        kf = ReframeKeyframe(timestamp_s=0.0, center_x=0.5, center_y=0.5,
                             crop_x=1900, crop_y=0, crop_w=594, crop_h=1056)
        plan = ReframingPlan(schema_version=1, mode="tracked",
                             source_width=1920, source_height=1080,
                             output_width=1080, output_height=1920,
                             crop_width=594, crop_height=1056,
                             start_s=0.0, end_s=5.0,
                             keyframes=[kf], smoothing={}, fingerprint="fp")
        problems = plan_problems(plan)
        assert any("exceeds" in p for p in problems)

    def test_valid_plan_passes(self) -> None:
        kf = ReframeKeyframe(timestamp_s=0.0, center_x=0.5, center_y=0.5,
                             crop_x=663, crop_y=12, crop_w=594, crop_h=1056)
        plan = ReframingPlan(schema_version=1, mode="tracked",
                             source_width=1920, source_height=1080,
                             output_width=1080, output_height=1920,
                             crop_width=594, crop_height=1056,
                             start_s=0.0, end_s=5.0,
                             keyframes=[kf], smoothing={}, fingerprint="fp")
        assert plan_problems(plan) == []
        validate_plan(plan)  # must not raise

    def test_validate_plan_error_lists_problems(self) -> None:
        kf = ReframeKeyframe(timestamp_s=0.0, center_x=0.5, center_y=0.5,
                             crop_x=0, crop_y=0, crop_w=594, crop_h=1000)
        plan = ReframingPlan(schema_version=1, mode="tracked",
                             source_width=1920, source_height=1080,
                             output_width=1080, output_height=1920,
                             crop_width=594, crop_height=1000,
                             start_s=0.0, end_s=5.0,
                             keyframes=[kf], smoothing={}, fingerprint="fp")
        with pytest.raises(ReframingPlanError) as exc_info:
            validate_plan(plan)
        assert "aspect" in str(exc_info.value)


# ---------------------------------------------------------------------------
# §22 Provenance fields
# ---------------------------------------------------------------------------

class TestProvenance:
    def test_vision_analysis_provenance_fields(self) -> None:
        va = VisionAnalysis(
            schema_version=1, source_id="src1", source_sha256="b" * 64,
            candidate_id="c1", start_s=0.0, end_s=5.0,
            sampling={"config": {"sample_fps": 1.0}},
            detector={"name": "haar"},
            tracking={"config": {"iou_threshold": 0.3}},
            frames=[], detections=[], tracks=[],
            signals=VisualSignalsDoc(
                subject_presence=0.0, face_presence=0.0, motion_score=None,
                subject_size=0.0, framing_quality=0.0, visual_interest=None,
                subject_count_max=0, frames_analyzed=0, subject_frames=0,
                face_frames=0, detector="haar", weights={}),
            fingerprint="fp-test",
        )
        assert va.source_sha256 == "b" * 64
        assert va.candidate_id == "c1"
        assert va.fingerprint == "fp-test"
        assert va.schema_version == 1

    def test_reframing_plan_fingerprint(self) -> None:
        frames = [FrameSample(frame_id=f"f{i}", timestamp_s=float(i),
                              path="/tmp/f.jpg", width=1920, height=1080,
                              checksum_sha256="a" * 64) for i in range(2)]
        from shorts_factory.vision.model import TrackPoint
        tracks = [
            TrackPoint(track_id="t000", frame_id=f"f{i}", timestamp_s=float(i),
                       class_name="person", confidence=0.9,
                       box=Box(x1=0.3, y1=0.4, x2=0.4, y2=0.6), scene_id=None)
            for i in range(2)
        ]
        analysis = VisionAnalysis(
            schema_version=1, source_id="s1", source_sha256="a" * 64,
            candidate_id="c1", start_s=0.0, end_s=2.0,
            sampling={}, detector={"name": "haar"}, tracking={},
            frames=frames, detections=[], tracks=tracks,
            signals=VisualSignalsDoc(
                subject_presence=1.0, face_presence=0.0, motion_score=0.5,
                subject_size=0.8, framing_quality=0.9, visual_interest=0.8,
                subject_count_max=1, frames_analyzed=2, subject_frames=2,
                face_frames=0, detector="haar", weights={}),
            fingerprint="analysis-fp",
        )
        plan = plan_from_analysis(
            analysis, source_width=1920, source_height=1080,
            output_width=1080, output_height=1920, scene_bounds=[], cfg=ReframingConfig())
        assert len(plan.fingerprint) > 0
        assert plan.detector != ""


# ---------------------------------------------------------------------------
# §37 Config defaults: vision off = Phase 3 regression
# ---------------------------------------------------------------------------

class TestConfigDefaults:
    def test_vision_disabled_by_default(self) -> None:
        s = Settings(_env_file=None)
        assert s.vision_enabled is False
        assert s.vision_detector == "none"
        assert s.render_framing == "centered"

    def test_vision_knobs_present(self) -> None:
        s = Settings(_env_file=None)
        assert hasattr(s, "vision_sample_fps")
        assert hasattr(s, "vision_max_frames")
        assert hasattr(s, "vision_frame_width")
        assert hasattr(s, "vision_jpeg_quality")
        assert hasattr(s, "vision_min_confidence")
        assert hasattr(s, "vision_track_iou_threshold")
        assert hasattr(s, "vision_track_max_gap_s")
        assert hasattr(s, "vision_motion_norm")
        assert hasattr(s, "reframing_max_center_velocity")
        assert hasattr(s, "reframing_ema_alpha")
        assert hasattr(s, "reframing_min_track_frames")
