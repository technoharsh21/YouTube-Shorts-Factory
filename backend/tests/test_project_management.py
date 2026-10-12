"""Phase Project: project & source management tests.

Covers: cross-project source reuse (critical), project-scoped duplicates,
browser upload, rename, search/sort, safe deletion (active jobs, YouTube
protection, storage isolation).
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from shorts_factory.api.main import create_app
from shorts_factory.config import Settings
from shorts_factory.db.database import Database


@pytest.fixture
def env(tmp_path):
    settings = Settings(
        _env_file=None,
        app_env="test",
        db_path=tmp_path / "db" / "test.db",
        media_root=tmp_path / "media",
        temp_dir=tmp_path / "tmp",
    )
    app = create_app(settings)
    with TestClient(app) as client:
        yield client, settings


@pytest.fixture
def env_db(env) -> Database:
    """Database handle on the same DB file the env client's app uses."""
    _, settings = env
    database = Database(settings.resolved_db_path())
    database.migrate()
    return database


@pytest.fixture
def client(env) -> TestClient:
    return env[0]


def _project(client: TestClient, name: str) -> str:
    r = client.post("/projects/", json={"name": name})
    assert r.status_code == 201
    return r.json()["id"]


# ---------------------------------------------------------------------------
# Source reuse (critical acceptance test)
# ---------------------------------------------------------------------------


def test_same_source_two_projects(client: TestClient, small_video: Path) -> None:
    a = _project(client, "Project A")
    b = _project(client, "Project B")
    body = {"project_id": a, "source_path": str(small_video)}
    r1 = client.post("/sources/import", json=body)
    assert r1.status_code == 201
    body_b = {"project_id": b, "source_path": str(small_video)}
    r2 = client.post("/sources/import", json=body_b)
    assert r2.status_code == 201, "same file in a different project must import"
    assert r2.json()["id"] != r1.json()["id"]


def test_duplicate_same_project_friendly_message(
    client: TestClient, small_video: Path
) -> None:
    a = _project(client, "Dup Project")
    body = {"project_id": a, "source_path": str(small_video)}
    assert client.post("/sources/import", json=body).status_code == 201
    r = client.post("/sources/import", json=body)
    assert r.status_code == 409
    assert "already imported in this project" in r.json()["detail"].lower()


def test_delete_project_a_keeps_project_b_source(
    client: TestClient, small_video: Path, env
) -> None:
    """Mandatory reuse-safety test: deleting A must not break B's source."""
    _, settings = env
    a = _project(client, "Project A")
    b = _project(client, "Project B")
    src_a = client.post(
        "/sources/import",
        json={"project_id": a, "source_path": str(small_video)}).json()
    src_b = client.post(
        "/sources/import",
        json={"project_id": b, "source_path": str(small_video)}).json()

    r = client.delete(f"/projects/{a}")
    assert r.status_code == 204

    # Project B untouched, its source file still exists on disk.
    assert client.get(f"/projects/{b}").status_code == 200
    got = client.get(f"/sources/{src_b['id']}")
    assert got.status_code == 200
    stored = Path(got.json()["storage_path"])
    assert stored.is_file()
    assert not Path(src_a["storage_path"]).exists()
    # B's copy must be inside B's project tree, never A's.
    assert b in str(stored) and a not in str(stored)


def test_project_storage_isolated(client: TestClient, small_video: Path) -> None:
    a = _project(client, "Iso A")
    b = _project(client, "Iso B")
    sa = client.post("/sources/import",
                     json={"project_id": a,
                           "source_path": str(small_video)}).json()
    sb = client.post("/sources/import",
                     json={"project_id": b,
                           "source_path": str(small_video)}).json()
    assert sa["storage_path"] != sb["storage_path"]
    assert Path(sa["storage_path"]).is_file()
    assert Path(sb["storage_path"]).is_file()


# ---------------------------------------------------------------------------
# Upload (browser file picker flow)
# ---------------------------------------------------------------------------


def test_upload_source(client: TestClient, small_video: Path) -> None:
    p = _project(client, "Upload Project")
    with small_video.open("rb") as fh:
        r = client.post(
            "/sources/upload",
            data={"project_id": p},
            files={"file": ("movie.mp4", fh, "video/mp4")},
        )
    assert r.status_code == 201
    data = r.json()
    assert data["filename"] == "movie.mp4"
    assert data["sha256"]
    assert data["size_bytes"] == small_video.stat().st_size
    assert Path(data["storage_path"]).is_file()


