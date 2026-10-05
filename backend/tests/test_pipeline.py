"""Pipeline stage tests: ordering, chaining, idempotency, corruption, no-audio."""

from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from shorts_factory.db.repos import ArtifactRepository, ProjectRepository, SourceVideoRepository
from shorts_factory.jobs.queue import JobQueue
from shorts_factory.jobs.runner import PipelineRunner
from shorts_factory.media.ffmpeg import FFmpegService
from shorts_factory.media.hashing import sha256_file
from shorts_factory.pipeline import STAGE_ORDER, StageDeps, enqueue_analysis
from shorts_factory.pipeline.stages import (
    ARTIFACT_KIND,
    StageRunner,
    handle_audio_extract,
    handle_scene_detect,
    handle_source_metadata,
    handle_source_validate,
    handle_transcribe,
)


@pytest.fixture
def deps(db, storage, settings) -> StageDeps:
    return StageDeps(
        sources=SourceVideoRepository(db),
        artifacts=ArtifactRepository(db),
        storage=storage,
        settings=settings,
        media=FFmpegService.from_settings(settings),
    )


@pytest.fixture
def queue(db, deps, settings) -> JobQueue:
    """Queue with a real StageRunner so we can test enqueue_analysis."""
    def make_runner() -> PipelineRunner:
        return StageRunner(deps)
    return JobQueue(db, settings, make_runner=make_runner)


@pytest.fixture
def proj(db) -> str:
    return ProjectRepository(db).create("pipeline-test", storage_path="").id


# -- helpers ---------------------------------------------------------------

def _job(input_data: dict) -> MagicMock:
    j = MagicMock()
    j.id = "job-001"
    j.input = input_data
    return j


def _mock_queue() -> MagicMock:
    q = MagicMock()
    q.complete = MagicMock()
    q.fail = MagicMock()
    q.update_progress = MagicMock()
    q.is_cancelled = MagicMock(return_value=False)
    return q


# -- stage ordering --------------------------------------------------------

def test_stage_order_is_correct() -> None:
    assert list(STAGE_ORDER) == [
        "source.validate", "source.metadata", "audio.extract",
        "transcribe", "scene.detect",
    ]


def test_artifact_kinds_cover_all_producers() -> None:
    producers = [k for k in ARTIFACT_KIND]
    expected = ["source.metadata", "audio.extract", "transcribe", "scene.detect"]
    assert producers == expected


# -- source.validate -------------------------------------------------------

def test_validate_unknown_source_fails(deps, db, proj):
    q = _mock_queue()
    job = _job({"source_id": "not-found", "project_id": proj})
    handle_source_validate(job, q, deps)
    q.fail.assert_called_once()
    assert "unknown source" in q.fail.call_args[0][1]


def test_validate_missing_file_fails(deps, db, proj):
    sv = SourceVideoRepository(db)
    src = sv.register(proj, "ghost.mp4", storage_path="/tmp/ghost.mp4", media_info={})
    q = _mock_queue()
    handle_source_validate(_job({"source_id": src.id, "project_id": proj}), q, deps)
    q.fail.assert_called_once()
    assert "not found" in q.fail.call_args[0][1]


def test_validate_checksum_mismatch_fails(deps, db, proj, tmp_path):
    """If stored hash != current hash, validation fails (file corrupted/modified)."""
    sv = SourceVideoRepository(db)
    fake = tmp_path / "fake.mp4"
    fake.write_bytes(b"content")
    src = sv.register(proj, "fake.mp4", storage_path=str(fake), media_info={})
    sv.finalize_import(src.id, sha256=sha256_file(fake), size_bytes=7,
                       storage_path=str(fake))

    # Tamper with the file after storing the hash
    fake.write_bytes(b"tampered content")

    q = _mock_queue()
    handle_source_validate(_job({"source_id": src.id, "project_id": proj}), q, deps)
    q.fail.assert_called_once()
    assert "checksum mismatch" in q.fail.call_args[0][1]


def test_validate_intact_source_succeeds(deps, db, proj, tmp_path):
    sv = SourceVideoRepository(db)
    f = tmp_path / "ok.mp4"
    f.write_bytes(b"ok content")
    h = sha256_file(f)
    src = sv.register(proj, "ok.mp4", storage_path=str(f), media_info={})
    sv.finalize_import(src.id, sha256=h, size_bytes=f.stat().st_size,
                       storage_path=str(f))

    q = _mock_queue()
    handle_source_validate(_job({"source_id": src.id, "project_id": proj}), q, deps)
    q.complete.assert_called_once()
    out = q.complete.call_args[0][1]
    assert out["source_id"] == src.id
    assert out["sha256"] == h


# -- source.metadata -------------------------------------------------------

