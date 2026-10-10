"""Tests for Phase 15: 1-Click Multi-Format Omni-Production Pack."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from shorts_factory.api.main import create_app
from shorts_factory.config import Settings
from shorts_factory.db.database import Database
from shorts_factory.db.repos import (
    ArtifactRepository,
    ShortRepository,
)
from shorts_factory.media.transcript import TranscriptDocument, TranscriptSegment


@pytest.fixture
def test_setup(tmp_path: Path) -> Iterator[tuple[TestClient, Settings, str, str]]:
    settings = Settings(
        _env_file=None,
        db_path=tmp_path / "db" / "test.db",
        media_root=tmp_path / "media",
        temp_dir=tmp_path / "tmp",
    )
    app = create_app(settings)
    with TestClient(app) as client:
        # 1. Create project
        p_res = client.post("/projects/", json={"name": "Pack Project"})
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
            source_duration_s=300.0,
            language="en",
            language_probability=0.99,
            created_at=datetime.now(UTC),
            segments=[
                TranscriptSegment(id=f"s{i}", start=i * 10.0, end=i * 10.0 + 8.5, text=f"Episode moment {i}")
                for i in range(30)
            ],
        )
        trans_file = tmp_path / "transcript.json"
        trans_file.write_text(trans_doc.model_dump_json(), encoding="utf-8")

        db = Database(settings.resolved_db_path())
        art_repo = ArtifactRepository(db)
        art_repo.record(
            source_id=source_id,
            kind="transcript",
            storage_path=str(trans_file),
            meta={"fingerprint": "trans_fp_1"},
        )

        yield client, settings, proj_id, source_id


def test_production_pack_full_suite(test_setup: tuple[TestClient, Settings, str, str]) -> None:
    client, settings, proj_id, source_id = test_setup

    payload = {
        "include_hindi_moments": True,
        "hindi_moments_count": 5,
        "include_english_moments": True,
        "english_moments_count": 5,
        "include_hindi_recap": True,
        "include_english_recap": True,
        "recap_duration_s": 75.0,
        "include_popular_dialogues": True,
        "dialogues_count": 2,
        "include_promo_teasers": True,
        "teasers_count": 2,
        "intro_skip_s": 5.0,
        "outro_skip_s": 10.0,
        "render_framing": "smart",
    }

    res = client.post(f"/sources/{source_id}/production-pack", json=payload)
    assert res.status_code == 201
    data = res.json()

    # Total: 5 + 5 + 1 + 1 + 2 + 2 = 16
    assert data["total_shorts_queued"] == 16
    assert len(data["items"]) == 16
    assert data["source_id"] == source_id

    categories = [it["category"] for it in data["items"]]
    assert categories.count("hindi_moment") == 5
    assert categories.count("english_moment") == 5
    assert categories.count("hindi_recap") == 1
    assert categories.count("english_recap") == 1
    assert categories.count("popular_dialogue") == 2
    assert categories.count("promo_teaser") == 2

    # Verify short properties in DB
    db = Database(settings.resolved_db_path())
    short_repo = ShortRepository(db)
    shorts = short_repo.list_for_project(proj_id)
    assert len(shorts) == 16

    for item in data["items"]:
        sh = short_repo.get(item["short_id"])
        assert sh is not None
        reqs = sh["requirements"]
        if item["category"] in ("hindi_moment", "hindi_recap"):
            assert reqs.get("language") == "hi"
            assert reqs.get("output_language") == "hi"
        elif item["category"] in ("english_moment", "english_recap", "promo_teaser"):
            assert reqs.get("language") == "en"
            assert reqs.get("output_language") == "en"


def test_production_pack_custom_counts(test_setup: tuple[TestClient, Settings, str, str]) -> None:
    client, settings, proj_id, source_id = test_setup

    payload = {
        "include_hindi_moments": True,
        "hindi_moments_count": 3,
        "include_english_moments": True,
        "english_moments_count": 3,
        "include_hindi_recap": True,
        "include_english_recap": False,
        "recap_duration_s": 60.0,
        "include_popular_dialogues": False,
        "include_promo_teasers": True,
        "teasers_count": 1,
        "render_framing": "presentation",
    }

    res = client.post(f"/sources/{source_id}/production-pack", json=payload)
    assert res.status_code == 201
    data = res.json()

    # 3 + 3 + 1 + 1 = 8
    assert data["total_shorts_queued"] == 8
    assert len(data["items"]) == 8


def test_production_pack_rejects_missing_source(test_setup: tuple[TestClient, Settings, str, str]) -> None:
    client, _, _, _ = test_setup
    res = client.post("/sources/non_existent_source/production-pack", json={})
    assert res.status_code == 400
    assert "source not found" in res.text
