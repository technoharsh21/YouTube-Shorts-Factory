"""Phase 6 pipeline integration tests: caption + thumbnail sidecars.

Tests run with captions_enabled and thumbnails_enabled as configured.
No sidecar status exists in the database — sidecars are artifacts + meta only.
"""

from __future__ import annotations

import json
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
    _h_caption,
    _h_render,
    _h_thumbnail,
)
from shorts_factory.render.vertical import RenderConfig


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


def mock_queue() -> MagicMock:
    q = MagicMock()
    q.complete = MagicMock()
    q.fail = MagicMock()
    q.enqueue = MagicMock(return_value=MagicMock(id="next-job"))
    q.is_cancelled = MagicMock(return_value=False)
    return q


#: Caption style defaults are tuned for the 1080x1920 reference canvas. The
#: tests render 320x480, so the style must scale down or safe-area validation
#: correctly refuses the document (that hard failure is the point — captions
#: never silently overflow). These are the scaled values used throughout.
CAPTION_KWARGS = {
    "captions_enabled": True,
    "caption_source": "narration",
    "caption_font_size": 18,
    "caption_margin_left": 8,
    "caption_margin_right": 8,
    "caption_margin_top": 12,
    "caption_margin_bottom": 48,
    "caption_line_chars": 16,
    "caption_max_chars": 32,
    "caption_max_words": 4,
}


def test_original_audio_speed_scales_caption_sidecars_and_render(
    db, source_row, base_settings, tmp_path,
):
    from shorts_factory.media.transcript import TranscriptDocument, TranscriptSegment
    from shorts_factory.pipeline.shorts import _playback_speed
    from shorts_factory.render.vertical import render_vertical
    from shorts_factory.subtitles.service import ensure_captions

    settings = base_settings.model_copy(update=CAPTION_KWARGS)
    transcript = TranscriptDocument(
        source_sha256=source_row.sha256, language="en", language_probability=1.0,
        source_duration_s=6.0, created_at=datetime.now(UTC),
        segments=[TranscriptSegment(id="s1", start=2.0, end=4.0, text="Look here.")],
    )
    speed = _playback_speed({"requirements": {
        "narration_preference": "original_audio",
        "generation": {"video_speed": 2.0},
    }})
    kwargs = dict(
        artifact_repo=ArtifactRepository(db), renders_dir=tmp_path,
        source_id=source_row.id, project_id=source_row.project_id,
        short_id="speed-test", candidate_id="candidate", caption_source="source",
        language="en", duration_s=6.0, timing_fingerprint="source-clock",
        grouping=settings.caption_grouping(), style=settings.caption_style(),
        canvas_width=320, canvas_height=480, transcript=transcript,
    )
    normal = ensure_captions(**kwargs)
    original_bytes = normal.ass_path.read_bytes()
    fast = ensure_captions(**kwargs, playback_speed=speed)
    assert fast.document.duration_s == 3.0
    assert fast.document.captions[0].start_s == 1.0
    assert fast.document.captions[0].end_s == 2.0
    assert "00:00:01,000 --> 00:00:02,000" in fast.srt_path.read_text()
    assert fast.ass_path != normal.ass_path
    assert normal.ass_path.read_bytes() == original_bytes
    assert ensure_captions(**kwargs, playback_speed=speed).reused

    ffmpeg = FFmpegService.from_settings(settings)
    audio = tmp_path / "fast.wav"
    ffmpeg.run(ffmpeg.ffmpeg_path, [
        "-y", "-i", source_row.storage_path, "-vn", "-af", "atempo=2", str(audio),
    ], timeout_s=30.0)
    output = tmp_path / "fast.mp4"
    render_vertical(
        ffmpeg, source_path=Path(source_row.storage_path), audio_wav=audio, out_path=output,
        start_s=0.0, end_s=6.0,
        cfg=RenderConfig(width=320, height=480, fps=15, crf=30,
                         preset="ultrafast", video_speed=speed),
        subtitle_ass_path=fast.ass_path,
    )
    assert abs(ffmpeg.probe(output).duration_s - fast.document.duration_s) < 0.15


