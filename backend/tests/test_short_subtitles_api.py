"""Tests for short SRT subtitle media endpoints and Autopilot subtitle URLs."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from shorts_factory.api.main import create_app
from shorts_factory.config import Settings
from shorts_factory.db.database import Database
from shorts_factory.db.repos import (
    CandidateRunRepository,
    ProjectRepository,
    ShortRepository,
    SourceVideoRepository,
)


def _seed_completed_short(tmp_path: Path) -> tuple[TestClient, Settings, Database, str]:
    db_path = tmp_path / "test.db"
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        db_path=db_path,
        media_root=tmp_path / "media",
        temp_dir=tmp_path / "tmp",
    )
    app = create_app(settings)
    client = TestClient(app)
    client.__enter__()
    db = Database(db_path)

    proj = ProjectRepository(db).create(
        name="Test Project",
        storage_path=str(settings.media_root / "projects" / "p1"),
    )
    src = SourceVideoRepository(db).register(
        project_id=proj.id,
        filename="ep01.mp4",
        storage_path=str(settings.media_root / "projects" / proj.id / "source" / "ep01.mp4"),
    )
    run = CandidateRunRepository(db).create(
        project_id=proj.id,
        source_id=src.id,
        source_sha256="abc123",
        requirements={"short_type": "highlight", "language": "en"},
        requirements_fingerprint="fp_req",
    )
    cand_id = "cand_test_1"
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO candidates (id, run_id, project_id, source_id, source_sha256,"
            " start_s, end_s, duration_s, transcript_segment_ids_json, scene_ids_json,"
            " text, generation_method, generation_config_json,"
            " source_analysis_version_json, status, created_at)"
            " VALUES (?, ?, ?, ?, ?, 0.0, 30.0, 30.0, '[]', '[]', 'hello', 'manual',"
            " '{}', '{}', 'selected', '2026-01-01T00:00:00Z')",
            (cand_id, run["id"], proj.id, src.id, "abc123"),
        )
    short_repo = ShortRepository(db)
    short = short_repo.create(
        project_id=proj.id,
        source_id=src.id,
        candidate_id=cand_id,
        run_id=run["id"],
        requirements={"short_type": "highlight", "language": "en"},
    )
    renders_dir = settings.media_root / "projects" / proj.id / "renders"
    renders_dir.mkdir(parents=True, exist_ok=True)
    mp4_path = renders_dir / f"{short['id']}.mp4"
    mp4_path.write_bytes(b"fake-mp4")

    with db.connect() as conn:
        conn.execute(
            "UPDATE shorts SET status = 'completed', output_path = ? WHERE id = ?",
            (str(mp4_path), short["id"]),
        )
    reg = client.post(
        "/auth/register",
        json={"username": "creator", "password": "secret"},
    )
    assert reg.status_code == 201
    token = reg.json()["token"]
    client.headers.update({"Authorization": f"Bearer {token}"})
    return client, settings, db, short["id"]


def test_subtitle_upload_download_vtt_and_autopilot_queue(tmp_path: Path) -> None:
    client, _settings, _db, short_id = _seed_completed_short(tmp_path)
    try:
        # Initially no subtitles
        res = client.get(f"/shorts/{short_id}/media/subtitles")
        assert res.status_code == 404

        queue_before = client.get("/autopilot/review-queue").json()
        assert len(queue_before) == 1
        assert queue_before[0]["has_subtitles"] is False
        assert queue_before[0]["subtitle_url"] is None

        # Upload / save manual SRT
        srt_body = "1\n00:00:00,000 --> 00:00:02,500\nHello YouTube!\n"
        put = client.put(
            f"/shorts/{short_id}/media/subtitles",
            json={"srt": srt_body},
        )
        assert put.status_code == 200
        assert put.json()["subtitle_url"] == f"/shorts/{short_id}/media/subtitles"

        # Download SRT
        dl = client.get(f"/shorts/{short_id}/media/subtitles?download=1")
        assert dl.status_code == 200
        assert f'filename="short-{short_id}.srt"' in dl.headers.get("content-disposition", "")
        assert "00:00:00,000 --> 00:00:02,500" in dl.text
        assert "Hello YouTube!" in dl.text

        # Preview WebVTT
        vtt = client.get(f"/shorts/{short_id}/media/subtitles?format=vtt")
        assert vtt.status_code == 200
        assert vtt.text.startswith("WEBVTT\n\n")
        assert "00:00:00.000 --> 00:00:02.500" in vtt.text

        # Autopilot review queue now includes subtitle_url
        queue_after = client.get("/autopilot/review-queue").json()
        assert len(queue_after) == 1
        assert queue_after[0]["has_subtitles"] is True
        assert queue_after[0]["subtitle_url"] == f"/shorts/{short_id}/media/subtitles"
    finally:
        client.__exit__(None, None, None)
