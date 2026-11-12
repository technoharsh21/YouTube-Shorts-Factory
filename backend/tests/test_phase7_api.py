"""Phase 7 API endpoint tests.

Covers every review/versioning/approval endpoint, invalid-state 409, missing-
required-field 422, media 404 guards, and ShortResponse carrying review+version.
"""

from __future__ import annotations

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
    ShortRepository,
)
from shorts_factory.media.hashing import sha256_file
from shorts_factory.narration.model import (
    NarrationScript,
    NarrationSegment,
    count_words,
)

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(
        _env_file=None,
        app_env="test",
        db_path=tmp_path / "db" / "r7.db",
        media_root=tmp_path / "media",
        temp_dir=tmp_path / "tmp",
    )


@pytest.fixture
def client(settings: Settings) -> TestClient:
    with TestClient(create_app(settings)) as c:
        yield c


@pytest.fixture
def db(settings: Settings) -> Database:
    d = Database(settings.resolved_db_path())
    d.migrate()
    return d


@pytest.fixture
def project_id(db: Database, storage) -> str:
    from shorts_factory.db.repos import ProjectRepository

    p = ProjectRepository(db).create("phase7-api", storage_path="")
    storage.create_project_layout(p.id)
    return p.id


@pytest.fixture
def source_id(db: Database, project_id: str, storage,
              small_video: Path) -> str:
    from shorts_factory.db.repos import SourceVideoRepository

    sv = SourceVideoRepository(db)
    copied = storage.media_root / "sources" / small_video.name
    copied.parent.mkdir(parents=True, exist_ok=True)
    copied.write_bytes(small_video.read_bytes())
    s = sv.register(project_id, small_video.name, storage_path=str(copied),
                    media_info={"has_audio": True})
    return sv.finalize_import(
        s.id, sha256=sha256_file(copied),
        size_bytes=int(copied.stat().st_size),
        storage_path=str(copied)).id


@pytest.fixture
def candidate_id(db: Database, project_id: str, source_id: str) -> str:
    run = CandidateRunRepository(db).create(
        project_id=project_id, source_id=source_id,
        source_sha256="b" * 64, requirements={"count": 1},
        requirements_fingerprint="r_fp_r7",
    )
    cand = Candidate(
        candidate_id="cand-r7", run_id=run["id"],
        project_id=project_id, source_id=source_id, source_sha256="b" * 64,
        start_s=0.0, end_s=2.0, duration_s=2.0,
        transcript_segment_ids=["s1"], text="Test candidate.",
        generation_method="transcript_window", generation_config={},
        source_analysis_version={},
        created_at=datetime(2024, 1, 1, tzinfo=UTC),
        status="selected", final_score=0.8, rank=1,
    )
    CandidateRepository(db).insert_many([cand])
    return cand.candidate_id


PIPELINE_STAGES = ["narrating", "timing", "tts", "composing", "rendering",
                   "validating", "completed"]


@pytest.fixture
def completed_short(db: Database, project_id: str, source_id: str,
                    candidate_id: str) -> dict:
    """A short at status=completed (no review record yet — pre-Phase-7 shape)."""
    run = CandidateRunRepository(db).list_for_source(source_id)[0]
    short = ShortRepository(db).create(
        project_id=project_id, source_id=source_id,
        candidate_id=candidate_id, run_id=run["id"],
        requirements={"count": 1},
    )
    for stage in PIPELINE_STAGES:
        ShortRepository(db).set_status(short["id"], stage)
    return ShortRepository(db).get(short["id"])


# ---------------------------------------------------------------------------
# GET /shorts/{id}/review
# ---------------------------------------------------------------------------

def test_get_review_404_when_none(client: TestClient, completed_short: dict) -> None:
    r = client.get(f"/shorts/{completed_short['id']}/review")
    assert r.status_code == 404