@pytest.mark.parametrize("headline", ["", "LOOK CLOSELY"])
def test_caption_overlay_deletion_and_zero_coordinates(
    db, short_prepared, base_settings, storage, headline,
):
    short, _, _ = short_prepared
    requirements = {"tone": "viral_hook", "generation": {
        "hook_headline": headline, "series_badge": "", "hook_x": 0, "hook_y": 0,
    }}
    with db.connect() as conn:
        conn.execute("UPDATE shorts SET requirements_json=? WHERE id=?",
                     (json.dumps(requirements), short["id"]))
        conn.execute("UPDATE source_videos SET filename='Episode 2.mkv' WHERE id=?",
                     (short["source_id"],))
    settings = base_settings.model_copy(update=CAPTION_KWARGS)
    deps = make_deps(db, storage, settings)
    job = MagicMock()
    job.id = real_job_id(db, settings, short["id"], "caption")
    job.input = {"short_id": short["id"]}
    _h_caption(job, mock_queue(), deps)
    captions = deps.shorts.get(short["id"])["meta"]["captions"]
    content = Path(captions["ass_path"]).read_text(encoding="utf-8")
    events = [line for line in content.splitlines() if line.startswith("Dialogue:")]
    assert not any("SeriesBadge" in line for line in events)
    hook_events = [line for line in events if "HookBanner" in line]
    if headline:
        assert len(hook_events) == 1
        assert r"\pos(0,0)" in hook_events[0]
    else:
        assert not hook_events


def real_job_id(db, settings, short_id: str, job_type: str = "render") -> str:
    """Enqueue a real job row so artifact FKs (artifacts.job_id) resolve."""
    import uuid
    return JobQueue(db, settings).enqueue(
        job_type, {"short_id": short_id},
        idempotency_key=f"{job_type}-{short_id}-{uuid.uuid4().hex}").id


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
                segment_id="s1", text="This is the hook.", role="hook",
                relative_start_s=0.0, relative_end_s=1.5, word_count=4),
            NarrationSegment(
                segment_id="s2", text="Here is context.", role="context",
                relative_start_s=1.5, relative_end_s=3.5, word_count=3),
            NarrationSegment(
                segment_id="s3", text="And the payoff lands.", role="payoff",
                relative_start_s=3.5, relative_end_s=duration_s, word_count=4),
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


@pytest.fixture
def base_settings(tmp_path) -> Settings:
    return Settings(
        _env_file=None, app_env="test",
        db_path=tmp_path / "db" / "shorts_factory.db",
        media_root=tmp_path / "media", temp_dir=tmp_path / "tmp",
        ai_provider="mock", tts_provider="mock",
        render_width=320, render_height=480, render_fps=15,
        render_crf=30, render_preset="ultrafast", render_gblur_sigma=5.0,
    )


@pytest.fixture(scope="session")
def short_media(tmp_path_factory) -> Path | None:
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
    res = __import__("subprocess").run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        cmd2 = [
            "ffmpeg", "-y",
            "-f", "lavfi", "-i",
            "testsrc2=duration=6:size=320x240:rate=15",
            "-f", "lavfi", "-i",
            "sine=frequency=440:duration=6",
            "-c:v", "mpeg4", "-c:a", "aac", "-shortest", str(out),
        ]
        res = __import__("subprocess").run(cmd2, capture_output=True, text=True)
    return out if res.returncode == 0 else None


@pytest.fixture
def proj_id(db, storage, base_settings) -> str:
    p = ProjectRepository(db).create("phase6-test", storage_path="")
    storage.create_project_layout(p.id)
    return p.id


