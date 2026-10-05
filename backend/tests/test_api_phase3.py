"""Phase 3 candidate-run API endpoints."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from shorts_factory.api.main import create_app
from shorts_factory.config import Settings
from shorts_factory.db.database import Database
from shorts_factory.jobs.queue import JobQueue
from shorts_factory.pipeline import STAGE_ORDER


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(
        _env_file=None,
        db_path=tmp_path / "db" / "test.db",
        media_root=tmp_path / "media",
        temp_dir=tmp_path / "tmp",
    )


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(settings)) as c:
        yield c


@pytest.fixture
def project_id(client: TestClient) -> str:
    r = client.post("/projects/", json={"name": "Phase3 Show"})
    assert r.status_code == 201
    return r.json()["id"]


@pytest.fixture
def source_id(client: TestClient, project_id: str,
              small_video: Path) -> str:
    r = client.post("/sources/import",
                    json={"project_id": project_id,
                          "source_path": str(small_video)})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _complete_analysis(settings: Settings, project_id: str,
                       source_id: str) -> None:
    """Simulate a finished analysis: every stage job COMPLETED."""
    db = Database(settings.resolved_db_path())
    queue = JobQueue(db, settings, make_runner=lambda: None)
    for stage in STAGE_ORDER:
        job = queue.enqueue(
            job_type=stage,
            input_data={"source_id": source_id},
            project_id=project_id,
            source_id=source_id,
            idempotency_key=f"pipeline:{source_id}:{stage}",
        )
        claimed = queue.claim("test-completer")
        assert claimed is not None and claimed.id == job.id
        queue.complete(job.id, {"simulated": True})


def test_start_unknown_source_404(client: TestClient) -> None:
    r = client.post("/candidate-runs/", json={
        "source_id": "nope", "requirements": {"count": 5}})
    assert r.status_code == 404


def test_start_requires_completed_analysis_409(
    client: TestClient, source_id: str
) -> None:
    r = client.post("/candidate-runs/", json={
        "source_id": source_id, "requirements": {"count": 5}})
    assert r.status_code == 409
    assert "analysis not complete" in r.json()["detail"]


def test_start_invalid_requirements_422(
    client: TestClient, settings: Settings, project_id: str, source_id: str
) -> None:
    _complete_analysis(settings, project_id, source_id)
    r = client.post("/candidate-runs/", json={
        "source_id": source_id,
        "requirements": {"count": 5, "min_duration_s": 50,
                         "max_duration_s": 10}})
    assert r.status_code == 422


def test_start_and_idempotent_join(
    client: TestClient, settings: Settings, project_id: str, source_id: str
) -> None:
    _complete_analysis(settings, project_id, source_id)
    body = {"source_id": source_id, "requirements": {"count": 3}}
    r = client.post("/candidate-runs/", json=body)
    assert r.status_code == 202, r.text
    data = r.json()
    run = data["run"]
    assert run["status"] == "pending"
    assert run["requirements"]["count"] == 3
    assert data["job"]["type"] == "generate"

    # Same fingerprint again → joins the same run + active job.
    r2 = client.post("/candidate-runs/", json=body)
    assert r2.status_code == 202
    assert r2.json()["run"]["id"] == run["id"]
    assert r2.json()["job"]["id"] == data["job"]["id"]

    # Different requirements → new run.
    r3 = client.post("/candidate-runs/", json={
        "source_id": source_id, "requirements": {"count": 10}})
    assert r3.status_code == 202
    assert r3.json()["run"]["id"] != run["id"]

    # GET endpoints.
    g = client.get(f"/candidate-runs/{run['id']}")
    assert g.status_code == 200
    assert g.json()["id"] == run["id"]

    c = client.get(f"/candidate-runs/{run['id']}/candidates")
    assert c.status_code == 200
    assert c.json() == []  # worker not running — queue is not consumed

    p = client.get(f"/candidate-runs/{run['id']}/provenance")
    assert p.status_code == 200
    assert p.json() == []

    lst = client.get(f"/sources/{source_id}/candidate-runs")
    assert lst.status_code == 200
    ids = [x["id"] for x in lst.json()]
    assert run["id"] in ids


def test_get_unknown_run_404(client: TestClient) -> None:
    assert client.get("/candidate-runs/nope").status_code == 404
    assert client.get(
        "/candidate-runs/nope/candidates").status_code == 404
    assert client.get(
        "/candidate-runs/nope/provenance").status_code == 404


def test_list_runs_unknown_source_404(client: TestClient) -> None:
    assert client.get(
        "/sources/nope/candidate-runs").status_code == 404
