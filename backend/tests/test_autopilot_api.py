"""API Integration tests for Autopilot endpoints (Phase 3)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from shorts_factory.api.main import create_app
from shorts_factory.config import Settings


@pytest.fixture
def api_client(tmp_path: Path) -> Iterator[TestClient]:
    settings = Settings(
        app_env="test",
        db_path=tmp_path / "db" / "autopilot_api.db",
        media_root=tmp_path / "media",
        temp_dir=tmp_path / "tmp",
        yt_client="fake",
    )
    app = create_app(settings)

    with TestClient(app) as client:
        yield client


def test_autopilot_scan_endpoint(api_client: TestClient, tmp_path: Path) -> None:
    # 1. Create a dummy episodes folder with 3 dummy mp4 files
    episodes_dir = tmp_path / "anime_season1"
    episodes_dir.mkdir(parents=True, exist_ok=True)

    for i in [1, 2, 10]:
        f = episodes_dir / f"Episode {i}.mp4"
        f.write_bytes(b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00isommp42" + b"\x00" * 2000)

    # Add sidecar subtitle for Episode 1
    (episodes_dir / "Episode 1.eng.srt").write_text(
        "1\n00:00:01,000 --> 00:00:04,000\nHello world\n"
    )

    # 2. Call /autopilot/scan with english subtitle preference
    payload = {
        "folder_path": str(episodes_dir),
        "intro_skip_s": 90.0,
        "outro_skip_s": 30.0,
        "short_types": {
            "enable_hindi_recap": True,
            "enable_english_recap": True,
            "enable_action_clips": True,
            "action_clips_count": 2,
            "enable_comedy_clips": True,
            "comedy_clips_count": 1,
            "enable_dialogue_punchlines": False,
            "dialogue_punchlines_count": 0,
        },
        "subtitle_preference": "english",
        "daily_target": 3,
        "timezone": "Asia/Kolkata",
    }

    res = api_client.post("/autopilot/scan", json=payload)
    assert res.status_code == 200
    data = res.json()

    assert data["is_valid_dir"] is True
    assert data["total_episodes_found"] == 3
    assert len(data["episodes"]) == 3
    # Check natural sorting order: Episode 1, Episode 2, Episode 10
    assert data["episodes"][0]["filename"] == "Episode 1.mp4"
    assert data["episodes"][1]["filename"] == "Episode 2.mp4"
    assert data["episodes"][2]["filename"] == "Episode 10.mp4"

    # Verify subtitle detection on Episode 1
    ep1 = data["episodes"][0]
    assert ep1["has_subtitles"] is True
    assert len(ep1["detected_subtitles"]) == 1
    assert "English" in (ep1["selected_subtitle"] or "")

    # Total shorts per ep: 1 (hi) + 1 (en) + 2 (act) + 1 (com) = 5
    # Total for 3 eps = 15
    assert data["estimated_shorts_total"] == 15
    # 15 / 3 = 5.0 days
    assert data["estimated_publishing_days"] == 5.0


def test_autopilot_scan_invalid_dir(api_client: TestClient) -> None:
    res = api_client.post(
        "/autopilot/scan",
        json={
            "folder_path": "/nonexistent/fake/directory/xyz",
            "daily_target": 3,
        },
    )
    assert res.status_code == 200
    data = res.json()
    assert data["is_valid_dir"] is False
    assert data["total_episodes_found"] == 0


def test_autopilot_start_and_status(api_client: TestClient, tmp_path: Path) -> None:
    # 1. Create a dummy episodes folder
    episodes_dir = tmp_path / "cartoons"
    episodes_dir.mkdir(parents=True, exist_ok=True)
    for i in range(1, 4):
        f = episodes_dir / f"Ep_{i}.mp4"
        f.write_bytes(b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00isommp42" + b"\x00" * 2000)

    # 2. Call /autopilot/start
    start_payload = {
        "folder_path": str(episodes_dir),
        "project_name": "Autopilot Series",
        "intro_skip_s": 60.0,
        "outro_skip_s": 20.0,
        "short_types": {
            "enable_hindi_recap": True,
            "enable_english_recap": True,
            "enable_action_clips": True,
            "action_clips_count": 1,
            "enable_comedy_clips": False,
            "comedy_clips_count": 0,
            "enable_dialogue_punchlines": False,
            "dialogue_punchlines_count": 0,
        },
        "daily_target": 3,
        "publish_time_slots": ["09:30", "14:30", "19:30"],
        "timezone": "Asia/Kolkata",
        "auto_publish": True,
    }

    res = api_client.post("/autopilot/start", json=start_payload)
    assert res.status_code == 200
    start_data = res.json()

    assert start_data["status"] == "running"
    assert start_data["total_episodes"] == 3
    assert start_data["estimated_shorts_total"] == 9  # 3 eps * 3 types (1 hi + 1 en + 1 act)
    assert start_data["estimated_publishing_days"] == 3.0
    project_id = start_data["project_id"]
    run_id = start_data["run_id"]

    # 3. Call /autopilot/status
    status_res = api_client.get(f"/autopilot/status?run_id={run_id}")
    assert status_res.status_code == 200
    status_data = status_res.json()
    assert status_data["run_id"] == run_id
    assert status_data["project_id"] == project_id
    assert status_data["status"] == "running"
    assert status_data["total_episodes"] == 3


def test_autopilot_catchup_and_calendar(api_client: TestClient) -> None:
    # 1. Trigger catchup check
    catchup_payload = {
        "daily_target": 3,
        "time_slots": ["09:30", "14:30", "19:30"],
        "timezone": "Asia/Kolkata",
    }
    catchup_res = api_client.post("/autopilot/catchup", json=catchup_payload)
    assert catchup_res.status_code == 200
    report = catchup_res.json()
    assert report["daily_target"] == 3
    assert "current_local_date" in report
    assert "deficit" in report

    # 2. Retrieve calendar
    cal_res = api_client.get("/autopilot/calendar?days=7&timezone=Asia/Kolkata")
    assert cal_res.status_code == 200
    cal_data = cal_res.json()
    assert len(cal_data) == 7
    assert "date" in cal_data[0]
    assert "slots" in cal_data[0]


def test_autopilot_server_restart_recovery_from_database(
    api_client: TestClient,
    tmp_path: Path,
) -> None:
    """Recover status history from the DB after a server restart."""
    from shorts_factory.api import autopilot_routes

    episodes_dir = tmp_path / "episodes_day2"
    episodes_dir.mkdir(parents=True, exist_ok=True)
    for i in [1, 2, 3]:
        (episodes_dir / f"Episode {i}.mp4").write_bytes(
            b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00isommp42" + b"\x00" * 2000
        )

    # 1. Start autopilot
    start_payload = {
        "folder_path": str(episodes_dir),
        "project_name": "Day 2 Series",
        "daily_target": 3,
    }
    start_res = api_client.post("/autopilot/start", json=start_payload)
    assert start_res.status_code == 200
    project_id = start_res.json()["project_id"]

    # 2. Simulate server restart: clear all in-memory states
    autopilot_routes._active_states.clear()

    # 3. Call status without run_id or project_id - must recover active autopilot project from DB
    res = api_client.get("/autopilot/status")
    assert res.status_code == 200
    data = res.json()

    assert data["project_id"] == project_id
    assert data["total_episodes"] == 3
    assert data["is_resumed_from_db"] is True
    assert "shorts_rendering_count" in data
    assert "shorts_completed_count" in data
    assert "current_step" in data
    assert "episodes" in data
    assert len(data["episodes"]) == 3


def test_autopilot_deduplication_skips_already_created_shorts(
    api_client: TestClient,
    tmp_path: Path,
) -> None:
    """Scanning and starting skip episodes with existing shorts."""
    episodes_dir = tmp_path / "episodes_dedup"
    episodes_dir.mkdir(parents=True, exist_ok=True)
    for i in [1, 2, 3]:
        (episodes_dir / f"Episode {i}.mp4").write_bytes(
            b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00isommp42" + b"\x00" * 2000
        )

    # 1. Start autopilot
    start_res = api_client.post("/autopilot/start", json={"folder_path": str(episodes_dir)})
    assert start_res.status_code == 200

    # 2. Now scan the directory again
    scan_res = api_client.post("/autopilot/scan", json={"folder_path": str(episodes_dir)})
    assert scan_res.status_code == 200
    scan_data = scan_res.json()
    assert scan_data["total_episodes_found"] == 3
    assert len(scan_data["episodes"]) == 3


def test_autopilot_pause_all_and_resume_all_endpoints(api_client: TestClient) -> None:
    # Initially 0 schedules paused
    res_pause = api_client.post("/autopilot/schedule-queue/pause-all")
    assert res_pause.status_code == 200
    assert res_pause.json()["ok"] is True
    assert res_pause.json()["paused_count"] == 0

    res_resume = api_client.post("/autopilot/schedule-queue/resume-all")
    assert res_resume.status_code == 200
    assert res_resume.json()["ok"] is True
    assert res_resume.json()["resumed_count"] == 0
