"""Tests for user authentication and per-user project isolation."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from shorts_factory.api.main import create_app
from shorts_factory.config import Settings
from shorts_factory.db.database import Database
from shorts_factory.db.repos import ProjectRepository, ShortRepository, SourceVideoRepository


def _make_client(tmp_path: Path) -> tuple[TestClient, Settings, Database]:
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
    return client, settings, Database(db_path)


def _auth_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_unauthenticated_projects_blocked_but_shared_settings_accessible(
    tmp_path: Path,
) -> None:
    client, _settings, _db = _make_client(tmp_path)
    try:
        assert client.get("/auth/status").json() == {"has_users": False}
        assert client.get("/projects/").status_code == 401
        assert client.get("/projects/summary").status_code == 401
        assert client.get("/shorts/").status_code == 401
        assert client.get("/jobs/").status_code == 401
        assert client.get("/autopilot/overview").status_code == 401

        # Shared endpoints remain accessible
        assert client.get("/settings").status_code == 200
        assert client.get("/render/profiles").status_code == 200
    finally:
        client.__exit__(None, None, None)


def test_first_user_claims_legacy_projects_and_users_are_isolated(
    tmp_path: Path,
) -> None:
    client, settings, db = _make_client(tmp_path)
    try:
        legacy = ProjectRepository(db).create(
            name="Legacy Project",
            storage_path=str(settings.media_root / "projects" / "legacy"),
        )

        # First user registers -> becomes admin and claims legacy project
        r1 = client.post(
            "/auth/register",
            json={"username": "alice", "password": "password1", "display_name": "Alice"},
        )
        assert r1.status_code == 201
        alice_token = r1.json()["token"]
        assert r1.json()["user"]["is_admin"] is True

        # Second user registers -> regular user
        r2 = client.post(
            "/auth/register",
            json={"username": "bob", "password": "password2", "display_name": "Bob"},
        )
        assert r2.status_code == 201
        bob_token = r2.json()["token"]
        assert r2.json()["user"]["is_admin"] is False

        # Alice sees Legacy Project and creates her own project
        alice_list = client.get("/projects/", headers=_auth_headers(alice_token)).json()
        assert [p["id"] for p in alice_list] == [legacy.id]

        p_alice = client.post(
            "/projects/",
            json={"name": "Alice Secret Project", "project_type": "shorts"},
            headers=_auth_headers(alice_token),
        )
        assert p_alice.status_code == 201
        alice_proj_id = p_alice.json()["id"]

        # Bob sees NO projects yet
        bob_list = client.get("/projects/", headers=_auth_headers(bob_token)).json()
        assert bob_list == []
        bob_summary = client.get("/projects/summary", headers=_auth_headers(bob_token)).json()
        assert bob_summary["total"] == 0

        # Bob cannot read, rename, or delete Alice's project
        assert (
            client.get(
                f"/projects/{alice_proj_id}", headers=_auth_headers(bob_token)
            ).status_code
            == 404
        )
        assert (
            client.patch(
                f"/projects/{alice_proj_id}",
                json={"name": "Hacked"},
                headers=_auth_headers(bob_token),
            ).status_code
            == 404
        )
        assert (
            client.delete(
                f"/projects/{alice_proj_id}", headers=_auth_headers(bob_token)
            ).status_code
            == 404
        )

        # Bob creates his own project; Alice cannot see Bob's project
        p_bob = client.post(
            "/projects/",
            json={"name": "Bob Project", "project_type": "core"},
            headers=_auth_headers(bob_token),
        )
        assert p_bob.status_code == 201
        bob_proj_id = p_bob.json()["id"]

        alice_ids = {
            p["id"]
            for p in client.get("/projects/", headers=_auth_headers(alice_token)).json()
        }
        assert alice_ids == {legacy.id, alice_proj_id}
        assert bob_proj_id not in alice_ids

        # Non-admin Bob cannot reset all data
        assert (
            client.post("/autopilot/reset", headers=_auth_headers(bob_token)).status_code
            == 403
        )
    finally:
        client.__exit__(None, None, None)


def test_sources_shorts_jobs_and_query_token_isolation(tmp_path: Path) -> None:
    client, settings, db = _make_client(tmp_path)
    try:
        alice_token = client.post(
            "/auth/register", json={"username": "alice", "password": "password1"}
        ).json()["token"]
        bob_token = client.post(
            "/auth/register", json={"username": "bob", "password": "password2"}
        ).json()["token"]

        proj_id = client.post(
            "/projects/",
            json={"name": "Alice Media", "project_type": "shorts"},
            headers=_auth_headers(alice_token),
        ).json()["id"]

        src = SourceVideoRepository(db).register(
            project_id=proj_id,
            filename="ep01.mp4",
            storage_path=str(settings.media_root / "projects" / proj_id / "source" / "ep01.mp4"),
        )
        with db.connect() as conn:
            conn.execute(
                "INSERT INTO candidate_runs (id, project_id, source_id, source_sha256,"
                " requirements_json, requirements_fingerprint, status, created_at, updated_at)"
                " VALUES ('run1', ?, ?, 'sha', '{}', 'fp', 'completed',"
                " '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')",
                (proj_id, src.id),
            )
            conn.execute(
                "INSERT INTO candidates (id, run_id, project_id, source_id, source_sha256,"
                " start_s, end_s, duration_s, transcript_segment_ids_json, scene_ids_json,"
                " text, generation_method, generation_config_json,"
                " source_analysis_version_json, status, created_at)"
                " VALUES ('cand1', 'run1', ?, ?, 'sha', 0.0, 20.0, 20.0, '[]', '[]',"
                " 'hi', 'manual', '{}', '{}', 'selected', '2026-01-01T00:00:00Z')",
                (proj_id, src.id),
            )
        short = ShortRepository(db).create(
            project_id=proj_id,
            source_id=src.id,
            candidate_id="cand1",
            run_id="run1",
            requirements={"short_type": "highlight"},
        )
        renders_dir = settings.media_root / "projects" / proj_id / "renders"
        renders_dir.mkdir(parents=True, exist_ok=True)
        mp4 = renders_dir / f"{short['id']}.mp4"
        mp4.write_bytes(b"mp4-bytes")
        with db.connect() as conn:
            conn.execute(
                "UPDATE shorts SET status = 'completed', output_path = ? WHERE id = ?",
                (str(mp4), short["id"]),
            )

        # Bob cannot see Alice's source, short, or autopilot queue
        assert (
            client.get(
                f"/sources/project/{proj_id}", headers=_auth_headers(bob_token)
            ).status_code
            == 404
        )
        assert (
            client.get(
                f"/sources/{src.id}", headers=_auth_headers(bob_token)
            ).status_code
            == 404
        )
        assert client.get("/shorts/", headers=_auth_headers(bob_token)).json() == []
        assert (
            client.get(
                f"/shorts/{short['id']}", headers=_auth_headers(bob_token)
            ).status_code
            == 404
        )
        assert (
            client.get(
                "/autopilot/review-queue", headers=_auth_headers(bob_token)
            ).json()
            == []
        )

        # Alice can stream media using ?token=... query parameter (for <video>/<img>)
        media_res = client.get(f"/shorts/{short['id']}/media/video?token={alice_token}")
        assert media_res.status_code == 200
        assert media_res.content == b"mp4-bytes"

        # Bob's query token is rejected with 404
        assert (
            client.get(
                f"/shorts/{short['id']}/media/video?token={bob_token}"
            ).status_code
            == 404
        )
    finally:
        client.__exit__(None, None, None)
