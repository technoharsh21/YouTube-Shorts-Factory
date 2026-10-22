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
    voices = tmp_path / "voices"
    voices.mkdir()
    for voice in ("en_US-ryan-high", "hi_IN-pratham-medium"):
        (voices / f"{voice}.onnx").write_bytes(b"fake model for discovery only")
    settings = Settings(
        _env_file=None,
        db_path=tmp_path / "db" / "test.db",
        media_root=tmp_path / "media",
        temp_dir=tmp_path / "tmp",
        piper_voices_dir=voices,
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
                TranscriptSegment(
                    id=f"s{i}", start=i * 10.0, end=i * 10.0 + 8.5, text=f"Episode moment {i}"
                )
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

    # Counts are a ceiling: do not fill shortages with duplicate scenes.
    assert 2 <= data["total_shorts_queued"] <= 16
    assert len(data["items"]) == data["total_shorts_queued"]
    assert data["total_shorts_queued"] + sum(data["shortages"].values()) == 16
    assert data["source_id"] == source_id

    categories = [it["category"] for it in data["items"]]
    assert categories.count("hindi_moment") <= 5
    assert categories.count("english_moment") <= 5
    assert categories.count("hindi_recap") == 1
    assert categories.count("english_recap") == 1
    assert categories.count("popular_dialogue") <= 2
    assert categories.count("promo_teaser") <= 2

    # Verify short properties in DB
    db = Database(settings.resolved_db_path())
    short_repo = ShortRepository(db)
    shorts = short_repo.list_for_project(proj_id)
    assert len(shorts) == data["total_shorts_queued"]
    clips = [it for it in data["items"] if not it["category"].endswith("recap")]
    for index, clip in enumerate(clips):
        for other in clips[index + 1 :]:
            overlap = max(
                0, min(clip["end_s"], other["end_s"]) - max(clip["start_s"], other["start_s"])
            )
            assert overlap / min(clip["duration_s"], other["duration_s"]) < 0.35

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

    assert 1 <= data["total_shorts_queued"] <= 8
    assert len(data["items"]) == data["total_shorts_queued"]
    assert data["total_shorts_queued"] + sum(data["shortages"].values()) == 8


def test_production_pack_rejects_missing_source(
    test_setup: tuple[TestClient, Settings, str, str],
) -> None:
    client, _, _, _ = test_setup
    res = client.post("/sources/non_existent_source/production-pack", json={})
    assert res.status_code == 400
    assert "source not found" in res.text


def test_pack_preserves_shared_branding_and_caption_choice(test_setup) -> None:
    client, settings, _, source_id = test_setup
    res = client.post(
        f"/sources/{source_id}/production-pack",
        json={
            "english_moments_count": 1,
            "captions_enabled": False,
            "config": {
                "watermark_enabled": True,
                "watermark_x": 123,
                "watermark_y": 456,
                "watermark_w": 160,
                "ai_director_enabled": False,
                "narration_preference": "original_audio",
            },
        },
    )
    assert res.status_code == 201, res.text
    items = res.json()["items"]
    assert items
    assert all(item["language"] != "hi" for item in items)
    repo = ShortRepository(Database(settings.resolved_db_path()))
    for item in items:
        config = repo.get(item["short_id"])["requirements"]["generation"]
        assert config["watermark_x"] == 123
        assert config["watermark_y"] == 456
        assert config["watermark_w"] == 160
        assert config["ai_director_enabled"] is False
        assert config["captions_enabled"] is False
        expected_mode = "original_audio" if item["category"] == "popular_dialogue" else "narrated"
        assert config["narration_preference"] == expected_mode


@pytest.mark.parametrize("duration", [18.0, 58.0])
def test_pack_boundary_durations_are_valid(test_setup, monkeypatch, duration) -> None:
    from shorts_factory.candidates.windows import WindowCandidate

    client, settings, _, source_id = test_setup
    monkeypatch.setattr(
        "shorts_factory.batch.pack.generate_windows",
        lambda *args: [
            WindowCandidate(
                start_s=0.0,
                end_s=duration,
                segments=[
                    TranscriptSegment(id="edge", start=0.0, end=duration, text="A complete scene.")
                ],
            )
        ],
    )
    res = client.post(
        f"/sources/{source_id}/production-pack",
        json={
            "english_moments_count": 1,
            "include_english_recap": False,
            "include_popular_dialogues": False,
            "teasers_count": 1,
        },
    )
    assert res.status_code == 201, res.text
    repo = ShortRepository(Database(settings.resolved_db_path()))
    for item in res.json()["items"]:
        config = repo.get(item["short_id"])["requirements"]["generation"]
        assert 0 < config["min_duration_s"] < config["max_duration_s"] <= 58


def test_pack_enqueue_failure_rolls_back_all_pack_writes(test_setup, monkeypatch) -> None:
    from shorts_factory.jobs.queue import JobQueue

    client, settings, _, source_id = test_setup
    db = Database(settings.resolved_db_path())
    tables = ("candidate_runs", "candidates", "shorts", "short_batch", "short_batch_item", "jobs")

    def counts():
        with db.connect() as conn:
            return {
                table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                for table in tables
            }

    before = counts()
    enqueue = JobQueue.enqueue
    calls = 0

    def failing_enqueue(self, *args, **kwargs):
        nonlocal calls
        calls += 1
        result = enqueue(self, *args, **kwargs)
        if calls == 2:
            raise ValueError("injected queue failure")
        return result

    monkeypatch.setattr(JobQueue, "enqueue", failing_enqueue)
    res = client.post(f"/sources/{source_id}/production-pack", json={})
    assert res.status_code == 400
    assert calls == 2
    assert counts() == before


def test_teaser_uses_a_short_speech_boundary_candidate(test_setup) -> None:
    from shorts_factory.db.repos import CandidateRepository

    client, settings, _, source_id = test_setup
    result = client.post(f"/sources/{source_id}/production-pack", json={
        "include_english_moments": False, "include_english_recap": False,
        "include_popular_dialogues": False, "include_promo_teasers": True,
        "teasers_count": 1,
    })
    assert result.status_code == 201, result.text
    item = result.json()["items"][0]
    db = Database(settings.resolved_db_path())
    short = ShortRepository(db).get(item["short_id"])
    candidate = CandidateRepository(db).get(short["candidate_id"])
    assert 0 < candidate.duration_s <= 30
    assert candidate.end_s == 28.5
    assert short["requirements"]["max_duration_s"] <= 30


def test_existing_recap_does_not_block_distinct_pack_moments(test_setup) -> None:
    client, _, _, source_id = test_setup
    recap_only = {
        "include_hindi_moments": False,
        "include_english_moments": False,
        "include_hindi_recap": False,
        "include_english_recap": True,
        "include_popular_dialogues": False,
        "include_promo_teasers": False,
    }
    first = client.post(f"/sources/{source_id}/production-pack", json=recap_only)
    assert first.status_code == 201, first.text
    original_recap = first.json()["items"][0]["short_id"]

    second = client.post(
        f"/sources/{source_id}/production-pack",
        json={**recap_only, "include_english_moments": True, "english_moments_count": 1},
    )
    assert second.status_code == 201, second.text
    assert [item["category"] for item in second.json()["items"]] == ["english_moment"]
    assert second.json()["shortages"]["english_recap"] == 1

    no_new_recap = client.post(f"/sources/{source_id}/production-pack", json=recap_only)
    assert no_new_recap.status_code == 400
    assert original_recap not in no_new_recap.text
