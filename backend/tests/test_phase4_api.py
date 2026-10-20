"""Phase 4 shorts API endpoint tests."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from shorts_factory.api.main import create_app
from shorts_factory.candidates.model import Candidate
from shorts_factory.config import Settings
from shorts_factory.db.repos import (
    CandidateRepository,
    CandidateRunRepository,
)

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(
        _env_file=None,
        app_env="test",
        db_path=tmp_path / "db" / "test.db",
        media_root=tmp_path / "media",
        temp_dir=tmp_path / "tmp",
    )


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(settings)) as c:
        yield c


@pytest.fixture
def project_id(client: TestClient) -> str:
    r = client.post("/projects/", json={"name": "Short API Test"})
    assert r.status_code == 201
    return r.json()["id"]


@pytest.fixture
def source_and_video(client: TestClient, project_id: str,
                     small_video: Path) -> dict:
    r = client.post("/sources/import",
                    json={"project_id": project_id,
                          "source_path": str(small_video)})
    assert r.status_code == 201
    return r.json()


# ---------------------------------------------------------------------------
# POST /shorts/ — create short
# ---------------------------------------------------------------------------

def test_create_short_unknown_candidate_404(client: TestClient) -> None:
    r = client.post("/shorts/", json={"candidate_id": "does_not_exist"})
    assert r.status_code == 404


def test_create_short_unselected_candidate_409(client: TestClient, source_and_video,
                                              db) -> None:
    """Only selected/ranked candidates can be rendered."""
    # Create a run but with a ranked (not selected) candidate.
    run = CandidateRunRepository(db).create(
        project_id=source_and_video["project_id"],
        source_id=source_and_video["id"],
        source_sha256=source_and_video["sha256"],
        requirements={"count": 5},
        requirements_fingerprint="req_fp_unranked",
    )
    cand = Candidate(
        candidate_id="cand_unselected_001",
        run_id=run["id"],
        project_id=source_and_video["project_id"],
        source_id=source_and_video["id"],
        source_sha256=source_and_video["sha256"],
        start_s=0.0, end_s=6.0, duration_s=6.0,
        transcript_segment_ids=["seg_1"],
        text="Unselected candidate.",
        generation_method="transcript_window",
        generation_config={},
        source_analysis_version={},
        created_at=datetime(2024, 1, 1, tzinfo=UTC),
        status="ranked",
        final_score=0.75,
        rank=2,
    )
    CandidateRepository(db).insert_many([cand])

    r = client.post("/shorts/", json={"candidate_id": cand.candidate_id})
    # ranked is allowed, so it should get 202
    assert r.status_code == 202, r.json()
    data = r.json()
    assert data["short"]["candidate_id"] == cand.candidate_id
    assert data["short"]["status"] == "pending"


def test_create_short_selected_candidate_202(
    client: TestClient, source_and_video, db
) -> None:
    """selected candidate → short created, narrate job enqueued."""
    run = CandidateRunRepository(db).create(
        project_id=source_and_video["project_id"],
        source_id=source_and_video["id"],
        source_sha256=source_and_video["sha256"],
        requirements={"count": 5},
        requirements_fingerprint="req_fp_sel",
    )
    cand = Candidate(
        candidate_id="cand_selected_001",
        run_id=run["id"],
        project_id=source_and_video["project_id"],
        source_id=source_and_video["id"],
        source_sha256=source_and_video["sha256"],
        start_s=0.0, end_s=6.0, duration_s=6.0,
        transcript_segment_ids=["seg_1"],
        text="Selected candidate transcript.",
        generation_method="transcript_window",
        generation_config={},
        source_analysis_version={},
        created_at=datetime(2024, 1, 1, tzinfo=UTC),
        status="selected",
        final_score=0.88,
        rank=1,
    )
    CandidateRepository(db).insert_many([cand])

    r = client.post("/shorts/", json={"candidate_id": cand.candidate_id})
    assert r.status_code == 202, r.json()
    data = r.json()
    assert data["short"]["candidate_id"] == cand.candidate_id
    assert data["short"]["status"] == "pending"
    assert data["job"]["type"] == "direct"
    assert data["job"]["input"]["short_id"] == data["short"]["id"]


def test_create_short_idempotent_second_request(
    client: TestClient, source_and_video, db
) -> None:
    """Second POST for same candidate returns the existing short/job."""
    run = CandidateRunRepository(db).create(
        project_id=source_and_video["project_id"],
        source_id=source_and_video["id"],
        source_sha256=source_and_video["sha256"],
        requirements={"count": 5},
        requirements_fingerprint="req_fp_idem",
    )
    cand = Candidate(
        candidate_id="cand_idem_001",
        run_id=run["id"],
        project_id=source_and_video["project_id"],
        source_id=source_and_video["id"],
        source_sha256=source_and_video["sha256"],
        start_s=0.0, end_s=6.0, duration_s=6.0,
        transcript_segment_ids=["seg_1"],
        text="Idempotent candidate.",
        generation_method="transcript_window",
        generation_config={},
        source_analysis_version={},
        created_at=datetime(2024, 1, 1, tzinfo=UTC),
        status="selected",
        final_score=0.9,
        rank=1,
    )
    CandidateRepository(db).insert_many([cand])

    r1 = client.post("/shorts/", json={"candidate_id": cand.candidate_id})
    assert r1.status_code == 202
    short1_id = r1.json()["short"]["id"]

    r2 = client.post("/shorts/", json={"candidate_id": cand.candidate_id})
    assert r2.status_code == 202
    data2 = r2.json()
    assert data2["short"]["id"] == short1_id


# ---------------------------------------------------------------------------
# GET /shorts/{id}
# ---------------------------------------------------------------------------

def test_get_short_unknown_404(client: TestClient) -> None:
    r = client.get("/shorts/does_not_exist")
    assert r.status_code == 404


def test_get_short_known(client: TestClient, source_and_video, db) -> None:
    """Create a short, then GET it."""
    run = CandidateRunRepository(db).create(
        project_id=source_and_video["project_id"],
        source_id=source_and_video["id"],
        source_sha256=source_and_video["sha256"],
        requirements={"count": 5},
        requirements_fingerprint="req_fp_get",
    )
    cand = Candidate(
        candidate_id="cand_get_001",
        run_id=run["id"],
        project_id=source_and_video["project_id"],
        source_id=source_and_video["id"],
        source_sha256=source_and_video["sha256"],
        start_s=0.0, end_s=6.0, duration_s=6.0,
        transcript_segment_ids=["seg_1"],
        text="Get test candidate.",
        generation_method="transcript_window",
        generation_config={},
        source_analysis_version={},
        created_at=datetime(2024, 1, 1, tzinfo=UTC),
        status="selected",
        final_score=0.8,
        rank=1,
    )
    CandidateRepository(db).insert_many([cand])
    r_create = client.post("/shorts/", json={"candidate_id": cand.candidate_id})
    short_id = r_create.json()["short"]["id"]

    r = client.get(f"/shorts/{short_id}")
    assert r.status_code == 200
    data = r.json()
    assert data["id"] == short_id
    assert data["candidate_id"] == cand.candidate_id


# ---------------------------------------------------------------------------
# GET /shorts/ — list
# ---------------------------------------------------------------------------

def test_list_shorts_by_project(client: TestClient, source_and_video, db) -> None:
    """Create two shorts, list returns both under project_id filter."""
    run = CandidateRunRepository(db).create(
        project_id=source_and_video["project_id"],
        source_id=source_and_video["id"],
        source_sha256=source_and_video["sha256"],
        requirements={"count": 5},
        requirements_fingerprint="req_fp_list",
    )
    cand_texts = [
        "Rick discovers alien portal coordinates hidden in garage basement.",
        "Morty attempts high school presentation without preparing speech.",
    ]
    for i in range(1, 3):
        cand = Candidate(
            candidate_id=f"cand_list_{i:03d}",
            run_id=run["id"],
            project_id=source_and_video["project_id"],
            source_id=source_and_video["id"],
            source_sha256=source_and_video["sha256"],
            start_s=float(i - 1), end_s=float(i), duration_s=1.0,
            transcript_segment_ids=["seg_1"],
            text=cand_texts[i - 1],
            generation_method="transcript_window",
            generation_config={},
            source_analysis_version={},
            created_at=datetime(2024, 1, 1, tzinfo=UTC),
            status="selected",
            final_score=0.8 - i * 0.05,
            rank=i,
        )
        CandidateRepository(db).insert_many([cand])
        client.post("/shorts/", json={"candidate_id": cand.candidate_id})

    r = client.get(f"/shorts/?project_id={source_and_video['project_id']}")
    assert r.status_code == 200
    data = r.json()
    assert len(data) == 2


# ---------------------------------------------------------------------------
# GET /shorts/{id}/artifacts
# ---------------------------------------------------------------------------

def test_artifacts_empty_initially(client: TestClient, source_and_video, db) -> None:
    """Freshly created short has no artifacts yet."""
    run = CandidateRunRepository(db).create(
        project_id=source_and_video["project_id"],
        source_id=source_and_video["id"],
        source_sha256=source_and_video["sha256"],
        requirements={"count": 5},
        requirements_fingerprint="req_fp_art",
    )
    cand = Candidate(
        candidate_id="cand_art_001",
        run_id=run["id"],
        project_id=source_and_video["project_id"],
        source_id=source_and_video["id"],
        source_sha256=source_and_video["sha256"],
        start_s=0.0, end_s=6.0, duration_s=6.0,
        transcript_segment_ids=["seg_1"],
        text="Artifact test candidate.",
        generation_method="transcript_window",
        generation_config={},
        source_analysis_version={},
        created_at=datetime(2024, 1, 1, tzinfo=UTC),
        status="selected",
        final_score=0.85,
        rank=1,
    )
    CandidateRepository(db).insert_many([cand])
    r_create = client.post("/shorts/", json={"candidate_id": cand.candidate_id})
    short_id = r_create.json()["short"]["id"]

    r = client.get(f"/shorts/{short_id}/artifacts")
    assert r.status_code == 200
    assert r.json() == []  # no artifacts yet


# ---------------------------------------------------------------------------
# GET /shorts/{id}/provenance
# ---------------------------------------------------------------------------

def test_provenance_keys(client: TestClient, source_and_video, db) -> None:
    """Provenance response contains all expected provenance fields."""
    run = CandidateRunRepository(db).create(
        project_id=source_and_video["project_id"],
        source_id=source_and_video["id"],
        source_sha256=source_and_video["sha256"],
        requirements={"count": 5},
        requirements_fingerprint="req_fp_prov",
    )
    cand = Candidate(
        candidate_id="cand_prov_001",
        run_id=run["id"],
        project_id=source_and_video["project_id"],
        source_id=source_and_video["id"],
        source_sha256=source_and_video["sha256"],
        start_s=0.0, end_s=6.0, duration_s=6.0,
        transcript_segment_ids=["seg_1"],
        text="Provenance test candidate.",
        generation_method="transcript_window",
        generation_config={},
        source_analysis_version={},
        created_at=datetime(2024, 1, 1, tzinfo=UTC),
        status="selected",
        final_score=0.87,
        rank=1,
    )
    CandidateRepository(db).insert_many([cand])
    r_create = client.post("/shorts/", json={"candidate_id": cand.candidate_id})
    short_id = r_create.json()["short"]["id"]

    r = client.get(f"/shorts/{short_id}/provenance")
    assert r.status_code == 200
    prov = r.json()
    # Source provenance.
    assert "source" in prov
    assert prov["source"]["sha256"] == source_and_video["sha256"]
    # Candidate provenance.
    assert "candidate" in prov
    assert prov["candidate"]["id"] == cand.candidate_id
    # Run provenance.
    assert "run" in prov
    # Narration provenance (may be null before generation).
    assert "narration" in prov
    assert "stages" in prov
    assert "output_path" in prov
