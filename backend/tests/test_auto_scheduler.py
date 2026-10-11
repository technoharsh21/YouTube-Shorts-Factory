"""Unit tests for YouTubeAutoScheduler and publishing slot allocator (Phase 2)."""

from __future__ import annotations

import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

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
from shorts_factory.youtube.auto_scheduler import (
    PublishingSlotConfig,
    YouTubeAutoScheduler,
    allocate_publishing_plan,
    calculate_slot_times,
    interleave_shorts_by_type_or_lang,
)


def test_calculate_slot_times_spacing_and_jitter() -> None:
    config = PublishingSlotConfig(
        daily_target=3,
        time_slots=["09:30", "14:30", "19:30"],
        timezone="Asia/Kolkata",
        jitter_minutes=10,
    )
    base_date = datetime.date(2026, 10, 15)
    slots = calculate_slot_times(base_date, config, count=6, seed=123)

    assert len(slots) == 6

    # First 3 slots on Day 0 (2026-10-15)
    for i in range(3):
        day_offset, date_str, time_str, sched_utc = slots[i]
        assert day_offset == 0
        assert date_str == "2026-10-15"
        assert sched_utc.endswith("Z")
        # Ensure time is within 10 mins of base time
        h, m = map(int, time_str.split(":"))
        if i == 0:
            assert 9 <= h <= 10
        elif i == 1:
            assert 14 <= h <= 15
        elif i == 2:
            assert 19 <= h <= 20

    # Next 3 slots on Day 1 (2026-10-16)
    for i in range(3, 6):
        day_offset, date_str, time_str, sched_utc = slots[i]
        assert day_offset == 1
        assert date_str == "2026-10-16"


def test_interleave_shorts_by_type_or_lang() -> None:
    shorts = [
        {"id": "s_hi_1", "language": "hi", "short_type": "story_recap_hindi"},
        {"id": "s_hi_2", "language": "hi", "short_type": "story_recap_hindi"},
        {"id": "s_hi_3", "language": "hi", "short_type": "story_recap_hindi"},
        {"id": "s_en_1", "language": "en", "short_type": "story_recap_english"},
        {"id": "s_en_2", "language": "en", "short_type": "story_recap_english"},
        {"id": "s_act_1", "language": "original", "short_type": "action_moment"},
        {"id": "s_act_2", "language": "original", "short_type": "comedy_moment"},
    ]

    interleaved = interleave_shorts_by_type_or_lang(shorts)
    assert len(interleaved) == 7

    # Interleaving should alternate between categories
    # Bucket 1: Hindi, Bucket 2: Clips, Bucket 3: English
    assert interleaved[0]["id"] == "s_hi_1"
    assert interleaved[1]["id"] == "s_act_1"
    assert interleaved[2]["id"] == "s_en_1"
    assert interleaved[3]["id"] == "s_hi_2"
    assert interleaved[4]["id"] == "s_act_2"
    assert interleaved[5]["id"] == "s_en_2"
    assert interleaved[6]["id"] == "s_hi_3"


def test_allocate_publishing_plan() -> None:
    config = PublishingSlotConfig(
        daily_target=3,
        time_slots=["09:30", "14:30", "19:30"],
        timezone="Asia/Kolkata",
        jitter_minutes=0,  # Zero jitter for exact equality check
    )
    start_date = datetime.date(2026, 11, 1)

    shorts = [
        {
            "id": "short_1",
            "language": "hi",
            "requirements": {"short_type": "story_recap_hindi", "title": "Hindi Ep 1"},
        },
        {
            "id": "short_2",
            "language": "en",
            "requirements": {"short_type": "story_recap_english", "title": "English Ep 1"},
        },
        {
            "id": "short_3",
            "language": "original",
            "requirements": {"short_type": "action_moment", "title": "Fight Ep 1"},
        },
        {
            "id": "short_4",
            "language": "hi",
            "requirements": {"short_type": "story_recap_hindi", "title": "Hindi Ep 2"},
        },
    ]

    plan = allocate_publishing_plan(shorts, config, start_date=start_date)
    assert len(plan) == 4

    assert plan[0].date_str == "2026-11-01"
    assert plan[0].time_str == "09:30"
    assert plan[0].timezone == "Asia/Kolkata"
    assert plan[0].scheduled_at_utc == "2026-11-01T04:00:00Z"

    assert plan[1].date_str == "2026-11-01"
    assert plan[1].time_str == "14:30"

    assert plan[2].date_str == "2026-11-01"
    assert plan[2].time_str == "19:30"

    # 4th item rolls over to Day 2 (2026-11-02 09:30)
    assert plan[3].date_str == "2026-11-02"
    assert plan[3].time_str == "09:30"
    assert plan[3].day_offset == 1