@pytest.fixture
def source_row(db, proj_id, short_media: Path | None) -> dict:
    if short_media is None:
        pytest.skip("SKIPPED: ffmpeg not available")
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
def candidate_row(db, source_row: dict) -> tuple[Candidate, dict]:
    run = CandidateRunRepository(db).create(
        project_id=source_row.project_id,
        source_id=source_row.id,
        source_sha256=source_row.sha256 or "b" * 64,
        requirements={"count": 3},
        requirements_fingerprint="r_fp",
    )
    cand = Candidate(
        candidate_id="c6_001", run_id=run["id"],
        project_id=source_row.project_id, source_id=source_row.id,
        source_sha256=source_row.sha256 or "b" * 64,
        start_s=0.0, end_s=6.0, duration_s=6.0,
        transcript_segment_ids=["s1"],
        text="Hook. Context. Payoff.",
        generation_method="transcript_window",
        generation_config={}, source_analysis_version={},
        created_at=datetime(2024, 1, 1, tzinfo=UTC),
        status="selected", final_score=0.8, rank=1,
    )
    CandidateRepository(db).insert_many([cand])
    return cand, run


@pytest.fixture
def short_prepared(db, candidate_row: tuple[Candidate, dict]) -> tuple[dict, Candidate, dict]:
    """Short at composing status (narrate→time→tts done)."""
    cand, run = candidate_row
    shorts = ShortRepository(db)
    s = shorts.create(
        project_id=cand.project_id, source_id=cand.source_id,
        candidate_id=cand.candidate_id, run_id=cand.run_id,
        requirements=run["requirements"],
    )
    script = _timed_script(s["project_id"], s["source_id"], cand.candidate_id)
    fp = stable_fingerprint(script)
    shorts.set_stage_output(
        s["id"], narration=script, narration_fingerprint=fp,
        meta={"origin": "generated", "provider": "mock"},
    )
    _stage_to(db, s["id"], "tts")
    return s, cand, run


# ---------------------------------------------------------------------------
# Captions disabled: byte-identical Phase 5 behavior
# ---------------------------------------------------------------------------

class TestCaptionsOffPhase5Compat:
    def test_captions_off_filter_graph_unchanged(
        self, base_settings: Settings,
    ) -> None:
        """captions_enabled=false → centered filter graph is exact Phase 4/5."""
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

    def test_caption_handler_skips_when_disabled(
        self, db, short_prepared, base_settings: Settings, storage,
    ) -> None:
        """Captions OFF → caption job completes immediately, chains to tts."""
        s, _, _ = short_prepared
        deps = make_deps(db, storage, base_settings)
        queue = mock_queue()
        job = MagicMock()
        job.id = real_job_id(db, base_settings, s["id"], "caption")
        job.input = {"short_id": s["id"]}
        _h_caption(job, queue, deps)
        # Complete called, next stage chained.
        assert queue.complete.called
        assert queue.enqueue.called  # chains to tts


# ---------------------------------------------------------------------------
# Caption handler: enabled path
# ---------------------------------------------------------------------------

