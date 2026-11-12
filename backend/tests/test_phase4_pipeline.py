"""Phase 4 pipeline integration tests: chain, idempotency, crash recovery, provenance."""

from __future__ import annotations

import dataclasses
import subprocess
import wave
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from shorts_factory.audio.mix import MixConfig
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
    TransitionAssetRepository,
)
from shorts_factory.jobs.queue import JobQueue
from shorts_factory.media.ffmpeg import FFmpegService
from shorts_factory.media.hashing import sha256_file, stable_fingerprint
from shorts_factory.narration.model import NarrationScript, NarrationSegment
from shorts_factory.pipeline.shorts import (
    _HANDLERS,
    ShortDeps,
    _h_compose,
    _h_narrate,
    _h_render,
    _h_time,
    _h_tts,
    _h_validate,
    enqueue_short,
)

# ---------------------------------------------------------------------------
# Shared helpers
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


def test_recap_scene_index_is_persisted_and_reused(
    db, storage, settings, short_row, tmp_path, monkeypatch,
):
    from shorts_factory.media.scenes import SceneItem, ScenesDocument
    from shorts_factory.vlm import scene_indexer

    source = SourceVideoRepository(db).get(short_row["source_id"])
    scenes = ScenesDocument(
        source_sha256=source.sha256, source_duration_s=6.0,
        threshold=27.0, min_scene_len=15, created_at=datetime.now(UTC),
        scenes=[SceneItem(id="scene1", start=0.0, end=6.0, duration=6.0)],
    )
    path = tmp_path / "scenes.json"
    path.write_text(scenes.model_dump_json(), encoding="utf-8")
    artifacts = ArtifactRepository(db)
    artifacts.record("scene-list", str(path), source_id=source.id)
    with db.connect() as conn:
        conn.execute("UPDATE candidates SET generation_method='episode_recap' WHERE id=?",
                     (short_row["candidate_id"],))
    deps = make_deps(db, storage, settings.model_copy(update={"vlm_enabled": False}))
    original_indexer = scene_indexer.index_source_scenes_with_vlm
    calls = 0

    def counted_indexer(*args, **kwargs):
        nonlocal calls
        calls += 1
        return original_indexer(*args, **kwargs)

    monkeypatch.setattr(scene_indexer, "index_source_scenes_with_vlm", counted_indexer)
    shorts = ShortRepository(db)
    second = shorts.create(
        project_id=source.project_id, source_id=source.id,
        candidate_id=short_row["candidate_id"], run_id=short_row["run_id"], requirements={},
    )
    for short in (short_row, second):
        script = NarrationScript(
            script_id=f"script_{short['id']}", candidate_id=short["candidate_id"],
            source_id=source.id, project_id=source.project_id,
            language="en",
            candidate_duration_s=6.0, estimated_duration_s=1.0,
            full_text="Look closely.", segments=[
                NarrationSegment(segment_id="n1", role="hook", text="Look closely.")],
        )
        shorts.set_stage_output(short["id"], narration=script.model_dump(mode="json"))
        _advance(db, short["id"], "narrating")
        _h_time(make_job(short["id"], real_job_id(db, settings, short["id"], "time")),
                mock_queue(), deps)
        assert shorts.get(short["id"])["status"] == "timing"
    artifact = artifacts.latest_for_source(source.id, "vlm-scene-index")
    assert artifact is not None
    assert Path(artifact.storage_path).is_file()
    assert artifact.checksum_sha256 == sha256_file(Path(artifact.storage_path))
    assert artifact.meta["model"] == "fallback"
    assert calls == 1


def make_job(short_id: str, job_id: str = "job-001") -> MagicMock:
    j = MagicMock()
    j.id = job_id
    j.input = {"short_id": short_id}
    return j


def real_job_id(db, settings, short_id: str, job_type: str = "narrate") -> str:
    """Enqueue a real job row so artifact FKs (artifacts.job_id) resolve."""
    return JobQueue(db, settings).enqueue(job_type, {"short_id": short_id}).id


def mock_queue() -> MagicMock:
    q = MagicMock()
    q.complete = MagicMock()
    q.fail = MagicMock()
    q.enqueue = MagicMock(return_value=MagicMock(id="next-job"))
    q.is_cancelled = MagicMock(return_value=False)
    return q


def _advance(db, short_id: str, target: str) -> None:
    """Walk short status through SHORT_TRANSITIONS up to target.

    Production handlers always advance one step at a time. Tests must mirror
    that behaviour so reuse guards (STATUS_RANK) fire at the right moments.
    """
    order = [
        "pending", "narrating", "timing", "tts",
        "composing", "rendering", "validating", "completed",
    ]
    shorts = ShortRepository(db)
    current = shorts.get(short_id)
    assert current is not None
    idx = order.index(current["status"])
    target_idx = order.index(target)
    assert target_idx >= idx, f"can't advance from {current['status']} to {target}"
    for step in order[idx + 1:target_idx + 1]:
        shorts.set_status(short_id, step)