def test_metadata_updates_source_and_records_artifact(deps, db, proj, small_video):
    sv = SourceVideoRepository(db)
    h = sha256_file(small_video)
    src = sv.register(proj, "small.mp4", storage_path=str(small_video), media_info={})
    sv.finalize_import(src.id, sha256=h, size_bytes=small_video.stat().st_size,
                       storage_path=str(small_video))

    q = _mock_queue()
    handle_source_metadata(_job({"source_id": src.id, "project_id": proj}), q, deps)
    q.complete.assert_called_once()

    updated = sv.get(src.id)
    assert updated.duration_s is not None
    assert updated.media_info


# -- audio.extract ---------------------------------------------------------

def test_audio_extract_no_audio_skips_gracefully(deps, db, proj, silent_video):
    sv = SourceVideoRepository(db)
    h = sha256_file(silent_video)
    src = sv.register(proj, "silent.mp4", storage_path=str(silent_video), media_info={})
    sv.finalize_import(src.id, sha256=h, size_bytes=silent_video.stat().st_size,
                       storage_path=str(silent_video))

    q = _mock_queue()
    handle_audio_extract(_job({"source_id": src.id, "project_id": proj}), q, deps)
    q.complete.assert_called_once()
    out = q.complete.call_args[0][1]
    assert out["skipped"] is True


def test_audio_extract_produces_wav_artifact(deps, db, proj, small_video):
    sv = SourceVideoRepository(db)
    h = sha256_file(small_video)
    src = sv.register(proj, "small.mp4", storage_path=str(small_video), media_info={})
    sv.finalize_import(src.id, sha256=h, size_bytes=small_video.stat().st_size,
                       storage_path=str(small_video))

    q = _mock_queue()
    handle_audio_extract(_job({"source_id": src.id, "project_id": proj}), q, deps)
    q.complete.assert_called_once()
    out = q.complete.call_args[0][1]
    assert out["skipped"] is False
    assert out["size_bytes"] > 0


# -- transcribe -----------------------------------------------------------

def test_transcribe_skips_when_audio_skipped(deps, db, proj, small_video, settings):
    sv = SourceVideoRepository(db)
    ar = ArtifactRepository(db)
    h = sha256_file(small_video)
    src = sv.register(proj, "small.mp4", storage_path=str(small_video), media_info={})
    sv.finalize_import(src.id, sha256=h, size_bytes=small_video.stat().st_size,
                       storage_path=str(small_video))

    # Register a "skipped" audio artifact
    ar.record(
        kind=ARTIFACT_KIND["audio.extract"], storage_path="/dev/null",
        project_id=proj, source_id=src.id,
        meta={"stage": "audio.extract", "skipped": True, "skip_reason": "no audio"},
    )

    q = _mock_queue()
    handle_transcribe(_job({"source_id": src.id, "project_id": proj}), q, deps)
    q.complete.assert_called_once()
    out = q.complete.call_args[0][1]
    assert out["skipped"] is True


def test_transcribe_with_fake_audio_uses_fake_transcriber(deps, db, proj, tmp_path):
    sv = SourceVideoRepository(db)
    audio = tmp_path / "fake.wav"
    audio.write_bytes(b"RIFF" + b"\x00" * 100 + b"WAVE")
    h = sha256_file(audio)

    src = sv.register(proj, "fake.mp4", storage_path=str(tmp_path / "fake.mp4"), media_info={})
    sv.finalize_import(src.id, sha256=h, size_bytes=100, storage_path=str(tmp_path / "fake.mp4"))

    ar = ArtifactRepository(db)
    ar.record(
        kind=ARTIFACT_KIND["audio.extract"], storage_path=str(audio),
        project_id=proj, source_id=src.id, checksum_sha256=h, size_bytes=audio.stat().st_size,
        meta={"stage": "audio.extract", "skipped": False},
    )

    # Fake the transcriber so we test the wiring without needing a real model
    fake_raw = MagicMock()
    fake_raw.language = "en"
    fake_raw.language_probability = 0.99
    fake_raw.duration_s = 1.0
    fake_raw.segments = []

    q = _mock_queue()

    class FakeTranscriber:
        def config_fingerprint(self) -> str:
            return "fake-fp"
        def transcribe(self, path: Path):
            return fake_raw
        def provenance(self) -> dict:
            return {"model": "tiny", "device": "cpu",
                    "compute_type": "int8", "word_timestamps": False,
                    "configured_language": ""}

    patch_target = "shorts_factory.pipeline.stages.FasterWhisperTranscriber"
    with patch(patch_target, return_value=FakeTranscriber()):
        handle_transcribe(_job({"source_id": src.id, "project_id": proj}), q, deps)

    q.complete.assert_called_once()
    out = q.complete.call_args[0][1]
    assert out["skipped"] is False
    assert out["language"] == "en"