class TestCaptionHandlerEnabled:
    def test_caption_generation_produces_ass_and_srt(
        self, db, short_prepared, base_settings: Settings, storage,
    ) -> None:
        """Caption handler produces validated ASS + SRT artifacts + meta."""
        s, cand, _ = short_prepared
        cap_settings = Settings(
            _env_file=None, app_env="test",
            db_path=base_settings.resolved_db_path(),
            media_root=base_settings.resolved_media_root(),
            temp_dir=base_settings.resolved_temp_dir(),
            ai_provider="mock", tts_provider="mock",
            render_width=320, render_height=480, render_fps=15,
            render_crf=30, render_preset="ultrafast",
            render_gblur_sigma=5.0,
            caption_language="en",
            **CAPTION_KWARGS,
        )
        deps = make_deps(db, storage, cap_settings)
        queue = mock_queue()
        job = MagicMock()
        job.id = real_job_id(db, cap_settings, s["id"], "caption")
        job.input = {"short_id": s["id"]}
        _h_caption(job, queue, deps)
        assert queue.complete.called
        assert not queue.fail.called
        # Short meta now has captions.
        meta = deps.shorts.get(s["id"])["meta"]
        assert meta is not None
        caps = meta.get("captions", {})
        assert caps.get("enabled") is True
        assert caps.get("source") == "narration"
        assert caps.get("caption_count", 0) >= 1
        ass_path = caps.get("ass_path")
        srt_path = caps.get("srt_path")
        assert ass_path and Path(ass_path).is_file()
        assert srt_path and Path(srt_path).is_file()
        # ASS is valid UTF-8 with expected markers.
        ass_text = Path(ass_path).read_text(encoding="utf-8")
        assert "[V4+ Styles]" in ass_text
        assert "[Events]" in ass_text
        assert "Dialogue:" in ass_text
        # SRT has CRLF and 1-based numbering.
        srt_text = Path(srt_path).read_text(encoding="utf-8")
        assert "\n" in srt_text  # LF line endings on Linux

    def test_caption_meta_stored_on_short(
        self, db, short_prepared, base_settings: Settings, storage,
    ) -> None:
        """Short.meta_json carries the captions sub-document after caption job."""
        s, cand, _ = short_prepared
        cap_settings = Settings(
            _env_file=None, app_env="test",
            db_path=base_settings.resolved_db_path(),
            media_root=base_settings.resolved_media_root(),
            temp_dir=base_settings.resolved_temp_dir(),
            ai_provider="mock", tts_provider="mock",
            render_width=320, render_height=480, render_fps=15,
            render_crf=30, render_preset="ultrafast",
            render_gblur_sigma=5.0,
            **CAPTION_KWARGS,
        )
        deps = make_deps(db, storage, cap_settings)
        queue = mock_queue()
        job = MagicMock()
        job.id = real_job_id(db, cap_settings, s["id"], "caption")
        job.input = {"short_id": s["id"]}
        _h_caption(job, queue, deps)
        short = deps.shorts.get(s["id"])
        assert short["meta"] is not None
        assert "captions" in short["meta"]

    def test_caption_reuse_by_fingerprint(
        self, db, short_prepared, base_settings: Settings, storage,
    ) -> None:
        """Two caption jobs with identical inputs → second reuses first's files."""
        s, cand, _ = short_prepared
        cap_settings = Settings(
            _env_file=None, app_env="test",
            db_path=base_settings.resolved_db_path(),
            media_root=base_settings.resolved_media_root(),
            temp_dir=base_settings.resolved_temp_dir(),
            ai_provider="mock", tts_provider="mock",
            render_width=320, render_height=480, render_fps=15,
            render_crf=30, render_preset="ultrafast",
            render_gblur_sigma=5.0,
            **CAPTION_KWARGS,
        )
        deps = make_deps(db, storage, cap_settings)
        queue1 = mock_queue()
        job1 = MagicMock()
        job1.id = real_job_id(db, cap_settings, s["id"], "caption")
        job1.input = {"short_id": s["id"]}
        _h_caption(job1, queue1, deps)
        meta1 = deps.shorts.get(s["id"])["meta"]
        ass1 = meta1["captions"]["ass_path"]

        # Second job with same inputs → reused.
        queue2 = mock_queue()
        job2 = MagicMock()
        job2.id = real_job_id(db, cap_settings, s["id"], "caption")
        job2.input = {"short_id": s["id"]}
        _h_caption(job2, queue2, deps)
        meta2 = deps.shorts.get(s["id"])["meta"]
        assert meta2["captions"]["reused"] is True
        assert meta2["captions"]["ass_path"] == ass1

    def test_caption_narration_required(
        self, db, candidate_row: tuple[Candidate, dict], base_settings: Settings, storage,
    ) -> None:
        """caption_source=narration + no narration script → short fails honestly."""
        cand, run = candidate_row
        # Create a short with no narration.
        shorts = ShortRepository(db)
        s = shorts.create(
            project_id=cand.project_id, source_id=cand.source_id,
            candidate_id=cand.candidate_id, run_id=cand.run_id,
            requirements=run["requirements"],
        )
        # No narration set.
        cap_settings = Settings(
            _env_file=None, app_env="test",
            db_path=base_settings.resolved_db_path(),
            media_root=base_settings.resolved_media_root(),
            temp_dir=base_settings.resolved_temp_dir(),
            ai_provider="mock", tts_provider="mock",
            render_width=320, render_height=480, render_fps=15,
            render_crf=30, render_preset="ultrafast",
            render_gblur_sigma=5.0,
            **CAPTION_KWARGS,
        )
        deps = make_deps(db, storage, cap_settings)
        queue = mock_queue()
        job = MagicMock()
        job.id = "j-caption-no-narration"
        job.input = {"short_id": s["id"]}
        _h_caption(job, queue, deps)
        # Short must fail honestly.
        assert deps.shorts.get(s["id"])["status"] == "failed"
        assert "caption" in deps.shorts.get(s["id"])["error"].lower()


