"""Unit tests for pausing and resuming YouTube upload schedules."""

from __future__ import annotations

import datetime
from pathlib import Path

import pytest

from shorts_factory.config import Settings
from shorts_factory.db.database import Database
from shorts_factory.db.repos import YouTubeConnectionRepository, YouTubeUploadRepository
from shorts_factory.jobs.queue import JobQueue
from shorts_factory.youtube.keystore import TokenKeyStore
from shorts_factory.youtube.model import UploadMetadata
from shorts_factory.youtube.schedule import (
    ACTIVE_SCHEDULE_STATES,
    PRE_UPLOAD_CANCEL_STATES,
    SCHEDULE_TRANSITIONS,
    ScheduleRepository,
    now_utc,
    utc_iso,
    validate_transition,
)
from shorts_factory.youtube.service import ScheduleConflictError, YouTubeUploadService


def test_schedule_transitions_matrix() -> None:
    assert "paused" in SCHEDULE_TRANSITIONS["scheduled"]
    assert "scheduled" in SCHEDULE_TRANSITIONS["paused"]
    assert "cancelled" in SCHEDULE_TRANSITIONS["paused"]
    assert "failed" in SCHEDULE_TRANSITIONS["paused"]
    assert "paused" in SCHEDULE_TRANSITIONS["retry_wait"]

    assert "paused" in ACTIVE_SCHEDULE_STATES
    assert "paused" in PRE_UPLOAD_CANCEL_STATES

    # Valid transitions
    validate_transition("scheduled", "paused")
    validate_transition("paused", "scheduled")
    validate_transition("retry_wait", "paused")
    validate_transition("paused", "cancelled")

    # Invalid transitions
    with pytest.raises(ValueError):
        validate_transition("processing", "paused")
    with pytest.raises(ValueError):
        validate_transition("published", "paused")


def _seed_test_short(db: Database) -> str:
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO projects(id, name, storage_path, created_at, updated_at)"
            " VALUES ('p1', 'P1', '/tmp/p1', 'now', 'now')"
        )
        conn.execute(
            "INSERT INTO source_videos(id, project_id, filename, storage_path, "
            "created_at, updated_at)"
            " VALUES ('src1', 'p1', 'test.mp4', '/tmp/test.mp4', 'now', 'now')"
        )
        conn.execute(
            "INSERT INTO candidate_runs(id, project_id, source_id, source_sha256, "
            "requirements_json, requirements_fingerprint, created_at, updated_at)"
            " VALUES ('run1', 'p1', 'src1', 'sha', '{}', 'fp', 'now', 'now')"
        )
        conn.execute(
            "INSERT INTO candidates(id, run_id, project_id, source_id, source_sha256, "
            "start_s, end_s, duration_s, transcript_segment_ids_json, status, created_at)"
            " VALUES ('cand1', 'run1', 'p1', 'src1', 'sha', 0.0, 10.0, 10.0, "
            "'[]', 'selected', 'now')"
        )
        conn.execute(
            "INSERT INTO shorts(id, project_id, source_id, candidate_id, run_id, status, "
            "requirements_json, created_at, updated_at)"
            " VALUES ('sh1', 'p1', 'src1', 'cand1', 'run1', 'completed', '{}', 'now', 'now')"
        )
    return "sh1"


def test_schedule_repo_pause_and_resume(tmp_path: Path) -> None:
    db = Database(tmp_path / "test.db")
    db.migrate()
    _seed_test_short(db)

    repo = ScheduleRepository(db)
    meta = UploadMetadata(title="My Short", description="Desc")
    sched_time = utc_iso(now_utc() + datetime.timedelta(hours=2))
    row = repo.create(
        short_id="sh1",
        version_number=1,
        fingerprint="fp1",
        scheduled_at_utc=sched_time,
        timezone="UTC",
        privacy_status="public",
        metadata=meta,
        video_checksum_sha256="sha1",
    )
    assert row["state"] == "scheduled"

    # Pause
    paused = repo.pause(row["id"])
    assert paused["state"] == "paused"

    # Idempotent pause
    assert repo.pause(row["id"])["state"] == "paused"

    # Verify due_for_upload ignores paused
    due = repo.due_for_upload(now_utc() + datetime.timedelta(hours=3), lead_s=0)
    assert not any(s["id"] == row["id"] for s in due)

    # Resume
    resumed = repo.resume(row["id"])
    assert resumed["state"] == "scheduled"

    # Now due_for_upload finds it
    due2 = repo.due_for_upload(now_utc() + datetime.timedelta(hours=3), lead_s=0)
    assert any(s["id"] == row["id"] for s in due2)


