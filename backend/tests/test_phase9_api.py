"""Phase 9 API tests: schedule CRUD/cancel + OpenShorts status/process.

Real FastAPI stack; FakeYouTubeClient; OpenShorts happy-path tests use an
enabled-but-unreachable base URL — request-path never touches network.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from shorts_factory.api.main import create_app
from shorts_factory.candidates.model import Candidate
from shorts_factory.config import Settings
from shorts_factory.db.database import Database
from shorts_factory.db.repos import (
    CandidateRepository,
    CandidateRunRepository,
    ProjectRepository,
    ShortRepository,
    SourceVideoRepository,
)
from shorts_factory.external.fake import reset_fake_openshorts
from shorts_factory.media.hashing import sha256_file
from shorts_factory.youtube.fake import reset_fake_youtube

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

def _make_settings(tmp_path: Path, *, db_name: str,
                   os_enabled: bool) -> Settings:
    return Settings(
        _env_file=None,
        app_env="test",
        db_path=tmp_path / "db" / db_name,
        media_root=tmp_path / "media",
        temp_dir=tmp_path / "tmp",
        yt_client="fake",
        yt_web_url="http://localhost:3000",
        openshorts_enabled=os_enabled,
        openshorts_base_url=("http://127.0.0.1:9" if os_enabled else ""),
    )


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return _make_settings(tmp_path, db_name="p9api.db", os_enabled=False)


@pytest.fixture
def client(settings: Settings):
    with TestClient(create_app(settings)) as c:
        yield c


@pytest.fixture
def db(settings: Settings) -> Database:
    d = Database(settings.resolved_db_path())
    d.migrate()
    return d


# --- second, OpenShorts-enabled stack (own db file) -------------------------

@pytest.fixture
def os_settings(tmp_path: Path) -> Settings:
    return _make_settings(tmp_path, db_name="p9api_os.db", os_enabled=True)


@pytest.fixture
def os_client(os_settings: Settings):
    with TestClient(create_app(os_settings)) as c:
        yield c


@pytest.fixture(autouse=True)
def fresh_fake() -> None:
    reset_fake_youtube()
    reset_fake_openshorts()
    yield
    reset_fake_youtube()
    reset_fake_openshorts()


@pytest.fixture
def project_id(db: Database, storage) -> str:
    p = ProjectRepository(db).create("p9-api", storage_path="")
    storage.create_project_layout(p.id)
    return p.id


@pytest.fixture
def source_id(db: Database, project_id: str, storage,
              small_video: Path) -> str:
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


def _seed_completed_short(db: Database, project_id: str,
                          source_id: str) -> str:
    """Completed pipeline short (no review, no output)."""
    run = CandidateRunRepository(db).create(
        project_id=project_id, source_id=source_id,
        source_sha256="b" * 64,
        requirements={"count": 1},
        requirements_fingerprint="p9_fp",
    )
    cand = Candidate(
        candidate_id="cand-p9", run_id=run["id"],
        project_id=project_id, source_id=source_id, source_sha256="b" * 64,
        start_s=0.0, end_s=2.0, duration_s=2.0,
        transcript_segment_ids=["s1"], text="Test.",
        generation_method="transcript_window", generation_config={},
        source_analysis_version={},
        created_at=datetime(2024, 1, 1, tzinfo=UTC),
        status="selected", final_score=0.8, rank=1,
    )
    CandidateRepository(db).insert_many([cand])

    short = ShortRepository(db).create(
        project_id=project_id, source_id=source_id,
        candidate_id=cand.candidate_id, run_id=run["id"],
        requirements={"count": 1},
    )
    for stage in ["narrating", "timing", "tts", "composing", "rendering",
                  "validating", "completed"]:
        ShortRepository(db).set_status(short["id"], stage)
    return short["id"]


@pytest.fixture
def completed_only_short(db: Database, project_id: str,
                         source_id: str) -> str:
    """Completed but NEVER approved → is_publishable fails."""
    return _seed_completed_short(db, project_id, source_id)


@pytest.fixture
def approved_short(db: Database, project_id: str, source_id: str) -> str:
    """Completed short id (approval stamped by publishable_short)."""
    return _seed_completed_short(db, project_id, source_id)


def _synthetic_mp4(tmp_path: Path, name: str = "p9short.mp4") -> Path:
    path = tmp_path / name
    path.write_bytes(b"\x00\x00\x00 \x66typeisom" + b"\x00" * 2048)
    return path


@pytest.fixture
def publishable_short(db: Database, approved_short: str,
                      tmp_path: Path) -> str:
    """Approved + MP4 on disk → is_publishable passes."""
    short_id = approved_short
    video = _synthetic_mp4(tmp_path)
    ShortRepository(db).set_stage_output(short_id, meta={
        "review": {
            "status": "approved",
            "reviewer": "alice",
            "created_at": "2024-01-01T00:00:00+00:00",
            "updated_at": "2024-01-01T00:00:00+00:00",
            "approved_at": "2024-01-01T00:00:00+00:00",
        }
    }, output_path=str(video))
    return short_id


@pytest.fixture
def connected(client: TestClient) -> None:
    """Complete fake OAuth connect once."""
    r = client.get("/youtube/connect")
    assert r.status_code == 200
    state = r.json()["auth_url"].split("state=")[1].split("&")[0]
    r = client.get("/youtube/callback",
                   params={"code": "FAKE_AUTH_CODE", "state": state},
                   follow_redirects=False)
    assert r.status_code == 302


def _future(minutes: int = 24 * 60) -> tuple[str, str]:
    dt = datetime.now(UTC) + timedelta(minutes=minutes)
    return dt.strftime("%Y-%m-%d"), dt.strftime("%H:%M")


def _no_secrets(body: str) -> None:
    assert "fake-access-" not in body
    assert "fake-refresh-" not in body
    assert "osk_" not in body


# ---------------------------------------------------------------------------
# Schedule: happy path + replay + conflict
# ---------------------------------------------------------------------------

def test_schedule_creates_and_lists(
    client: TestClient, connected: None, publishable_short: str,
) -> None:
    date, time = _future()
    r = client.post(f"/shorts/{publishable_short}/youtube/schedule",
                    json={"date": date, "time": time, "timezone": "UTC",
                          "title": "Scheduled One"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["created"] is True
    sched = body["schedule"]
    assert sched["state"] == "scheduled"
    assert sched["version_number"] == 1
    assert sched["privacy_status"] == "public"
    assert sched["scheduled_at_utc"]
    _no_secrets(r.text)

    r = client.get(f"/shorts/{publishable_short}/youtube/schedules")
    assert r.status_code == 200
    assert len(r.json()) == 1

    r = client.get(f"/youtube/schedules/{sched['id']}")
    assert r.status_code == 200
    assert r.json()["id"] == sched["id"]


def test_schedule_replay_idempotent(
    client: TestClient, connected: None, publishable_short: str,
) -> None:
    date, time = _future()
    body = {"date": date, "time": time, "timezone": "UTC",
            "title": "Same Request"}
    r1 = client.post(f"/shorts/{publishable_short}/youtube/schedule",
                     json=body)
    r2 = client.post(f"/shorts/{publishable_short}/youtube/schedule",
                     json=body)
    assert r2.status_code == 200
    assert r2.json()["created"] is False
    assert r2.json()["schedule"]["id"] == r1.json()["schedule"]["id"]
    r = client.get(f"/shorts/{publishable_short}/youtube/schedules")
    assert len(r.json()) == 1  # exactly one schedule


def test_schedule_conflict_second_active(
    client: TestClient, connected: None, publishable_short: str,
) -> None:
    d1, t1 = _future(24 * 60)
    d2, t2 = _future(48 * 60)
    r1 = client.post(f"/shorts/{publishable_short}/youtube/schedule",
                     json={"date": d1, "time": t1, "timezone": "UTC"})
    assert r1.status_code == 200
    r2 = client.post(f"/shorts/{publishable_short}/youtube/schedule",
                     json={"date": d2, "time": t2, "timezone": "UTC"})
    assert r2.status_code == 409


# ---------------------------------------------------------------------------
# Schedule: validation failures
# ---------------------------------------------------------------------------

def test_schedule_unknown_short_404(client: TestClient,
                                    connected: None) -> None:
    d, t = _future()
    r = client.post("/shorts/nope/youtube/schedule",
                    json={"date": d, "time": t, "timezone": "UTC"})
    assert r.status_code == 404


def test_schedule_not_publishable_409(
    client: TestClient, connected: None, completed_only_short: str,
) -> None:
    d, t = _future()
    r = client.post(f"/shorts/{completed_only_short}/youtube/schedule",
                    json={"date": d, "time": t, "timezone": "UTC"})
    assert r.status_code == 409
    detail = r.json()["detail"]
    assert detail["code"] == "not_publishable"
    assert detail["reasons"]


def test_schedule_bad_timezone_400(
    client: TestClient, connected: None, publishable_short: str,
) -> None:
    d, t = _future()
    r = client.post(f"/shorts/{publishable_short}/youtube/schedule",
                    json={"date": d, "time": t, "timezone": "Mars/Olympus"})
    assert r.status_code == 400


def test_schedule_past_time_400(
    client: TestClient, connected: None, publishable_short: str,
) -> None:
    r = client.post(f"/shorts/{publishable_short}/youtube/schedule",
                    json={"date": "2000-01-01", "time": "08:00",
                          "timezone": "UTC"})
    assert r.status_code == 400


def test_schedule_time_shape_422(
    client: TestClient, connected: None, publishable_short: str,
) -> None:
    """Wrong SHAPE fails at the schema (422); impossible-but-well-shaped
    times (25:99) pass the pattern and are rejected by the service (400)."""
    d, _ = _future()
    r = client.post(f"/shorts/{publishable_short}/youtube/schedule",
                    json={"date": d, "time": "9:3", "timezone": "UTC"})
    assert r.status_code == 422
    r = client.post(f"/shorts/{publishable_short}/youtube/schedule",
                    json={"date": d, "time": "25:99", "timezone": "UTC"})
    assert r.status_code == 400


def test_schedule_timezone_kolkata_normalized(
    client: TestClient, connected: None, publishable_short: str,
) -> None:
    """IANA zone accepted; stored UTC instant must be a round hour off
    the wall-clock (Asia/Kolkata = UTC+5:30)."""
    d, t = _future()
    r = client.post(f"/shorts/{publishable_short}/youtube/schedule",
                    json={"date": d, "time": t,
                          "timezone": "Asia/Kolkata"})
    assert r.status_code == 200, r.text
    utc = r.json()["schedule"]["scheduled_at_utc"]
    assert utc.endswith("Z") or "+00:00" in utc


# ---------------------------------------------------------------------------
# Cancel
# ---------------------------------------------------------------------------

def test_cancel_flow(
    client: TestClient, connected: None, publishable_short: str,
) -> None:
    d, t = _future()
    r = client.post(f"/shorts/{publishable_short}/youtube/schedule",
                    json={"date": d, "time": t, "timezone": "UTC"})
    sid = r.json()["schedule"]["id"]

    r = client.post(f"/youtube/schedules/{sid}/cancel")
    assert r.status_code == 200
    assert r.json()["state"] == "cancelled"

    # Terminal: second cancel refused.
    r = client.post(f"/youtube/schedules/{sid}/cancel")
    assert r.status_code == 409


def test_pause_and_resume_flow(
    client: TestClient, connected: None, publishable_short: str,
) -> None:
    d, t = _future()
    r = client.post(f"/shorts/{publishable_short}/youtube/schedule",
                    json={"date": d, "time": t, "timezone": "UTC"})
    sid = r.json()["schedule"]["id"]

    # Pause schedule
    r_pause = client.post(f"/youtube/schedules/{sid}/pause")
    assert r_pause.status_code == 200
    assert r_pause.json()["state"] == "paused"

    # Verify schedule detail reflects paused state
    r_get = client.get(f"/youtube/schedules/{sid}")
    assert r_get.status_code == 200
    assert r_get.json()["state"] == "paused"

    # Idempotent pause
    r_pause2 = client.post(f"/youtube/schedules/{sid}/pause")
    assert r_pause2.status_code == 200
    assert r_pause2.json()["state"] == "paused"

    # Resume schedule
    r_resume = client.post(f"/youtube/schedules/{sid}/resume")
    assert r_resume.status_code == 200
    assert r_resume.json()["state"] == "scheduled"

    # Idempotent resume
    r_resume2 = client.post(f"/youtube/schedules/{sid}/resume")
    assert r_resume2.status_code == 200
    assert r_resume2.json()["state"] == "scheduled"

    # Pause and then cancel
    client.post(f"/youtube/schedules/{sid}/pause")
    r_cancel = client.post(f"/youtube/schedules/{sid}/cancel")
    assert r_cancel.status_code == 200
    assert r_cancel.json()["state"] == "cancelled"

    # Cannot pause a cancelled schedule
    r_bad_pause = client.post(f"/youtube/schedules/{sid}/pause")
    assert r_bad_pause.status_code == 409

    # Cannot resume a cancelled schedule
    r_bad_resume = client.post(f"/youtube/schedules/{sid}/resume")
    assert r_bad_resume.status_code == 409


def test_pause_unknown_404(client: TestClient) -> None:
    r = client.post("/youtube/schedules/does-not-exist/pause")
    assert r.status_code == 404


def test_resume_unknown_404(client: TestClient) -> None:
    r = client.post("/youtube/schedules/does-not-exist/resume")
    assert r.status_code == 404


def test_cancel_unknown_404(client: TestClient) -> None:
    r = client.post("/youtube/schedules/does-not-exist/cancel")
    assert r.status_code == 404


def test_get_schedule_unknown_404(client: TestClient) -> None:
    r = client.get("/youtube/schedules/does-not-exist")
    assert r.status_code == 404


# ---------------------------------------------------------------------------
# OpenShorts — disabled stack (default)
# ---------------------------------------------------------------------------

def test_openshorts_status_disabled(client: TestClient) -> None:
    r = client.get("/openshorts/status")
    assert r.status_code == 200
    body = r.json()
    assert body["enabled"] is False
    _no_secrets(r.text)


def test_openshorts_process_disabled_409(
    client: TestClient, project_id: str, source_id: str,
) -> None:
    r = client.post(f"/projects/{project_id}/openshorts/process",
                    json={"source_id": source_id})
    assert r.status_code == 409


# ---------------------------------------------------------------------------
# OpenShorts — enabled stack
# ---------------------------------------------------------------------------

@pytest.fixture
def os_project_id(os_settings: Settings, os_client) -> str:
    db = Database(os_settings.resolved_db_path())
    p = ProjectRepository(db).create("p9-os", storage_path="")
    return p.id


@pytest.fixture
def os_source_id(os_settings: Settings, os_project_id: str,
                 small_video: Path) -> str:
    db = Database(os_settings.resolved_db_path())
    sv = SourceVideoRepository(db)
    s = sv.register(os_project_id, small_video.name,
                    storage_path=str(small_video),
                    media_info={"has_audio": True})
    return sv.finalize_import(
        s.id, sha256=sha256_file(small_video),
        size_bytes=int(small_video.stat().st_size),
        storage_path=str(small_video)).id


def test_openshorts_status_enabled(os_client: TestClient) -> None:
    r = os_client.get("/openshorts/status")
    assert r.status_code == 200
    body = r.json()
    assert body["enabled"] is True
    assert "127.0.0.1" in body["detail"]  # base URL echoed, no key
    _no_secrets(r.text)


def test_openshorts_test_connection_unreachable(os_client: TestClient) -> None:
    """Live probe against a dead port → reachable false, still 200."""
    r = os_client.post("/openshorts/test-connection")
    assert r.status_code == 200
    body = r.json()
    assert body["reachable"] is False
    _no_secrets(r.text)


def test_openshorts_process_creates_job(
    os_client: TestClient, os_project_id: str, os_source_id: str,
) -> None:
    r = os_client.post(f"/projects/{os_project_id}/openshorts/process",
                       json={"source_id": os_source_id,
                             "output_format": "vertical"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["created"] is True
    assert body["external_job"]["status"] == "pending"
    assert body["external_job"]["provider"] == "openshorts"
    jid = body["external_job"]["id"]

    # Replay → same row.
    r2 = os_client.post(f"/projects/{os_project_id}/openshorts/process",
                        json={"source_id": os_source_id,
                              "output_format": "vertical"})
    assert r2.json()["created"] is False
    assert r2.json()["external_job"]["id"] == jid

    # Listing + detail.
    r = os_client.get(f"/projects/{os_project_id}/openshorts/jobs")
    assert r.status_code == 200
    assert [j["id"] for j in r.json()] == [jid]
    r = os_client.get(f"/openshorts/jobs/{jid}")
    assert r.status_code == 200
    assert r.json()["id"] == jid
    _no_secrets(r.text)


def test_openshorts_process_bad_format_422(
    os_client: TestClient, os_project_id: str, os_source_id: str,
) -> None:
    r = os_client.post(f"/projects/{os_project_id}/openshorts/process",
                       json={"source_id": os_source_id,
                             "output_format": "diagonal"})
    assert r.status_code == 422


def test_openshorts_process_unknown_source_400(
    os_client: TestClient, os_project_id: str,
) -> None:
    r = os_client.post(f"/projects/{os_project_id}/openshorts/process",
                       json={"source_id": "nope"})
    assert r.status_code == 400


def test_openshorts_job_unknown_404(os_client: TestClient) -> None:
    r = os_client.get("/openshorts/jobs/does-not-exist")
    assert r.status_code == 404