def test_upload_duplicate_same_project(client: TestClient,
                                       small_video: Path) -> None:
    p = _project(client, "Upload Dup")
    with small_video.open("rb") as fh:
        assert client.post(
            "/sources/upload", data={"project_id": p},
            files={"file": ("movie.mp4", fh, "video/mp4")}).status_code == 201
    with small_video.open("rb") as fh:
        r = client.post(
            "/sources/upload", data={"project_id": p},
            files={"file": ("movie-again.mp4", fh, "video/mp4")})
    assert r.status_code == 409
    assert "already imported" in r.json()["detail"].lower()


def test_upload_cross_project_allowed(client: TestClient,
                                      small_video: Path) -> None:
    a = _project(client, "UX A")
    b = _project(client, "UX B")
    for pid in (a, b):
        with small_video.open("rb") as fh:
            r = client.post(
                "/sources/upload", data={"project_id": pid},
                files={"file": ("movie.mp4", fh, "video/mp4")})
        assert r.status_code == 201


def test_upload_unsupported_extension(client: TestClient,
                                      tmp_path: Path) -> None:
    p = _project(client, "Bad Ext")
    bogus = tmp_path / "notes.txt"
    bogus.write_bytes(b"not a video")
    with bogus.open("rb") as fh:
        r = client.post(
            "/sources/upload", data={"project_id": p},
            files={"file": ("notes.txt", fh, "text/plain")})
    assert r.status_code == 415


def test_upload_traversal_filename_sanitized(client: TestClient,
                                             small_video: Path,
                                             env) -> None:
    """Client-supplied path components must never escape project storage."""
    _, settings = env
    p = _project(client, "Traversal")
    with small_video.open("rb") as fh:
        r = client.post(
            "/sources/upload", data={"project_id": p},
            files={"file": ("../../etc/passwd.mp4", fh, "video/mp4")})
    assert r.status_code == 201
    data = r.json()
    # Stored name is source-id based; filename metadata is a bare basename.
    assert "/" not in data["filename"]
    assert ".." not in data["filename"]
    root = settings.resolved_media_root().resolve()
    stored = Path(data["storage_path"]).resolve()
    assert stored.is_relative_to(root)


def test_upload_unknown_project_404(client: TestClient,
                                    small_video: Path) -> None:
    with small_video.open("rb") as fh:
        r = client.post(
            "/sources/upload", data={"project_id": "nonexistent123"},
            files={"file": ("movie.mp4", fh, "video/mp4")})
    assert r.status_code == 404


def test_upload_size_limit(env, small_video: Path) -> None:
    _, base = env
    # Tight limit below the test video size -> honest 400, no partial import.
    settings2 = Settings(
        _env_file=None,
        app_env="test",
        db_path=base.resolved_db_path(),
        media_root=base.resolved_media_root(),
        temp_dir=base.resolved_temp_dir(),
        max_source_upload_bytes=1024,
    )
    app2 = create_app(settings2)
    with TestClient(app2) as c2:
        p = _project(c2, "SizeLimit")
        with small_video.open("rb") as fh:
            r = c2.post(
                "/sources/upload", data={"project_id": p},
                files={"file": ("movie.mp4", fh, "video/mp4")})
        assert r.status_code == 400
        assert "too large" in r.json()["detail"].lower()
        # No source row left behind.
        assert c2.get(f"/sources/project/{p}").json() == []


# ---------------------------------------------------------------------------
# Rename
# ---------------------------------------------------------------------------


def test_rename_project(client: TestClient) -> None:
    p = _project(client, "Old Name")
    r = client.patch(f"/projects/{p}", json={"name": "New Name"})
    assert r.status_code == 200
    assert r.json()["name"] == "New Name"
    assert client.get(f"/projects/{p}").json()["name"] == "New Name"


def test_rename_validation(client: TestClient) -> None:
    p = _project(client, "Val")
    assert client.patch(f"/projects/{p}", json={"name": ""}).status_code == 422
    assert client.patch(f"/projects/{p}",
                        json={"name": "   "}).status_code == 400
    assert client.patch(f"/projects/{p}",
                        json={"name": "x" * 201}).status_code == 422


def test_rename_unknown_project_404(client: TestClient) -> None:
    r = client.patch("/projects/doesnotexist", json={"name": "X"})
    assert r.status_code == 404


