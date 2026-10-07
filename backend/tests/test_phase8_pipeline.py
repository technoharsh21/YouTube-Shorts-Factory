"""Phase 8 pipeline / worker integration tests.

Drives YouTubeUploadService.handle_upload and handle_thumbnail via JobQueue.
All network calls go to FakeYouTubeClient; no real YouTube traffic.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from shorts_factory.config import Settings
from shorts_factory.db.database import Database
from shorts_factory.db.repos import (
    CandidateRepository,
    CandidateRunRepository,
    ShortRepository,
    YouTubeConnectionRepository,
    YouTubeUploadRepository,
)
from shorts_factory.jobs.queue import JobQueue, JobStatus, _row_to_job
from shorts_factory.media.hashing import sha256_file
from shorts_factory.youtube.errors import YouTubeApiError
from shorts_factory.youtube.fake import (
    THUMBNAIL_CALLS,
    FakeScript,
    FakeYouTubeClient,
    reset_fake_youtube,
)
from shorts_factory.youtube.keystore import TokenKeyStore
from shorts_factory.youtube.model import UploadMetadata
from shorts_factory.youtube.service import YouTubeUploadService

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,
        app_env="test",
        db_path=tmp_path / "db" / "p8pipe.db",
        media_root=tmp_path / "media",
        temp_dir=tmp_path / "tmp",
        yt_client="fake",
    )


@pytest.fixture
def db(settings: Settings) -> Database:
    d = Database(settings.resolved_db_path())
    d.migrate()
    return d


@pytest.fixture
def queue(db: Database) -> JobQueue:
    return JobQueue(db)


@pytest.fixture(autouse=True)
def fresh_fake() -> None:
    reset_fake_youtube()
    yield
    reset_fake_youtube()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _svc(db: Database, queue: JobQueue, settings: Settings,
         client: FakeYouTubeClient | None = None) -> YouTubeUploadService:
    YouTubeConnectionRepository(db).ensure_singleton()
    return YouTubeUploadService(
        db=db, queue=queue, settings=settings,
        client=client or FakeYouTubeClient(),
        upload_repo=YouTubeUploadRepository(db),
        conn_repo=YouTubeConnectionRepository(db),
        keystore=_keystore(settings, tmp_path=settings.resolved_db_path().parent / "secrets"),
    )


def _keystore(settings: Settings, tmp_path: Path) -> TokenKeyStore:
    from shorts_factory.youtube.keystore import TokenKeyStore
    tmp_path.mkdir(parents=True, exist_ok=True)
    return TokenKeyStore(settings, tmp_path)


def _synthetic_mp4(tmp: Path, size: int = 4096) -> Path:
    """File with ftyp brand → passes _validate_video."""
    p = tmp / "short.mp4"
    p.write_bytes(b"\x00\x00\x00\x20ftypisom" + b"\x00" * (size - 8))
    return p


def _big_synthetic(tmp: Path) -> Path:
    """600 KiB → 3 chunks at default 256 KiB chunk size."""
    p = tmp / "big.mp4"
    p.write_bytes(b"\x00\x00\x00\x20ftypisom" + b"\x00" * (600 * 1024 - 8))
    return p


def _fake_connect(svc: YouTubeUploadService) -> None:
    """Fake OAuth: create state, consume it, exchange code, persist connection."""
    from shorts_factory.youtube.service import OAuthStateRepository
    state_repo = OAuthStateRepository(svc.db)
    raw = state_repo.create(ttl_seconds=600)
    # complete_connect consumes the state itself (single-use)
    svc.complete_connect("FAKE_AUTH_CODE", raw)


def _make_short(db: Database, tmp: Path,
                video_path: Path,
                thumb_path: Path | None = None) -> str:
    """Minimal short: project→source→candidate→completed+approved+output."""
    from datetime import UTC, datetime

    from shorts_factory.candidates.model import Candidate
    from shorts_factory.storage.layout import StorageLayout

    p = __import__("shorts_factory.db.repos",
                    fromlist=["ProjectRepository"]).ProjectRepository(db).create(
        "p8pipe", storage_path="")
    StorageLayout(tmp / "media", tmp / "tmp").create_project_layout(p.id)

    sv = __import__("shorts_factory.db.repos",
                     fromlist=["SourceVideoRepository"]).SourceVideoRepository(db)
    v = sv.register(p.id, "v.mp4", str(video_path), {"has_audio": True})
    sid = sv.finalize_import(
        v.id, sha256=sha256_file(video_path),
        size_bytes=int(video_path.stat().st_size),
        storage_path=str(video_path)).id

    run = CandidateRunRepository(db).create(
        project_id=p.id, source_id=sid,
        source_sha256="a" * 64, requirements={"count": 1},
        requirements_fingerprint="pipe_fp")
    cand = Candidate(
        candidate_id="cp", run_id=run["id"], project_id=p.id,
        source_id=sid, source_sha256="a" * 64,
        start_s=0.0, end_s=2.0, duration_s=2.0,
        transcript_segment_ids=["s1"], text="T.",
        generation_method="transcript_window", generation_config={},
        source_analysis_version={},
        created_at=datetime(2024, 1, 1, tzinfo=UTC),
        status="selected", final_score=0.8, rank=1)
    CandidateRepository(db).insert_many([cand])

    short = ShortRepository(db).create(
        project_id=p.id, source_id=sid,
        candidate_id=cand.candidate_id, run_id=run["id"],
        requirements={"count": 1})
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
    if thumb_path:
        meta["thumbnail"] = {"path": str(thumb_path)}
    ShortRepository(db).set_stage_output(
        short["id"], meta=meta, output_path=str(video_path))
    return short["id"]


def _metadata(title: str = "Test") -> UploadMetadata:
    return UploadMetadata(title=title)


# ---------------------------------------------------------------------------
# Happy path
# ---------------------------------------------------------------------------

def test_upload_completes_with_video_id(
    db: Database, queue: JobQueue, settings: Settings, tmp_path: Path,
) -> None:
    svc = _svc(db, queue, settings)
    _fake_connect(svc)

    video = _synthetic_mp4(tmp_path)
    short_id = _make_short(db, tmp_path, video)
    result = svc.request_upload(short_id, _metadata())
    rec_id = result["upload_id"]
    assert result["status"] == "pending"

    job = queue.claim("w1")
    svc.handle_upload(job, queue)

    # Job completed
    with db.connect() as conn:
        updated = _row_to_job(conn.execute(
            "SELECT * FROM jobs WHERE id=?", (job.id,)).fetchone())
    assert updated.status is JobStatus.COMPLETED
    assert updated.output.get("youtube_video_id", "").startswith("fk")

    # Record updated
    rec = YouTubeUploadRepository(db).get(rec_id)
    assert rec["status"] == "uploaded"
    assert rec["youtube_video_id"] == updated.output["youtube_video_id"]
    assert rec["youtube_video_id"].startswith("fk")


# ---------------------------------------------------------------------------
# Flaky → resume from persisted offset
# ---------------------------------------------------------------------------

def test_flaky_upload_resumes_and_completes(
    db: Database, queue: JobQueue, settings: Settings, tmp_path: Path,
) -> None:
    """Fail chunk 1 → retry resumes from 0 → chunk 1 completes → chunk 2 sends
    remaining → total reached → query_resumable sees done → commit.

    The fake enforces strict byte-offset, so a wrong offset raises.
    Successful resume proves the persisted URI + bytes_sent survived the failure.
    """
    # 600 KiB → 3 chunks of 256 KiB. Fail chunk 1: after retry succeeds,
    # pos=256000 < total=600000 → loop ends → query_resumable → done.
    video = _big_synthetic(tmp_path)
    short_id = _make_short(db, tmp_path, video)

    reset_fake_youtube()
    script = FakeScript(fail_next_chunks=1)
    client = FakeYouTubeClient(script=script)
    svc = _svc(db, queue, settings, client=client)
    _fake_connect(svc)

    result = svc.request_upload(short_id, _metadata(title="Resume"))
    rec_id = result["upload_id"]

    # First claim: chunk 1 fails → upload goes to pending (retryable)
    job1 = queue.claim("w1")
    with pytest.raises(YouTubeApiError, match="network"):
        svc.handle_upload(job1, queue)
    # Worker-crash equivalent: runner records the failure → job RETRYING
    queue.fail(job1.id, "chunk 1 network failure")

    rec = YouTubeUploadRepository(db).get(rec_id)
    assert rec["status"] == "pending"
    assert rec.get("resumable_uri") is not None  # URI persisted

    # Second claim: query_resumable finds bytes received → resume
    job2 = queue.claim("w1")
    assert job2 is not None
    svc.handle_upload(job2, queue)  # no offset error → resume worked

    rec2 = YouTubeUploadRepository(db).get(rec_id)
    assert rec2["status"] == "uploaded"
    assert rec2["youtube_video_id"].startswith("fk")


# ---------------------------------------------------------------------------
# Upload same short twice → exactly one video ID
# ---------------------------------------------------------------------------

def test_upload_twice_one_video_id(
    db: Database, queue: JobQueue, settings: Settings, tmp_path: Path,
) -> None:
    svc = _svc(db, queue, settings)
    _fake_connect(svc)

    video = _synthetic_mp4(tmp_path)
    short_id = _make_short(db, tmp_path, video)

    r1 = svc.request_upload(short_id, _metadata())
    job = queue.claim("w1")
    svc.handle_upload(job, queue)

    # Second request: already_uploaded
    uploaded = YouTubeUploadRepository(db).get(r1["upload_id"])
    r2 = svc.request_upload(short_id, _metadata())
    assert r2["status"] == "already_uploaded"
    assert r2["upload_id"] == r1["upload_id"]
    assert r2["youtube_video_id"] == uploaded["youtube_video_id"]

    # Only ONE video ID in DB
    with db.connect() as conn:
        ids = list(conn.execute(
            "SELECT DISTINCT youtube_video_id FROM youtube_upload"
            " WHERE youtube_video_id IS NOT NULL").fetchall())
    assert len(ids) == 1


# ---------------------------------------------------------------------------
# Crash/recovery: fresh service reads persisted URI
# ---------------------------------------------------------------------------

def test_crash_recovery_resumes_from_persisted_uri(
    db: Database, queue: JobQueue, settings: Settings, tmp_path: Path,
) -> None:
    """Simulate worker crash after upload starts: inject a resumable URI into
    the DB, then a new service picks it up and resumes."""
    video = _big_synthetic(tmp_path)
    short_id = _make_short(db, tmp_path, video)

    # Service A: fake connect, request upload
    svc_a = _svc(db, queue, settings)
    _fake_connect(svc_a)
    result = svc_a.request_upload(short_id, _metadata(title="Recovery"))
    rec_id = result["upload_id"]

    # Manually start a resumable session (simulates mid-upload crash)
    token = svc_a.get_access_token()
    from shorts_factory.youtube.service import _build_body
    rec = YouTubeUploadRepository(db).get(rec_id)
    body = _build_body(rec, "en")
    total = int(video.stat().st_size)
    uri = svc_a.client.start_resumable_upload(token, body, total)
    # Send first chunk manually
    chunk = video.read_bytes()[:256 * 1024]
    result_chunk = svc_a.client.upload_chunk(token, uri, chunk, 0, total)
    # Persist session so new service finds it
    YouTubeUploadRepository(db).set_resumable(
        rec_id, resumable_uri=uri, total_bytes=total)
    YouTubeUploadRepository(db).set_bytes_sent(rec_id, result_chunk.bytes_received)
    YouTubeUploadRepository(db).set_status(rec_id, "uploading")

    # Service B: fresh instance picks up persisted URI
    # Fresh worker: same DB connection state (already connected), new queue
    queue_b = JobQueue(db)
    svc_b = _svc(db, queue_b, settings)

    job_b = queue_b.claim("w2")
    assert job_b is not None
    svc_b.handle_upload(job_b, queue_b)

    rec2 = YouTubeUploadRepository(db).get(rec_id)
    assert rec2["status"] == "uploaded"
    assert rec2["youtube_video_id"].startswith("fk")


# ---------------------------------------------------------------------------
# Checksum mismatch → invalid_metadata failure
# ---------------------------------------------------------------------------

def test_checksum_mismatch_fails(
    db: Database, queue: JobQueue, settings: Settings, tmp_path: Path,
) -> None:
    svc = _svc(db, queue, settings)
    _fake_connect(svc)

    video = _synthetic_mp4(tmp_path)
    short_id = _make_short(db, tmp_path, video)

    result = svc.request_upload(short_id, _metadata())
    rec_id = result["upload_id"]

    # Overwrite file after upload request → checksum changes
    video.write_bytes(b"\x00\x00\x00\x20ftypisom" + b"\xff" * 4096)

    from shorts_factory.youtube.service import UploadPreconditionError
    job = queue.claim("w1")
    with pytest.raises(UploadPreconditionError, match="checksum"):
        svc.handle_upload(job, queue)

    rec = YouTubeUploadRepository(db).get(rec_id)
    assert rec["status"] == "failed"
    assert rec.get("error_kind") == "invalid_metadata"


# ---------------------------------------------------------------------------
# Thumbnail: fail → retry → succeed; video stays uploaded
# ---------------------------------------------------------------------------

def test_thumbnail_fail_retry_succeeds_video_stays_uploaded(
    db: Database, queue: JobQueue, settings: Settings, tmp_path: Path,
) -> None:
    reset_fake_youtube()
    # Client that fails thumbnails but not video uploads
    script = FakeScript(fail_thumbnail=True)
    client = FakeYouTubeClient(script=script)
    svc = _svc(db, queue, settings, client=client)
    _fake_connect(svc)

    video = _synthetic_mp4(tmp_path)
    thumb = tmp_path / "thumb.jpg"
    thumb.write_bytes(b"\xff\xd8\xff\xe0" + b"x" * 100)
    short_id = _make_short(db, tmp_path, video, thumb_path=thumb)

    result = svc.request_upload(short_id, _metadata())
    rec_id = result["upload_id"]

    # Video upload: succeeds (client only fails thumbnails)
    job = queue.claim("w1")
    svc.handle_upload(job, queue)

    rec = YouTubeUploadRepository(db).get(rec_id)
    assert rec["status"] == "uploaded"
    # Thumbnail job was enqueued by _commit_upload (status still 'none' —
    # it only moves once the thumbnail worker runs).

    # Thumbnail job fails
    thumb_job = queue.claim("w1")
    assert thumb_job is not None
    with pytest.raises(YouTubeApiError, match="thumbnails.set"):
        svc.handle_thumbnail(thumb_job, queue)
    queue.fail(thumb_job.id, "thumbnail failure")
    # Mark the exhausted job terminal so the idempotency key frees up
    with db.connect() as conn:
        conn.execute("UPDATE jobs SET status='FAILED' WHERE id=?",
                     (thumb_job.id,))

    rec = YouTubeUploadRepository(db).get(rec_id)
    assert rec.get("thumbnail_status") == "failed"
    assert rec["status"] == "uploaded"  # video survived

    # Reset: new client without thumbnail failure, retry
    reset_fake_youtube()
    svc.client = FakeYouTubeClient()
    svc.retry_thumbnail(rec_id)

    thumb_job2 = queue.claim("w1")
    assert thumb_job2 is not None
    svc.handle_thumbnail(thumb_job2, queue)

    rec2 = YouTubeUploadRepository(db).get(rec_id)
    assert rec2.get("thumbnail_status") == "uploaded"
    assert rec2["status"] == "uploaded"
    assert (rec["youtube_video_id"], len(thumb.read_bytes())) in THUMBNAIL_CALLS


# ---------------------------------------------------------------------------
# No thumbnail meta → no thumbnail job enqueued
# ---------------------------------------------------------------------------

def test_no_thumbnail_job_when_no_meta(
    db: Database, queue: JobQueue, settings: Settings, tmp_path: Path,
) -> None:
    svc = _svc(db, queue, settings)
    _fake_connect(svc)

    video = _synthetic_mp4(tmp_path)
    short_id = _make_short(db, tmp_path, video, thumb_path=None)

    svc.request_upload(short_id, _metadata())
    job = queue.claim("w1")
    svc.handle_upload(job, queue)

    # No thumbnail job should be waiting
    thumb_job = queue.claim("w1")
    assert thumb_job is None


# ---------------------------------------------------------------------------
# Approval revoked mid-flight → permission failure
# ---------------------------------------------------------------------------

def test_revoked_approval_fails_upload(
    db: Database, queue: JobQueue, settings: Settings, tmp_path: Path,
) -> None:
    svc = _svc(db, queue, settings)
    _fake_connect(svc)

    video = _synthetic_mp4(tmp_path)
    short_id = _make_short(db, tmp_path, video)

    result = svc.request_upload(short_id, _metadata())
    rec_id = result["upload_id"]

    # Revoke approval AFTER enqueue
    ShortRepository(svc.db).set_stage_output(short_id, meta={
        "review": {
            "status": "rejected", "reviewer": "alice",
            "created_at": "2024-01-01T00:00:00+00:00",
            "updated_at": "2024-01-01T00:00:00+00:00",
            "reason": "Audio distorted.",
        }
    })

    from shorts_factory.youtube.service import UploadNotAllowed
    job = queue.claim("w1")
    with pytest.raises(UploadNotAllowed):
        svc.handle_upload(job, queue)

    rec = YouTubeUploadRepository(db).get(rec_id)
    assert rec["status"] == "failed"
    assert rec.get("error_kind") == "permission"
