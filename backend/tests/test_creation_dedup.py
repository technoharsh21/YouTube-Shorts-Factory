"""Tests for creation-time duplicate content prevention and cross-project deduplication."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from threading import Barrier
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from shorts_factory.api.main import create_app
from shorts_factory.candidates.dedup import (
    ExistingSceneRange,
    candidate_overlaps_scene,
    get_existing_scene_ranges,
    suppress_previously_created_candidates,
    transcript_text_similarity,
)
from shorts_factory.candidates.model import Candidate
from shorts_factory.config import Settings
from shorts_factory.db.database import Database
from shorts_factory.db.repos import (
    CandidateRepository,
    CandidateRunRepository,
    ProjectRepository,
    ShortRepository,
    SourceVideoRepository,
)


def _make_candidate(
    cid: str,
    start_s: float,
    end_s: float,
    *,
    project_id: str = "proj_1",
    source_id: str = "src_1",
    source_sha256: str = "a" * 64,
    run_id: str = "run_1",
    status: str = "proposed",
) -> Candidate:
    final_score = 0.9 if status in ("scored", "ranked", "selected") else None
    rank = 1 if status in ("ranked", "selected") else None
    return Candidate(
        candidate_id=cid,
        run_id=run_id,
        project_id=project_id,
        source_id=source_id,
        source_sha256=source_sha256,
        start_s=start_s,
        end_s=end_s,
        duration_s=end_s - start_s,
        transcript_segment_ids=["seg_1"],
        text="A dramatic test scene",
        generation_method="transcript_window",
        generation_config={},
        source_analysis_version={},
        created_at=datetime.now(UTC),
        status=status,
        final_score=final_score,
        rank=rank,
    )


def test_candidate_overlaps_scene_metrics() -> None:
    # 1. Exact match (100% containment and IoU)
    overlaps, metric = candidate_overlaps_scene(10.0, 40.0, 10.0, 40.0, threshold=0.40)
    assert overlaps is True
    assert metric == pytest.approx(1.0)

    # 2. Sub-interval contained within larger scene (100% containment)
    overlaps, metric = candidate_overlaps_scene(15.0, 35.0, 10.0, 40.0, threshold=0.40)
    assert overlaps is True
    assert metric == pytest.approx(1.0)

    # 3. 50% overlap (15s out of 30s)
    overlaps, metric = candidate_overlaps_scene(25.0, 55.0, 10.0, 40.0, threshold=0.40)
    assert overlaps is True
    assert metric >= 0.40

    # 4. Tiny overlap (2s out of 30s = 6.6%)
    overlaps, metric = candidate_overlaps_scene(38.0, 68.0, 10.0, 40.0, threshold=0.40)
    assert overlaps is False
    assert metric < 0.40

    # 5. Completely disjoint
    overlaps, metric = candidate_overlaps_scene(50.0, 80.0, 10.0, 40.0, threshold=0.40)
    assert overlaps is False
    assert metric == 0.0


def test_suppress_previously_created_candidates() -> None:
    existing = [
        ExistingSceneRange(
            short_id="short_alpha",
            source_id="src_1",
            source_sha256="a" * 64,
            start_s=10.0,
            end_s=40.0,
            status="completed",
            title="Existing Scene 1",
            is_uploaded=True,
        )
    ]

    c1 = _make_candidate("c1", 12.0, 42.0)  # overlaps ~93% with short_alpha
    c2 = _make_candidate("c2", 60.0, 90.0)  # non-overlapping

    cands = [c1, c2]
    suppressed_count = suppress_previously_created_candidates(cands, existing, threshold=0.40)

    assert suppressed_count == 1
    assert c1.status == "duplicate"
    assert "previously_created_scene" in (c1.rejection_reason or "")
    assert "short_alpha" in (c1.rejection_reason or "")
    assert c2.status == "proposed"
    assert c2.rejection_reason is None


def test_get_existing_scene_ranges_cross_project(tmp_path: Path) -> None:
    db = Database(tmp_path / "test.db")
    db.migrate()
    proj_repo = ProjectRepository(db)
    src_repo = SourceVideoRepository(db)
    run_repo = CandidateRunRepository(db)
    cand_repo = CandidateRepository(db)
    short_repo = ShortRepository(db)

    hash_x = "x" * 64
    # Project 1 with Source 1 (hash HASH_X)
    p1 = proj_repo.create("Project One", str(tmp_path / "p1"))
    s1 = src_repo.register(p1.id, "ep.mp4", "/path/ep.mp4")
    src_repo.finalize_import(s1.id, sha256=hash_x, size_bytes=1000, storage_path="/path/ep.mp4")
    src_repo.set_status(s1.id, "validated")

    run1 = run_repo.create(
        project_id=p1.id,
        source_id=s1.id,
        source_sha256=hash_x,
        requirements={"count": 3},
        requirements_fingerprint="fp1",
    )
    cand1 = _make_candidate(
        "c_p1",
        10.0,
        40.0,
        project_id=p1.id,
        source_id=s1.id,
        source_sha256=hash_x,
        run_id=run1["id"],
    )
    cand_repo.insert_many([cand1])

    # Completed short in Project 1
    sh1 = short_repo.create(
        project_id=p1.id,
        source_id=s1.id,
        candidate_id=cand1.candidate_id,
        run_id=run1["id"],
        requirements={},
    )
    with db.connect() as conn:
        conn.execute("UPDATE shorts SET status = 'completed' WHERE id = ?", (sh1["id"],))

    # Project 2 re-importing the same file (same hash HASH_X, but different source_id s2)
    p2 = proj_repo.create("Project Two", str(tmp_path / "p2"))
    s2 = src_repo.register(p2.id, "ep.mp4", "/path/ep2.mp4")
    src_repo.finalize_import(s2.id, sha256=hash_x, size_bytes=1000, storage_path="/path/ep2.mp4")
    src_repo.set_status(s2.id, "validated")

    # Querying existing scenes for Project 2's source_id MUST find Project 1's short via HASH_X!
    existing = get_existing_scene_ranges(db, source_id=s2.id, source_sha256=hash_x)
    assert len(existing) == 1
    assert existing[0].short_id == sh1["id"]
    assert existing[0].start_s == 10.0
    assert existing[0].end_s == 40.0


def test_api_create_short_rejects_duplicate_scene_without_force(tmp_path: Path) -> None:
    settings = Settings(
        _env_file=None,
        db_path=tmp_path / "api_test.db",
        media_root=tmp_path / "media",
        temp_dir=tmp_path / "tmp",
    )
    app = create_app(settings)
    db = Database(settings.resolved_db_path())
    db.migrate()

    proj_repo = ProjectRepository(db)
    src_repo = SourceVideoRepository(db)
    run_repo = CandidateRunRepository(db)
    cand_repo = CandidateRepository(db)
    short_repo = ShortRepository(db)

    hash_shared = "s" * 64
    p = proj_repo.create("Api Test Project", str(tmp_path / "api_p"))
    s = src_repo.register(p.id, "ep.mp4", "/path/ep.mp4")
    src_repo.finalize_import(s.id, sha256=hash_shared, size_bytes=1000, storage_path="/path/ep.mp4")
    src_repo.set_status(s.id, "validated")
    run = run_repo.create(
        project_id=p.id,
        source_id=s.id,
        source_sha256=hash_shared,
        requirements={"count": 2},
        requirements_fingerprint="fp_shared",
    )

    # Candidate 1 and Candidate 2 covering the same scene [15-45s]
    c1 = _make_candidate(
        "cand_first",
        15.0,
        45.0,
        project_id=p.id,
        source_id=s.id,
        source_sha256=hash_shared,
        run_id=run["id"],
        status="selected",
    )
    c2 = _make_candidate(
        "cand_second",
        15.0,
        45.0,
        project_id=p.id,
        source_id=s.id,
        source_sha256=hash_shared,
        run_id=run["id"],
        status="selected",
    )
    cand_repo.insert_many([c1, c2])

    # First short completes
    sh1 = short_repo.create(
        project_id=p.id,
        source_id=s.id,
        candidate_id=c1.candidate_id,
        run_id=run["id"],
        requirements={},
    )
    with db.connect() as conn:
        conn.execute("UPDATE shorts SET status = 'completed' WHERE id = ?", (sh1["id"],))

    with TestClient(app) as client:
        # Creating a short from candidate 2 without force must be rejected with 409
        r = client.post("/shorts/", json={"candidate_id": c2.candidate_id, "force": False})
        assert r.status_code == 409
        detail = r.json()["detail"]
        assert "Duplicate content rejected" in detail
        assert "100%" in detail

        # Creating with force=True must override and succeed
        r_forced = client.post("/shorts/", json={"candidate_id": c2.candidate_id, "force": True})
        assert r_forced.status_code == 202


def test_concurrent_short_creation_cannot_claim_same_scene_twice(tmp_path: Path) -> None:
    settings = Settings(_env_file=None, db_path=tmp_path / "concurrent.db",
                        media_root=tmp_path / "media", temp_dir=tmp_path / "tmp")
    app = create_app(settings)
    db = Database(settings.resolved_db_path())
    db.migrate()
    proj = ProjectRepository(db).create("Concurrent", str(tmp_path / "media"))
    source_repo = SourceVideoRepository(db)
    source = source_repo.register(proj.id, "ep.mp4", str(tmp_path / "ep.mp4"))
    source_repo.finalize_import(source.id, sha256="a" * 64,
                                size_bytes=100, storage_path=source.storage_path)
    run = CandidateRunRepository(db).create(
        project_id=proj.id, source_id=source.id, source_sha256="a" * 64,
        requirements={"count": 2}, requirements_fingerprint="concurrent",
    )
    candidates = CandidateRepository(db)
    candidates.insert_many([
        _make_candidate(cid, 10, 40, project_id=proj.id, source_id=source.id,
                        run_id=run["id"], status="selected")
        for cid in ("simultaneous-a", "simultaneous-b")
    ])
    barrier = Barrier(2)
    with TestClient(app) as client:
        def create(candidate_id: str):
            barrier.wait(timeout=10)
            return client.post("/shorts/", json={"candidate_id": candidate_id})

        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(create, ("simultaneous-a", "simultaneous-b")))

    assert sorted(response.status_code for response in responses) == [202, 409]
    assert len(ShortRepository(db).list_for_project(proj.id)) == 1


def test_transcript_text_similarity_and_scene_overlap() -> None:
    text_1 = "Listen Morty you have to come with me to the garage right now"
    text_2 = "Listen Morty, you have to come with me to the garage right now!"
    text_3 = "The galactic federation is looking for us across every dimension"

    # Same dialogue with different punctuation should match >= 90%
    sim_match = transcript_text_similarity(text_1, text_2)
    assert sim_match >= 0.90

    # Completely different dialogue should be 0.0 or near 0
    sim_diff = transcript_text_similarity(text_1, text_3)
    assert sim_diff < 0.20

    # Timestamps are non-overlapping [10-30s] vs [50-70s], but dialogue text matches:
    overlaps, metric = candidate_overlaps_scene(
        10.0,
        30.0,
        50.0,
        70.0,
        threshold=0.40,
        cand_text=text_1,
        scene_text=text_2,
        text_threshold=0.50,
    )
    assert overlaps is True
    assert metric >= 0.50


def test_get_existing_scene_ranges_cross_project_candidates(tmp_path: Path) -> None:
    db = Database(tmp_path / "test_cross_cands.db")
    db.migrate()
    proj_repo = ProjectRepository(db)
    src_repo = SourceVideoRepository(db)
    run_repo = CandidateRunRepository(db)
    cand_repo = CandidateRepository(db)

    hash_val = "k" * 64
    # Project 1: Candidate selected
    p1 = proj_repo.create("Project One", str(tmp_path / "p1"))
    s1 = src_repo.register(p1.id, "ep.mp4", "/path/ep.mp4")
    src_repo.finalize_import(s1.id, sha256=hash_val, size_bytes=1000, storage_path="/path/ep.mp4")
    src_repo.set_status(s1.id, "validated")

    run1 = run_repo.create(
        project_id=p1.id,
        source_id=s1.id,
        source_sha256=hash_val,
        requirements={"count": 1},
        requirements_fingerprint="fp1",
    )
    cand1 = _make_candidate(
        "cand_p1",
        10.0,
        40.0,
        project_id=p1.id,
        source_id=s1.id,
        source_sha256=hash_val,
        run_id=run1["id"],
        status="selected",
    )
    cand_repo.insert_many([cand1])

    # Project 2: Same video, new candidate run
    p2 = proj_repo.create("Project Two", str(tmp_path / "p2"))
    s2 = src_repo.register(p2.id, "ep.mp4", "/path/ep2.mp4")
    src_repo.finalize_import(s2.id, sha256=hash_val, size_bytes=1000, storage_path="/path/ep2.mp4")
    src_repo.set_status(s2.id, "validated")

    # When querying existing scenes for Project 2 with include_ranked_candidates=True,
    # cand_p1 from Project 1 MUST be detected!
    existing = get_existing_scene_ranges(
        db,
        source_id=s2.id,
        source_sha256=hash_val,
        current_project_id=p2.id,
        include_ranked_candidates=True,
    )
    assert len(existing) == 1
    assert existing[0].candidate_id == "cand_p1"
    assert existing[0].project_id == p1.id

    # Running suppress_previously_created_candidates suppresses overlapping candidate in Project 2
    cand_p2 = _make_candidate(
        "cand_p2",
        12.0,
        42.0,
        project_id=p2.id,
        source_id=s2.id,
        source_sha256=hash_val,
        run_id="run_p2",
        status="scored",
    )
    cands_p2 = [cand_p2]
    suppressed = suppress_previously_created_candidates(cands_p2, existing, threshold=0.40)
    assert suppressed == 1
    assert cand_p2.status == "duplicate"
    assert "cand_p1" in (cand_p2.rejection_reason or "")


@pytest.mark.parametrize("voice_mode", ["narrated", "original_audio"])
def test_new_project_discovers_unused_moments_from_same_video(
    tmp_path: Path, voice_mode: str,
) -> None:
    """Ranked suggestions elsewhere cannot suppress uncreated scenes here."""
    from shorts_factory.pipeline.candidates import CandidateDeps, handle_deduplicate, handle_rank

    db = Database(tmp_path / "candidate-discovery.db")
    db.migrate()
    projects = ProjectRepository(db)
    sources = SourceVideoRepository(db)
    runs = CandidateRunRepository(db)
    candidates = CandidateRepository(db)
    shorts = ShortRepository(db)
    sha = "b" * 64

    def source_and_run(name: str):
        project = projects.create(name, str(tmp_path / name))
        source = sources.register(project.id, "episode.mp4", str(tmp_path / name / "episode.mp4"))
        sources.finalize_import(
            source.id, sha256=sha, size_bytes=100, storage_path=source.storage_path,
        )
        run = runs.create(project_id=project.id, source_id=source.id, source_sha256=sha,
                          requirements={"count": 2, "narration_preference": voice_mode},
                          requirements_fingerprint=name)
        return project, source, run

    old_project, old_source, old_run = source_and_run("old")
    first = _make_candidate("old-created", 10, 40, project_id=old_project.id,
                            source_id=old_source.id, source_sha256=sha,
                            run_id=old_run["id"], status="selected")
    unused = _make_candidate("old-unused", 80, 110, project_id=old_project.id,
                             source_id=old_source.id, source_sha256=sha,
                             run_id=old_run["id"], status="ranked")
    candidates.insert_many([first, unused])
    shorts.create(project_id=old_project.id, source_id=old_source.id,
                  candidate_id=first.candidate_id, run_id=old_run["id"], requirements={})

    new_project, new_source, new_run = source_and_run("new")
    created_overlap = _make_candidate("new-overlap", 10, 40, project_id=new_project.id,
                                      source_id=new_source.id, source_sha256=sha,
                                      run_id=new_run["id"])
    created_overlap.text = "The first scene already became a short"
    available = _make_candidate("new-available", 80, 110, project_id=new_project.id,
                                source_id=new_source.id, source_sha256=sha,
                                run_id=new_run["id"])
    available.text = "An entirely different encounter follows later"
    candidates.insert_many([created_overlap, available])
    deps = CandidateDeps(
        sources=sources, artifacts=MagicMock(), runs=runs, candidates=candidates,
        ai_jobs=MagicMock(), settings=Settings(_env_file=None, db_path=db.path),
    )
    queue = MagicMock()
    job = MagicMock()
    job.id = "dedup-job"
    job.input = {"run_id": new_run["id"], "pipeline": False}
    handle_deduplicate(job, queue, deps)
    assert candidates.get("new-overlap").status == "duplicate"
    assert candidates.get("new-available").status == "proposed"

    available = candidates.get("new-available")
    available.status = "scored"
    available.final_score = 0.9
    candidates.update(available)
    job.id = "rank-job"
    handle_rank(job, queue, deps)
    assert candidates.get("new-available").status == "selected"
    assert runs.get(new_run["id"])["counts"]["selected"] == 1


def test_api_review_approve_rejects_duplicate_scene_without_force(tmp_path: Path) -> None:
    settings = Settings(
        _env_file=None,
        db_path=tmp_path / "api_review_test.db",
        media_root=tmp_path / "media",
        temp_dir=tmp_path / "tmp",
    )
    app = create_app(settings)
    db = Database(settings.resolved_db_path())
    db.migrate()

    proj_repo = ProjectRepository(db)
    src_repo = SourceVideoRepository(db)
    run_repo = CandidateRunRepository(db)
    cand_repo = CandidateRepository(db)
    short_repo = ShortRepository(db)

    hash_shared = "r" * 64
    p = proj_repo.create("Review Test Project", str(tmp_path / "review_p"))
    s = src_repo.register(p.id, "ep.mp4", "/path/ep.mp4")
    src_repo.finalize_import(s.id, sha256=hash_shared, size_bytes=1000, storage_path="/path/ep.mp4")
    src_repo.set_status(s.id, "validated")
    run = run_repo.create(
        project_id=p.id,
        source_id=s.id,
        source_sha256=hash_shared,
        requirements={"count": 2},
        requirements_fingerprint="fp_review",
    )

    c1 = _make_candidate(
        "c_rev1",
        20.0,
        50.0,
        project_id=p.id,
        source_id=s.id,
        source_sha256=hash_shared,
        run_id=run["id"],
        status="selected",
    )
    c2 = _make_candidate(
        "c_rev2",
        22.0,
        52.0,
        project_id=p.id,
        source_id=s.id,
        source_sha256=hash_shared,
        run_id=run["id"],
        status="selected",
    )
    cand_repo.insert_many([c1, c2])

    sh1 = short_repo.create(
        project_id=p.id,
        source_id=s.id,
        candidate_id=c1.candidate_id,
        run_id=run["id"],
        requirements={},
    )
    sh2 = short_repo.create(
        project_id=p.id,
        source_id=s.id,
        candidate_id=c2.candidate_id,
        run_id=run["id"],
        requirements={},
    )

    # Mark both shorts as completed, and short 1 as approved
    with db.connect() as conn:
        conn.execute(
            "UPDATE shorts SET status = 'completed', "
            "meta_json = json_object('review', json_object('status', 'approved')) WHERE id = ?",
            (sh1["id"],),
        )
        conn.execute(
            "UPDATE shorts SET status = 'completed' WHERE id = ?",
            (sh2["id"],),
        )

    checklist_pass = {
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
    }

    with TestClient(app) as client:
        # Start review for short 2
        r_start = client.post(f"/shorts/{sh2['id']}/review/start", json={"reviewer": "qa-tester"})
        assert r_start.status_code == 200

        # Approving short 2 without force must be blocked with HTTP 409 Conflict
        r_app = client.post(
            f"/shorts/{sh2['id']}/review/approve",
            json={"checklist": checklist_pass, "reviewer": "qa-tester", "force": False},
        )
        assert r_app.status_code == 409
        detail = r_app.json()["detail"]
        assert "Duplicate content approval blocked" in detail
        assert sh1["id"] in detail

        # Approving with force=True must override and succeed
        r_force = client.post(
            f"/shorts/{sh2['id']}/review/approve",
            json={"checklist": checklist_pass, "reviewer": "qa-tester", "force": True},
        )
        assert r_force.status_code == 200
        assert r_force.json()["status"] == "approved"


def test_api_review_approve_rejects_matching_transcript_dialogue(tmp_path: Path) -> None:
    settings = Settings(
        _env_file=None,
        db_path=tmp_path / "api_transcript_review_test.db",
        media_root=tmp_path / "media",
        temp_dir=tmp_path / "tmp",
    )
    app = create_app(settings)
    db = Database(settings.resolved_db_path())
    db.migrate()

    proj_repo = ProjectRepository(db)
    src_repo = SourceVideoRepository(db)
    run_repo = CandidateRunRepository(db)
    cand_repo = CandidateRepository(db)
    short_repo = ShortRepository(db)

    hash_shared = "t" * 64
    p = proj_repo.create("Transcript Review Project", str(tmp_path / "trans_p"))
    s = src_repo.register(p.id, "ep.mp4", "/path/ep.mp4")
    src_repo.finalize_import(s.id, sha256=hash_shared, size_bytes=1000, storage_path="/path/ep.mp4")
    src_repo.set_status(s.id, "validated")
    run = run_repo.create(
        project_id=p.id,
        source_id=s.id,
        source_sha256=hash_shared,
        requirements={"count": 2},
        requirements_fingerprint="fp_trans",
    )

    # Completely different timestamps ([10-25s] vs [80-95s]), but matching verbatim dialogue
    dialogue_a = "Listen Morty we need to go to dimension C-137 immediately"
    dialogue_b = "Listen Morty, we need to go to dimension C-137 immediately!"
    c1 = _make_candidate(
        "c_trans1",
        10.0,
        25.0,
        project_id=p.id,
        source_id=s.id,
        source_sha256=hash_shared,
        run_id=run["id"],
        status="selected",
    )
    c1.text = dialogue_a
    c2 = _make_candidate(
        "c_trans2",
        80.0,
        95.0,
        project_id=p.id,
        source_id=s.id,
        source_sha256=hash_shared,
        run_id=run["id"],
        status="selected",
    )
    c2.text = dialogue_b
    cand_repo.insert_many([c1, c2])

    sh1 = short_repo.create(
        project_id=p.id,
        source_id=s.id,
        candidate_id=c1.candidate_id,
        run_id=run["id"],
        requirements={},
    )
    sh2 = short_repo.create(
        project_id=p.id,
        source_id=s.id,
        candidate_id=c2.candidate_id,
        run_id=run["id"],
        requirements={},
    )

    with db.connect() as conn:
        conn.execute(
            "UPDATE shorts SET status = 'completed', "
            "meta_json = json_object('review', json_object('status', 'approved')) WHERE id = ?",
            (sh1["id"],),
        )
        conn.execute(
            "UPDATE shorts SET status = 'completed' WHERE id = ?",
            (sh2["id"],),
        )

    checklist_pass = {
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
    }

    with TestClient(app) as client:
        client.post(f"/shorts/{sh2['id']}/review/start", json={"reviewer": "qa-tester"})
        # Approval without force must block due to matching dialogue transcript
        r_app = client.post(
            f"/shorts/{sh2['id']}/review/approve",
            json={"checklist": checklist_pass, "reviewer": "qa-tester", "force": False},
        )
        assert r_app.status_code == 409
        assert "Duplicate content approval blocked" in r_app.json()["detail"]


def test_autopilot_scanner_detects_already_processed_episode(tmp_path: Path) -> None:
    from shorts_factory.autopilot.model import AutopilotConfig, ShortTypeSelection
    from shorts_factory.autopilot.scanner import scan_episodes_directory

    db = Database(tmp_path / "scanner_test.db")
    db.migrate()
    proj_repo = ProjectRepository(db)
    src_repo = SourceVideoRepository(db)
    cand_repo = CandidateRepository(db)
    short_repo = ShortRepository(db)

    ep_dir = tmp_path / "episodes"
    ep_dir.mkdir()
    ep_file = ep_dir / "S01E01.mp4"
    ep_file.write_bytes(b"\x00" * 4096)

    hash_ep = "e" * 64
    p = proj_repo.create("Autopilot Scanner Project", str(tmp_path / "auto_p"))
    s = src_repo.register(p.id, ep_file.name, str(ep_file))
    src_repo.finalize_import(s.id, sha256=hash_ep, size_bytes=4096, storage_path=str(ep_file))
    src_repo.set_status(s.id, "validated")

    run_repo = CandidateRunRepository(db)
    run = run_repo.create(
        project_id=p.id,
        source_id=s.id,
        source_sha256=hash_ep,
        requirements={},
        requirements_fingerprint="fp_auto",
    )
    c1 = _make_candidate(
        "c_auto1",
        0.0,
        30.0,
        project_id=p.id,
        source_id=s.id,
        source_sha256=hash_ep,
        run_id=run["id"],
    )
    cand_repo.insert_many([c1])

    # Create completed short with short_type="hindi_recap"
    sh = short_repo.create(
        project_id=p.id,
        source_id=s.id,
        candidate_id=c1.candidate_id,
        run_id=run["id"],
        requirements={"short_type": "hindi_recap"},
    )
    with db.connect() as conn:
        conn.execute("UPDATE shorts SET status = 'completed' WHERE id = ?", (sh["id"],))

    cfg = AutopilotConfig(
        folder_path=str(ep_dir),
        short_types=ShortTypeSelection(
            enable_hindi_recap=True,
            enable_english_recap=False,
            enable_action_clips=False,
            enable_comedy_clips=False,
            enable_dialogue_punchlines=False,
        ),
    )

    class DummyFFmpeg:
        def probe(self, p: Any) -> Any:
            class DummyProbe:
                duration_s = 1200.0

                def to_dict(self) -> dict[str, Any]:
                    return {"format": {"duration": "1200.0"}}

            return DummyProbe()

    res = scan_episodes_directory(str(ep_dir), config=cfg, ffmpeg=DummyFFmpeg(), db=db)
    assert res.is_valid_dir is True
    assert len(res.episodes) == 1
    ep = res.episodes[0]
    assert ep.already_processed is True
    assert ep.status == "completed"
    assert "hindi_recap" in ep.existing_shorts_types
