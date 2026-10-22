"""Unit and integration tests for Autopilot Global Review & Release Pipeline."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from shorts_factory.api.main import create_app
from shorts_factory.config import Settings
from shorts_factory.db.repos import (
    ProjectRepository,
    ShortRepository,
    SourceVideoRepository,
    YouTubeUploadRepository,
)


@pytest.fixture
def test_setup(tmp_path: Path) -> Iterator[tuple[TestClient, Settings]]:
    settings = Settings(
        app_env="test",
        db_path=tmp_path / "db" / "review_pipeline.db",
        media_root=tmp_path / "media",
        temp_dir=tmp_path / "tmp",
        yt_client="fake",
    )
    app = create_app(settings)

    with TestClient(app) as client:
        yield client, settings


def test_autopilot_review_and_approval_flow(
    test_setup: tuple[TestClient, Settings], tmp_path: Path
) -> None:
    client, settings = test_setup

    # 1. Check initial overview
    ov_res = client.get("/autopilot/overview")
    assert ov_res.status_code == 200
    ov = ov_res.json()
    assert ov["pending_review_count"] == 0
    assert ov["scheduled_count"] == 0
    assert ov["uploaded_count"] == 0
    assert ov["daily_target"] == 3

    # 2. Seed a completed rendered short across a project
    from shorts_factory.db.database import Database

    db = Database(settings.db_path)
    proj_repo = ProjectRepository(db)
    p_dir = tmp_path / "media" / "projects" / "test_p"
    p_dir.mkdir(parents=True, exist_ok=True)
    p = proj_repo.create("Review Test Series", str(p_dir), settings={"autopilot": 1})

    src_repo = SourceVideoRepository(db)
    dummy_source_file = tmp_path / "Episode_01.mp4"
    dummy_source_file.write_bytes(b"dummy")
    src = src_repo.register(
        project_id=p.id,
        filename="Episode_01.mp4",
        storage_path=str(dummy_source_file),
        media_info={"duration_s": 1200.0},
    )

    # Rendered short output file
    renders_dir = tmp_path / "media" / "projects" / p.id / "renders"
    renders_dir.mkdir(parents=True, exist_ok=True)
    out_file = renders_dir / "short_test_01.mp4"
    out_file.write_bytes(b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00isommp42" + b"\x00" * 2000)

    from datetime import UTC, datetime

    from shorts_factory.candidates.model import Candidate
    from shorts_factory.db.repos import CandidateRepository, CandidateRunRepository

    run = CandidateRunRepository(db).create(
        project_id=p.id,
        source_id=src.id,
        source_sha256="a" * 64,
        requirements={"count": 1},
        requirements_fingerprint="req_fp",
    )
    cand = Candidate(
        candidate_id="cand_01",
        run_id=run["id"],
        project_id=p.id,
        source_id=src.id,
        source_sha256="a" * 64,
        start_s=0.0,
        end_s=15.0,
        duration_s=15.0,
        transcript_segment_ids=["seg_1"],
        text="Epic fight scene",
        generation_method="transcript_window",
        generation_config={},
        source_analysis_version={},
        created_at=datetime(2024, 1, 1, tzinfo=UTC),
        status="selected",
        final_score=0.95,
        rank=1,
    )
    CandidateRepository(db).insert_many([cand])

    short_repo = ShortRepository(db)
    short = short_repo.create(
        project_id=p.id,
        source_id=src.id,
        candidate_id=cand.candidate_id,
        run_id=run["id"],
        requirements={
            "title": "Epic Boss Battle Short",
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
            "title": "Epic Boss Battle Short",
            "hook": "The ultimate showdown begins now!",
            "payoff": "A legendary victory secured.",
            "review": {
                "status": "ready_for_review",
            },
        },
    )

    # 3. Fetch review queue - should find the completed short
    q_res = client.get("/autopilot/review-queue")
    assert q_res.status_code == 200
    items = q_res.json()
    assert len(items) == 1
    assert items[0]["id"] == short_id
    assert items[0]["title"] == "Epic Boss Battle Short"
    assert items[0]["hook"] == "The ultimate showdown begins now!"
    assert items[0]["review_status"] == "ready_for_review"

    # 4. Approve and schedule short
    approve_res = client.post(
        f"/autopilot/review-queue/{short_id}/approve",
        json={
            "title": "Epic Boss Battle Short (Approved)",
            "description": "Watch the epic climax in full HD!",
            "tags": ["anime", "action", "shorts"],
            "pinned_comment": "Who was your favourite hero in this fight? Let us know below!",
        },
    )
    assert approve_res.status_code == 200
    appr_data = approve_res.json()
    assert appr_data["ok"] is True
    assert appr_data["review_status"] == "approved"
    assert "scheduled_slot" in appr_data
    slot = appr_data["scheduled_slot"]
    assert "date_str" in slot
    assert "time_str" in slot

    # 5. After approval, review queue must be empty
    q_res2 = client.get("/autopilot/review-queue")
    assert q_res2.status_code == 200
    assert len(q_res2.json()) == 0

    # 6. Schedule queue must now have this short
    sch_res = client.get("/autopilot/schedule-queue")
    assert sch_res.status_code == 200
    sch_items = sch_res.json()
    assert len(sch_items) == 1
    assert sch_items[0]["short_id"] == short_id
    assert sch_items[0]["title"] == "Epic Boss Battle Short (Approved)"

    # 7. Test publish-now endpoint
    pub_res = client.post(f"/autopilot/schedule-queue/{short_id}/publish-now")
    assert pub_res.status_code == 200
    pub_data = pub_res.json()
    assert pub_data["ok"] is True

    # 8. Mark upload as 'uploaded' with youtube video id to verify uploaded queue & deletion
    upload_repo = YouTubeUploadRepository(db)
    u_list = upload_repo.list_for_short(short_id)
    assert len(u_list) >= 1
    u_id = u_list[0]["id"]
    with db.connect() as conn:
        conn.execute(
            "UPDATE youtube_upload SET status = 'uploaded', youtube_video_id = ? WHERE id = ?",
            ("TEST_YT_12345", u_id),
        )

    # 9. Test uploaded queue
    upl_res = client.get("/autopilot/uploaded")
    assert upl_res.status_code == 200
    upl_items = upl_res.json()
    assert len(upl_items) == 1
    assert upl_items[0]["short_id"] == short_id
    assert upl_items[0]["youtube_video_id"] == "TEST_YT_12345"
    assert upl_items[0]["youtube_url"] == "https://youtube.com/shorts/TEST_YT_12345"
    assert upl_items[0]["can_delete"] is True

    # 10. Test deleting short: deletes file and short row
    assert out_file.exists()
    del_res = client.delete(f"/autopilot/shorts/{short_id}")
    assert del_res.status_code == 200
    assert del_res.json()["ok"] is True
    assert not out_file.exists()

    # Short must no longer exist in DB
    assert short_repo.get(short_id) is None


def test_autopilot_cadence_config(test_setup: tuple[TestClient, Settings]) -> None:
    client, _ = test_setup

    # Fetch default config
    cfg_res = client.get("/autopilot/config")
    assert cfg_res.status_code == 200
    cfg = cfg_res.json()
    assert cfg["daily_target"] == 3
    assert cfg["time_slots"] == ["09:30", "14:30", "19:30"]

    # Update config
    put_res = client.put(
        "/autopilot/config",
        json={
            "daily_target": 4,
            "time_slots": ["08:00", "12:00", "16:00", "20:00"],
            "timezone": "UTC",
        },
    )
    assert put_res.status_code == 200
    updated = put_res.json()
    assert updated["daily_target"] == 4
    assert updated["timezone"] == "UTC"
    assert len(updated["time_slots"]) == 4

    # Verify overview picks up the new config
    ov_res = client.get("/autopilot/overview")
    assert ov_res.status_code == 200
    ov = ov_res.json()
    assert ov["daily_target"] == 4
    assert ov["timezone"] == "UTC"


def test_autopilot_review_rejection_flow(
    test_setup: tuple[TestClient, Settings], tmp_path: Path
) -> None:
    client, settings = test_setup
    from shorts_factory.db.database import Database

    db = Database(settings.db_path)
    proj_repo = ProjectRepository(db)
    p_dir = tmp_path / "media" / "projects" / "p_reject"
    p_dir.mkdir(parents=True, exist_ok=True)
    p = proj_repo.create("Rejection Test Series", str(p_dir), settings={"autopilot": 1})

    src_repo = SourceVideoRepository(db)
    dummy_source_file = tmp_path / "Episode_Reject.mp4"
    dummy_source_file.write_bytes(b"dummy")
    src = src_repo.register(
        project_id=p.id,
        filename="Episode_Reject.mp4",
        storage_path=str(dummy_source_file),
        media_info={"duration_s": 600.0},
    )

    renders_dir = tmp_path / "media" / "projects" / p.id / "renders"
    renders_dir.mkdir(parents=True, exist_ok=True)
    out_file = renders_dir / "short_reject_01.mp4"
    out_file.write_bytes(b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00isommp42" + b"\x00" * 2000)

    from datetime import UTC, datetime

    from shorts_factory.candidates.model import Candidate
    from shorts_factory.db.repos import CandidateRepository, CandidateRunRepository

    run = CandidateRunRepository(db).create(
        project_id=p.id,
        source_id=src.id,
        source_sha256="b" * 64,
        requirements={"count": 1},
        requirements_fingerprint="req_fp_reject",
    )
    cand = Candidate(
        candidate_id="cand_rej_01",
        run_id=run["id"],
        project_id=p.id,
        source_id=src.id,
        source_sha256="b" * 64,
        start_s=0.0,
        end_s=20.0,
        duration_s=20.0,
        transcript_segment_ids=["seg_rej"],
        text="Sample candidate text",
        generation_method="transcript_window",
        generation_config={},
        source_analysis_version={},
        created_at=datetime(2024, 1, 1, tzinfo=UTC),
        status="selected",
        final_score=0.9,
        rank=1,
    )
    CandidateRepository(db).insert_many([cand])

    short_repo = ShortRepository(db)
    short = short_repo.create(
        project_id=p.id,
        source_id=src.id,
        candidate_id=cand.candidate_id,
        run_id=run["id"],
        requirements={"title": "Short To Reject", "short_type": "highlight", "language": "en"},
    )
    short_id = short["id"]
    with db.connect() as conn:
        conn.execute("UPDATE shorts SET status = 'completed' WHERE id = ?", (short_id,))
    short_repo.set_stage_output(
        short_id,
        output_path=str(out_file),
        meta={"title": "Short To Reject", "review": {"status": "ready_for_review"}},
    )

    # 1. Short is in review queue
    q_res = client.get("/autopilot/review-queue")
    assert q_res.status_code == 200
    items = q_res.json()
    assert any(it["id"] == short_id for it in items)

    # 2. Reject short with custom reason
    rej_res = client.post(
        f"/autopilot/review-queue/{short_id}/reject",
        json={"reason": "Audio desync in climax"},
    )
    assert rej_res.status_code == 200
    rej_data = rej_res.json()
    assert rej_data["ok"] is True
    assert rej_data["review_status"] == "rejected"
    assert rej_data["reason"] == "Audio desync in climax"

    # 3. Short is now removed from review queue
    q_res_after = client.get("/autopilot/review-queue")
    assert q_res_after.status_code == 200
    assert not any(it["id"] == short_id for it in q_res_after.json())

    # 4. Verified in DB: meta contains review.status = 'rejected'
    db_short = short_repo.get(short_id)
    assert db_short is not None
    assert db_short["meta"]["review"]["status"] == "rejected"
    assert db_short["meta"]["review"]["reason"] == "Audio desync in climax"
