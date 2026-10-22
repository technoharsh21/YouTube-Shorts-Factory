"""Unit/integration tests for YouTube commentThreads.insert posting."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from shorts_factory.api.main import create_app
from shorts_factory.config import Settings
from shorts_factory.db.database import Database
from shorts_factory.db.repos import (
    CandidateRepository,
    CandidateRunRepository,
    ShortRepository,
    YouTubeConnectionRepository,
    YouTubeUploadRepository,
)
from shorts_factory.jobs.queue import JobQueue
from shorts_factory.media.hashing import sha256_file
from shorts_factory.youtube.client import GoogleYouTubeClient
from shorts_factory.youtube.errors import YouTubeApiError
from shorts_factory.youtube.fake import (
    COMMENT_THREAD_CALLS,
    FakeYouTubeClient,
    reset_fake_youtube,
)
from shorts_factory.youtube.keystore import TokenKeyStore
from shorts_factory.youtube.metadata_builder import (
    UploadMetadata,
    build_youtube_upload_metadata,
)
from shorts_factory.youtube.service import YouTubeUploadService

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,
        app_env="test",
        db_path=tmp_path / "db" / "yt_pinned.db",
        media_root=tmp_path / "media",
        temp_dir=tmp_path / "tmp",
        yt_client="fake",
        yt_web_url="http://localhost:3000",
    )


@pytest.fixture
def client(settings: Settings) -> TestClient:
    with TestClient(create_app(settings)) as c:
        yield c


@pytest.fixture
def db(settings: Settings) -> Database:
    d = Database(settings.resolved_db_path())
    d.migrate()
    return d


@pytest.fixture(autouse=True)
def fresh_fake() -> None:
    reset_fake_youtube()
    yield
    reset_fake_youtube()


@pytest.fixture
def project_id(db: Database, storage) -> str:
    from shorts_factory.db.repos import ProjectRepository

    p = ProjectRepository(db).create("yt-pinned-test", storage_path="")
    storage.create_project_layout(p.id)
    return p.id


PIPELINE_STAGES = [
    "narrating",
    "timing",
    "tts",
    "composing",
    "rendering",
    "validating",
    "completed",
]


@pytest.fixture
def source_id(db: Database, project_id: str, storage, small_video: Path) -> str:
    from shorts_factory.db.repos import SourceVideoRepository

    sv = SourceVideoRepository(db)
    copied = storage.media_root / "sources" / small_video.name
    copied.parent.mkdir(parents=True, exist_ok=True)
    copied.write_bytes(small_video.read_bytes())
    s = sv.register(
        project_id, small_video.name, storage_path=str(copied), media_info={"has_audio": True}
    )
    return sv.finalize_import(
        s.id,
        sha256=sha256_file(copied),
        size_bytes=int(copied.stat().st_size),
        storage_path=str(copied),
    ).id


@pytest.fixture
def candidate_id(db: Database, project_id: str, source_id: str) -> str:
    from shorts_factory.candidates.model import Candidate

    run = CandidateRunRepository(db).create(
        project_id=project_id,
        source_id=source_id,
        source_sha256="b" * 64,
        requirements={"count": 1},
        requirements_fingerprint="p8_fp",
    )
    cand = Candidate(
        candidate_id="cand-pin",
        run_id=run["id"],
        project_id=project_id,
        source_id=source_id,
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
    return cand.candidate_id


@pytest.fixture
def ready_short(
    db: Database, project_id: str, source_id: str, candidate_id: str, tmp_path: Path
) -> dict:
    run = CandidateRunRepository(db).list_for_source(source_id)[0]
    short = ShortRepository(db).create(
        project_id=project_id,
        source_id=source_id,
        candidate_id=candidate_id,
        run_id=run["id"],
        requirements={"count": 1, "language": "en", "short_type": "hindi_recap"},
    )
    for stage in PIPELINE_STAGES:
        ShortRepository(db).set_status(short["id"], stage)

    video = tmp_path / "short.mp4"
    video.write_bytes(b"\x00\x00\x00 \x66typeisom" + b"\x00" * 2048)
    ShortRepository(db).set_stage_output(
        short["id"],
        meta={
            "review": {
                "status": "approved",
                "reviewer": "alice",
                "created_at": "2024-01-01T00:00:00+00:00",
                "updated_at": "2024-01-01T00:00:00+00:00",
                "approved_at": "2024-01-01T00:00:00+00:00",
            }
        },
        output_path=str(video),
    )
    return ShortRepository(db).get(short["id"])


# ---------------------------------------------------------------------------
# Unit Tests: GoogleYouTubeClient & FakeYouTubeClient
# ---------------------------------------------------------------------------


def test_google_youtube_client_post_comment_thread() -> None:
    client = GoogleYouTubeClient(client_id="cid", client_secret="sec")
    mock_response_payload = (
        b'{"id": "comment_thread_123", "snippet": {"videoId": "video_abc", '
        b'"topLevelComment": {"snippet": {"textOriginal": "What do you think?"}}}}')

    with patch.object(
        client, "_raw", return_value=(200, MagicMock(), mock_response_payload)
    ) as mock_raw:
        res = client.post_comment_thread(
            access_token="fake_token",
            video_id="video_abc",
            text="What do you think?",
        )
        assert res["id"] == "comment_thread_123"
        mock_raw.assert_called_once()
        url_called = mock_raw.call_args[0][0]
        kwargs = mock_raw.call_args[1]
        assert "commentThreads" in url_called
        assert kwargs["method"] == "POST"
        body_obj = json.loads(kwargs["body"].decode("utf-8"))
        assert body_obj["snippet"]["videoId"] == "video_abc"
        assert (
            body_obj["snippet"]["topLevelComment"]["snippet"]["textOriginal"]
            == "What do you think?"
        )


def test_google_youtube_client_post_comment_thread_error() -> None:
    client = GoogleYouTubeClient(client_id="cid", client_secret="sec")

    with patch.object(
        client,
        "_raw",
        side_effect=YouTubeApiError("Comments disabled", kind="permission"),
    ):
        with pytest.raises(YouTubeApiError) as exc_info:
            client.post_comment_thread(
                access_token="fake_token",
                video_id="video_abc",
                text="Hello world",
            )
        assert exc_info.value.kind == "permission"


def test_fake_youtube_client_post_comment_thread() -> None:
    fake = FakeYouTubeClient()
    res = fake.post_comment_thread(
        access_token="fake_tok",
        video_id="vid_xyz",
        text="🔥 Debate prompt!",
    )
    assert res["id"].startswith("comment_")
    assert ("vid_xyz", "🔥 Debate prompt!") in COMMENT_THREAD_CALLS


# ---------------------------------------------------------------------------
# Metadata Builder: Priority & Fallback
# ---------------------------------------------------------------------------


def test_metadata_builder_pinned_comment_overrides(db: Database) -> None:
    short_payload = {
        "id": "short_test_pin",
        "requirements": {
            "title": "Super Short",
            "language": "en",
            "short_type": "hindi_recap",
        },
        "meta": {
            "pinned_comment": "Pre-saved pinned comment from meta",
        },
    }

    # Uses meta when no override provided
    meta1 = build_youtube_upload_metadata(db, short_payload)
    assert meta1.pinned_comment == "Pre-saved pinned comment from meta"

    # Explicit override takes top priority
    meta2 = build_youtube_upload_metadata(
        db, short_payload, override_pinned_comment="Explicit user override comment"
    )
    assert meta2.pinned_comment == "Explicit user override comment"


def _keystore(settings: Settings, tmp_path: Path) -> TokenKeyStore:
    tmp_path.mkdir(parents=True, exist_ok=True)
    return TokenKeyStore(settings, tmp_path)


def _svc(
    db: Database,
    queue: JobQueue,
    settings: Settings,
    client: FakeYouTubeClient | None = None,
) -> YouTubeUploadService:
    YouTubeConnectionRepository(db).ensure_singleton()
    return YouTubeUploadService(
        db=db,
        queue=queue,
        settings=settings,
        client=client or FakeYouTubeClient(),
        upload_repo=YouTubeUploadRepository(db),
        conn_repo=YouTubeConnectionRepository(db),
        keystore=_keystore(settings, tmp_path=settings.resolved_db_path().parent / "secrets"),
    )


def _fake_connect(svc: YouTubeUploadService) -> None:
    from shorts_factory.youtube.service import OAuthStateRepository

    state_repo = OAuthStateRepository(svc.db)
    raw = state_repo.create(ttl_seconds=600)
    svc.complete_connect("FAKE_AUTH_CODE", raw)


# ---------------------------------------------------------------------------
# Service & Worker Execution: Automatic Comment Posting
# ---------------------------------------------------------------------------


def test_upload_service_posts_pinned_comment_automatically(
    db: Database, settings: Settings, ready_short: dict
) -> None:
    queue = JobQueue(db)
    svc = _svc(db, queue, settings)
    _fake_connect(svc)

    metadata = UploadMetadata(
        title="Test Upload with Pin",
        description="Testing automated pinned comment posting",
        tags=["shorts", "test"],
        pinned_comment="🔥 What was the best part of this episode? 👇",
    )

    req = svc.request_upload(
        short_id=ready_short["id"],
        metadata=metadata,
        force=True,
    )
    rec_id = req["upload_id"]

    job = queue.claim("w1")
    assert job is not None
    svc.handle_upload(job, queue)

    rec = YouTubeUploadRepository(db).get(rec_id)
    assert rec["status"] == "uploaded"
    assert rec["youtube_video_id"] is not None

    # Verify that Fake YouTube recorded the comment thread post
    assert len(COMMENT_THREAD_CALLS) >= 1
    called_video_ids = [c[0] for c in COMMENT_THREAD_CALLS]
    called_texts = [c[1] for c in COMMENT_THREAD_CALLS]
    assert rec["youtube_video_id"] in called_video_ids
    assert "🔥 What was the best part of this episode? 👇" in called_texts


def test_schedule_service_posts_pinned_comment_automatically(
    db: Database, settings: Settings, ready_short: dict
) -> None:
    queue = JobQueue(db)
    svc = _svc(db, queue, settings)
    _fake_connect(svc)

    metadata = UploadMetadata(
        title="Test Schedule with Pin",
        description="Testing automated scheduled pinned comment posting",
        tags=["shorts", "test"],
        pinned_comment="🔥 Debate time: Who is right? 👇",
    )

    ShortRepository(db).set_stage_output(
        ready_short["id"],
        meta={
            "pinned_comment": "🔥 Debate time: Who is right? 👇",
            "review": {
                "status": "approved",
                "reviewer": "alice",
                "created_at": "2024-01-01T00:00:00+00:00",
                "updated_at": "2024-01-01T00:00:00+00:00",
                "approved_at": "2024-01-01T00:00:00+00:00",
            },
        },
        output_path=ready_short["output_path"],
    )

    req = svc.request_schedule(
        ready_short["id"],
        metadata,
        date_str="2028-10-15",
        time_str="14:00",
        timezone="UTC",
    )
    sched_id = req["schedule"]["id"]
    svc.schedule_repo.set_state(sched_id, "processing")
    schedule = svc.schedule_repo.get(sched_id)
    assert schedule is not None

    dummy_job = MagicMock()
    dummy_job.id = "job_sched_test"

    svc._do_schedule_upload(schedule, dummy_job, queue)

    # Verify Fake YouTube recorded the comment thread post
    assert len(COMMENT_THREAD_CALLS) >= 1
    called_texts = [c[1] for c in COMMENT_THREAD_CALLS]
    assert "🔥 Debate time: Who is right? 👇" in called_texts


def test_api_manual_post_comment_endpoint(
    client: TestClient, db: Database, ready_short: dict
) -> None:
    # 1. Connect YouTube channel on client
    r_conn = client.get("/youtube/connect")
    state = r_conn.json()["auth_url"].split("state=")[1].split("&")[0]
    client.get("/youtube/callback", params={"code": "FAKE_AUTH_CODE", "state": state})

    # 2. Before upload: manual comment should fail with 400
    r_before = client.post(
        f"/shorts/{ready_short['id']}/youtube/comment",
        json={"text": "Hello before upload"},
    )
    assert r_before.status_code == 400
    assert "has not been uploaded to YouTube yet" in r_before.json()["detail"]

    # 3. Simulate an upload record that has already been published
    up_repo = YouTubeUploadRepository(db)
    rec = up_repo.create(
        short_id=ready_short["id"],
        fingerprint="fp_comment_manual",
        title="Uploaded Short",
        description="Desc",
        tags=["shorts"],
        category_id="24",
        privacy_status="public",
        self_declared_made_for_kids=False,
        video_checksum_sha256="abc",
    )
    up_repo.set_uploaded(
        rec["id"],
        youtube_video_id="fk_manual_video_123",
        youtube_response={"id": "fk_manual_video_123"},
    )

    # 4. Now post comment manually via API
    r_after = client.post(
        f"/shorts/{ready_short['id']}/youtube/comment",
        json={"text": "Manual pinned comment posted from frontend"},
    )
    assert r_after.status_code == 200
    data = r_after.json()
    assert data["ok"] is True
    assert data["comment"]["id"] is not None

    assert any(
        c == ("fk_manual_video_123", "Manual pinned comment posted from frontend")
        for c in COMMENT_THREAD_CALLS
    )


def test_metadata_put_updates_pinned_comment(client: TestClient, ready_short: dict) -> None:
    # Update metadata including pinned_comment
    r_put = client.put(
        f"/shorts/{ready_short['id']}/metadata",
        json={
            "title": "Custom Title",
            "pinned_comment": "Custom pinned debate prompt!",
        },
    )
    assert r_put.status_code == 200
    data = r_put.json()
    assert data["title"] == "Custom Title"
    assert data["pinned_comment"] == "Custom pinned debate prompt!"

    # Verify GET /metadata returns the updated pinned comment
    r_get = client.get(f"/shorts/{ready_short['id']}/metadata")
    assert r_get.status_code == 200
    assert r_get.json()["pinned_comment"] == "Custom pinned debate prompt!"