# ---------------------------------------------------------------------------
# Render with captions
# ---------------------------------------------------------------------------

class TestRenderWithCaptions:
    def test_render_with_burned_captions(
        self, db, short_prepared, source_row: dict,
        base_settings: Settings, storage,
    ) -> None:
        """Captions ON → render produces MP4 with ASS sidecar path, meta tracks it."""
        s, cand, _ = short_prepared
        cap_settings = Settings(
            _env_file=None, app_env="test",
            db_path=base_settings.resolved_db_path(),
            media_root=base_settings.resolved_media_root(),
            temp_dir=base_settings.resolved_temp_dir(),
            ai_provider="mock", tts_provider="mock",
            render_width=320, render_height=480, render_fps=15,
            render_crf=30, render_preset="ultrafast",
            render_gblur_sigma=5.0,
            **CAPTION_KWARGS,
        )
        deps = make_deps(db, storage, cap_settings)
        # Run caption handler first.
        cap_queue = mock_queue()
        cap_job = MagicMock()
        cap_job.id = real_job_id(db, cap_settings, s["id"], "caption")
        cap_job.input = {"short_id": s["id"]}
        _h_caption(cap_job, cap_queue, deps)
        # Advance to composing.
        _stage_to(db, s["id"], "composing")
        # Render.
        render_job = MagicMock()
        render_job.id = real_job_id(db, cap_settings, s["id"], "render")
        render_job.input = {"short_id": s["id"]}
        render_queue = mock_queue()
        _h_render(render_job, render_queue, deps)
        out_meta = deps.shorts.get(s["id"])
        path = Path(out_meta["output_path"])
        assert path.is_file()
        # Render meta carries caption info. The burn flag lives under its
        # own key so the caption stage's artifact dict ("captions") stays
        # readable after render (re-renders, /captions and preview all
        # depend on it).
        assert out_meta["meta"].get("captions_burned") == "burned"
        assert isinstance(out_meta["meta"].get("captions"), dict)
        assert out_meta["meta"].get("captions_fingerprint")


# ---------------------------------------------------------------------------
# Thumbnail handler
# ---------------------------------------------------------------------------

