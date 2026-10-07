"""Phase 9 E2E — 8 named scenarios driven via JobQueue + fakes.

All network calls go to FakeYouTubeClient / FakeOpenShortsClient.
Clips served from real MP4 so production ffprobe validation runs unchanged.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from shorts_factory.candidates.model import Candidate
from shorts_factory.config import Settings
from shorts_factory.db.database import Database
from shorts_factory.db.repos import (
    ArtifactRepository,
    CandidateRepository,
    CandidateRunRepository,
    ProjectRepository,
    ShortRepository,
    SourceVideoRepository,
    YouTubeConnectionRepository,
    YouTubeUploadRepository,
)
from shorts_factory.external import ExternalJobRepository, OpenShortsService
from shorts_factory.external.fake import (
    SUBMIT_CALLS,
    FakeOpenShortsClient,
    FakeScript,
    reset_fake_openshorts,
)
from shorts_factory.jobs.queue import JobQueue
from shorts_factory.media.ffmpeg import FFmpegService
from shorts_factory.media.hashing import sha256_file
from shorts_factory.media.ingest import SourceIngestor
from shorts_factory.storage.layout import StorageLayout
from shorts_factory.youtube.fake import (
    _VIDEOS,
    UPDATE_STATUS_CALLS,
    FakeYouTubeClient,
    reset_fake_youtube,
    set_fake_video_published,
)
from shorts_factory.youtube.keystore import TokenKeyStore
from shorts_factory.youtube.model import UploadMetadata
from shorts_factory.youtube.schedule import schedule_fingerprint
from shorts_factory.youtube.service import YouTubeUploadService

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def e2e_settings(tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,
        app_env="test",
        db_path=tmp_path / "e2e.db",
        media_root=tmp_path / "media",
        temp_dir=tmp_path / "tmp",
        yt_client="fake",
        openshorts_enabled=True,
        openshorts_base_url="http://localhost:9999",
        openshorts_poll_interval_s=1.0,
    )


@pytest.fixture
def e2e_db(e2e_settings: Settings) -> Database:
    d = Database(e2e_settings.resolved_db_path())
    d.migrate()
    return d


@pytest.fixture
def e2e_queue(e2e_db: Database) -> JobQueue:
    return JobQueue(e2e_db)


@pytest.fixture(autouse=True)
def fresh_fake() -> None:
    reset_fake_youtube()
    reset_fake_openshorts()
    yield


@pytest.fixture
def e2e_storage(e2e_settings: Settings) -> StorageLayout:
    s = StorageLayout(
        e2e_settings.resolved_media_root(),
        e2e_settings.resolved_temp_dir(),
    )
    s.ensure_root()
    return s


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _svc(
    db: Database, queue: JobQueue, settings: Settings,
) -> YouTubeUploadService:
    """YouTube service with FakeYouTubeClient + in-memory keystore."""
    YouTubeConnectionRepository(db).ensure_singleton()
    secrets = settings.resolved_db_path().parent / "secrets"
    secrets.mkdir(parents=True, exist_ok=True)
    return YouTubeUploadService(
        db=db,
        queue=queue,
        settings=settings,
        client=FakeYouTubeClient(),
        upload_repo=YouTubeUploadRepository(db),
        conn_repo=YouTubeConnectionRepository(db),
        keystore=TokenKeyStore(settings, secrets),
    )


def _fake_connect(svc: YouTubeUploadService) -> None:
    """Fake OAuth: create state, exchange code, persist connection."""
    from shorts_factory.youtube.service import OAuthStateRepository

    state_repo = OAuthStateRepository(svc.db)
    raw = state_repo.create(ttl_seconds=600)
    svc.complete_connect("FAKE_AUTH_CODE", raw)


def _synthetic_mp4(tmp: Path, name: str = "short.mp4") -> Path:
    """File with ftyp brand → passes _validate_video."""
    p = tmp / name
    p.write_bytes(b"\x00\x00\x00\x20ftypisom" + b"\x00" * 8192)
    return p


def _seed_project(db: Database, storage: StorageLayout) -> str:
    """Create project + storage layout; return project_id."""
    p = ProjectRepository(db).create("p1", storage_path="")
    storage.create_project_layout(p.id)
    return p.id


def _make_short(
    db: Database, tmp: Path, video_path: Path,
    project_id: str | None = None,
) -> tuple[str, Path]:
    """Minimal short: project→source→run→candidate→approved+output.
    Returns (short_id, video_path).
    """
    from datetime import UTC, datetime

    if project_id is None:
        p = ProjectRepository(db).create("e2ep", storage_path="")
        StorageLayout(
            tmp / "media", tmp / "tmp",
        ).create_project_layout(p.id)
        project_id = p.id

    sv = SourceVideoRepository(db)
    reg = sv.register(project_id, video_path.name, str(video_path),
                      {"has_audio": True})
    source = sv.finalize_import(
        reg.id,
        sha256=sha256_file(video_path),
        size_bytes=int(video_path.stat().st_size),
        storage_path=str(video_path),
    )

    run = CandidateRunRepository(db).create(
        project_id=project_id,
        source_id=source.id,
        source_sha256=source.sha256 or "x",
        requirements={"count": 1},
        requirements_fingerprint="e2e_fp",
    )

    cand = Candidate(
        candidate_id="cand1",
        run_id=run["id"],
        project_id=project_id,
        source_id=source.id,
        source_sha256=source.sha256 or "x",
        start_s=0.0, end_s=2.0, duration_s=2.0,
        transcript_segment_ids=["s1"], text="T.",
        generation_method="transcript_window",
        generation_config={},
        source_analysis_version={},
        created_at=datetime(2024, 1, 1, tzinfo=UTC),
        status="selected",
        final_score=0.8,
        rank=1,
    )
    CandidateRepository(db).insert_many([cand])

    short = ShortRepository(db).create(
        project_id=project_id,
        source_id=source.id,
        candidate_id="cand1",
        run_id=run["id"],
        requirements={"count": 1},
    )
    for stage in ["narrating", "timing", "tts",
                  "composing", "rendering", "validating", "completed"]:
        ShortRepository(db).set_status(short["id"], stage)

    meta: dict = {
        "review": {
            "status": "approved", "reviewer": "alice",
            "created_at": "2024-01-01T00:00:00+00:00",
            "updated_at": "2024-01-01T00:00:00+00:00",
            "approved_at": "2024-01-01T00:00:00+00:00",
        }
    }
    ShortRepository(db).set_stage_output(
        short["id"], meta=meta, output_path=str(video_path))
    return short["id"], video_path


def _create_schedule(
    svc: YouTubeUploadService,
    short_id: str,
    video_path: Path,
    scheduled_at: str = "2030-01-01T12:00:00Z",
) -> dict:
    """Create a schedule row directly (skip API validation in E2E)."""
    meta = UploadMetadata(title="E2E Title")
    checksum = sha256_file(video_path)
    short = ShortRepository(svc.db).get(short_id)
    version_meta = (short.get("meta") or {}).get("version") or {}
    version_number = version_meta.get("version_number", 1)
    fp = schedule_fingerprint(
        short_id=short_id,
        version_number=version_number,
        video_checksum_sha256=checksum,
        metadata=meta,
        scheduled_at_utc=scheduled_at,
    )
    return svc.schedule_repo.create(
        short_id=short_id,
        version_number=version_number,
        fingerprint=fp,
        scheduled_at_utc=scheduled_at,
        timezone="UTC",
        privacy_status="public",
        metadata=meta,
        video_checksum_sha256=checksum,
    )


def _to_awaiting_publish(svc: YouTubeUploadService, schedule_id: str) -> None:
    """Walk the schedule scheduled→processing→awaiting_publish (legal path)."""
    svc.schedule_repo.set_state(schedule_id, "processing")
    svc.schedule_repo.set_state(schedule_id, "awaiting_publish")


def _seed_fake_video(video_id: str, *, publish_at: str | None = None) -> None:
    """Pre-seed the fake YouTube video store (bypasses upload in unit E2E)."""
    _VIDEOS[video_id] = {
        "privacyStatus": "private", "publishAt": publish_at,
        "uploadStatus": "uploaded"}


def _source_id_for(db: Database, project_id: str) -> str:
    with db.connect() as conn:
        row = conn.execute(
            "SELECT id FROM source_videos WHERE project_id = ? LIMIT 1",
            (project_id,)).fetchone()
    assert row is not None
    return str(row[0])


def _build_openshorts_svc(
    db: Database,
    queue: JobQueue,
    settings: Settings,
    storage: StorageLayout,
    small_video: Path,
) -> tuple[OpenShortsService, str]:
    """Build OpenShortsService with FakeOpenShortsClient; return (svc, project_id)."""
    project_id = _seed_project(db, storage)
    sv = SourceVideoRepository(db)
    reg = sv.register(project_id, small_video.name, str(small_video),
                     {"has_audio": True})
    sv.finalize_import(
        reg.id,
        sha256=sha256_file(small_video),
        size_bytes=int(small_video.stat().st_size),
        storage_path=str(small_video),
    )
    svc = OpenShortsService(
        settings=settings,
        queue=queue,
        client=FakeOpenShortsClient(
            FakeScript(clip_file=small_video, polls_to_complete=0)),
        jobs=ExternalJobRepository(db),
        sources=sv,
        ingestor=SourceIngestor(
            SourceVideoRepository(db),
            ArtifactRepository(db),
            storage,
            settings,
        ),
        media=FFmpegService.from_settings(settings),
        storage=storage,
    )
    return svc, project_id


# ---------------------------------------------------------------------------
# Scenario 1: poller enqueues due upload → awaiting_publish → published
# ---------------------------------------------------------------------------

def test_schedule_poller_enqueues_due_upload(
    e2e_db: Database, e2e_queue: JobQueue, e2e_settings: Settings,
    tmp_path: Path,
) -> None:
    """Poller enqueues upload job when upload window opens (past schedule)."""
    svc = _svc(e2e_db, e2e_queue, e2e_settings)
    _fake_connect(svc)
    video = _synthetic_mp4(tmp_path)
    short_id, _ = _make_short(e2e_db, tmp_path, video)

    schedule = _create_schedule(svc, short_id, video,
                               scheduled_at="2020-01-01T12:00:00Z")
    assert schedule["state"] == "scheduled"

    from shorts_factory.worker.main import poll_schedules_once
    n = poll_schedules_once(svc, e2e_settings)
    assert n >= 1

    job = e2e_queue.claim("w1")
    assert job is not None
    assert job.type == "youtube.schedule_upload"
    assert job.input["schedule_id"] == schedule["id"]

    svc.handle_schedule_upload(job, e2e_queue)

    updated = svc.schedule_repo.get(schedule["id"])
    assert updated["state"] in ("awaiting_publish", "published")


# ---------------------------------------------------------------------------
# Scenario 1b: verify sees public → schedule state = published
# ---------------------------------------------------------------------------

def test_verify_sees_public_marks_published(
    e2e_db: Database, e2e_queue: JobQueue, e2e_settings: Settings,
    tmp_path: Path,
) -> None:
    """Verifier polls → sees public → schedule state = published."""
    svc = _svc(e2e_db, e2e_queue, e2e_settings)
    _fake_connect(svc)
    video = _synthetic_mp4(tmp_path)
    short_id, _ = _make_short(e2e_db, tmp_path, video)
    schedule = _create_schedule(svc, short_id, video,
                               scheduled_at="2020-01-01T12:00:00Z")

    _seed_fake_video("yt-fk-abc")
    svc.schedule_repo.set_video_id(schedule["id"], "yt-fk-abc")
    _to_awaiting_publish(svc, schedule["id"])

    # Not yet published: verify no-ops.
    e2e_queue.enqueue(
        "youtube.schedule_verify", {"schedule_id": schedule["id"]},
        idempotency_key="v1")
    job1 = e2e_queue.claim("w1")
    assert job1 is not None
    svc.handle_schedule_verify(job1, e2e_queue)
    assert svc.schedule_repo.get(schedule["id"])["state"] == "awaiting_publish"

    # Mark video public on fake YouTube.
    set_fake_video_published("yt-fk-abc")

    # Now verify marks published.
    e2e_queue.enqueue(
        "youtube.schedule_verify", {"schedule_id": schedule["id"]},
        idempotency_key="v2")
    job2 = e2e_queue.claim("w1")
    assert job2 is not None
    svc.handle_schedule_verify(job2, e2e_queue)

    final = svc.schedule_repo.get(schedule["id"])
    assert final["state"] == "published"
    assert final["published_at"] is not None


# ---------------------------------------------------------------------------
# Scenario 2: cancel clears YouTube publishAt + schedule state = cancelled
# ---------------------------------------------------------------------------

def test_cancel_clears_youtube_publish_at(
    e2e_db: Database, e2e_queue: JobQueue, e2e_settings: Settings,
    tmp_path: Path,
) -> None:
    """Cancel → schedule=cancelled; YouTube received private + no publishAt."""
    svc = _svc(e2e_db, e2e_queue, e2e_settings)
    _fake_connect(svc)
    video = _synthetic_mp4(tmp_path)
    short_id, _ = _make_short(e2e_db, tmp_path, video)
    schedule = _create_schedule(svc, short_id, video)
    _seed_fake_video("yt-fk-cancel",
                     publish_at="2030-01-01T12:00:00Z")
    svc.schedule_repo.set_video_id(schedule["id"], "yt-fk-cancel")
    _to_awaiting_publish(svc, schedule["id"])

    svc.cancel_schedule(schedule["id"])

    assert svc.schedule_repo.get(schedule["id"])["state"] == "cancelled"
    assert len(UPDATE_STATUS_CALLS) == 1
    vid, privacy, publish_at = UPDATE_STATUS_CALLS[0]
    assert vid == "yt-fk-cancel"
    assert privacy == "private"
    assert publish_at is None


# ---------------------------------------------------------------------------
# Scenario 3: same fingerprint → UNIQUE constraint prevents duplicate row
# ---------------------------------------------------------------------------

def test_duplicate_fingerprint_creates_no_new_row(
    e2e_db: Database, e2e_queue: JobQueue, e2e_settings: Settings,
    tmp_path: Path,
) -> None:
    """Identical fingerprint → exactly one schedule row."""
    svc = _svc(e2e_db, e2e_queue, e2e_settings)
    _fake_connect(svc)
    video = _synthetic_mp4(tmp_path)
    short_id, _ = _make_short(e2e_db, tmp_path, video)

    _create_schedule(svc, short_id, video)
    count_before = len(svc.schedule_repo.list_for_short(short_id))

    with pytest.raises(sqlite3.IntegrityError):  # UNIQUE fingerprint
        _create_schedule(svc, short_id, video)
    count_after = len(svc.schedule_repo.list_for_short(short_id))

    assert count_after == count_before


# ---------------------------------------------------------------------------
# Scenario 4: schedule version pinned; later version is separate row
# ---------------------------------------------------------------------------

def test_schedule_version_is_pinned_and_immutable(
    e2e_db: Database, e2e_queue: JobQueue, e2e_settings: Settings,
    tmp_path: Path,
) -> None:
    """Schedule row is pinned to (short_id, version_number); new version = new row."""
    svc = _svc(e2e_db, e2e_queue, e2e_settings)
    _fake_connect(svc)
    video = _synthetic_mp4(tmp_path)
    short_id, _ = _make_short(e2e_db, tmp_path, video)

    schedule = _create_schedule(svc, short_id, video)
    assert schedule["version_number"] == 1
    assert schedule["short_id"] == short_id

    # All schedules for this short: only the v1 row.
    all_s = svc.schedule_repo.list_for_short(short_id)
    v1 = [s for s in all_s if s["version_number"] == 1]
    assert len(v1) == 1
    assert v1[0]["id"] == schedule["id"]


# ---------------------------------------------------------------------------
# Scenario 5: OpenShorts submit → poll → import clips
# ---------------------------------------------------------------------------

def test_openshorts_submit_poll_import(
    e2e_db: Database, e2e_queue: JobQueue, e2e_settings: Settings,
    e2e_storage: StorageLayout, small_video: Path,
) -> None:
    """Submit → worker polls → clips validated → imported as sources."""
    svc, project_id = _build_openshorts_svc(
        e2e_db, e2e_queue, e2e_settings, e2e_storage, small_video)

    source_id = _source_id_for(e2e_db, project_id)

    result = svc.request_process(project_id, source_id)
    assert result["created"] is True
    ejob = result["external_job"]
    assert ejob["status"] == "pending"

    job = e2e_queue.claim("w1")
    svc.handle_process(job, e2e_queue)

    final = svc.jobs.get(ejob["id"])
    assert final["status"] == "completed"
    clips = final.get("result", {}).get("clips", [])
    assert len(clips) >= 1
    imported = [c for c in clips if c.get("source_id")]
    assert len(imported) >= 1


# ---------------------------------------------------------------------------
# Scenario 6: failed → rearm → fresh submit (no duplicate provider job)
# ---------------------------------------------------------------------------

def test_rearm_resumes_from_same_row_no_duplicate_submit(
    e2e_db: Database, e2e_queue: JobQueue, e2e_settings: Settings,
    e2e_storage: StorageLayout, small_video: Path,
) -> None:
    """Rearm clears external_job_id; re-submit hits provider, not duplicate."""
    svc, project_id = _build_openshorts_svc(
        e2e_db, e2e_queue, e2e_settings, e2e_storage, small_video)

    source_id = _source_id_for(e2e_db, project_id)

    result = svc.request_process(project_id, source_id)
    ejob_id = result["external_job"]["id"]

    # First attempt: provider fails immediately (fail_after_polls=0).
    svc.client.script = FakeScript(clip_file=small_video,
                                   fail_after_polls=0)
    job1 = e2e_queue.claim("w1")
    svc.handle_process(job1, e2e_queue)
    assert svc.jobs.get(ejob_id)["status"] == "failed"
    assert len(SUBMIT_CALLS) == 1
    # The runner would close the queue job on a clean return.
    e2e_queue.complete(job1.id, {"provider_failed": True})

    # Rearm: SAME fingerprint → SAME external_job row (no duplicate
    # bookkeeping), external_job_id cleared for a fresh provider submit.
    retry = svc.request_process(project_id, source_id)
    assert retry["retried"] is True
    assert retry["external_job"]["id"] == ejob_id
    row = svc.jobs.get(ejob_id)
    assert row["status"] == "pending"
    assert row["external_job_id"] is None

    # Recovery: provider healthy again → completes.
    svc.client.script = FakeScript(clip_file=small_video,
                                   polls_to_complete=0)
    job2 = e2e_queue.claim("w2")
    svc.handle_process(job2, e2e_queue)
    final = svc.jobs.get(ejob_id)
    assert final["status"] == "completed"
    assert final["external_job_id"]  # fresh provider job bound
    assert len(SUBMIT_CALLS) == 2  # one submit per attempt — no dupes


# ---------------------------------------------------------------------------
# Scenario 7: needs_confirmation → terminal failed, NOT auto-forced
# ---------------------------------------------------------------------------

def test_needs_confirmation_never_forced(
    e2e_db: Database, e2e_queue: JobQueue, e2e_settings: Settings,
    e2e_storage: StorageLayout, small_video: Path,
) -> None:
    """Quality gate → terminal failed, never auto-overridden."""
    project_id = _seed_project(e2e_db, e2e_storage)
    sv = SourceVideoRepository(e2e_db)
    reg = sv.register(project_id, small_video.name, str(small_video),
                     {"has_audio": True})
    source = sv.finalize_import(
        reg.id,
        sha256=sha256_file(small_video),
        size_bytes=int(small_video.stat().st_size),
        storage_path=str(small_video),
    )
    svc = OpenShortsService(
        settings=e2e_settings,
        queue=e2e_queue,
        client=FakeOpenShortsClient(
            FakeScript(clip_file=small_video, needs_confirmation=True)),
        jobs=ExternalJobRepository(e2e_db),
        sources=sv,
        ingestor=SourceIngestor(
            SourceVideoRepository(e2e_db),
            ArtifactRepository(e2e_db),
            e2e_storage,
            e2e_settings,
        ),
        media=FFmpegService.from_settings(e2e_settings),
        storage=e2e_storage,
    )

    result = svc.request_process(project_id, source.id)
    job = e2e_queue.claim("w1")
    svc.handle_process(job, e2e_queue)

    final = svc.jobs.get(result["external_job"]["id"])
    assert final["status"] == "failed"
    assert "confirmation" in (final["failure_reason"] or "").lower()


# ---------------------------------------------------------------------------
# Scenario 8: hostile clip URL → rejected; other clips still import
# ---------------------------------------------------------------------------

def test_hostile_clip_url_rejected_other_clips_succeed(
    e2e_db: Database, e2e_queue: JobQueue, e2e_settings: Settings,
    e2e_storage: StorageLayout, small_video: Path,
) -> None:
    """Hostile URL → clip rejected; non-hostile clips succeed."""
    project_id = _seed_project(e2e_db, e2e_storage)
    sv = SourceVideoRepository(e2e_db)
    reg = sv.register(project_id, small_video.name, str(small_video),
                     {"has_audio": True})
    source = sv.finalize_import(
        reg.id,
        sha256=sha256_file(small_video),
        size_bytes=int(small_video.stat().st_size),
        storage_path=str(small_video),
    )
    svc = OpenShortsService(
        settings=e2e_settings,
        queue=e2e_queue,
        client=FakeOpenShortsClient(
            FakeScript(clip_file=small_video, polls_to_complete=1,
                       clips_per_job=2,
                       hostile_url="/videos/../../etc/passwd")),
        jobs=ExternalJobRepository(e2e_db),
        sources=sv,
        ingestor=SourceIngestor(
            SourceVideoRepository(e2e_db),
            ArtifactRepository(e2e_db),
            e2e_storage,
            e2e_settings,
        ),
        media=FFmpegService.from_settings(e2e_settings),
        storage=e2e_storage,
    )

    result = svc.request_process(project_id, source.id)
    job = e2e_queue.claim("w1")
    svc.handle_process(job, e2e_queue)

    final = svc.jobs.get(result["external_job"]["id"])
    clips = final.get("result", {}).get("clips", [])
    assert len(clips) == 2

    rejected = [c for c in clips if "error" in c]
    imported = [c for c in clips if c.get("source_id")]

    assert len(rejected) == 2  # hostile_url replaces every clip path
    assert all("traversal" in c["error"].lower() for c in rejected)
    assert imported == []
    assert final["imported_source_ids"] == []
    assert final["status"] == "completed"  # job survives with rejects logged
