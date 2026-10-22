"""API integration test for episode recap candidate & short creation."""

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from shorts_factory.api.main import create_app
from shorts_factory.config import Settings
from shorts_factory.media.transcript import TranscriptDocument, TranscriptSegment


@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    settings = Settings(
        _env_file=None,
        db_path=tmp_path / "db" / "test.db",
        media_root=tmp_path / "media",
        temp_dir=tmp_path / "tmp",
        source_audio_volume=0.0,
        render_profile="episode_recap",
    )
    app = create_app(settings)
    with TestClient(app) as test_client:
        yield test_client


def test_episode_recap_endpoint(client: TestClient, tmp_path: Path) -> None:
    # 1. Create project
    p_res = client.post("/projects/", json={"name": "Recap Project"})
    assert p_res.status_code == 201
    proj_id = p_res.json()["id"]

    # 2. Upload dummy video
    fake_video = tmp_path / "ep1.mp4"
    fake_video.write_bytes(b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00isommp42")
    with fake_video.open("rb") as f:
        s_res = client.post(
            "/sources/upload",
            data={"project_id": proj_id},
            files={"file": ("ep1.mp4", f, "video/mp4")},
        )
    assert s_res.status_code == 201
    source_id = s_res.json()["id"]

    # 3. Create mock transcript artifact
    trans_doc = TranscriptDocument(
        source_sha256="b" * 64,
        source_duration_s=1200.0,
        language="en",
        language_probability=0.99,
        created_at=datetime.now(UTC),
        segments=[
            TranscriptSegment(
                id="s1", start=5.0, end=15.0, text="Nobita finds the secret gadget."
            ),
            TranscriptSegment(
                id="s2", start=300.0, end=320.0, text="Doraemon warns not to abuse it."
            ),
            TranscriptSegment(
                id="s3", start=800.0, end=820.0, text="Giant takes it and causes chaos."
            ),
            TranscriptSegment(
                id="s4", start=1100.0, end=1150.0, text="Everything gets resolved happily."
            ),
        ],
    )
    trans_path = (
        tmp_path / "media" / "projects" / proj_id / "analysis" / f"{source_id}.transcript.json"
    )
    trans_path.parent.mkdir(parents=True, exist_ok=True)
    trans_path.write_text(trans_doc.model_dump_json(), encoding="utf-8")

    from shorts_factory.api.routes import _db
    from shorts_factory.db.repos import ArtifactRepository
    assert _db is not None
    ArtifactRepository(_db).record(
        kind="transcript",
        storage_path=str(trans_path),
        project_id=proj_id,
        source_id=source_id,
        checksum_sha256="c" * 64,
        size_bytes=len(trans_path.read_bytes()),
        meta={"stage": "transcribe"},
    )

    # 4. Call episode recap endpoint
    recap_res = client.post(
        f"/sources/{source_id}/episode-recap",
        json={"duration_s": 80.0, "custom_instruction": "Highlight comedy beats"},
    )
    assert recap_res.status_code == 202
    data = recap_res.json()
    assert "short" in data
    assert "job" in data
    assert data["job"]["id"]
    assert data["short"]["project_id"] == proj_id
    assert data["short"]["requirements"]["mode"] == "episode_recap"
    assert data["short"]["requirements"]["target_duration_s"] == 80.0

    repeat = client.post(f"/sources/{source_id}/episode-recap", json={"duration_s": 50.0})
    assert repeat.status_code == 409
    assert data["short"]["id"] in repeat.json()["detail"]

    # Re-importing the same bytes in a different project cannot silently
    # generate a second English recap either.
    other = client.post("/projects/", json={"name": "Other Project"}).json()["id"]
    with fake_video.open("rb") as video:
        second_source = client.post(
            "/sources/upload", data={"project_id": other},
            files={"file": ("ep1.mp4", video, "video/mp4")},
        ).json()["id"]
    duplicate = client.post(f"/sources/{second_source}/episode-recap", json={})
    assert duplicate.status_code == 409