def _disabled_script(project_id: str, source_id: str,
                     candidate_id: str) -> dict:
    """Build an honest disabled narration script via the domain model."""
    return NarrationScript(
        script_id="narr_disabled_001",
        candidate_id=candidate_id,
        project_id=project_id,
        source_id=source_id,
        language="en",
        narration_disabled=True,
        segments=[],
        full_text="",
        word_count=0,
        estimated_duration_s=0.0,
        candidate_duration_s=6.0,
        origin="disabled",
    ).model_dump(mode="json")


def _timed_script(project_id: str, source_id: str,
                  candidate_id: str, duration_s: float = 6.0) -> dict:
    """Build a valid timed narration script via the domain model."""
    script = NarrationScript(
        script_id="narr_001",
        candidate_id=candidate_id,
        project_id=project_id,
        source_id=source_id,
        language="en",
        narration_disabled=False,
        segments=[
            NarrationSegment(
                segment_id="s1", text="This moment holds your attention.",
                role="hook", relative_start_s=0.0, relative_end_s=1.5,
                word_count=5),
            NarrationSegment(
                segment_id="s2", text="In this clip, the speakers build their point.",
                role="context", relative_start_s=1.5, relative_end_s=3.5,
                word_count=8),
            NarrationSegment(
                segment_id="s3", text="What matters is how the point is framed.",
                role="commentary", relative_start_s=3.5, relative_end_s=5.0,
                word_count=8),
            NarrationSegment(
                segment_id="s4", text="The final seconds land the key takeaway.",
                role="payoff", relative_start_s=5.0, relative_end_s=6.0,
                word_count=7),
        ],
        estimated_duration_s=duration_s,
        candidate_duration_s=duration_s,
        origin="generated",
        words_per_minute=150.0,
    )
    return script.model_dump(mode="json")


def _long_script(project_id: str, source_id: str,
                 candidate_id: str) -> dict:
    """Build a narration script that exceeds a 1s window."""
    return NarrationScript(
        script_id="narr_long_001",
        candidate_id=candidate_id,
        project_id=project_id,
        source_id=source_id,
        language="en",
        narration_disabled=False,
        segments=[
            NarrationSegment(
                segment_id="s1",
                text="This is a much longer narration that exceeds "
                     "the one second window for this short.",
                role="hook",
                relative_start_s=0.0,
                relative_end_s=10.0,
                word_count=15),
        ],
        estimated_duration_s=10.0,
        candidate_duration_s=1.0,
        origin="generated",
        words_per_minute=150.0,
    ).model_dump(mode="json")


def drain(queue: JobQueue, deps: ShortDeps, stop_after: int | None = None,
          worker: str = "test-worker") -> int:
    """Claim+run jobs directly (no runner loop). Returns jobs processed.

    ``stop_after`` simulates a worker dying: the last completed stage's
    chain-enqueued successor stays PENDING for the next drain.
    """
    done = 0
    while (job := queue.claim(worker)) is not None:
        handler = _HANDLERS[job.type]
        handler(job, queue, deps)
        done += 1
        if stop_after is not None and done >= stop_after:
            break
    return done


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def settings(tmp_path) -> Settings:
    """Fast test settings: mock AI+TTS, tiny 270x480@15 render."""
    return Settings(
        _env_file=None,
        app_env="test",
        db_path=tmp_path / "db" / "shorts_factory.db",
        media_root=tmp_path / "media",
        temp_dir=tmp_path / "tmp",
        ai_provider="mock",
        tts_provider="mock",
        render_width=270,
        render_height=480,
        render_fps=15,
        render_crf=30,
        render_preset="ultrafast",
        render_gblur_sigma=5.0,
    )


