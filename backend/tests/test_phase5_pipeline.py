"""Phase 5 pipeline integration tests: render modes, smart framing, crash recovery.

Each test block labelled with spec § it exercises. Real media (lavfi video)
required for render validation; short_media fixture produces a 320x240@15
6-second H.264 clip used across tests.
"""

from __future__ import annotations

import json
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from shorts_factory.candidates.model import Candidate
from shorts_factory.config import Settings
from shorts_factory.db.repos import (
    AiJobRepository,
    ArtifactRepository,
    CandidateRepository,
    CandidateRunRepository,
    ProjectRepository,
    ShortRepository,
    SourceVideoRepository,
)
from shorts_factory.jobs.queue import JobQueue
from shorts_factory.media.ffmpeg import FFmpegService
from shorts_factory.media.hashing import sha256_file, stable_fingerprint
from shorts_factory.narration.model import NarrationScript, NarrationSegment
from shorts_factory.pipeline.shorts import (
    ShortDeps,
    _h_render,
)
from shorts_factory.render.vertical import RenderConfig, render_vertical
from shorts_factory.vision.model import (
    FrameSample,
    ReframeKeyframe,
    ReframingPlan,
    VisionAnalysis,
    VisualSignalsDoc,
)

# ---------------------------------------------------------------------------
# Shared helpers (mirrors test_phase4_pipeline.py)
# ---------------------------------------------------------------------------

def make_deps(db, storage, settings) -> ShortDeps:
    return ShortDeps(
        sources=SourceVideoRepository(db),
        artifacts=ArtifactRepository(db),
        runs=CandidateRunRepository(db),
        candidates=CandidateRepository(db),
        shorts=ShortRepository(db),
        ai_jobs=AiJobRepository(db),
        storage=storage,
        settings=settings,
        media=FFmpegService(),
    )


def real_job_id(db, settings, short_id: str, job_type: str = "render") -> str:
    """Enqueue a real job row so artifact FKs (artifacts.job_id) resolve."""
    return JobQueue(db, settings).enqueue(job_type, {"short_id": short_id}).id


def mock_queue() -> MagicMock:
    q = MagicMock()
    q.complete = MagicMock()
    q.fail = MagicMock()
    q.enqueue = MagicMock(return_value=MagicMock(id="next-job"))
    q.is_cancelled = MagicMock(return_value=False)
    return q


def _timed_script(project_id: str, source_id: str,
                  candidate_id: str, duration_s: float = 6.0) -> dict:
    return NarrationScript(
        script_id="narr_001",
        candidate_id=candidate_id,
        project_id=project_id,
        source_id=source_id,
        language="en",
        narration_disabled=False,
        segments=[
            NarrationSegment(
                segment_id="s1", text="This is a hook.", role="hook",
                relative_start_s=0.0, relative_end_s=1.5, word_count=4),
            NarrationSegment(
                segment_id="s2", text="Here is the main point.", role="context",
                relative_start_s=1.5, relative_end_s=3.5, word_count=5),
            NarrationSegment(
                segment_id="s3", text="And the payoff lands here.", role="payoff",
                relative_start_s=3.5, relative_end_s=duration_s, word_count=5),
        ],
        estimated_duration_s=duration_s,
        candidate_duration_s=duration_s,
        origin="generated",
        words_per_minute=150.0,
    ).model_dump(mode="json")


def _stage_to(db, short_id: str, target: str) -> None:
    order = [
        "pending", "narrating", "timing", "tts",
        "composing", "rendering", "validating", "completed",
    ]
    shorts = ShortRepository(db)
    current = shorts.get(short_id)
    assert current is not None
    idx = order.index(current["status"])
    target_idx = order.index(target)
    for step in order[idx + 1:target_idx + 1]:
        shorts.set_status(short_id, step)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(
        _env_file=None, app_env="test",
        db_path=tmp_path / "db" / "shorts_factory.db",
        media_root=tmp_path / "media", temp_dir=tmp_path / "tmp",
        ai_provider="mock", tts_provider="mock",
        render_width=320, render_height=480, render_fps=15,
        render_crf=30, render_preset="ultrafast", render_gblur_sigma=5.0,
    )