# ---------------------------------------------------------------------------
# Search / sort
# ---------------------------------------------------------------------------


def test_search_projects(client: TestClient) -> None:
    _project(client, "Podcast Deep Dive")
    _project(client, "Cooking Tips")
    r = client.get("/projects/summary", params={"q": "podcast"})
    assert r.status_code == 200
    names = [p["name"] for p in r.json()["projects"]]
    assert names == ["Podcast Deep Dive"]
    r2 = client.get("/projects/summary", params={"q": "zzz-nothing"})
    assert r2.json() == {"projects": [], "total": 0}


def test_sort_projects(client: TestClient) -> None:
    _project(client, "beta")
    _project(client, "alpha")
    r = client.get("/projects/summary", params={"sort": "name"})
    names = [p["name"] for p in r.json()["projects"]]
    assert names == ["alpha", "beta"]


def test_project_summary_real_counts(client: TestClient) -> None:
    p = _project(client, "Counts")
    r = client.get("/projects/summary")
    proj = next(x for x in r.json()["projects"] if x["id"] == p)
    assert proj["source_count"] == 0
    assert proj["short_total"] == 0


def _short_in_project(db: Database, client: TestClient,
                     project_id: str, small_video: Path) -> str:
    """Create a real short (source -> run -> candidate -> short) so FK
    constraints are satisfied for YouTube-history deletion tests."""
    from datetime import UTC, datetime

    from shorts_factory.candidates.model import Candidate
    from shorts_factory.db.repos import (
        CandidateRepository,
        CandidateRunRepository,
        ShortRepository,
    )

    src = client.post(
        "/sources/import",
        json={"project_id": project_id,
              "source_path": str(small_video)}).json()
    run = CandidateRunRepository(db).create(
        project_id=project_id, source_id=src["id"],
        source_sha256=src["sha256"], requirements={"count": 1},
        requirements_fingerprint=f"fp-{project_id}",
    )
    cand = Candidate(
        candidate_id=f"cand-{project_id}", run_id=run["id"],
        project_id=project_id, source_id=src["id"],
        source_sha256=src["sha256"], start_s=0.0, end_s=2.0, duration_s=2.0,
        transcript_segment_ids=["s1"], text="Test.",
        generation_method="transcript_window", generation_config={},
        source_analysis_version={},
        created_at=datetime(2024, 1, 1, tzinfo=UTC),
        status="selected", final_score=0.8, rank=1,
    )
    CandidateRepository(db).insert_many([cand])
    short = ShortRepository(db).create(
        project_id=project_id, source_id=src["id"],
        candidate_id=cand.candidate_id, run_id=run["id"],
        requirements={"count": 1},
    )
    return short["id"]


# ---------------------------------------------------------------------------
# Delete safety
# ---------------------------------------------------------------------------


def test_delete_project_204(client: TestClient, env) -> None:
    client, settings = env
    p = _project(client, "Delete Me")
    assert client.delete(f"/projects/{p}").status_code == 204
    assert client.get(f"/projects/{p}").status_code == 404
    assert not (settings.resolved_media_root() / "projects" / p).exists()


def test_delete_unknown_404(client: TestClient) -> None:
    assert client.delete("/projects/nope-nope").status_code == 404


def test_delete_with_active_jobs_blocked(client: TestClient) -> None:
    p = _project(client, "Busy Project")
    r = client.post("/jobs/", json={
        "type": "transcribe", "project_id": p,
        "input_data": {"source_id": "x"}})
    assert r.status_code == 201
    d = client.delete(f"/projects/{p}")
    assert d.status_code == 409
    assert "active processing" in d.json()["detail"].lower()
    # Cancel the job, then deletion is allowed.
    assert client.post(f"/jobs/{r.json()['id']}/cancel").status_code == 200
    assert client.delete(f"/projects/{p}").status_code == 204


