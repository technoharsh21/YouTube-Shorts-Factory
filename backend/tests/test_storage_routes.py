"""Tests for storage management and artifact cleanup routes (/storage/stats, /storage/clean)."""

from __future__ import annotations

from datetime import UTC, datetime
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
    ShortRepository,
)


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
    _, settings = env
    database = Database(settings.resolved_db_path())
    database.migrate()
    return database


@pytest.fixture
def client(env) -> TestClient:
    return env[0]


def _create_short(db: Database, client: TestClient, project_id: str, video_path: Path) -> str:
    src = client.post(
        "/sources/import",
        json={"project_id": project_id, "source_path": str(video_path)},
    ).json()
    run = CandidateRunRepository(db).create(
        project_id=project_id,
        source_id=src["id"],
        source_sha256=src["sha256"],
        requirements={"count": 1},
        requirements_fingerprint=f"fp-{project_id}",
    )
    cand = Candidate(
        candidate_id=f"cand-{project_id}",
        run_id=run["id"],
        project_id=project_id,
        source_id=src["id"],
        source_sha256=src["sha256"],
        start_s=0.0,
        end_s=2.0,
        duration_s=2.0,
        transcript_segment_ids=["s1"],
        text="Test short.",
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
        source_id=src["id"],
        candidate_id=cand.candidate_id,
        run_id=run["id"],
        requirements={"count": 1},
    )
    return short["id"]


def test_storage_stats_returns_expected_schema(client: TestClient) -> None:
    res = client.get("/storage/stats")
    assert res.status_code == 200
    data = res.json()

    assert "disk_total_bytes" in data
    assert "disk_free_bytes" in data
    assert "disk_used_pct" in data
    assert "total_app_bytes" in data

    for cat in ("sources", "renders", "narration", "analysis", "temp_and_scratch"):
        assert cat in data
        assert "bytes" in data[cat]
        assert "file_count" in data[cat]
        assert "human_size" in data[cat]
        assert isinstance(data[cat]["bytes"], int)
        assert isinstance(data[cat]["file_count"], int)

    assert "uploaded_reclaimable_bytes" in data
    assert "uploaded_shorts_count" in data
    assert isinstance(data["uploaded_reclaimable_bytes"], int)
    assert isinstance(data["uploaded_shorts_count"], int)


def test_clean_tmp_scratch_files(client: TestClient, env) -> None:
    _, settings = env
    temp_dir = settings.resolved_temp_dir()
    temp_dir.mkdir(parents=True, exist_ok=True)

    scratch_file = temp_dir / "scratch_test_file.tmp"
    scratch_file.write_bytes(b"x" * 1024)

    assert scratch_file.exists()

    res = client.post("/storage/clean", json={"clean_temp": True, "clean_uploaded_shorts": False})
    assert res.status_code == 200
    data = res.json()

    assert data["files_removed"] >= 1
    assert data["freed_bytes"] >= 1024
    assert data["cleaned_temp_files"] >= 1
    assert not scratch_file.exists()


def test_reclaim_uploaded_shorts(
    client: TestClient, env_db: Database, env, small_video: Path
) -> None:
    _, settings = env
    media_root = settings.resolved_media_root()

    # Create project and short
    proj_res = client.post("/projects/", json={"name": "Reclaim Test"})
    assert proj_res.status_code == 201
    proj_id = proj_res.json()["id"]

    short_id = _create_short(env_db, client, proj_id, small_video)

    # Create rendered video file on disk
    proj_dir = media_root / "projects" / proj_id
    renders_dir = proj_dir / "renders"
    renders_dir.mkdir(parents=True, exist_ok=True)
    video_path = renders_dir / f"{short_id}.mp4"
    video_path.write_bytes(b"V" * (50 * 1024))  # 50 KB video

    # Update short record with output_path and mark completed
    with env_db.connect() as conn:
        conn.execute(
            "UPDATE shorts SET status = 'completed', output_path = ? WHERE id = ?",
            (str(video_path), short_id),
        )
        conn.execute(
            "INSERT INTO youtube_upload (id, short_id, fingerprint, status, youtube_video_id, "
            "title, description, tags_json, category_id, privacy_status, "
            "video_checksum_sha256, created_at, updated_at)"
            " VALUES ('up_rec_1', ?, 'fprec', 'uploaded', 'yt_vid_abc', 'Title', "
            "'Desc', '[]', '22', 'public',"
            " 'deadbeef', '2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00')",
            (short_id,),
        )

    # Check stats reports reclaimable
    stats_res = client.get("/storage/stats")
    assert stats_res.status_code == 200
    stats_data = stats_res.json()
    assert stats_data["uploaded_shorts_count"] == 1
    assert stats_data["uploaded_reclaimable_bytes"] == 50 * 1024

    # Execute reclaim
    clean_res = client.post(
        "/storage/clean", json={"clean_temp": False, "clean_uploaded_shorts": True}
    )
    assert clean_res.status_code == 200
    clean_data = clean_res.json()
    assert clean_data["cleaned_uploaded_shorts"] == 1
    assert clean_data["freed_bytes"] >= 50 * 1024
    assert not video_path.exists()

    # Verify short record output_path is NULL in DB
    with env_db.connect() as conn:
        row = conn.execute("SELECT output_path FROM shorts WHERE id = ?", (short_id,)).fetchone()
        assert row is not None
        assert row["output_path"] is None