# -- scene.detect ----------------------------------------------------------

def test_scene_detect_runs_on_valid_video(deps, db, proj, small_video):
    sv = SourceVideoRepository(db)
    h = sha256_file(small_video)
    src = sv.register(proj, "small.mp4", storage_path=str(small_video), media_info={})
    sv.finalize_import(src.id, sha256=h, size_bytes=small_video.stat().st_size,
                       storage_path=str(small_video))

    q = _mock_queue()
    handle_scene_detect(_job({"source_id": src.id, "project_id": proj}), q, deps)
    q.complete.assert_called_once()
    out = q.complete.call_args[0][1]
    assert "scene_count" in out


# -- enqueue_analysis -----------------------------------------------------

def test_enqueue_analysis_returns_job(queue, db, proj):
    sv = SourceVideoRepository(db)
    src = sv.register(proj, "x.mp4", storage_path="/dev/null", media_info={})
    job = enqueue_analysis(queue, src.id, proj)
    assert job.type == "source.validate"
    assert job.source_id == src.id


def test_enqueue_analysis_idempotent(queue, db, proj):
    sv = SourceVideoRepository(db)
    src = sv.register(proj, "x.mp4", storage_path="/dev/null", media_info={})
    job1 = enqueue_analysis(queue, src.id, proj)
    job2 = enqueue_analysis(queue, src.id, proj)
    assert job1.id == job2.id  # same job returned (idempotent)


def test_chaining_enqueues_next_stage_on_completion(queue, deps, db, proj,
                                                    small_video):
    """A completed stage with pipeline=true enqueues exactly the next stage."""
    sv = SourceVideoRepository(db)
    h = sha256_file(small_video)
    src = sv.register(proj, "small.mp4", storage_path=str(small_video), media_info={})
    sv.finalize_import(src.id, sha256=h, size_bytes=small_video.stat().st_size,
                       storage_path=str(small_video))

    queue.enqueue(
        "source.metadata",
        {"source_id": src.id, "project_id": proj, "pipeline": True},
        project_id=proj, source_id=src.id,
    )
    job = queue.claim("test-worker")
    assert job is not None and job.type == "source.metadata"

    handle_source_metadata(job, queue, deps)  # real ffprobe, chains on complete

    jobs = queue.list_jobs(project_id=proj)
    by_type: dict[str, list] = {}
    for j in jobs:
        by_type.setdefault(j.type, []).append(j)
    assert by_type["source.metadata"][0].status.value == "COMPLETED"
    assert len(by_type.get("audio.extract", [])) == 1  # chained, once
    assert by_type["audio.extract"][0].input["pipeline"] is True


# -- idempotency / reuse --------------------------------------------------

def test_audio_reuses_existing_artifact_when_checksum_ok(
    deps, db, proj, small_video
):
    sv = SourceVideoRepository(db)
    ar = ArtifactRepository(db)
    h = sha256_file(small_video)
    src = sv.register(proj, "small.mp4", storage_path=str(small_video), media_info={})
    sv.finalize_import(src.id, sha256=h, size_bytes=small_video.stat().st_size,
                       storage_path=str(small_video))

    # Pre-create a valid audio artifact
    audio = deps.storage.project_paths(proj).analysis / "audio" / f"{src.id}.wav"
    audio.parent.mkdir(parents=True, exist_ok=True)
    audio.write_bytes(b"RIFFfakeWAVE")
    sha = sha256_file(audio)
    ar.record(
        kind=ARTIFACT_KIND["audio.extract"], storage_path=str(audio),
        project_id=proj, source_id=src.id, checksum_sha256=sha, size_bytes=audio.stat().st_size,
        meta={"stage": "audio.extract", "skipped": False},
    )

    q = _mock_queue()
    handle_audio_extract(_job({"source_id": src.id, "project_id": proj}), q, deps)

    # Completed with reused artifact — no new file written
    q.complete.assert_called_once()
    out = q.complete.call_args[0][1]
    assert out["size_bytes"] == audio.stat().st_size


# -- StageRunner dispatch -------------------------------------------------

def test_stage_runner_dispatches_by_job_type(deps) -> None:
    runner = StageRunner(deps)
    for stage in STAGE_ORDER:
        assert runner.handles(stage)
    assert not runner.handles("test.echo")   # belongs to TestRunner
    assert not runner.handles("unknown.stage")


def test_stage_runner_fails_unknown_type(deps) -> None:
    runner = StageRunner(deps)
    q = _mock_queue()
    job = _job({})
    job.type = "no.such.stage"
    asyncio.run(runner.run(job, q))
    q.fail.assert_called_once()
    assert "no handler" in q.fail.call_args[0][1]