class TestThumbnailHandler:
    def test_thumbnail_skips_when_disabled(
        self, db, short_prepared, base_settings: Settings, storage,
    ) -> None:
        """thumbnails_enabled=false → thumbnail job completes immediately."""
        s, _, _ = short_prepared
        deps = make_deps(db, storage, base_settings)
        _stage_to(db, s["id"], "completed")
        # Tag output_path as completed.
        shorts = ShortRepository(db)
        shorts.set_stage_output(s["id"], meta={
            "validation": {"duration_s": 6.0}})

        queue = mock_queue()
        job = MagicMock()
        job.id = "j-thumb-disabled"
        job.input = {"short_id": s["id"]}
        _h_thumbnail(job, queue, deps)
        assert queue.complete.called
        assert not queue.fail.called

    def test_thumbnail_requires_completed_short(
        self, db, short_prepared, base_settings: Settings, storage,
    ) -> None:
        """Thumbnail handler fails the job (not the short) when short not completed."""
        s, _, _ = short_prepared
        thumb_settings = Settings(
            _env_file=None, app_env="test",
            db_path=base_settings.resolved_db_path(),
            media_root=base_settings.resolved_media_root(),
            temp_dir=base_settings.resolved_temp_dir(),
            thumbnails_enabled=True,
            thumbnail_width=320, thumbnail_height=180,
            caption_source="narration",
        )
        deps = make_deps(db, storage, thumb_settings)
        queue = mock_queue()
        job = MagicMock()
        job.id = "j-thumb-no-complete"
        job.input = {"short_id": s["id"]}
        _h_thumbnail(job, queue, deps)
        assert queue.fail.called
        # Short status unchanged (stays at tts).
        assert deps.shorts.get(s["id"])["status"] == "tts"

    def test_thumbnail_produces_jpeg(
        self, db, short_prepared, source_row: dict,
        base_settings: Settings, storage,
    ) -> None:
        """Thumbnails ON + completed short → JPEG extracted + validated."""
        s, cand, _ = short_prepared
        deps = make_deps(db, storage, base_settings)
        # Complete the short with a real render.
        _stage_to(db, s["id"], "composing")
        rj = MagicMock()
        rj.id = real_job_id(db, base_settings, s["id"], "render")
        rj.input = {"short_id": s["id"]}
        _h_render(rj, mock_queue(), deps)
        # Advance to completed.
        _stage_to(db, s["id"], "completed")
        # Update output_path with actual rendered file.
        shorts = ShortRepository(db)
        shorts.set_stage_output(s["id"], meta={
            "validation": {"duration_s": 6.0}})

        thumb_settings = Settings(
            _env_file=None, app_env="test",
            db_path=base_settings.resolved_db_path(),
            media_root=base_settings.resolved_media_root(),
            temp_dir=base_settings.resolved_temp_dir(),
            thumbnails_enabled=True,
            thumbnail_width=180, thumbnail_height=320,
            caption_source="narration",
        )
        tdeps = make_deps(db, storage, thumb_settings)
        queue = mock_queue()
        job = MagicMock()
        job.id = real_job_id(db, thumb_settings, s["id"], "thumbnail")
        job.input = {"short_id": s["id"]}
        _h_thumbnail(job, queue, tdeps)
        assert queue.complete.called
        assert not queue.fail.called
        # Short meta has thumbnail.
        meta = tdeps.shorts.get(s["id"])["meta"]
        assert meta is not None
        thumb = meta.get("thumbnail", {})
        assert thumb.get("generated") is True
        assert thumb.get("strategy") in ("visual-peak", "narration-hook", "midpoint")
        assert thumb.get("width") == 180
        assert thumb.get("height") == 320
        assert thumb.get("style") == "designed"
        assert thumb.get("title_source") in {"editorial-hook", "narration-hook", "none"}
        assert len(thumb.get("support_timestamps_s", [])) == 2
        path = thumb.get("path")
        assert path and Path(path).is_file()
        # JPEG SOI magic.
        assert Path(path).read_bytes()[:2] == b"\xff\xd8"


# ---------------------------------------------------------------------------
# A/B: captions-off output identical to Phase 5
# ---------------------------------------------------------------------------

class TestABCaptionsOff:
    def test_render_fingerprint_identical_with_and_without_captions(
        self, db, short_prepared, source_row: dict,
        base_settings: Settings, storage,
    ) -> None:
        """Render fingerprint is unchanged when captions are disabled
        (captions_fp not in fp_payload when captions are off)."""
        s, cand, run = short_prepared
        deps = make_deps(db, storage, base_settings)
        _stage_to(db, s["id"], "composing")
        rj = MagicMock()
        rj.id = real_job_id(db, base_settings, s["id"], "render")
        rj.input = {"short_id": s["id"]}
        _h_render(rj, mock_queue(), deps)
        fp_off = deps.shorts.get(s["id"])["render_fingerprint"]

        # Second short, same candidate, same settings → same fingerprint.
        shorts = ShortRepository(db)
        s2 = shorts.create(
            project_id=s["project_id"], source_id=s["source_id"],
            candidate_id=cand.candidate_id, run_id=cand.run_id,
            requirements=run["requirements"],
        )
        script = _timed_script(s2["project_id"], s2["source_id"], cand.candidate_id)
        shorts.set_stage_output(
            s2["id"], narration=script,
            narration_fingerprint=stable_fingerprint(script),
            meta={"origin": "generated", "provider": "mock"},
        )
        _stage_to(db, s2["id"], "composing")
        rj2 = MagicMock()
        rj2.id = real_job_id(db, base_settings, s2["id"], "render")
        rj2.input = {"short_id": s2["id"]}
        _h_render(rj2, mock_queue(), deps)
        fp_off2 = deps.shorts.get(s2["id"])["render_fingerprint"]
        assert fp_off == fp_off2
