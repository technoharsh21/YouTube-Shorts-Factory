"""API integration tests using TestClient."""

from __future__ import annotations

from collections.abc import Iterator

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
    app = create_app(settings)
    # Context manager triggers lifespan startup (db migrate, storage init)
    with TestClient(app) as client:
        yield client


def test_health_endpoint(client: TestClient) -> None:
    r = client.get("/health")
    assert r.status_code == 200
    data = r.json()
    assert data["ok"] is True
    assert data["version"] == "0.1.0"
    assert data["schema_version"] > 0
    assert data["storage_writable"] is True


def test_create_project(client: TestClient) -> None:
    r = client.post("/projects/", json={"name": "Test Show"})
    assert r.status_code == 201
    data = r.json()
    assert data["name"] == "Test Show"
    assert data["status"] == "active"
    assert "id" in data
    assert data["storage_path"].endswith(data["id"])


def test_list_projects(client: TestClient) -> None:
    client.post("/projects/", json={"name": "Show A"})
    client.post("/projects/", json={"name": "Show B"})
    r = client.get("/projects/")
    assert r.status_code == 200
    names = {p["name"] for p in r.json()}
    assert names == {"Show A", "Show B"}


def test_get_project_not_found(client: TestClient) -> None:
    r = client.get("/projects/doesnotexist")
    assert r.status_code == 404


def test_enqueue_job(client: TestClient) -> None:
    r = client.post("/jobs/", json={
        "type": "test.echo",
        "input_data": {"msg": "hello"},
    })
    assert r.status_code == 201
    data = r.json()
    assert data["type"] == "test.echo"
    assert data["status"] == "PENDING"


def test_enqueue_job_with_project(client: TestClient) -> None:
    proj = client.post("/projects/", json={"name": "Proj"}).json()
    r = client.post("/jobs/", json={
        "type": "test.echo",
        "input_data": {},
        "project_id": proj["id"],
    })
    assert r.status_code == 201
    assert r.json()["project_id"] == proj["id"]


def test_enqueue_idempotency_key(client: TestClient) -> None:
    r1 = client.post("/jobs/", json={
        "type": "test.echo",
        "input_data": {},
        "idempotency_key": "idempotency-1",
    })
    assert r1.status_code == 201
    r2 = client.post("/jobs/", json={
        "type": "test.echo",
        "input_data": {},
        "idempotency_key": "idempotency-1",
    })
    assert r2.status_code == 409


def test_list_and_get_job(client: TestClient) -> None:
    created = client.post("/jobs/", json={"type": "test.echo", "input_data": {}}).json()
    r = client.get(f"/jobs/{created['id']}")
    assert r.status_code == 200
    assert r.json()["id"] == created["id"]


def test_list_jobs_by_project(client: TestClient) -> None:
    proj = client.post("/projects/", json={"name": "P"}).json()
    client.post("/jobs/", json={"type": "test.echo", "input_data": {}, "project_id": proj["id"]})
    r = client.get(f"/jobs/?project_id={proj['id']}")
    assert r.status_code == 200
    assert len(r.json()) == 1


def test_cancel_pending_job(client: TestClient) -> None:
    job = client.post("/jobs/", json={"type": "test.echo", "input_data": {}}).json()
    r = client.post(f"/jobs/{job['id']}/cancel")
    assert r.status_code == 200
    assert r.json()["cancelled"] is True
    assert client.get(f"/jobs/{job['id']}").json()["status"] == "CANCELLED"


def test_queue_status_endpoint(client: TestClient) -> None:
    r = client.get("/jobs/status/queue")
    assert r.status_code == 200
    assert "running_job_id" in r.json()
    assert "queued_count" in r.json()


def test_register_source_video(client: TestClient) -> None:
    proj = client.post("/projects/", json={"name": "Show"}).json()
    r = client.post("/sources/register", json={
        "project_id": proj["id"],
        "filename": "ep1.mp4",
        "storage_path": "/media/ep1.mp4",
        "media_info": {"duration": 300.0},
    })
    assert r.status_code == 201
    assert r.json()["filename"] == "ep1.mp4"


def test_register_source_video_unknown_project(client: TestClient) -> None:
    r = client.post("/sources/register", json={
        "project_id": "ghost",
        "filename": "x.mp4",
        "storage_path": "/x.mp4",
        "media_info": {},
    })
    assert r.status_code == 400