def test_service_pause_and_resume_conflicts(tmp_path: Path) -> None:
    db = Database(tmp_path / "test_svc.db")
    db.migrate()
    _seed_test_short(db)

    settings = Settings(
        _env_file=None,
        app_env="test",
        db_path=tmp_path / "test_svc.db",
        media_root=tmp_path / "media",
        temp_dir=tmp_path / "tmp",
    )
    repo = ScheduleRepository(db)
    meta = UploadMetadata(title="My Short", description="Desc")
    sched_time = utc_iso(now_utc() + datetime.timedelta(hours=2))
    row = repo.create(
        short_id="sh1",
        version_number=1,
        fingerprint="fp1",
        scheduled_at_utc=sched_time,
        timezone="UTC",
        privacy_status="public",
        metadata=meta,
        video_checksum_sha256="sha1",
    )

    secrets = tmp_path / "secrets"
    secrets.mkdir(parents=True, exist_ok=True)
    svc = YouTubeUploadService(
        db=db,
        queue=JobQueue(db),
        settings=settings,
        client=None,  # type: ignore[arg-type]
        upload_repo=YouTubeUploadRepository(db),
        conn_repo=YouTubeConnectionRepository(db),
        keystore=TokenKeyStore(settings, secrets),
    )

    # Pause via service
    paused = svc.pause_schedule(row["id"])
    assert paused["state"] == "paused"

    # Idempotent pause
    assert svc.pause_schedule(row["id"])["state"] == "paused"

    # Resume via service
    resumed = svc.resume_schedule(row["id"])
    assert resumed["state"] == "scheduled"

    # Idempotent resume
    assert svc.resume_schedule(row["id"])["state"] == "scheduled"

    # Cancel via repo and try pausing
    repo.set_state(row["id"], "cancelled")
    with pytest.raises(ScheduleConflictError):
        svc.pause_schedule(row["id"])

    with pytest.raises(ScheduleConflictError):
        svc.resume_schedule(row["id"])

    with pytest.raises(KeyError):
        svc.pause_schedule("nonexistent-id")


def test_schedule_repo_pause_all_and_resume_all(tmp_path: Path) -> None:
    db = Database(tmp_path / "test_all.db")
    db.migrate()
    _seed_test_short(db)

    repo = ScheduleRepository(db)
    meta = UploadMetadata(title="My Short", description="Desc")
    sched_time = utc_iso(now_utc() + datetime.timedelta(hours=2))
    row1 = repo.create(
        short_id="sh1",
        version_number=1,
        fingerprint="fp1",
        scheduled_at_utc=sched_time,
        timezone="UTC",
        privacy_status="public",
        metadata=meta,
        video_checksum_sha256="sha1",
    )
    assert row1["state"] == "scheduled"

    # Pause all
    count = repo.pause_all()
    assert count == 1
    assert repo.get(row1["id"])["state"] == "paused"

    # None due for upload
    due = repo.due_for_upload(now_utc() + datetime.timedelta(hours=3), lead_s=0)
    assert len(due) == 0

    # Resume all
    res_count = repo.resume_all()
    assert res_count == 1
    assert repo.get(row1["id"])["state"] == "scheduled"

    # Now due for upload finds it
    due2 = repo.due_for_upload(now_utc() + datetime.timedelta(hours=3), lead_s=0)
    assert any(s["id"] == row1["id"] for s in due2)