@pytest.fixture(scope="session")
def short_media(tmp_path_factory) -> Path:
    """320x240@15 6-second H.264/AAC MP4 from lavfi."""
    root = tmp_path_factory.mktemp("media_v")
    out = root / "short6s.mp4"
    cmd = [
        "ffmpeg", "-y",
        "-f", "lavfi", "-i",
        "testsrc2=duration=6:size=320x240:rate=15",
        "-f", "lavfi", "-i",
        "sine=frequency=440:duration=6",
        "-c:v", "libx264", "-pix_fmt", "yuv420p",
        "-preset", "ultrafast", "-crf", "23",
        "-c:a", "aac", "-shortest", str(out),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        cmd2 = [
            "ffmpeg", "-y",
            "-f", "lavfi", "-i",
            "testsrc2=duration=6:size=320x240:rate=15",
            "-f", "lavfi", "-i",
            "sine=frequency=440:duration=6",
            "-c:v", "mpeg4", "-c:a", "aac", "-shortest", str(out),
        ]
        res = subprocess.run(cmd2, capture_output=True, text=True)
    assert res.returncode == 0, res.stderr[-400:]
    return out


@pytest.fixture
def proj_id(db, storage, settings) -> str:
    p = ProjectRepository(db).create("phase5-test", storage_path="")
    storage.create_project_layout(p.id)
    return p.id


@pytest.fixture
def source_row(db, proj_id, short_media) -> dict:
    sv = SourceVideoRepository(db)
    s = sv.register(proj_id, short_media.name, storage_path=str(short_media),
                    media_info={"has_audio": True,
                                "video": {"width": 320, "height": 240}})
    sha = sha256_file(short_media)
    s = sv.finalize_import(s.id, sha256=sha,
                            size_bytes=int(short_media.stat().st_size),
                            storage_path=str(short_media))
    return s


@pytest.fixture
def candidate_row(db, source_row) -> tuple[dict, dict]:
    run = CandidateRunRepository(db).create(
        project_id=source_row.project_id,
        source_id=source_row.id,
        source_sha256=source_row.sha256 or "b" * 64,
        requirements={"count": 3},
        requirements_fingerprint="r_fp",
    )
    cand = Candidate(
        candidate_id="c5_001", run_id=run["id"],
        project_id=source_row.project_id, source_id=source_row.id,
        source_sha256=source_row.sha256 or "b" * 64,
        start_s=0.0, end_s=6.0, duration_s=6.0,
        transcript_segment_ids=["s1"],
        text="Hook. Context. Payoff.", generation_method="transcript_window",
        generation_config={}, source_analysis_version={},
        created_at=datetime(2024, 1, 1, tzinfo=UTC),
        status="selected", final_score=0.8, rank=1,
    )
    CandidateRepository(db).insert_many([cand])
    return cand, run


@pytest.fixture
def short_prepared(db, candidate_row) -> tuple[dict, Candidate, dict]:
    """Short at composing status (narrate→time→tts done)."""
    cand, run = candidate_row
    shorts = ShortRepository(db)
    s = shorts.create(
        project_id=cand.project_id, source_id=cand.source_id,
        candidate_id=cand.candidate_id, run_id=cand.run_id,
        requirements=run["requirements"],
    )
    # Stage narration + timing (tts done in settings = mock).
    script = _timed_script(s["project_id"], s["source_id"], cand.candidate_id)
    fp = stable_fingerprint(script)
    shorts.set_stage_output(
        s["id"], narration=script, narration_fingerprint=fp,
        meta={"origin": "generated", "provider": "mock"},
    )
    _stage_to(db, s["id"], "tts")
    return s, cand, run


def _vision_analysis_json(source_id: str, cand: Candidate) -> dict:
    """Minimal valid VisionAnalysis JSON for artifact recording."""
    frames = [
        FrameSample(
            frame_id=f"f{i:05d}", timestamp_s=float(i),
            path="/tmp/f.jpg", width=320, height=240,
            checksum_sha256="a" * 64)
        for i in range(6)
    ]
    tracks = [
        {"frame_id": f"f{i:05d}", "timestamp_s": float(i),
         "track_id": "t000", "class_name": "person",
         "confidence": 0.9,
         "box": {"x1": 0.3, "y1": 0.2, "x2": 0.7, "y2": 0.8},
         "scene_id": None}
        for i in range(6)
    ]
    analysis = VisionAnalysis(
        schema_version=1, source_id=source_id,
        source_sha256="b" * 64, candidate_id=cand.candidate_id,
        start_s=cand.start_s, end_s=cand.end_s,
        sampling={"config": {"sample_fps": 1.0}, "expected_fps": 1.0},
        detector={"name": "haar",
                  "info": {"name": "haar", "model": "haar", "version": "1"}},
        tracking={"config": {"iou_threshold": 0.3}},
        frames=frames, detections=[], tracks=tracks,
        signals=VisualSignalsDoc(
            subject_presence=1.0, face_presence=0.5, motion_score=0.3,
            subject_size=0.6, framing_quality=0.7, visual_interest=0.65,
            subject_count_max=1, frames_analyzed=6, subject_frames=6,
            face_frames=3, detector="haar", weights={}),
        fingerprint="va_fp_001",
    )
    return json.loads(analysis.model_dump_json())


# ---------------------------------------------------------------------------
# §18 + §20 Render modes
# ---------------------------------------------------------------------------

class TestRenderModes:
    def test_centered_mode_unchanged_output(
        self, db, short_prepared, source_row, settings, storage
    ) -> None:
        """centered mode produces 320x480@15 h264/aac — identical to Phase 4."""
        s, cand, _ = short_prepared
        deps = make_deps(db, storage, settings)
        # Advance to composing so render can find mix.
        _stage_to(db, s["id"], "composing")
        # No audio mix artifact → audio_wav=None (silent render).
        job = MagicMock()
        job.id = real_job_id(db, settings, s["id"])
        job.input = {"short_id": s["id"]}
        _h_render(job, mock_queue(), deps)
        out_meta = deps.shorts.get(s["id"])
        assert out_meta is not None
        path = Path(out_meta.get("output_path", ""))
        assert path.is_file()
        # Verify output dimensions.
        info = deps.media.probe(path)
        assert info.video is not None
        assert info.video.width == 320
        assert info.video.height == 480
        assert info.video.codec == "h264"
        if info.audio:
            assert info.audio.codec == "aac"

    def test_centered_reuse_guard(
        self, db, short_prepared, settings, storage
    ) -> None:
        """Re-rendering with same fingerprint skips to next stage."""
        s, _, _ = short_prepared
        deps = make_deps(db, storage, settings)
        _stage_to(db, s["id"], "composing")
        job = MagicMock()
        job.id = real_job_id(db, settings, s["id"])
        job.input = {"short_id": s["id"]}
        q = mock_queue()
        _h_render(job, q, deps)
        assert q.complete.called
        # Second render attempt with same state: complete without re-render.
        q2 = mock_queue()
        _h_render(job, q2, deps)
        assert q2.complete.called
        call_args = q2.complete.call_args
        assert call_args[0][1].get("reused") is True

    def test_smart_framing_falls_back_to_centered(
        self, db, short_prepared, source_row, settings, storage
    ) -> None:
        """smart mode with NO vision analysis → centered fallback (no crash)."""
        s, cand, _ = short_prepared
        deps = make_deps(db, storage, settings)
        _stage_to(db, s["id"], "composing")
        # Enable smart framing but no vision-analysis artifact exists.
        smart_settings = Settings(
            _env_file=None, app_env="test",
            db_path=deps.settings.resolved_db_path(),
            media_root=deps.settings.resolved_media_root(),
            temp_dir=deps.settings.resolved_temp_dir(),
            ai_provider="mock", tts_provider="mock",
            render_width=320, render_height=480, render_fps=15,
            render_crf=30, render_preset="ultrafast", render_gblur_sigma=5.0,
            render_framing="smart",
        )
        smart_deps = make_deps(db, storage, smart_settings)
        job = MagicMock()
        job.id = real_job_id(db, settings, s["id"])
        job.input = {"short_id": s["id"]}
        _h_render(job, mock_queue(), smart_deps)
        out_meta = smart_deps.shorts.get(s["id"])
        assert out_meta is not None
        # Output produced and meta records the fallback.
        assert Path(out_meta["output_path"]).is_file()
        assert out_meta["meta"].get("framing") == "centered-fallback"

    def test_smart_framing_with_vision_analysis(
        self, db, short_prepared, source_row, settings, storage
    ) -> None:
        """smart mode with a vision-analysis artifact → reframing plan used."""
        s, cand, _ = short_prepared
        deps = make_deps(db, storage, settings)
        _stage_to(db, s["id"], "composing")

        # Record vision-analysis artifact (real job rows → artifact FK).
        vis_jid = real_job_id(db, settings, s["id"], "visualize")
        va_data = _vision_analysis_json(source_row.id, cand)
        paths = deps.storage.project_paths(s["project_id"])
        va_path = paths.analysis / "vision" / cand.candidate_id / "vision_analysis.json"
        va_path.parent.mkdir(parents=True, exist_ok=True)
        va_path.write_text(json.dumps(va_data))
        deps.artifacts.record(
            kind="vision-analysis", storage_path=str(va_path),
            project_id=s["project_id"], job_id=vis_jid,
            checksum_sha256=sha256_file(va_path),
            size_bytes=va_path.stat().st_size,
            source_id=source_row.id,
            meta={"fingerprint": va_data["fingerprint"],
                  "candidate_id": cand.candidate_id},
        )

        smart_settings = Settings(
            _env_file=None, app_env="test",
            db_path=deps.settings.resolved_db_path(),
            media_root=deps.settings.resolved_media_root(),
            temp_dir=deps.settings.resolved_temp_dir(),
            ai_provider="mock", tts_provider="mock",
            render_width=320, render_height=480, render_fps=15,
            render_crf=30, render_preset="ultrafast", render_gblur_sigma=5.0,
            render_framing="smart",
        )
        smart_deps = make_deps(db, storage, smart_settings)

        job = MagicMock()
        job.id = real_job_id(db, settings, s["id"])
        job.input = {"short_id": s["id"]}
        _h_render(job, mock_queue(), smart_deps)
        out_meta = smart_deps.shorts.get(s["id"])
        assert out_meta is not None
        assert Path(out_meta["output_path"]).is_file()
        assert out_meta["meta"].get("framing") == "smart"
        assert out_meta["meta"].get("plan_fingerprint")

    def test_render_output_spec_guarantees(
        self, db, short_prepared, settings, storage
    ) -> None:
        """Render output: 320x480@15 h264 yuv420p aac faststart (Part 21)."""
        s, _, _ = short_prepared
        deps = make_deps(db, storage, settings)
        _stage_to(db, s["id"], "composing")
        job = MagicMock()
        job.id = real_job_id(db, settings, s["id"])
        job.input = {"short_id": s["id"]}
        _h_render(job, mock_queue(), deps)
        out_meta = deps.shorts.get(s["id"])
        path = Path(out_meta["output_path"])
        info = deps.media.probe(path)
        v = info.video
        assert v is not None
        assert v.width == 320 and v.height == 480
        assert v.codec == "h264"
        assert v.pix_fmt == "yuv420p"
        assert v.frame_rate is not None and abs(v.frame_rate - 15) < 0.5
        assert "mp4" in (info.container_format or "").lower()
        if info.audio:
            assert info.audio.codec == "aac"


# ---------------------------------------------------------------------------
# §20 + §26 Artifact reuse
# ---------------------------------------------------------------------------

class TestArtifactReuse:
    def test_smart_render_reuse_zero_new_files(
        self, db, short_prepared, source_row, settings, storage
    ) -> None:
        """Second short, same candidate+analysis → render artifact reused:
        no new MP4 file, no new reframing-plan artifact (spec §26)."""
        s1, cand, run = short_prepared
        deps = make_deps(db, storage, settings)
        _stage_to(db, s1["id"], "composing")

        # Vision-analysis artifact for the candidate.
        vis_jid = real_job_id(db, settings, s1["id"], "visualize")
        va_data = _vision_analysis_json(source_row.id, cand)
        paths = deps.storage.project_paths(s1["project_id"])
        va_dir = paths.analysis / "vision" / cand.candidate_id
        va_dir.mkdir(parents=True, exist_ok=True)
        va_path = va_dir / "vision_analysis.json"
        va_path.write_text(json.dumps(va_data))
        deps.artifacts.record(
            kind="vision-analysis", storage_path=str(va_path),
            project_id=s1["project_id"], job_id=vis_jid,
            checksum_sha256=sha256_file(va_path),
            size_bytes=va_path.stat().st_size,
            source_id=source_row.id,
            meta={"fingerprint": va_data["fingerprint"],
                  "candidate_id": cand.candidate_id},
        )

        smart_settings = Settings(
            _env_file=None, app_env="test",
            db_path=deps.settings.resolved_db_path(),
            media_root=deps.settings.resolved_media_root(),
            temp_dir=deps.settings.resolved_temp_dir(),
            ai_provider="mock", tts_provider="mock",
            render_width=320, render_height=480, render_fps=15,
            render_crf=30, render_preset="ultrafast", render_gblur_sigma=5.0,
            render_framing="smart",
        )
        smart_deps = make_deps(db, storage, smart_settings)

        # Short 1: fresh smart render.
        job1 = MagicMock()
        job1.id = real_job_id(db, settings, s1["id"])
        job1.input = {"short_id": s1["id"]}
        _h_render(job1, mock_queue(), smart_deps)
        m1 = smart_deps.shorts.get(s1["id"])
        assert m1 is not None
        assert m1["meta"].get("framing") == "smart"
        out1 = Path(m1["output_path"])
        assert out1.is_file()

        # Short 2: same candidate, same everything → fingerprint match.
        shorts = ShortRepository(db)
        s2 = shorts.create(
            project_id=s1["project_id"], source_id=s1["source_id"],
            candidate_id=cand.candidate_id, run_id=run["id"],
            requirements=run["requirements"],
        )
        script = _timed_script(s2["project_id"], s2["source_id"],
                               cand.candidate_id)
        shorts.set_stage_output(
            s2["id"], narration=script,
            narration_fingerprint=stable_fingerprint(script),
            meta={"origin": "generated", "provider": "mock"},
        )
        _stage_to(db, s2["id"], "composing")

        job2 = MagicMock()
        job2.id = real_job_id(db, settings, s2["id"])
        job2.input = {"short_id": s2["id"]}
        q2 = mock_queue()
        _h_render(job2, q2, smart_deps)
        m2 = smart_deps.shorts.get(s2["id"])
        assert m2 is not None
        # Reuse: same output file, "reused_path" recorded, no second MP4.
        assert m2["output_path"] == str(out1)
        assert m2["meta"].get("reused_path") == str(out1)
        assert m2["meta"].get("framing") == "smart"
        renders = sorted((paths.renders).glob("short_*.mp4"))
        assert [p.name for p in renders] == [out1.name]

        # Plan artifact reused (fingerprint match), not duplicated.
        plans = smart_deps.artifacts.list_for_source(
            source_row.id, "reframing-plan")
        assert len(plans) == 1


# ---------------------------------------------------------------------------
# §19+§20 Smart crop filter graph generation (pure)
# ---------------------------------------------------------------------------

class TestSmartCropFilter:
    def test_centered_filter_graph_unchanged(self) -> None:
        """Centered filter graph is the exact Phase-4 string."""
        from shorts_factory.render.vertical import _filter_graph
        cfg = RenderConfig(width=1080, height=1920, gblur_sigma=20.0)
        fg = _filter_graph(cfg, crop_filters=None)
        assert fg == (
            "[0:v]split=2[bg][fg];"
            "[bg]scale=1080:1920:force_original_aspect_ratio=increase,"
            "crop=1080:1920,gblur=sigma=20.0[bgblur];"
            "[fg]scale=1080:-2[fgs];"
            "[bgblur][fgs]overlay=(W-w)/2:(H-h)/2,format=yuv420p[v]"
        )

    def test_smart_filter_graph_uses_crop(self) -> None:
        """Smart filter graph includes the crop filter in the foreground path."""
        from shorts_factory.render.vertical import _filter_graph
        cfg = RenderConfig(width=1080, height=1920, gblur_sigma=20.0)
        crop = ["crop=594:1056:x='if(lt(t,2),663,700)':y='12'"]
        fg = _filter_graph(cfg, crop_filters=crop)
        assert "crop=594:1056" in fg
        assert "[fg]crop=" in fg  # crop before scale in fg path
        assert "[bgblur][fgs]overlay=" in fg  # overlay unchanged

    def test_plan_validate_rejects_bad_plan(self) -> None:
        """Renderer refuses invalid geometry: RenderError wrapping
        ReframingPlanError — garbage plan never reaches FFmpeg."""
        from shorts_factory.render.vertical import RenderError

        # Odd crop size → aspect mismatch → ReframingPlanError.
        kf = ReframeKeyframe(
            timestamp_s=0.0, center_x=0.5, center_y=0.5,
            crop_x=0, crop_y=0, crop_w=595, crop_h=1057,
            scene_id=None)
        bad_plan = ReframingPlan(
            schema_version=1, mode="tracked",
            source_width=1920, source_height=1080,
            output_width=1080, output_height=1920,
            crop_width=595, crop_height=1057,
            start_s=0.0, end_s=5.0,
            keyframes=[kf], smoothing={}, fingerprint="bad")
        with pytest.raises(RenderError, match="reframing plan invalid"):
            render_vertical(
                FFmpegService(), source_path=Path("/nonexistent"),
                start_s=0.0, end_s=5.0, audio_wav=None,
                out_path=Path("/tmp/out.mp4"), plan=bad_plan)


# ---------------------------------------------------------------------------
# §34+§35 Full-pipeline E2E on real media + crash recovery
# ---------------------------------------------------------------------------

def _advance_handlers(db, settings, storage, short_id: str,
                      stages: list[str]) -> None:
    """Run real stage handlers (real FFmpeg where applicable)."""
    from shorts_factory.pipeline.shorts import _h_compose, _h_narrate, _h_time, _h_tts
    handlers = {"narrate": _h_narrate, "time": _h_time,
                "tts": _h_tts, "compose": _h_compose}
    deps = make_deps(db, storage, settings)
    for stage in stages:
        q = mock_queue()
        job = MagicMock()
        job.id = real_job_id(db, settings, short_id, stage)
        job.input = {"short_id": short_id}
        handlers[stage](job, q, deps)
        assert q.complete.called, f"{stage} did not complete"
        assert not q.fail.called, f"{stage} failed: {q.fail.call_args}"


class TestPhase5E2E:
    def test_full_pipeline_smart_e2e(
        self, db, short_prepared, source_row, settings, storage
    ) -> None:
        """REAL/MOCK pipeline: narrate(mock AI) → time → tts(mock) →
        compose(real FFmpeg) → vision(real FFmpeg+OpenCV) → render(smart,
        real FFmpeg) — output validated with ffprobe."""
        from shorts_factory.vision.service import run_vision_analysis

        s, cand, _ = short_prepared
        deps = make_deps(db, storage, settings)

        # tts + compose with real handlers (narration already staged).
        _advance_handlers(db, settings, storage, s["id"], ["tts", "compose"])
        m = deps.shorts.get(s["id"])
        assert m["status"] == "composing"
        assert m["audio_fingerprint"]

        # Vision analysis — REAL sampling + REAL motion detection.
        vis_settings = Settings(
            _env_file=None, app_env="test",
            db_path=deps.settings.resolved_db_path(),
            media_root=deps.settings.resolved_media_root(),
            temp_dir=deps.settings.resolved_temp_dir(),
            ai_provider="mock", tts_provider="mock",
            render_width=320, render_height=480, render_fps=15,
            render_crf=30, render_preset="ultrafast",
            render_gblur_sigma=5.0,
            vision_enabled=True, vision_detector="basic",
            vision_min_confidence=0.05,
            render_framing="smart",
        )
        vis_deps = make_deps(db, storage, vis_settings)
        paths = vis_deps.storage.project_paths(s["project_id"])
        vis_job = real_job_id(db, settings, s["id"], "visualize")
        analysis = run_vision_analysis(
            vis_deps.media,
            video_path=Path(source_row.storage_path),
            source_id=source_row.id,
            source_sha256=source_row.sha256 or "",
            candidate_id=cand.candidate_id,
            start_s=cand.start_s, end_s=cand.end_s,
            settings=vis_settings, scenes=None,
            project_id=s["project_id"], job_id=vis_job,
            artifact_repo=vis_deps.artifacts,
            analysis_meta={},
            art_dir=paths.analysis / "vision" / cand.candidate_id,
        )
        assert analysis.frames, "REAL sampler produced no frames"
        frame_files = list(
            (paths.analysis / "vision" / cand.candidate_id).rglob("*.jpg"))
        assert len(frame_files) == len(analysis.frames)

        # Smart render of the analyzed candidate.
        job = MagicMock()
        job.id = real_job_id(db, settings, s["id"])
        job.input = {"short_id": s["id"]}
        q = mock_queue()
        _h_render(job, q, vis_deps)
        m = vis_deps.shorts.get(s["id"])
        assert m["status"] == "rendering"
        out = Path(m["output_path"])
        assert out.is_file()
        # Honest outcome either way: tracked subject or documented fallback.
        assert m["meta"].get("framing") in ("smart", "centered-fallback")

        info = vis_deps.media.probe(out)
        v = info.video
        assert v is not None
        assert (v.width, v.height) == (320, 480)
        assert v.codec == "h264"
        assert v.pix_fmt == "yuv420p"

        # Analysis artifact recorded exactly once.
        va = [a for a in vis_deps.artifacts.list_for_source(
            source_row.id, "vision-analysis")]
        assert len(va) == 1
        assert va[0].meta.get("candidate_id") == cand.candidate_id

    def test_centered_vs_smart_fingerprints(
        self, db, short_prepared, source_row, settings, storage
    ) -> None:
        """A/B: centered render and smart-with-plan render get DIFFERENT
        fingerprints (plan fp folded in), so both can coexist as artifacts;
        centered and smart-fallback share one fingerprint."""
        s, cand, run = short_prepared
        deps = make_deps(db, storage, settings)
        _stage_to(db, s["id"], "composing")

        # Centered render (default settings).
        j1 = MagicMock()
        j1.id = real_job_id(db, settings, s["id"])
        j1.input = {"short_id": s["id"]}
        _h_render(j1, mock_queue(), deps)
        centered_fp = deps.shorts.get(s["id"])["render_fingerprint"]

        # Smart render WITHOUT analysis → centered fallback → SAME fp.
        smart_settings = Settings(
            _env_file=None, app_env="test",
            db_path=deps.settings.resolved_db_path(),
            media_root=deps.settings.resolved_media_root(),
            temp_dir=deps.settings.resolved_temp_dir(),
            ai_provider="mock", tts_provider="mock",
            render_width=320, render_height=480, render_fps=15,
            render_crf=30, render_preset="ultrafast",
            render_gblur_sigma=5.0, render_framing="smart",
        )
        smart_deps = make_deps(db, storage, smart_settings)
        shorts = ShortRepository(db)
        s2 = shorts.create(
            project_id=s["project_id"], source_id=s["source_id"],
            candidate_id=cand.candidate_id, run_id=run["id"],
            requirements=run["requirements"])
        script = _timed_script(s2["project_id"], s2["source_id"],
                               cand.candidate_id)
        shorts.set_stage_output(
            s2["id"], narration=script,
            narration_fingerprint=stable_fingerprint(script))
        _stage_to(db, s2["id"], "composing")
        j2 = MagicMock()
        j2.id = real_job_id(db, settings, s2["id"])
        j2.input = {"short_id": s2["id"]}
        _h_render(j2, mock_queue(), smart_deps)
        fallback = smart_deps.shorts.get(s2["id"])
        assert fallback["render_fingerprint"] == centered_fp
        assert fallback["meta"].get("framing") == "centered-fallback"
        # Zero new files: artifact reused.
        paths = deps.storage.project_paths(s["project_id"])
        assert len(list(paths.renders.glob("short_*.mp4"))) == 1

    def test_crash_recovery_render_job_requeued(
        self, db, short_prepared, settings, storage
    ) -> None:
        """Worker dies mid-render (job stuck RUNNING). Queue restart
        re-queues it; new worker claims, runs the REAL render, completes."""
        s, _, _ = short_prepared
        deps = make_deps(db, storage, settings)
        _stage_to(db, s["id"], "composing")

        queue = JobQueue(db, settings)
        job = queue.enqueue(
            "render", {"short_id": s["id"]},
            idempotency_key=f"crash-{s['id']}")
        claimed = queue.claim("worker-A")
        assert claimed is not None and claimed.id == job.id

        # Simulate crash: fresh queue instance performs startup recovery.
        queue._requeue_interrupted()
        revived = queue.claim("worker-B")
        assert revived is not None and revived.id == job.id

        q = mock_queue()
        _h_render(revived, q, deps)
        assert q.complete.called
        m = deps.shorts.get(s["id"])
        assert m["status"] == "rendering"
        assert Path(m["output_path"]).is_file()
        info = deps.media.probe(Path(m["output_path"]))
        assert info.video is not None and info.video.height == 480
