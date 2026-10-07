"""Phase 8 API tests: OAuth connect/callback/disconnect, channel, upload
request, upload list/detail, retry-thumbnail. Uses the real FastAPI stack
with FakeYouTubeClient so no real network calls occur."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from shorts_factory.api.main import create_app
from shorts_factory.config import Settings
from shorts_factory.db.database import Database
from shorts_factory.db.repos import (
    CandidateRepository,
    CandidateRunRepository,
    ShortRepository,
)
from shorts_factory.media.hashing import sha256_file
from shorts_factory.youtube.fake import REVOKED, reset_fake_youtube

# ---------------------------------------------------------------------------
# Fixtures — mirror Phase 7 test patterns
# ---------------------------------------------------------------------------

@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,
        app_env="test",
        db_path=tmp_path / "db" / "p8api.db",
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

    p = ProjectRepository(db).create("p8-api", storage_path="")
    storage.create_project_layout(p.id)
    return p.id


@pytest.fixture
def source_id(db: Database, project_id: str, storage,
              small_video: Path) -> str:
    from shorts_factory.db.repos import SourceVideoRepository

    sv = SourceVideoRepository(db)
    copied = storage.media_root / "sources" / small_video.name
    copied.parent.mkdir(parents=True, exist_ok=True)
    copied.write_bytes(small_video.read_bytes())
    s = sv.register(project_id, small_video.name, storage_path=str(copied),
                    media_info={"has_audio": True})
    return sv.finalize_import(
        s.id, sha256=sha256_file(copied),
        size_bytes=int(copied.stat().st_size),
        storage_path=str(copied)).id


@pytest.fixture
def candidate_id(db: Database, project_id: str, source_id: str) -> str:
    run = CandidateRunRepository(db).create(
        project_id=project_id, source_id=source_id,
        source_sha256="b" * 64,
        requirements={"count": 1},
        requirements_fingerprint="p8_fp",
    )
    from datetime import UTC, datetime

    from shorts_factory.candidates.model import Candidate
    cand = Candidate(
        candidate_id="cand-p8", run_id=run["id"],
        project_id=project_id, source_id=source_id, source_sha256="b" * 64,
        start_s=0.0, end_s=2.0, duration_s=2.0,
        transcript_segment_ids=["s1"], text="Test.",
        generation_method="transcript_window", generation_config={},
        source_analysis_version={},
        created_at=datetime(2024, 1, 1, tzinfo=UTC),
        status="selected", final_score=0.8, rank=1,
    )
    CandidateRepository(db).insert_many([cand])
    return cand.candidate_id


PIPELINE_STAGES = [
    "narrating", "timing", "tts", "composing", "rendering", "validating",
    "completed",
]


@pytest.fixture
def completed_short(db: Database, project_id: str, source_id: str,
                    candidate_id: str) -> dict:
    run = CandidateRunRepository(db).list_for_source(source_id)[0]
    short = ShortRepository(db).create(
        project_id=project_id, source_id=source_id,
        candidate_id=candidate_id, run_id=run["id"],
        requirements={"count": 1},
    )
    for stage in PIPELINE_STAGES:
        ShortRepository(db).set_status(short["id"], stage)
    return ShortRepository(db).get(short["id"])


def _synthetic_mp4(tmp_path: Path) -> Path:
    """Smallest file that passes _validate_video (ftyp brand at bytes 4:8)."""
    path = tmp_path / "short.mp4"
    path.write_bytes(b"\x00\x00\x00 \x66typeisom" + b"\x00" * 2048)
    return path


@pytest.fixture
def approved_short(db: Database, completed_short: dict,
                   tmp_path: Path) -> dict:
    """Completed + approved + real MP4 on disk → is_publishable passes."""
    video = _synthetic_mp4(tmp_path)
    ShortRepository(db).set_stage_output(completed_short["id"], meta={
        "review": {
            "status": "approved",
            "reviewer": "alice",
            "created_at": "2024-01-01T00:00:00+00:00",
            "updated_at": "2024-01-01T00:00:00+00:00",
            "approved_at": "2024-01-01T00:00:00+00:00",
        }
    }, output_path=str(video))
    return ShortRepository(db).get(completed_short["id"])


def _approve(db: Database, short: dict) -> None:
    """Stamp approved + real output_path so is_publishable passes."""
    ShortRepository(db).set_stage_output(short["id"], meta={
        "review": {
            "status": "approved",
            "reviewer": "alice",
            "created_at": "2024-01-01T00:00:00+00:00",
            "updated_at": "2024-01-01T00:00:00+00:00",
            "approved_at": "2024-01-01T00:00:00+00:00",
        }
    }, output_path=short["output_path"])


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _no_leaked_tokens(body: str | bytes) -> None:
    """Fail if bearer tokens or refresh tokens appear in response body."""
    text = body.decode() if isinstance(body, bytes) else body
    assert "fake-access-" not in text, "access token leaked into response"
    assert "fake-refresh-" not in text, "refresh token leaked into response"


# ---------------------------------------------------------------------------
# GET /youtube/status
# ---------------------------------------------------------------------------

def test_status_disconnected_when_fresh(client: TestClient) -> None:
    r = client.get("/youtube/status")
    assert r.status_code == 200
    data = r.json()
    assert data["status"] == "disconnected"
    _no_leaked_tokens(r.text)


# ---------------------------------------------------------------------------
# GET /youtube/connect → /youtube/callback
# ---------------------------------------------------------------------------

def test_connect_then_callback(client: TestClient) -> None:
    # 1. Get auth URL
    r = client.get("/youtube/connect")
    assert r.status_code == 200
    _no_leaked_tokens(r.text)

    # 2. In fake mode connect_url points directly at the callback
    auth_url = r.json()["auth_url"]
    assert "/youtube/callback" in auth_url
    state = auth_url.split("state=")[1].split("&")[0]
    code = "FAKE_AUTH_CODE"

    # 3. Callback → 302 redirect to web UI with ok
    r = client.get("/youtube/callback", params={"code": code, "state": state},
                  follow_redirects=False)
    assert r.status_code == 302
    assert "youtube=ok" in r.headers["location"]

    # 4. Status now shows connected + channel
    r = client.get("/youtube/status")
    assert r.status_code == 200
    data = r.json()
    assert data["status"] == "connected"
    assert data["channel_id"] == "UC_FAKE_CHANNEL_1"
    assert data["channel_title"] == "Fake Channel"
    _no_leaked_tokens(r.text)


def test_state_replay_returns_error(client: TestClient) -> None:
    r = client.get("/youtube/connect")
    auth_url = r.json()["auth_url"]
    state = auth_url.split("state=")[1].split("&")[0]
    code = "FAKE_AUTH_CODE"

    # First use succeeds
    client.get("/youtube/callback", params={"code": code, "state": state})

    # Replay same state → error redirect
    r = client.get("/youtube/callback", params={"code": code, "state": state},
                   follow_redirects=False)
    assert r.status_code == 302
    assert "youtube=error" in r.headers["location"]


def test_unknown_state_returns_error(client: TestClient) -> None:
    r = client.get("/youtube/callback", params={
        "code": "FAKE_AUTH_CODE",
        "state": "this-is-not-a-valid-state",
    }, follow_redirects=False)
    assert r.status_code == 302
    assert "youtube=error" in r.headers["location"]


def test_no_leaked_tokens_in_error_redirect(client: TestClient) -> None:
    r = client.get("/youtube/callback", params={
        "code": "BAD_CODE", "state": "fake-state",
    }, follow_redirects=False)
    # Error message in location should be sanitized
    location = r.headers.get("location", "")
    assert "fake-access-" not in location
    assert "fake-refresh-" not in location


# ---------------------------------------------------------------------------
# POST /youtube/disconnect
# ---------------------------------------------------------------------------

def test_disconnect(client: TestClient) -> None:
    # Connect first
    r = client.get("/youtube/connect")
    state = r.json()["auth_url"].split("state=")[1].split("&")[0]
    client.get("/youtube/callback", params={"code": "FAKE_AUTH_CODE", "state": state})

    # Disconnect
    r = client.post("/youtube/disconnect")
    assert r.status_code == 200
    assert r.json()["status"] == "disconnected"
    _no_leaked_tokens(r.text)

    # Refresh token was sent to fake revoke endpoint
    assert "fake-refresh-token-stable" in REVOKED


# ---------------------------------------------------------------------------
# GET /youtube/channel
# ---------------------------------------------------------------------------

def test_channel_401_when_disconnected(client: TestClient) -> None:
    r = client.get("/youtube/channel")
    assert r.status_code == 401


def test_channel_200_when_connected(client: TestClient) -> None:
    r = client.get("/youtube/connect")
    state = r.json()["auth_url"].split("state=")[1].split("&")[0]
    client.get("/youtube/callback", params={"code": "FAKE_AUTH_CODE", "state": state})

    r = client.get("/youtube/channel")
    assert r.status_code == 200
    data = r.json()
    assert data["channel_id"] == "UC_FAKE_CHANNEL_1"
    assert data["channel_title"] == "Fake Channel"
    _no_leaked_tokens(r.text)


# ---------------------------------------------------------------------------
# POST /shorts/{id}/youtube/upload — not publishable
# ---------------------------------------------------------------------------

def test_upload_409_when_not_approved(
    client: TestClient, completed_short: dict,
) -> None:
    r = client.post(f"/shorts/{completed_short['id']}/youtube/upload")
    assert r.status_code == 409
    detail = r.json()["detail"]
    assert detail["code"] == "not_publishable"
    assert isinstance(detail["reasons"], list)
    _no_leaked_tokens(r.text)


# ---------------------------------------------------------------------------
# POST /shorts/{id}/youtube/upload — approved, no file
# ---------------------------------------------------------------------------

def test_upload_409_when_no_output_file(
    client: TestClient, db: Database, completed_short: dict,
) -> None:
    _approve(db, completed_short)
    r = client.post(f"/shorts/{completed_short['id']}/youtube/upload")
    assert r.status_code == 409


# ---------------------------------------------------------------------------
# POST /shorts/{id}/youtube/upload — approved + real MP4
# ---------------------------------------------------------------------------

def test_upload_accepted_for_approved_short(
    client: TestClient, approved_short: dict,
) -> None:
    r = client.post(f"/shorts/{approved_short['id']}/youtube/upload")
    assert r.status_code == 200
    data = r.json()
    assert data["status"] == "pending"
    assert "upload_id" in data
    assert "fingerprint" in data
    _no_leaked_tokens(r.text)


def test_upload_returns_pending_not_uploading(
    client: TestClient, approved_short: dict,
) -> None:
    """request_upload returns pending immediately; async worker uploads."""
    r = client.post(f"/shorts/{approved_short['id']}/youtube/upload")
    assert r.json()["status"] == "pending"


# ---------------------------------------------------------------------------
# Duplicate upload
# ---------------------------------------------------------------------------

def test_duplicate_upload_returns_same_upload_id(
    client: TestClient, approved_short: dict,
) -> None:
    r1 = client.post(f"/shorts/{approved_short['id']}/youtube/upload")
    assert r1.status_code == 200
    id1 = r1.json()["upload_id"]

    # Second request -> same record, no duplicate
    r2 = client.post(f"/shorts/{approved_short['id']}/youtube/upload")
    assert r2.status_code == 200
    assert r2.json()["upload_id"] == id1


def test_duplicate_upload_only_one_pending_job(
    client: TestClient, db: Database, approved_short: dict,
) -> None:
    """Two POSTs must not create two active jobs for the same fingerprint."""
    r1 = client.post(f"/shorts/{approved_short['id']}/youtube/upload")
    id1 = r1.json()["upload_id"]

    r2 = client.post(f"/shorts/{approved_short['id']}/youtube/upload")
    id2 = r2.json()["upload_id"]
    assert id1 == id2

    # Only ONE active (non-terminal) job for this upload record
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT id FROM jobs"
            " WHERE idempotency_key=? AND status NOT IN"
            " ('COMPLETED','FAILED','CANCELLED')",
            (f"youtube:{id1}:video",)).fetchall()
    assert len(rows) == 1


# ---------------------------------------------------------------------------
# Upload with custom metadata
# ---------------------------------------------------------------------------

def test_upload_custom_title(
    client: TestClient, approved_short: dict,
) -> None:
    r = client.post(
        f"/shorts/{approved_short['id']}/youtube/upload",
        params={"title": "My Custom Title"})
    assert r.status_code == 200
    detail = client.get(
        f"/youtube/uploads/{r.json()['upload_id']}").json()
    assert detail["title"] == "My Custom Title"


def test_upload_uses_meta_defaults(
    client: TestClient, db: Database, completed_short: dict, tmp_path: Path,
) -> None:
    """No query params -> defaults come from short meta."""
    video = _synthetic_mp4(tmp_path)
    ShortRepository(db).set_stage_output(completed_short["id"], meta={
        "title": "Meta Title",
        "description": "Meta Description",
        "tags": ["meta-tag"],
        "review": {
            "status": "approved",
            "reviewer": "alice",
            "created_at": "2024-01-01T00:00:00+00:00",
            "updated_at": "2024-01-01T00:00:00+00:00",
            "approved_at": "2024-01-01T00:00:00+00:00",
        }
    }, output_path=str(video))

    r = client.post(f"/shorts/{completed_short['id']}/youtube/upload")
    assert r.status_code == 200
    detail = client.get(
        f"/youtube/uploads/{r.json()['upload_id']}").json()
    assert detail["title"] == "Meta Title"
    assert detail["description"] == "Meta Description"
    assert detail["tags"] == ["meta-tag"]


def test_upload_101_char_title_rejected(
    client: TestClient, approved_short: dict,
) -> None:
    r = client.post(
        f"/shorts/{approved_short['id']}/youtube/upload",
        params={"title": "A" * 101})
    assert r.status_code == 400
    _no_leaked_tokens(r.text)


# ---------------------------------------------------------------------------
# GET /shorts/{id}/youtube/uploads
# ---------------------------------------------------------------------------

def test_list_uploads(
    client: TestClient, approved_short: dict,
) -> None:
    r1 = client.post(f"/shorts/{approved_short['id']}/youtube/upload")
    upload_id = r1.json()["upload_id"]

    r = client.get(f"/shorts/{approved_short['id']}/youtube/uploads")
    assert r.status_code == 200
    data = r.json()
    assert isinstance(data, list)
    assert len(data) >= 1
    # Newest first
    assert data[0]["id"] == upload_id
    _no_leaked_tokens(r.text)


def test_list_uploads_404_unknown_short(client: TestClient) -> None:
    r = client.get("/shorts/no-such-short/youtube/uploads")
    assert r.status_code == 404


# ---------------------------------------------------------------------------
# GET /youtube/uploads/{id}
# ---------------------------------------------------------------------------

def test_get_upload_detail(
    client: TestClient, approved_short: dict,
) -> None:
    r1 = client.post(f"/shorts/{approved_short['id']}/youtube/upload")
    upload_id = r1.json()["upload_id"]

    r = client.get(f"/youtube/uploads/{upload_id}")
    assert r.status_code == 200
    data = r.json()
    assert data["id"] == upload_id
    assert data["short_id"] == approved_short['id']
    assert "fingerprint" not in data  # not in serialize
    assert "credential_blob" not in data
    _no_leaked_tokens(r.text)


def test_get_upload_404(client: TestClient) -> None:
    assert client.get("/youtube/uploads/not-real").status_code == 404


# ---------------------------------------------------------------------------
# POST /youtube/uploads/{id}/retry-thumbnail
# ---------------------------------------------------------------------------

def test_retry_thumbnail_409_when_not_uploaded(
    client: TestClient, approved_short: dict,
) -> None:
    r = client.post(f"/shorts/{approved_short['id']}/youtube/upload")
    upload_id = r.json()["upload_id"]

    r = client.post(f"/youtube/uploads/{upload_id}/retry-thumbnail")
    assert r.status_code == 409


# ---------------------------------------------------------------------------
# Credential blob never plaintext
# ---------------------------------------------------------------------------

def test_credential_blob_encrypted_not_plaintext(
    client: TestClient, db: Database, settings: Settings,
) -> None:
    """Connect and verify DB credential_blob contains no plaintext tokens."""
    r = client.get("/youtube/connect")
    state = r.json()["auth_url"].split("state=")[1].split("&")[0]
    client.get("/youtube/callback", params={"code": "FAKE_AUTH_CODE", "state": state})

    with db.connect() as conn:
        row = conn.execute(
            "SELECT credential_blob FROM youtube_connection").fetchone()
    assert row is not None
    blob = row["credential_blob"]
    # Encrypted blob is Fernet (base64 + "g" magic bytes); plaintext JSON would
    # contain "access_token" key directly
    import json
    try:
        json.loads(blob)
    except json.JSONDecodeError:
        pass  # not parseable — it is an encrypted Fernet token
    else:
        raise AssertionError(
            "credential_blob is plaintext JSON, not encrypted")
    # Raw DB file must not contain the plaintext fake tokens either
    db_bytes = Path(settings.resolved_db_path()).read_bytes()
    assert b"fake-access-" not in db_bytes
    assert b"fake-refresh-" not in db_bytes


# ---------------------------------------------------------------------------
# All responses free of bearer/refresh tokens
# ---------------------------------------------------------------------------

def test_no_token_leak_in_any_response(
    client: TestClient, db: Database, completed_short: dict,
) -> None:
    """Every endpoint that could return data must not echo tokens."""
    # Connect
    r = client.get("/youtube/connect")
    state = r.json()["auth_url"].split("state=")[1].split("&")[0]
    client.get("/youtube/callback", params={"code": "FAKE_AUTH_CODE", "state": state})

    endpoints = [
        ("/youtube/status", "get"),
        ("/youtube/channel", "get"),
        ("/youtube/disconnect", "post"),
        (f"/shorts/{completed_short['id']}/youtube/upload", "post"),
        (f"/shorts/{completed_short['id']}/youtube/uploads", "get"),
    ]
    for path, method in endpoints:
        r = client.get(path) if method == "get" else client.post(path)
        _no_leaked_tokens(r.text)