def _create_test_short(
    db: Database,
    small_video: Path,
    *,
    project_id: str,
    title: str = "Test Short",
) -> dict[str, Any]:
    from datetime import UTC, datetime

    from shorts_factory.candidates.model import Candidate
    from shorts_factory.media.hashing import sha256_file

    sha = sha256_file(small_video)
    src_repo = SourceVideoRepository(db)
    src = src_repo.register(
        project_id=project_id,
        filename="ep1.mp4",
        storage_path=str(small_video),
        media_info={"duration_s": 60.0},
    )
    src_repo.set_status(src.id, "validated")

    run_repo = CandidateRunRepository(db)
    run = run_repo.create(
        project_id=project_id,
        source_id=src.id,
        source_sha256=sha,
        requirements={"target_duration_s": 60.0},
        requirements_fingerprint="fake_rfp",
    )

    cand_id = f"cand_{title.replace(' ', '_').lower()}"
    cand = Candidate(
        candidate_id=cand_id,
        run_id=run["id"],
        project_id=project_id,
        source_id=src.id,
        source_sha256=sha,
        start_s=0.0,
        end_s=30.0,
        duration_s=30.0,
        transcript_segment_ids=["s1"],
        scene_ids=[],
        text="Sample transcript",
        generation_method="transcript_window",
        generation_config={},
        source_analysis_version={},
        created_at=datetime(2026, 10, 15, tzinfo=UTC),
        status="selected",
        final_score=0.9,
        rank=1,
    )

    cand_repo = CandidateRepository(db)
    cand_repo.insert_many([cand])

    short_repo = ShortRepository(db)
    short = short_repo.create(
        project_id=project_id,
        source_id=src.id,
        candidate_id=cand.candidate_id,
        run_id=run["id"],
        requirements={"title": title, "language": "hi", "short_type": "story_recap_hindi"},
    )

    meta_payload = {
        "title": title,
        "review": {
            "status": "approved",
            "reviewer": "auto",
            "created_at": "2026-10-15T00:00:00Z",
            "updated_at": "2026-10-15T00:00:00Z",
            "approved_at": "2026-10-15T00:00:00Z",
            "checklist": {
                "narration_clear": True,
                "narration_matches_moment": True,
                "hook_strong": True,
                "captions_readable": True,
                "captions_safe_area": True,
                "framing_ok": True,
                "thumbnail_ok": True,
                "audio_balanced": True,
                "no_render_errors": True,
                "duration_ok": True,
                "requirements_met": True,
            },
        },
    }

    import json

    with db.connect() as conn:
        conn.execute(
            "UPDATE shorts SET status = 'completed', output_path = ?, meta_json = ? WHERE id = ?",
            (
                str(small_video),
                json.dumps(meta_payload),
                short["id"],
            ),
        )
    return short_repo.get(short["id"])  # type: ignore[return-value]


