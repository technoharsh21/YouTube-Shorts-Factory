"""Tests for YouTube upload & schedule deduplication guards."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from shorts_factory.candidates.model import Candidate
from shorts_factory.config import Settings
from shorts_factory.db.database import Database
from shorts_factory.db.repos import (
    CandidateRepository,
    CandidateRunRepository,
    ProjectRepository,
    ShortRepository,
    SourceVideoRepository,
    YouTubeConnectionRepository,
    YouTubeUploadRepository,
)
from shorts_factory.jobs.queue import JobQueue
from shorts_factory.worker.main import poll_schedules_once
from shorts_factory.youtube import ScheduleConflictError
from shorts_factory.youtube.fake import FakeYouTubeClient
from shorts_factory.youtube.keystore import TokenKeyStore
from shorts_factory.youtube.model import UploadMetadata
from shorts_factory.youtube.service import YouTubeUploadService


def _setup_service(tmp_path: Path) -> tuple[YouTubeUploadService, Database, str]:
    settings = Settings(
        data_dir=tmp_path / "data",
        yt_client="fake",
    )
    db = Database(tmp_path / "test.db")
    db.migrate()

    projs = ProjectRepository(db)
    p = projs.create("Test Proj", storage_path="")
    sources = SourceVideoRepository(db)
    orig_path = tmp_path / "orig.mp4"
    orig_path.write_bytes(b"orig")
    reg = sources.register(p.id, orig_path.name, str(orig_path), {"has_audio": True})
    s = sources.finalize_import(reg.id, sha256="dummy", size_bytes=4, storage_path=str(orig_path))

    run = CandidateRunRepository(db).create(
        project_id=p.id,
        source_id=s.id,
        source_sha256="b" * 64,
        requirements={"count": 1},
        requirements_fingerprint="fp1",
    )
    cand = Candidate(
        candidate_id="cand-1",
        run_id=run["id"],
        project_id=p.id,
        source_id=s.id,
        source_sha256="b" * 64,
        start_s=0.0,
        end_s=2.0,
        duration_s=2.0,
        transcript_segment_ids=["s1"],
        text="Test.",
        generation_method="transcript_window",
        generation_config={},
        source_analysis_version={},
        created_at=datetime(2024, 1, 1, tzinfo=UTC),
        status="selected",
        final_score=0.8,
        rank=1,
    )
    CandidateRepository(db).insert_many([cand])

    dummy_video = tmp_path / "rendered.mp4"
    dummy_video.write_bytes(b"\x00\x00\x00 \x66typeisom" + b"\x00" * 2048)

    shorts = ShortRepository(db)
    short = shorts.create(
        project_id=p.id,
        source_id=s.id,
        candidate_id=cand.candidate_id,
        run_id=run["id"],
        requirements={"count": 1},
    )
    for stage in [
        "narrating",
        "timing",
        "tts",
        "composing",
        "rendering",
        "validating",
        "completed",
    ]:
        shorts.set_status(short["id"], stage)
    shorts.set_stage_output(
        short["id"],
        output_path=str(dummy_video),
        meta={
            "review": {
                "status": "approved",
                "reviewer": "test",
                "created_at": "2024-01-01T00:00:00+00:00",
                "updated_at": "2024-01-01T00:00:00+00:00",
                "approved_at": "2024-01-01T00:00:00+00:00",
            }
        },
    )

    keystore = TokenKeyStore(settings, tmp_path / "secrets")
    conn_repo = YouTubeConnectionRepository(db)
    conn_repo.set_connected(
        channel_id="chan1",
        channel_title="Test Channel",
        channel_thumbnail_url=None,
        scopes=["https://www.googleapis.com/auth/youtube.upload"],
        credential_blob=keystore.encrypt(
            {"access_token": "acc", "refresh_token": "ref", "expires_at": 9999999999}
        ),
        key_source="keyfile",
        access_token_expires_at="2099-01-01T00:00:00Z",
    )

    queue = JobQueue(db, settings)
    upload_repo = YouTubeUploadRepository(db)
    client = FakeYouTubeClient()

    service = YouTubeUploadService(
        db=db,
        settings=settings,
        queue=queue,
        keystore=keystore,
        conn_repo=conn_repo,
        upload_repo=upload_repo,
        client=client,
    )
    return service, db, short["id"]


def test_cannot_schedule_if_already_uploaded(tmp_path: Path) -> None:
    service, db, short_id = _setup_service(tmp_path)
    meta = UploadMetadata(title="Test Short", description="Desc")

    # Mark short as uploaded
    service.upload_repo.create(
        short_id=short_id,
        fingerprint="fp1",
        title="Test Short",
        description="Desc",
        tags=[],
        category_id="22",
        privacy_status="public",
        self_declared_made_for_kids=False,
        video_checksum_sha256="dummy",
    )
    uploads = service.upload_repo.list_for_short(short_id)
    service.upload_repo.set_uploaded(
        uploads[0]["id"], youtube_video_id="yt123", youtube_response={}
    )

    # Scheduling should now be refused with ScheduleConflictError
    with pytest.raises(ScheduleConflictError, match="already been uploaded"):
        service.request_schedule(
            short_id,
            meta,
            date_str="2027-01-01",
            time_str="12:00",
            timezone="UTC",
        )


def test_direct_upload_cancels_active_schedule(tmp_path: Path) -> None:
    service, db, short_id = _setup_service(tmp_path)
    meta = UploadMetadata(title="Test Short", description="Desc")

    # Create schedule
    res = service.request_schedule(
        short_id,
        meta,
        date_str="2027-01-01",
        time_str="12:00",
        timezone="UTC",
    )
    sched_id = res["schedule"]["id"]
    sched = service.schedule_repo.get(sched_id)
    assert sched["state"] == "scheduled"

    # Now request direct upload
    service.request_upload(short_id, meta, force=True)

    # Schedule should be automatically cancelled
    updated_sched = service.schedule_repo.get(sched_id)
    assert updated_sched["state"] == "cancelled"


def test_worker_poller_cancels_due_schedule_if_uploaded(tmp_path: Path) -> None:
    service, db, short_id = _setup_service(tmp_path)
    meta = UploadMetadata(title="Test Short", description="Desc")

    # Create an overdue schedule
    sched = service.schedule_repo.create(
        short_id=short_id,
        version_number=1,
        fingerprint="fp-overdue",
        scheduled_at_utc="2020-01-01T00:00:00Z",
        timezone="UTC",
        privacy_status="public",
        metadata=meta,
        video_checksum_sha256="checksum",
    )

    # Pre-existing direct upload
    rec = service.upload_repo.create(
        short_id=short_id,
        fingerprint="fp-direct",
        title="Test Short",
        description="Desc",
        tags=[],
        category_id="22",
        privacy_status="public",
        self_declared_made_for_kids=False,
        video_checksum_sha256="checksum",
    )
    service.upload_repo.set_uploaded(rec["id"], youtube_video_id="live_yt_id", youtube_response={})

    # Worker polls
    enqueued = poll_schedules_once(service, service.settings)
    assert enqueued == 0

    # Overdue schedule should have been transitioned to cancelled
    updated_sched = service.schedule_repo.get(sched["id"])
    assert updated_sched["state"] == "cancelled"


def test_sync_upload_status_detects_deletion(tmp_path: Path) -> None:
    service, db, short_id = _setup_service(tmp_path)

    rec = service.upload_repo.create(
        short_id=short_id,
        fingerprint="fp-sync",
        title="Test Short",
        description="Desc",
        tags=[],
        category_id="22",
        privacy_status="public",
        self_declared_made_for_kids=False,
        video_checksum_sha256="checksum",
    )
    service.upload_repo.set_uploaded(
        rec["id"], youtube_video_id="deleted_on_yt", youtube_response={}
    )

    res = service.sync_upload_status(rec["id"])
    assert res["status"] == "failed"
    assert res["error_kind"] == "deleted"