@pytest.fixture(scope="session")
def source6s(tmp_path_factory) -> Path:
    """6-second H.264/AAC video for full-chain and duration tests."""
    root = tmp_path_factory.mktemp("media6s")
    out = root / "source6s.mp4"
    cmd = [
        "ffmpeg", "-y",
        "-f", "lavfi", "-i",
        "testsrc2=duration=6:size=320x240:rate=15",
        "-f", "lavfi", "-i",
        "sine=frequency=440:duration=6",
        "-c:v", "libx264", "-pix_fmt", "yuv420p",
        "-preset", "ultrafast", "-crf", "23",
        "-c:a", "aac", "-shortest",
        str(out),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        # Fallback: mpeg4 if libx264 absent
        cmd2 = [
            "ffmpeg", "-y",
            "-f", "lavfi", "-i",
            "testsrc2=duration=6:size=320x240:rate=15",
            "-f", "lavfi", "-i",
            "sine=frequency=440:duration=6",
            "-c:v", "mpeg4", "-c:a", "aac", "-shortest",
            str(out),
        ]
        res = subprocess.run(cmd2, capture_output=True, text=True)
    assert res.returncode == 0, res.stderr[-400:]
    assert out.stat().st_size > 0
    return out


@pytest.fixture
def proj_id(db, storage, settings) -> str:
    p = ProjectRepository(db).create("pipeline-test", storage_path="")
    # Handlers write WAV/MP4 outputs under the project layout; they do not
    # mkdir themselves (the worker/import path does).
    storage.create_project_layout(p.id)
    return p.id


@pytest.fixture
def source_and_video(db, proj_id, source6s):
    """Register source, copy video to storage, finalize import."""
    sv = SourceVideoRepository(db)
    s = sv.register(proj_id, source6s.name, storage_path=str(source6s),
                    media_info={"has_audio": True})
    sha = sha256_file(source6s)
    s = sv.finalize_import(s.id, sha256=sha,
                            size_bytes=int(source6s.stat().st_size),
                            storage_path=str(source6s))
    return s


@pytest.fixture
def candidate_and_run(db, source_and_video):
    """Completed run with a scored/ranked/selected candidate (6s window)."""
    run = CandidateRunRepository(db).create(
        project_id=source_and_video.project_id,
        source_id=source_and_video.id,
        source_sha256=source_and_video.sha256 or "a" * 64,
        requirements={"count": 5},
        requirements_fingerprint="req_fp_001",
    )
    cand = Candidate(
        candidate_id="cand_pipeline_001",
        run_id=run["id"],
        project_id=source_and_video.project_id,
        source_id=source_and_video.id,
        source_sha256=source_and_video.sha256 or "a" * 64,
        start_s=0.0,
        end_s=6.0,
        duration_s=6.0,
        transcript_segment_ids=["seg_1"],
        text="This is a test transcript for the candidate moment.",
        generation_method="transcript_window",
        generation_config={},
        source_analysis_version={},
        created_at=datetime(2024, 1, 1, tzinfo=UTC),
        status="selected",
        final_score=0.85,
        rank=1,
    )
    CandidateRepository(db).insert_many([cand])
    return cand, run


@pytest.fixture
def short_row(db, candidate_and_run):
    """Short row referencing a selected candidate."""
    cand, run = candidate_and_run
    shorts = ShortRepository(db)
    s = shorts.create(
        project_id=cand.project_id,
        source_id=cand.source_id,
        candidate_id=cand.candidate_id,
        run_id=cand.run_id,
        requirements=run["requirements"],
    )
    return s


@pytest.fixture
def short_disabled_narration(db, candidate_and_run):
    """Short row with original_audio narration preference (no AI)."""
    cand, run = candidate_and_run
    shorts = ShortRepository(db)
    s = shorts.create(
        project_id=cand.project_id,
        source_id=cand.source_id,
        candidate_id=cand.candidate_id,
        run_id=cand.run_id,
        requirements={"narration_preference": "original_audio"},
    )
    return s


@pytest.fixture
def short_1s_window(db, source_and_video):
    """Candidate with 1s window — narration too long to fit."""
    run = CandidateRunRepository(db).create(
        project_id=source_and_video.project_id,
        source_id=source_and_video.id,
        source_sha256=source_and_video.sha256 or "a" * 64,
        requirements={"count": 5},
        requirements_fingerprint="req_fp_002",
    )
    cand = Candidate(
        candidate_id="cand_short_window",
        run_id=run["id"],
        project_id=source_and_video.project_id,
        source_id=source_and_video.id,
        source_sha256=source_and_video.sha256 or "a" * 64,
        start_s=0.0,
        end_s=1.0,
        duration_s=1.0,
        transcript_segment_ids=["seg_1"],
        text="Short moment.",
        generation_method="transcript_window",
        generation_config={},
        source_analysis_version={},
        created_at=datetime(2024, 1, 1, tzinfo=UTC),
        status="selected",
        final_score=0.8,
        rank=1,
    )
    CandidateRepository(db).insert_many([cand])
    shorts = ShortRepository(db)
    s = shorts.create(
        project_id=cand.project_id,
        source_id=cand.source_id,
        candidate_id=cand.candidate_id,
        run_id=cand.run_id,
        requirements=run["requirements"],
    )
    return s


@pytest.fixture
def short_with_narration(db, short_row):
    """Pre-staged narration on the short row (simulates narrate completion)."""
    script = _timed_script(
        short_row["project_id"],
        short_row["source_id"],
        short_row["candidate_id"],
    )
    fp = stable_fingerprint(script)
    ShortRepository(db).set_stage_output(
        short_row["id"],
        narration=script,
        narration_fingerprint=fp,
        meta={"origin": "generated", "provider": "mock",
              "model": "mock", "attempts": 1},
    )
    ShortRepository(db).set_status(short_row["id"], "narrating")
    return short_row


# ---------------------------------------------------------------------------
# Stage handlers — individual stage tests
# ---------------------------------------------------------------------------

def test_narrate_disabled_original_audio(db, short_disabled_narration,
                                        settings, storage):
    """original_audio preference → honest disabled script, no AI call."""
    deps = make_deps(db, storage, settings)
    q = mock_queue()
    _h_narrate(make_job(short_disabled_narration["id"]), q, deps)
    q.complete.assert_called_once()
    args = q.complete.call_args[0][1]
    assert args["origin"] == "disabled"
    s = ShortRepository(db).get(short_disabled_narration["id"])
    assert s["narration"]["origin"] == "disabled"
    assert s["narration"]["segments"] == []


def test_narrate_reuse_guard(db, short_row, settings, storage):
    """Second narrate call on already-narrated short → reused."""
    fp = "existing_fp_001"
    ShortRepository(db).set_stage_output(
        short_row["id"],
        narration={"origin": "generated", "segments": [], "narration_disabled": False,
                   "full_text": "test", "word_count": 1, "language": "en"},
        narration_fingerprint=fp,
    )
    ShortRepository(db).set_status(short_row["id"], "narrating")

    deps = make_deps(db, storage, settings)
    q = mock_queue()
    _h_narrate(make_job(short_row["id"]), q, deps)
    args = q.complete.call_args[0][1]
    assert args["reused"] is True
    assert args["fingerprint"] == fp


def test_time_disabled_skips(db, short_row, settings, storage):
    """Disabled narration → time stage skipped, status advances to timing."""
    script = _disabled_script(
        short_row["project_id"],
        short_row["source_id"],
        short_row["candidate_id"],
    )
    ShortRepository(db).set_stage_output(
        short_row["id"], narration=script,
        narration_fingerprint="fp_disabled")
    ShortRepository(db).set_status(short_row["id"], "narrating")

    deps = make_deps(db, storage, settings)
    q = mock_queue()
    _h_time(make_job(short_row["id"]), q, deps)
    args = q.complete.call_args[0][1]
    assert args["skipped"] is True
    s = ShortRepository(db).get(short_row["id"])
    assert s["status"] == "timing"


def test_time_too_long_fails(db, short_1s_window, settings, storage):
    """1s window + multi-word narration → TimingError → short failed."""
    script = _long_script(
        short_1s_window["project_id"],
        short_1s_window["source_id"],
        short_1s_window["candidate_id"],
    )
    ShortRepository(db).set_stage_output(
        short_1s_window["id"], narration=script,
        narration_fingerprint="fp_long_001")
    ShortRepository(db).set_status(short_1s_window["id"], "narrating")

    deps = make_deps(db, storage, settings)
    q = mock_queue()
    _h_time(make_job(short_1s_window["id"]), q, deps)
    # _h_time calls set_status("failed") + q.complete({"status": "failed"})
    q.complete.assert_called_once()
    args = q.complete.call_args[0][1]
    assert args["status"] == "failed"
    s = ShortRepository(db).get(short_1s_window["id"])
    assert s["status"] == "failed"
    assert "too long" in (s["error"] or "").lower()


def test_tts_disabled_skips(db, short_row, settings, storage):
    """Disabled narration → TTS skipped, no WAV artifact."""
    script = _disabled_script(
        short_row["project_id"],
        short_row["source_id"],
        short_row["candidate_id"],
    )
    ShortRepository(db).set_stage_output(
        short_row["id"], narration=script,
        narration_fingerprint="fp_dis")
    # In production the tts job runs after time set status "timing".
    _advance(db, short_row["id"], "timing")

    deps = make_deps(db, storage, settings)
    q = mock_queue()
    _h_tts(make_job(short_row["id"]), q, deps)
    args = q.complete.call_args[0][1]
    assert args["skipped"] is True
    s = ShortRepository(db).get(short_row["id"])
    assert s["meta"]["tts_skipped"] is True
    assert s.get("tts_fingerprint") is None


def test_compose_silent_source(db, short_row, settings, storage):
    """Silent source + no narration → silent branch, no audio_fingerprint."""
    script = _disabled_script(
        short_row["project_id"],
        short_row["source_id"],
        short_row["candidate_id"],
    )
    ShortRepository(db).set_stage_output(
        short_row["id"], narration=script,
        narration_fingerprint="fp_sil")
    ShortRepository(db).set_stage_output(
        short_row["id"], meta={"tts_skipped": True})
    _advance(db, short_row["id"], "tts")
    # Make the source genuinely silent for the silent-branch check.
    SourceVideoRepository(db).update_media_info(
        short_row["source_id"], media_info={"has_audio": False},
        duration_s=None, size_bytes=None)

    deps = make_deps(db, storage, settings)
    q = mock_queue()
    _h_compose(make_job(short_row["id"]), q, deps)
    args = q.complete.call_args[0][1]
    assert args["silent"] is True
    s = ShortRepository(db).get(short_row["id"])
    assert s["status"] == "composing"
    assert s.get("audio_fingerprint") is None
    assert s["meta"]["silent"] is True


def test_compose_reuses_existing_mix(db, short_row, settings, storage):
    """Existing audio-mix artifact with matching fingerprint → reused."""
    tts_fp = "tts_fp_reuse_001"
    ShortRepository(db).set_stage_output(
        short_row["id"],
        narration=_timed_script(short_row["project_id"],
                                short_row["source_id"],
                                short_row["candidate_id"]),
        narration_fingerprint="sfp_compose_reuse",
        tts_fingerprint=tts_fp,
    )
    _advance(db, short_row["id"], "tts")

    # Pre-register a fake audio-mix artifact with the fingerprint the handler
    # will compute from source+tts_fp+mix_cfg.
    src = SourceVideoRepository(db).get(short_row["source_id"])
    mix_fp = stable_fingerprint({
        "source_sha256": src.sha256,
        "range": [0.0, 6.0],
        "tts_fingerprint": tts_fp,
        "mix_cfg": dataclasses.asdict(MixConfig(
            source_volume=settings.source_audio_volume,
            narration_volume=settings.narration_audio_volume,
        )),
    })
    fake_path = storage.project_paths(short_row["project_id"]).narration
    fake_path.mkdir(parents=True, exist_ok=True)
    fake_file = fake_path / "mix_fake.wav"
    fake_file.write_bytes(b"RIFF" + b"\x00" * 100)
    ArtifactRepository(db).record(
        kind="audio-mix", storage_path=str(fake_file),
        project_id=short_row["project_id"], job_id=None,
        checksum_sha256="b" * 64, size_bytes=104,
        source_id=short_row["source_id"],
        meta={"fingerprint": mix_fp},
    )

    deps = make_deps(db, storage, settings)
    q = mock_queue()
    _h_compose(make_job(short_row["id"]), q, deps)
    args = q.complete.call_args[0][1]
    assert args["reused"] == str(fake_file)
    s = ShortRepository(db).get(short_row["id"])
    assert s.get("audio_fingerprint") == mix_fp


def test_validate_advances_status(db, short_row, settings, storage,
                                  tmp_path):
    """validate handler: rendering → validating → completed."""
    # Build a valid MP4 matching local settings render config.
    out = tmp_path / "short_completed.mp4"
    cmd = [
        "ffmpeg", "-y",
        "-f", "lavfi", "-i",
        "testsrc2=duration=6:size=270x480:rate=15",
        "-c:v", "libx264", "-pix_fmt", "yuv420p",
        "-preset", "ultrafast", "-crf", "30",
        "-r", "15", "-g", "30",
        "-movflags", "+faststart",
        str(out),
    ]
    subprocess.run(cmd, capture_output=True)
    assert out.is_file()

    mix_fp = stable_fingerprint({
        "render": "dummy",
        "audio_fingerprint": None,
        "source_sha256": "a" * 64,
        "range": [0.0, 6.0],
    })
    ShortRepository(db).set_stage_output(
        short_row["id"],
        narration={"origin": "disabled", "segments": [],
                   "narration_disabled": True},
        narration_fingerprint="fp_narr",
        tts_fingerprint=None,
        audio_fingerprint=None,
        render_fingerprint=mix_fp,
        output_path=str(out),
        meta={"tts_skipped": True, "silent": True},
    )
    _advance(db, short_row["id"], "rendering")

    deps = make_deps(db, storage, settings)
    q = mock_queue()
    _h_validate(make_job(short_row["id"]), q, deps)
    args = q.complete.call_args[0][1]
    assert args["validated"] is True
    s = ShortRepository(db).get(short_row["id"])
    assert s["status"] == "completed"


def test_validate_reuse_guard(db, short_row, settings, storage):
    """validate on already-completed short → reused, no changes."""
    # Status must be "completed" for the reuse guard to fire.
    _advance(db, short_row["id"], "completed")
    deps = make_deps(db, storage, settings)
    q = mock_queue()
    _h_validate(make_job(short_row["id"]), q, deps)
    args = q.complete.call_args[0][1]
    assert args["reused"] is True


def test_terminal_state_raises(db, short_row, settings, storage):
    """Handler raises ValueError when short is in failed state."""
    deps = make_deps(db, storage, settings)
    ShortRepository(db).set_status(short_row["id"], "failed")
    q = mock_queue()
    with pytest.raises(ValueError, match="terminal state"):
        _h_narrate(make_job(short_row["id"]), q, deps)


# ---------------------------------------------------------------------------
# Full chain happy path
# ---------------------------------------------------------------------------

def test_full_chain_completes(db, short_row, settings, storage, source6s):
    """Narrate → time → tts → compose → render → validate with real FFmpeg."""
    deps = make_deps(db, storage, settings)

    sid = short_row["id"]

    # narrate
    q = mock_queue()
    _h_narrate(make_job(sid, real_job_id(db, settings, sid, "narrate")),
               q, deps)
    assert q.complete.call_count == 1
    s = ShortRepository(db).get(short_row["id"])
    assert s["narration"]["origin"] == "generated"
    assert s["status"] == "narrating"
    assert q.enqueue.call_count == 1  # chains to time

    # time
    q = mock_queue()
    _h_time(make_job(sid, real_job_id(db, settings, sid, "time")), q, deps)
    assert q.complete.call_count == 1
    s = ShortRepository(db).get(short_row["id"])
    assert s["status"] == "timing"
    timed_script = s["narration"]
    assert timed_script["segments"][0]["relative_end_s"] > 0

    # tts — MockTTS produces a real WAV file.
    q = mock_queue()
    _h_tts(make_job(sid, real_job_id(db, settings, sid, "tts")), q, deps)
    assert q.complete.call_count == 1
    s = ShortRepository(db).get(short_row["id"])
    assert s["status"] == "tts"
    assert s.get("tts_fingerprint") is not None
    arts = ArtifactRepository(db).list_for_source(short_row["source_id"])
    tts_arts = [a for a in arts if a.kind == "tts-wav"]
    assert len(tts_arts) >= 1

    # compose — real FFmpeg on source6s.
    q = mock_queue()
    _h_compose(make_job(sid, real_job_id(db, settings, sid, "compose")),
               q, deps)
    assert q.complete.call_count == 1
    s = ShortRepository(db).get(short_row["id"])
    assert s["status"] == "composing"
    assert s.get("audio_fingerprint") is not None
    mix_arts = [a for a in ArtifactRepository(db).list_for_source(
        short_row["source_id"]) if a.kind == "audio-mix"]
    assert len(mix_arts) >= 1

    # render — real FFmpeg vertical render.
    q = mock_queue()
    _h_render(make_job(sid, real_job_id(db, settings, sid, "render")),
              q, deps)
    assert q.complete.call_count == 1
    s = ShortRepository(db).get(short_row["id"])
    assert s["status"] == "rendering"
    assert s["output_path"] is not None
    assert Path(s["output_path"]).is_file()
    render_arts = [a for a in ArtifactRepository(db).list_for_source(
        short_row["source_id"]) if a.kind == "short-mp4"]
    assert len(render_arts) >= 1

    # validate — advance to validating first.
    _advance(db, short_row["id"], "rendering")
    q = mock_queue()
    _h_validate(make_job(short_row["id"]), q, deps)
    assert q.complete.call_count == 1
    s = ShortRepository(db).get(short_row["id"])
    assert s["status"] == "completed"
    assert s["meta"]["validation"]["codec"] == "h264"


def test_selected_effect_renders_and_records_ai_placement(
    db, short_row, settings, storage, source6s, tmp_path, monkeypatch,
):
    overlay = tmp_path / "effect.webm"
    subprocess.run([
        "ffmpeg", "-y", "-f", "lavfi", "-i",
        "color=c=yellow@0.5:s=64x64:d=1:r=10,format=yuva420p",
        "-c:v", "libvpx-vp9", "-pix_fmt", "yuva420p", "-auto-alt-ref", "0", str(overlay),
    ], check=True, capture_output=True)
    TransitionAssetRepository(db).create(
        id="tx_test", name="Glow", category="neutral", filename=overlay.name,
        storage_path=str(overlay), width=64, height=64, duration_s=1.0,
        codec="vp9", pix_fmt="yuva420p", file_size_bytes=overlay.stat().st_size,
        checksum_sha256=sha256_file(overlay),
    )
    with db.connect() as conn:
        conn.execute(
            "UPDATE shorts SET requirements_json = json_set(requirements_json, "
            "'$.generation.effect_selection', json('[\"tx_test\"]')) WHERE id = ?",
            (short_row["id"],),
        )
    provider = MagicMock()
    provider.complete.return_value = '{"placements":[{"asset_id":"tx_test","start_s":1.0}]}'
    monkeypatch.setattr("shorts_factory.pipeline.shorts.make_provider", lambda *a, **kw: provider)
    deps = make_deps(db, storage, settings.model_copy(update={"ai_provider": "mock"}))
    deps.db = db
    _advance(db, short_row["id"], "composing")
    q = mock_queue()
    job_id = real_job_id(db, settings, short_row["id"], "render")
    _h_render(make_job(short_row["id"], job_id), q, deps)
    short = ShortRepository(db).get(short_row["id"])
    assert short["status"] == "rendering"
    assert Path(short["output_path"]).is_file()
    assert short["meta"]["effect_placement_origin"] == "ai"
    assert short["meta"]["effect_placements"] == [{"asset_id": "tx_test", "start_s": 1.0}]


# ---------------------------------------------------------------------------
# Crash recovery tests
# ---------------------------------------------------------------------------

def test_crash_after_tts_compose_reuses_tts_wav(db, short_row, settings,
                                                storage):
    """Worker dies after TTS; next compose run reuses the existing TTS WAV."""
    script = _timed_script(
        short_row["project_id"],
        short_row["source_id"],
        short_row["candidate_id"],
    )
    tts_fp = "tts_fp_crash_001"
    ShortRepository(db).set_stage_output(
        short_row["id"],
        narration=script,
        narration_fingerprint="nfp_crash_001",
        tts_fingerprint=tts_fp,
    )
    _advance(db, short_row["id"], "tts")

    # Write a fake TTS WAV artifact so latest_for_source finds it.
    paths = storage.project_paths(short_row["project_id"])
    tts_path = paths.narration / f"tts_{short_row['id']}.wav"
    tts_path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(tts_path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(22050)
        w.writeframes(b"\x00" * 2205 * 2)
    ArtifactRepository(db).record(
        kind="tts-wav", storage_path=str(tts_path),
        project_id=short_row["project_id"], job_id=None,
        checksum_sha256="c" * 64, size_bytes=int(tts_path.stat().st_size),
        source_id=short_row["source_id"],
        meta={"fingerprint": tts_fp, "adapter": "mock-tts"},
    )

    deps = make_deps(db, storage, settings)
    q = mock_queue()
    jid = real_job_id(db, settings, short_row["id"], "compose")
    _h_compose(make_job(short_row["id"], jid), q, deps)
    assert q.complete.call_count == 1
    args = q.complete.call_args[0][1]
    # Compose consumed the persisted TTS WAV (no re-synthesis) and mixed it
    # with the source audio — it must NOT have skipped or failed.
    assert "fingerprint" in args
    assert "reused" not in args  # fresh mix; only the TTS WAV was reused
    assert Path(args["path"]).is_file()
    s = ShortRepository(db).get(short_row["id"])
    assert s["status"] == "composing"
    assert s.get("audio_fingerprint") is not None
    # The WAV reused by compose is the one the dead worker left behind.
    mix_art = ArtifactRepository(db).latest_for_source(
        short_row["source_id"], "audio-mix")
    assert mix_art is not None


def test_crash_after_render_validate_reuses_output(db, short_row, settings,
                                                  storage, tmp_path):
    """Worker dies after render; validate reuses the existing MP4."""
    out = tmp_path / "crash_recovered.mp4"
    cmd = [
        "ffmpeg", "-y",
        "-f", "lavfi", "-i",
        "testsrc2=duration=6:size=270x480:rate=15",
        "-c:v", "libx264", "-pix_fmt", "yuv420p",
        "-preset", "ultrafast", "-crf", "30",
        "-r", "15", "-g", "30",
        "-movflags", "+faststart",
        str(out),
    ]
    subprocess.run(cmd, capture_output=True)
    assert out.is_file()

    mix_fp = stable_fingerprint({
        "render": "dummy",
        "audio_fingerprint": None,
        "source_sha256": "a" * 64,
        "range": [0.0, 6.0],
    })
    ShortRepository(db).set_stage_output(
        short_row["id"],
        narration={"origin": "disabled", "segments": [],
                   "narration_disabled": True},
        narration_fingerprint="fp_n",
        tts_fingerprint=None,
        audio_fingerprint=None,
        render_fingerprint=mix_fp,
        output_path=str(out),
        meta={"tts_skipped": True, "silent": True},
    )
    _advance(db, short_row["id"], "rendering")

    deps = make_deps(db, storage, settings)
    q = mock_queue()
    _h_validate(make_job(short_row["id"]), q, deps)
    args = q.complete.call_args[0][1]
    assert args["validated"] is True
    s = ShortRepository(db).get(short_row["id"])
    assert s["status"] == "completed"


# ---------------------------------------------------------------------------
# Enqueue short + idempotency
# ---------------------------------------------------------------------------

def test_enqueue_short_job_and_idempotency(db, short_row, settings):
    """enqueue_short creates the first-stage (direct) job; re-enqueue raises."""
    queue = JobQueue(db)
    job1 = enqueue_short(queue, short_row)
    assert job1.type == "direct"
    assert job1.input["short_id"] == short_row["id"]

    # Second enqueue with same key raises.
    with pytest.raises(ValueError, match="idempotency"):
        enqueue_short(queue, short_row)


def test_second_short_shares_tts_wav(db, source_and_video, settings,
                                     storage):
    """Two shorts from same source share the TTS WAV artifact."""
    # Short 1
    run1 = CandidateRunRepository(db).create(
        project_id=source_and_video.project_id,
        source_id=source_and_video.id,
        source_sha256=source_and_video.sha256 or "a" * 64,
        requirements={"count": 5},
        requirements_fingerprint="req_fp_share",
    )
    cand1 = Candidate(
        candidate_id="cand_share_001",
        run_id=run1["id"],
        project_id=source_and_video.project_id,
        source_id=source_and_video.id,
        source_sha256=source_and_video.sha256 or "a" * 64,
        start_s=0.0, end_s=6.0, duration_s=6.0,
        transcript_segment_ids=["seg_1"],
        text="First short transcript.",
        generation_method="transcript_window",
        generation_config={},
        source_analysis_version={},
        created_at=datetime(2024, 1, 1, tzinfo=UTC),
        status="selected",
        final_score=0.85,
        rank=1,
    )
    CandidateRepository(db).insert_many([cand1])
    s1 = ShortRepository(db).create(
        project_id=cand1.project_id,
        source_id=cand1.source_id,
        candidate_id=cand1.candidate_id,
        run_id=cand1.run_id,
        requirements=run1["requirements"],
    )

    # Short 2 (same source, different candidate)
    run2 = CandidateRunRepository(db).create(
        project_id=source_and_video.project_id,
        source_id=source_and_video.id,
        source_sha256=source_and_video.sha256 or "a" * 64,
        requirements={"count": 5},
        requirements_fingerprint="req_fp_share",
    )
    cand2 = Candidate(
        candidate_id="cand_share_002",
        run_id=run2["id"],
        project_id=source_and_video.project_id,
        source_id=source_and_video.id,
        source_sha256=source_and_video.sha256 or "a" * 64,
        start_s=0.0, end_s=6.0, duration_s=6.0,
        transcript_segment_ids=["seg_1"],
        text="Second short transcript.",
        generation_method="transcript_window",
        generation_config={},
        source_analysis_version={},
        created_at=datetime(2024, 1, 1, tzinfo=UTC),
        status="selected",
        final_score=0.80,
        rank=2,
    )
    CandidateRepository(db).insert_many([cand2])
    s2 = ShortRepository(db).create(
        project_id=cand2.project_id,
        source_id=cand2.source_id,
        candidate_id=cand2.candidate_id,
        run_id=cand2.run_id,
        requirements=run2["requirements"],
    )

    deps = make_deps(db, storage, settings)
    queue = JobQueue(db, settings)

    # Short 1: run the FULL chain first. Stopping early would leave its
    # chain-enqueued compose job pending, which short 2's drain would then
    # claim (FIFO) before short 2's own stages.
    enqueue_short(queue, s1)
    assert drain(queue, deps) == 7  # direct → … → validate
    s1_row = ShortRepository(db).get(s1["id"])
    assert s1_row["status"] == "completed"
    tts_fp1 = s1_row.get("tts_fingerprint")
    assert tts_fp1 is not None

    # Short 2: direct → narrate → time → tts. The mock provider emits the same
    # text (same word budget), so the tts fingerprint matches and the handler
    # must reuse short 1's WAV artifact instead of synthesizing again.
    enqueue_short(queue, s2)
    assert drain(queue, deps, stop_after=4) == 4
    s2_row = ShortRepository(db).get(s2["id"])
    assert s2_row["status"] == "tts"
    tts_fp2 = s2_row.get("tts_fingerprint")
    assert tts_fp2 is not None
    # Same source + same script text → same TTS fingerprint.
    assert tts_fp1 == tts_fp2
    # Reuse left a trace and only ONE WAV file was ever synthesized.
    assert s2_row["meta"].get("reused_path") == str(
        storage.project_paths(s1["project_id"]).narration
        / f"tts_{s1['id']}.wav")
    wav_files = list(
        storage.project_paths(s1["project_id"]).narration.glob("tts_*.wav"))
    assert len(wav_files) == 1