def test_get_review_200_with_record(client: TestClient, db: Database,
                                    completed_short: dict) -> None:
    ShortRepository(db).set_stage_output(completed_short["id"], meta={
        "review": {
            "status": "reviewing", "reviewer": "alice",
            "created_at": "2024-01-01T00:00:00+00:00",
            "updated_at": "2024-01-01T00:00:00+00:00",
        }})
    r = client.get(f"/shorts/{completed_short['id']}/review")
    assert r.status_code == 200
    assert r.json()["status"] == "reviewing"


def test_get_review_404_unknown_short(client: TestClient) -> None:
    assert client.get("/shorts/does-not-exist/review").status_code == 404


# ---------------------------------------------------------------------------
# POST /shorts/{id}/review/start
# ---------------------------------------------------------------------------

def test_review_start_200(client: TestClient, completed_short: dict) -> None:
    r = client.post(
        f"/shorts/{completed_short['id']}/review/start",
        json={"reviewer": "bob"},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "reviewing"
    assert body["reviewer"] == "bob"


def test_review_start_409_when_not_completed(
    client: TestClient, db: Database, project_id: str, source_id: str,
    candidate_id: str,
) -> None:
    """Review actions require a completed short — an in-flight pipeline has
    no finished video to approve."""
    run = CandidateRunRepository(db).list_for_source(source_id)[0]
    short = ShortRepository(db).create(
        project_id=project_id, source_id=source_id,
        candidate_id=candidate_id, run_id=run["id"],
        requirements={"count": 1},
    )
    r = client.post(f"/shorts/{short['id']}/review/start", json={})
    assert r.status_code == 409
    assert "completed" in r.json()["detail"]


def test_review_action_unknown_short_404(client: TestClient) -> None:
    assert client.post("/shorts/nope/review/start", json={}).status_code == 404


def test_review_start_409_illegal_transition(client: TestClient,
                                             completed_short: dict) -> None:
    # Start twice.
    client.post(f"/shorts/{completed_short['id']}/review/start", json={})
    r = client.post(f"/shorts/{completed_short['id']}/review/start", json={})
    assert r.status_code == 409


# ---------------------------------------------------------------------------
# POST /shorts/{id}/review/approve
# ---------------------------------------------------------------------------

def _full_checklist() -> dict:
    return {
        "narration_clear": True,
        "narration_matches_moment": True,
        "hook_strong": True,
        "framing_ok": True,
        "audio_balanced": True,
        "no_render_errors": True,
        "duration_ok": True,
        "requirements_met": True,
        "captions_readable": True,
        "captions_safe_area": True,
        "thumbnail_ok": True,
    }


def test_approve_200_all_critical(
    client: TestClient, completed_short: dict
) -> None:
    client.post(f"/shorts/{completed_short['id']}/review/start", json={})
    r = client.post(
        f"/shorts/{completed_short['id']}/review/approve",
        json={"checklist": _full_checklist()},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "approved"
    assert body["approved_at"] is not None


def test_approve_409_missing_critical(client: TestClient, completed_short: dict) -> None:
    client.post(f"/shorts/{completed_short['id']}/review/start", json={})
    partial = {k: (k == "narration_clear") for k in _full_checklist()}
    r = client.post(
        f"/shorts/{completed_short['id']}/review/approve",
        json={"checklist": partial},
    )
    assert r.status_code == 409
    assert "critical" in r.json()["detail"]


def test_approve_409_not_yet_reviewing(client: TestClient, completed_short: dict) -> None:
    """Cannot approve from ready_for_review — must start first."""
    r = client.post(
        f"/shorts/{completed_short['id']}/review/approve",
        json={"checklist": _full_checklist()},
    )
    assert r.status_code == 409


# ---------------------------------------------------------------------------
# POST /shorts/{id}/review/reject
# ---------------------------------------------------------------------------

def test_reject_200(client: TestClient, completed_short: dict) -> None:
    client.post(f"/shorts/{completed_short['id']}/review/start", json={})
    r = client.post(
        f"/shorts/{completed_short['id']}/review/reject",
        json={"reason": "Audio is clipped."},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "rejected"
    assert body["reason"] == "Audio is clipped."


def test_reject_422_missing_reason(client: TestClient, completed_short: dict) -> None:
    """Schema enforces min_length=1 on reason → 422 before service runs."""
    client.post(f"/shorts/{completed_short['id']}/review/start", json={})
    r = client.post(
        f"/shorts/{completed_short['id']}/review/reject",
        json={"reason": ""},
    )
    assert r.status_code == 422


# ---------------------------------------------------------------------------
# POST /shorts/{id}/review/request-changes
# ---------------------------------------------------------------------------

def test_request_changes_200(client: TestClient, completed_short: dict) -> None:
    client.post(f"/shorts/{completed_short['id']}/review/start", json={})
    r = client.post(
        f"/shorts/{completed_short['id']}/review/request-changes",
        json={"requested_changes": "Rewrite the hook."},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "needs_changes"


def test_request_changes_422_missing(client: TestClient, completed_short: dict) -> None:
    client.post(f"/shorts/{completed_short['id']}/review/start", json={})
    r = client.post(
        f"/shorts/{completed_short['id']}/review/request-changes",
        json={"requested_changes": ""},
    )
    assert r.status_code == 422


# ---------------------------------------------------------------------------
# POST /shorts/{id}/review/notes
# ---------------------------------------------------------------------------

def test_notes_200_reviewing(client: TestClient, completed_short: dict) -> None:
    client.post(f"/shorts/{completed_short['id']}/review/start", json={})
    r = client.post(
        f"/shorts/{completed_short['id']}/review/notes",
        json={"notes": "The hook is solid but the ending drags."},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["notes"] == "The hook is solid but the ending drags."
    assert body["status"] == "reviewing"  # status unchanged


# ---------------------------------------------------------------------------
# GET /shorts/{id}/versions
# ---------------------------------------------------------------------------

def test_versions_200(client: TestClient, completed_short: dict,
                      db: Database) -> None:
    """GET /versions returns the whole lineage oldest→newest, typed."""
    short_repo = ShortRepository(db)
    v2 = short_repo.create_version(completed_short)
    for stage in PIPELINE_STAGES:      # v2 walks the same legal transitions
        short_repo.set_status(v2["id"], stage)

    r = client.get(f"/shorts/{completed_short['id']}/versions")
    assert r.status_code == 200
    bodies = r.json()
    assert [b["version"]["version_number"] for b in bodies] == [1, 2]
    assert bodies[1]["version"]["parent_short_id"] == completed_short["id"]
    assert bodies[1]["version"]["lineage"] == [completed_short["id"]]


# ---------------------------------------------------------------------------
# POST /shorts/{id}/regenerate
# ---------------------------------------------------------------------------

def test_regenerate_202(client: TestClient, completed_short: dict) -> None:
    r = client.post(
        f"/shorts/{completed_short['id']}/regenerate",
        json={"requested_changes": "Make the hook punchier."},
    )
    assert r.status_code == 202
    body = r.json()
    assert body["short"]["version"]["version_number"] == 2
    assert body["job"]["type"] == "direct"


# ---------------------------------------------------------------------------
# POST /shorts/{id}/edit-script
# ---------------------------------------------------------------------------

def _script_dump(texts: list[str], short: dict) -> dict:
    """A real NarrationScript dump for this short (extra=forbid means a
    hand-written dict is not good enough)."""
    return NarrationScript(
        script_id="narr_api", candidate_id=short["candidate_id"],
        project_id=short["project_id"], source_id=short["source_id"],
        language="en",
        segments=[
            NarrationSegment(segment_id=f"seg{i}", text=t, role="hook",
                             word_count=count_words(t))
            for i, t in enumerate(texts, start=1)
        ],
        full_text=" ".join(texts),
        word_count=sum(count_words(t) for t in texts),
        candidate_duration_s=2.0,
    ).model_dump(mode="json")


def test_edit_script_202(client: TestClient, completed_short: dict,
                         db: Database) -> None:
    ShortRepository(db).set_stage_output(
        completed_short["id"],
        narration=_script_dump(["Old hook."], completed_short))

    r = client.post(
        f"/shorts/{completed_short['id']}/edit-script",
        json={"segments": ["A brand new hook."]},
    )
    assert r.status_code == 202
    body = r.json()
    assert body["short"]["version"]["version_number"] == 2
    # Narrate is SKIPPED: the row is pre-seeded and the job starts at `time`.
    assert body["job"]["type"] == "time"
    assert body["short"]["status"] == "narrating"
    assert body["short"]["narration"]["segments"][0]["text"] == "A brand new hook."


def test_edit_script_409_no_narration(client: TestClient,
                                      completed_short: dict) -> None:
    r = client.post(
        f"/shorts/{completed_short['id']}/edit-script",
        json={"segments": ["New hook."]},
    )
    assert r.status_code == 409


def test_edit_script_422_wrong_segment_count(client: TestClient,
                                             completed_short: dict,
                                             db: Database) -> None:
    ShortRepository(db).set_stage_output(
        completed_short["id"],
        narration=_script_dump(["Seg one.", "Seg two."], completed_short))

    r = client.post(
        f"/shorts/{completed_short['id']}/edit-script",
        json={"segments": ["Only one."]},
    )
    assert r.status_code == 422


def test_edit_script_422_blank_segment(client: TestClient,
                                       completed_short: dict,
                                       db: Database) -> None:
    ShortRepository(db).set_stage_output(
        completed_short["id"],
        narration=_script_dump(["Seg one."], completed_short))

    r = client.post(
        f"/shorts/{completed_short['id']}/edit-script",
        json={"segments": ["   "]},
    )
    assert r.status_code == 422


# ---------------------------------------------------------------------------
# GET /shorts/{id}/publishable
# ---------------------------------------------------------------------------

def test_publishable_false_not_approved(client: TestClient, completed_short: dict) -> None:
    r = client.get(f"/shorts/{completed_short['id']}/publishable")
    assert r.status_code == 200
    body = r.json()
    assert body["publishable"] is False
    assert len(body["reasons"]) > 0


def test_publishable_false_rejected(client: TestClient, completed_short: dict) -> None:
    # Go to reject.
    client.post(f"/shorts/{completed_short['id']}/review/start", json={})
    client.post(
        f"/shorts/{completed_short['id']}/review/reject",
        json={"reason": "Bad quality."},
    )
    r = client.get(f"/shorts/{completed_short['id']}/publishable")
    assert r.json()["publishable"] is False


def test_publishable_false_approved_but_file_missing(
    client: TestClient, db: Database, completed_short: dict
) -> None:
    # Approved but output_path is None (no real file).
    ShortRepository(db).set_stage_output(
        completed_short["id"], meta={
            "review": {
                "status": "approved",
                "reviewer": "alice",
                "created_at": "2024-01-01T00:00:00+00:00",
                "updated_at": "2024-01-01T00:00:00+00:00",
                "approved_at": "2024-01-01T00:00:00+00:00",
            }
        })
    r = client.get(f"/shorts/{completed_short['id']}/publishable")
    assert r.json()["publishable"] is False
    assert any("not found" in re or "no output path" in re for re in r.json()["reasons"])


# ---------------------------------------------------------------------------
# POST /shorts/{id}/thumbnail — sidecar re-trigger (review action)
# ---------------------------------------------------------------------------

@pytest.fixture
def thumb_client(settings: Settings) -> TestClient:
    """Same DB, app run with thumbnails enabled (default is off)."""
    s = settings.model_copy(update={"thumbnails_enabled": True})
    with TestClient(create_app(s)) as c:
        yield c


def test_thumbnail_retrigger_409_when_disabled(
    client: TestClient, completed_short: dict
) -> None:
    r = client.post(f"/shorts/{completed_short['id']}/thumbnail")
    assert r.status_code == 409
    assert "disabled" in r.json()["detail"]


def test_thumbnail_retrigger_404_unknown(client: TestClient) -> None:
    assert client.post("/shorts/nope/thumbnail").status_code == 404


def test_thumbnail_retrigger_409_without_render(
    thumb_client: TestClient, completed_short: dict
) -> None:
    """No output_path yet → nothing to extract a frame from."""
    r = thumb_client.post(f"/shorts/{completed_short['id']}/thumbnail")
    assert r.status_code == 409
    assert "rendered" in r.json()["detail"]


def test_thumbnail_retrigger_202_and_duplicate_409(
    thumb_client: TestClient, db: Database, completed_short: dict
) -> None:
    ShortRepository(db).set_stage_output(
        completed_short["id"], output_path="/tmp/r7-rendered.mp4")
    r = thumb_client.post(f"/shorts/{completed_short['id']}/thumbnail")
    assert r.status_code == 202
    assert r.json()["type"] == "thumbnail"
    # Same idempotency key as the pipeline → never double-queued.
    r2 = thumb_client.post(f"/shorts/{completed_short['id']}/thumbnail")
    assert r2.status_code == 409
    assert "already exists" in r2.json()["detail"]


# ---------------------------------------------------------------------------
# Media 404 guards
# ---------------------------------------------------------------------------

def test_media_video_404_not_found(client: TestClient, completed_short: dict) -> None:
    r = client.get(f"/shorts/{completed_short['id']}/media/video")
    assert r.status_code == 404


def test_media_thumbnail_404_not_found(client: TestClient, completed_short: dict) -> None:
    r = client.get(f"/shorts/{completed_short['id']}/media/thumbnail")
    assert r.status_code == 404


def test_media_thumbnail_download(
    client: TestClient, db: Database, settings: Settings, completed_short: dict,
) -> None:
    thumbnail = settings.resolved_media_root() / "test-thumbnail.jpg"
    thumbnail.parent.mkdir(parents=True, exist_ok=True)
    thumbnail.write_bytes(b"\xff\xd8thumbnail\xff\xd9")
    ShortRepository(db).set_stage_output(
        completed_short["id"], meta={"thumbnail": {"path": str(thumbnail)}})

    response = client.get(
        f"/shorts/{completed_short['id']}/media/thumbnail?download=1")

    assert response.status_code == 200
    assert response.headers["content-disposition"] == (
        f'attachment; filename="short-{completed_short["id"]}-thumbnail.jpg"'
    )


def test_media_video_404_outside_root(client: TestClient, db: Database,
                                      completed_short: dict) -> None:
    """Path traversal attempt is an honest 404, not served."""
    ShortRepository(db).set_stage_output(
        completed_short["id"], output_path="/etc/passwd")
    r = client.get(f"/shorts/{completed_short['id']}/media/video")
    assert r.status_code == 404


# ---------------------------------------------------------------------------
# ShortResponse carries review + version
# ---------------------------------------------------------------------------

def test_short_response_has_version(
    client: TestClient, completed_short: dict
) -> None:
    r = client.get(f"/shorts/{completed_short['id']}")
    assert r.status_code == 200
    body = r.json()
    assert "version" in body
    assert body["version"]["version_number"] == 1
    assert body["version"]["parent_short_id"] is None
    assert body["version"]["lineage"] == []


def test_short_list_includes_review_and_version(
    client: TestClient, completed_short: dict, project_id: str
) -> None:
    client.post(f"/shorts/{completed_short['id']}/review/start",
                json={"reviewer": "carol"})
    r = client.get("/shorts/", params={"project_id": project_id})
    assert r.status_code == 200
    row = next(b for b in r.json() if b["id"] == completed_short["id"])
    assert row["review"]["status"] == "reviewing"
    assert row["review"]["reviewer"] == "carol"
    assert row["version"]["version_number"] == 1