def test_daily_catchup_deficit_recovery(
    db: Database,
    settings: Settings,
    small_video: Path,
) -> None:
    proj_repo = ProjectRepository(db)
    proj = proj_repo.create(name="Autopilot Catchup Test", storage_path=str(small_video.parent))

    # Create 3 ready completed shorts
    for i in range(1, 4):
        _create_test_short(db, small_video, project_id=proj.id, title=f"Catchup Short {i}")

    scheduler = YouTubeAutoScheduler(db=db, settings=settings)

    # Initial state: 0 published today, deficit is 3
    tz = ZoneInfo("Asia/Kolkata")
    today_str = datetime.datetime.now(datetime.UTC).astimezone(tz).strftime("%Y-%m-%d")

    pub_cnt, await_cnt = scheduler.get_daily_published_count(today_str, "Asia/Kolkata")
    assert pub_cnt == 0
    assert await_cnt == 0

    config = PublishingSlotConfig(daily_target=3, timezone="Asia/Kolkata")
    report = scheduler.check_and_execute_daily_catchup(
        project_id=proj.id,
        config=config,
    )

    assert report.daily_target == 3
    assert report.deficit == 3
    assert len(report.actions) == 3
    assert report.remaining_deficit == 0
    for act in report.actions:
        assert act.action_type == "upload_enqueued"
        assert act.upload_id is not None


def test_daily_catchup_already_satisfied(
    db: Database,
    settings: Settings,
    small_video: Path,
) -> None:
    proj_repo = ProjectRepository(db)
    proj = proj_repo.create(name="Autopilot Full Test", storage_path=str(small_video.parent))

    # Mark 3 uploads as already completed today
    tz = ZoneInfo("Asia/Kolkata")
    today_dt = datetime.datetime.now(datetime.UTC).astimezone(tz)
    today_str = today_dt.strftime("%Y-%m-%d")

    upload_repo = YouTubeUploadRepository(db)
    for i in range(3):
        s = _create_test_short(db, small_video, project_id=proj.id, title=f"Done Short {i}")
        up = upload_repo.create(
            short_id=s["id"],
            fingerprint=f"fp_done_{i}_{today_str}",
            title=f"Done Short {i}",
            description="desc",
            tags=["shorts"],
            category_id="22",
            privacy_status="public",
            self_declared_made_for_kids=False,
            video_checksum_sha256="fake_sha",
        )
        upload_repo.set_status(up["id"], "uploading")
        upload_repo.set_status(up["id"], "uploaded")

    scheduler = YouTubeAutoScheduler(db=db, settings=settings)
    pub_cnt, await_cnt = scheduler.get_daily_published_count(today_str, "Asia/Kolkata")
    assert pub_cnt == 3

    config = PublishingSlotConfig(daily_target=3, timezone="Asia/Kolkata")
    report = scheduler.check_and_execute_daily_catchup(
        project_id=proj.id,
        config=config,
    )

    assert report.daily_target == 3
    assert report.deficit == 0
    assert report.remaining_deficit == 0
    assert len(report.actions) == 0


def test_schedule_slots_and_calendar(
    db: Database,
    settings: Settings,
    small_video: Path,
) -> None:
    proj_repo = ProjectRepository(db)
    proj = proj_repo.create(name="Autopilot Calendar Test", storage_path=str(small_video.parent))

    short = _create_test_short(db, small_video, project_id=proj.id, title="Calendar Short 1")

    # Set future date
    future_date = (datetime.datetime.now(datetime.UTC) + datetime.timedelta(days=2)).date()
    future_date_str = future_date.strftime("%Y-%m-%d")

    config = PublishingSlotConfig(daily_target=3, timezone="Asia/Kolkata")
    slots = allocate_publishing_plan([short], config, start_date=future_date)

    assert len(slots) == 1
    scheduler = YouTubeAutoScheduler(db=db, settings=settings)

    scheduled_slots = scheduler.schedule_slots(slots)
    assert len(scheduled_slots) == 1
    assert scheduled_slots[0].status == "scheduled"
    assert scheduled_slots[0].schedule_id is not None

    # Test get_publishing_calendar
    calendar = scheduler.get_publishing_calendar(
        start_date=future_date_str,
        days=3,
        timezone="Asia/Kolkata",
    )
    assert len(calendar) == 3
    assert calendar[0]["date"] == future_date_str
    assert len(calendar[0]["slots"]) == 1
    assert "Calendar Short 1" in calendar[0]["slots"][0]["title"]