def test_delete_with_scheduled_content_blocked(
    client: TestClient, env_db: Database, small_video: Path
) -> None:
    """Scheduled YouTube Shorts protect the project from deletion (§37)."""
    p = _project(client, "Scheduled Project")
    short_id = _short_in_project(env_db, client, p, small_video)
    with env_db.connect() as conn:
        conn.execute(
            "INSERT INTO youtube_schedule (id, short_id, version_number,"
            " fingerprint, state, scheduled_at_utc, timezone, privacy_status,"
            " title, description, video_checksum_sha256, created_at,"
            " updated_at) VALUES ('sched1', ?, 1, 'fp1', 'scheduled',"
            " '2030-01-01T00:00:00Z', 'UTC', 'public', 'T', 'D',"
            " 'deadbeef', '2025-01-01T00:00:00+00:00',"
            " '2025-01-01T00:00:00+00:00')",
            (short_id,),
        )
    d = client.delete(f"/projects/{p}")
    assert d.status_code == 409
    assert "scheduled" in d.json()["detail"].lower()
    assert client.get(f"/projects/{p}").status_code == 200


def test_delete_with_published_content_blocked(
    client: TestClient, env_db: Database, small_video: Path
) -> None:
    """Published uploads protect publishing history (§37)."""
    p = _project(client, "Published Project")
    short_id = _short_in_project(env_db, client, p, small_video)
    with env_db.connect() as conn:
        conn.execute(
            "INSERT INTO youtube_upload (id, short_id, fingerprint, status,"
            " youtube_video_id, title, description, tags_json, category_id,"
            " privacy_status, video_checksum_sha256, created_at, updated_at)"
            " VALUES ('up1', ?, 'fpup1', 'uploaded', 'vid123', 'T', 'D',"
            " '[]', '22', 'public', 'deadbeef',"
            " '2025-01-01T00:00:00+00:00', '2025-01-01T00:00:00+00:00')",
            (short_id,),
        )
    d = client.delete(f"/projects/{p}")
    assert d.status_code == 409
    assert "published" in d.json()["detail"].lower()


def test_delete_with_published_content_allowed_when_forced(
    client: TestClient, env_db: Database, small_video: Path
) -> None:
    """Explicit force=true deletes projects even with published uploads."""
    p = _project(client, "Published Project Forced")
    short_id = _short_in_project(env_db, client, p, small_video)
    with env_db.connect() as conn:
        conn.execute(
            "INSERT INTO youtube_upload (id, short_id, fingerprint, status,"
            " youtube_video_id, title, description, tags_json, category_id,"
            " privacy_status, video_checksum_sha256, created_at, updated_at)"
            " VALUES ('up2', ?, 'fpup2', 'uploaded', 'vid456', 'T', 'D',"
            " '[]', '22', 'public', 'deadbeef',"
            " '2025-01-01T00:00:00+00:00', '2025-01-01T00:00:00+00:00')",
            (short_id,),
        )
    # Blocked without force
    d = client.delete(f"/projects/{p}")
    assert d.status_code == 409
    # Succeeds with force=true
    d_forced = client.delete(f"/projects/{p}?force=true")
    assert d_forced.status_code == 204
    assert client.get(f"/projects/{p}").status_code == 404


def test_delete_with_failed_shorts_allowed(
    client: TestClient, env_db: Database, small_video: Path
) -> None:
    """Ordinary generated Shorts (no YouTube involvement) do not block."""
    p = _project(client, "Has Shorts")
    _short_in_project(env_db, client, p, small_video)
    assert client.delete(f"/projects/{p}").status_code == 204


def test_delete_cascades_children(client: TestClient, env_db: Database,
                                  small_video: Path, env) -> None:
    _, settings = env
    p = _project(client, "Cascade")
    src = client.post("/sources/import",
                      json={"project_id": p,
                            "source_path": str(small_video)}).json()
    assert client.delete(f"/projects/{p}").status_code == 204
    with env_db.connect() as conn:
        assert conn.execute(
            "SELECT 1 FROM source_videos WHERE id = ?",
            (src["id"],)).fetchone() is None
    assert not Path(src["storage_path"]).exists()
    root = settings.resolved_media_root().resolve()
    proj_dir = root / "projects" / p
    assert not proj_dir.exists()


def test_malformed_project_id_cannot_escape_storage(env) -> None:
    """A traversal-style id never reaches the filesystem (validate_id)."""
    client, settings = env
    from shorts_factory.storage.layout import StorageLayout
    layout = StorageLayout(settings.resolved_media_root(),
                           settings.resolved_temp_dir())
    with pytest.raises(ValueError):
        layout.project_paths("../../etc")


def test_health_exposes_upload_limit(client: TestClient) -> None:
    data = client.get("/health").json()
    assert data["max_upload_bytes"] == 20 * 1024 * 1024 * 1024
