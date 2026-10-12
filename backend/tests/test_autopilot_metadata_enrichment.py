"""Tests verifying automatic metadata generation, entertainment category enforcement,
and elimination of random/placeholder names in the Autopilot review & publishing pipeline.
"""

from __future__ import annotations

from collections.abc import Iterator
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
    ProjectRepository,
    ShortRepository,
    SourceVideoRepository,
    YouTubeUploadRepository,
)
from shorts_factory.youtube.metadata_builder import (
    build_youtube_upload_metadata,
    generate_clean_entertainment_title,
    is_placeholder_title,
)


@pytest.fixture
def enrichment_setup(tmp_path: Path) -> Iterator[tuple[TestClient, Settings, Database]]:
    settings = Settings(
        app_env="test",
        db_path=tmp_path / "db" / "enrichment.db",
        media_root=tmp_path / "media",
        temp_dir=tmp_path / "tmp",
        yt_client="fake",
        ai_provider="none",  # Tests deterministic generator contract
    )
    app = create_app(settings)
    db = Database(settings.db_path)

    with TestClient(app) as client:
        yield client, settings, db


def test_is_placeholder_title() -> None:
    """Verify that generic, fallback, or random hex titles are detected as placeholders."""
    # Placeholders
    assert is_placeholder_title(None) is True
    assert is_placeholder_title("") is True
    assert is_placeholder_title("   ") is True
    assert is_placeholder_title("Short") is True
    assert is_placeholder_title("short 123") is True
    assert is_placeholder_title("Short 123") is True
    assert is_placeholder_title("Short #1") is True
    assert is_placeholder_title("Short #00d343") is True
    assert is_placeholder_title("Short #d11575e5") is True
    assert is_placeholder_title("Episode 00d343") is True
    assert is_placeholder_title("Avengers Assemble S01E16 #00d343") is True
    assert is_placeholder_title("One Piece E1071 #85c4e9") is True
    assert is_placeholder_title("Untitled") is True
    assert is_placeholder_title("Draft") is True

    # Real, legitimate titles
    assert is_placeholder_title("Avengers Assemble S01E16") is False
    assert is_placeholder_title("[Story Explainer] Avengers Assemble S01E16 #shorts") is False
    assert is_placeholder_title("Dracula Receives The Ultimatum | Avengers Assemble #shorts") is False
    assert is_placeholder_title("[Action Climax] Epic Boss Battle Climax #shorts") is False


def test_review_queue_autofills_entertainment_metadata(
    enrichment_setup: tuple[TestClient, Settings, Database],
    tmp_path: Path,
) -> None:
    """Verify review queue automatically enriches missing/placeholder metadata with Category 24."""
    client, settings, db = enrichment_setup

    # 1. Create project & source
    proj_repo = ProjectRepository(db)
    p_dir = tmp_path / "media" / "projects" / "test_p"
    p_dir.mkdir(parents=True, exist_ok=True)
    p = proj_repo.create("Avengers Series", str(p_dir))

    src_repo = SourceVideoRepository(db)
    dummy_source = tmp_path / "Avengers_Assemble_S01E16.mp4"
    dummy_source.write_bytes(b"dummy")
    src = src_repo.register(
        project_id=p.id,
        filename="Avengers_Assemble_S01E16.mp4",
        storage_path=str(dummy_source),
        media_info={"duration_s": 1200.0},
    )

    run = CandidateRunRepository(db).create(
        project_id=p.id,
        source_id=src.id,
        source_sha256="b" * 64,
        requirements={"count": 1},
        requirements_fingerprint="req_fp",
    )
    cand = Candidate(
        candidate_id="cand_meta_01",
        run_id=run["id"],
        project_id=p.id,
        source_id=src.id,
        source_sha256="b" * 64,
        start_s=0.0,
        end_s=25.0,
        duration_s=25.0,
        transcript_segment_ids=["seg_1"],
        text="Avengers fight scene",
        generation_method="transcript_window",
        generation_config={},
        source_analysis_version={},
        created_at=datetime(2024, 1, 1, tzinfo=UTC),
        status="selected",
        final_score=0.95,
        rank=1,
    )
    CandidateRepository(db).insert_many([cand])

    renders_dir = tmp_path / "media" / "projects" / p.id / "renders"
    renders_dir.mkdir(parents=True, exist_ok=True)
    out_file = renders_dir / "short_meta_01.mp4"
    out_file.write_bytes(b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00isommp42" + b"\x00" * 2000)

    # Short with NO title and NO description (raw completed render)
    short_repo = ShortRepository(db)
    short = short_repo.create(
        project_id=p.id,
        source_id=src.id,
        candidate_id=cand.candidate_id,
        run_id=run["id"],
        requirements={
            "short_type": "highlight",
            "language": "en",
        },
    )
    short_id = short["id"]
    with db.connect() as conn:
        conn.execute("UPDATE shorts SET status = 'completed' WHERE id = ?", (short_id,))
    short_repo.set_stage_output(
        short_id,
        output_path=str(out_file),
        meta={
            "director_plan": {
                "hook": "Lord Dracula receives a chilling ultimatum from the Cabal.",
                "payoff": "Defy us and we shall not be merciful.",
            },
            "review": {
                "status": "ready_for_review",
            },
        },
    )

    # 2. Fetch Review Queue - must be auto-filled
    q_res = client.get("/autopilot/review-queue")
    assert q_res.status_code == 200
    items = q_res.json()
    assert len(items) == 1
    item = items[0]

    # Verify Title: proper headline, NEVER 'Short 123' or raw hash
    assert item["title"] != "Short"
    assert "Short #" not in item["title"]
    assert "#" not in item["title"] or "#shorts" in item["title"]
    assert "Avengers Assemble S01E16" in item["title"]
    assert "Lord Dracula" in item["title"]

    # Verify Description: rich, not empty
    assert len(item["description"]) > 50
    assert "Lord Dracula receives a chilling ultimatum" in item["description"]
    assert "#shorts" in item["description"]

    # Verify Tags: tailored list
    assert len(item["tags"]) >= 3
    assert "shorts" in item["tags"]

    # Verify Category: Entertainment (ID: 24)
    assert item["category_id"] == "24"
    assert item["category_name"] == "Entertainment"

    # Verify Pinned Comment: debate question
    assert len(item["pinned_comment"]) > 20

    # 3. Approve and schedule short without payload -> retains rich metadata
    appr_res = client.post(f"/autopilot/review-queue/{short_id}/approve")
    assert appr_res.status_code == 200
    appr_data = appr_res.json()
    assert appr_data["ok"] is True
    assert "scheduled_slot" in appr_data

    # Schedule queue must now have this short with the rich title
    sch_res = client.get("/autopilot/schedule-queue")
    assert sch_res.status_code == 200
    sch_items = sch_res.json()
    assert len(sch_items) == 1
    assert sch_items[0]["title"] == item["title"]
    assert "Short #" not in sch_items[0]["title"]

    # 4. Immediate upload publishes with Category 24 (Entertainment)
    pub_res = client.post(f"/autopilot/schedule-queue/{short_id}/publish-now")
    assert pub_res.status_code == 200
    pub_data = pub_res.json()
    assert pub_data["ok"] is True

    # Check upload metadata stored in DB
    upload_repo = YouTubeUploadRepository(db)
    u_list = upload_repo.list_for_short(short_id)
    assert len(u_list) >= 1
    stored_upload = u_list[0]
    assert stored_upload["category_id"] == "24"
    assert "Short #" not in stored_upload["title"]
    assert len(stored_upload["description"]) > 50
