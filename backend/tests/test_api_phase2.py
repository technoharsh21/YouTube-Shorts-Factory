"""Phase 2 API endpoints: import, inspect, analyze, analysis status."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from shorts_factory.api.main import create_app
from shorts_factory.config import Settings


@pytest.fixture
def client(tmp_path) -> Iterator[TestClient]:
    settings = Settings(
        _env_file=None,
        db_path=tmp_path / "db" / "test.db",
        media_root=tmp_path / "media",
        temp_dir=tmp_path / "tmp",
    )
    with TestClient(create_app(settings)) as c:
        yield c


@pytest.fixture
def project_id(client: TestClient) -> str:
    r = client.post("/projects/", json={"name": "Phase2 Show"})
    assert r.status_code == 201
    return r.json()["id"]


def test_health_reports_ffmpeg(client: TestClient) -> None:
    data = client.get("/health").json()
    assert data["ffmpeg_available"] is True  # dev machine has ffmpeg


def test_import_source(client: TestClient, project_id: str,
                       small_video: Path) -> None:
    r = client.post("/sources/import",
                    json={"project_id": project_id,
                          "source_path": str(small_video)})
    assert r.status_code == 201, r.text
    src = r.json()
    assert src["status"] == "registered"
    assert len(src["sha256"]) == 64
    assert src["size_bytes"] == small_video.stat().st_size
    assert src["filename"] == "small.mp4"

    # inspectable
    g = client.get(f"/sources/{src['id']}")
    assert g.status_code == 200
    assert g.json()["sha256"] == src["sha256"]


def test_import_missing_file_404(client: TestClient, project_id: str) -> None:
    r = client.post("/sources/import",
                    json={"project_id": project_id,
                          "source_path": "/nope/missing.mp4"})
    assert r.status_code == 404


def test_import_unsupported_extension_415(client: TestClient, project_id: str,
                                          tmp_path: Path) -> None:
    fake = tmp_path / "notes.pdf"
    fake.write_bytes(b"%PDF-1.4")
    r = client.post("/sources/import",
                    json={"project_id": project_id,
                          "source_path": str(fake)})
    assert r.status_code == 415


def test_import_duplicate_409(client: TestClient, project_id: str,
                              small_video: Path) -> None:
    body = {"project_id": project_id, "source_path": str(small_video)}
    r1 = client.post("/sources/import", json=body)
    assert r1.status_code == 201
    r2 = client.post("/sources/import", json=body)
    assert r2.status_code == 409
    assert "already imported" in r2.json()["detail"].lower()


def test_analyze_starts_pipeline(client: TestClient, project_id: str,
                                 small_video: Path) -> None:
    src = client.post("/sources/import",
                      json={"project_id": project_id,
                            "source_path": str(small_video)}).json()

    r = client.post(f"/sources/{src['id']}/analyze")
    assert r.status_code == 202
    job = r.json()
    assert job["type"] == "source.validate"

    # Idempotent: second call returns the active job, not a 409/second job
    r2 = client.post(f"/sources/{src['id']}/analyze")
    assert r2.status_code == 202
    assert r2.json()["id"] == job["id"]


def test_analyze_unknown_source_404(client: TestClient) -> None:
    assert client.post("/sources/bogus/analyze").status_code == 404


def test_analysis_status_lists_stages(client: TestClient, project_id: str,
                                      small_video: Path) -> None:
    src = client.post("/sources/import",
                      json={"project_id": project_id,
                            "source_path": str(small_video)}).json()
    client.post(f"/sources/{src['id']}/analyze")

    r = client.get(f"/sources/{src['id']}/analysis")
    assert r.status_code == 200
    data = r.json()
    stages = [s["stage"] for s in data["stages"]]
    assert stages == ["source.validate", "source.metadata", "audio.extract",
                      "transcribe", "scene.detect"]
    assert data["stages"][0]["status"] == "PENDING"
    assert data["stages"][1]["status"] == "not_started"
    # ingestion artifact already present
    assert any(a["kind"] == "source-media" for a in data["artifacts"])


def test_analysis_status_unknown_source_404(client: TestClient) -> None:
    assert client.get("/sources/bogus/analysis").status_code == 404


def test_job_status_endpoints_still_work(client: TestClient, project_id: str,
                                         small_video: Path) -> None:
    src = client.post("/sources/import",
                      json={"project_id": project_id,
                            "source_path": str(small_video)}).json()
    job = client.post(f"/sources/{src['id']}/analyze").json()
    g = client.get(f"/jobs/{job['id']}")
    assert g.status_code == 200
    assert g.json()["type"] == "source.validate"
    assert g.json()["input"]["source_id"] == src["id"]
