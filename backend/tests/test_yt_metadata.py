"""AI metadata + real-YouTube-config tests.

Covers: the metadata generator (clamping, retries, refusal to invent),
the worker-side ``metadata`` handler (approval gate, error persistence),
the metadata API (generate gate, duplicate guard, human edit + persistence,
upload defaults from stored metadata), the approval-time enqueue hook,
``client_mode`` honesty in /youtube/status, and OAuth failure surfaces on
the REAL Google client HTTP layer (network mocked, code under test is the
production client — never the fake).
"""

from __future__ import annotations

import io
import json
import urllib.error
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from shorts_factory.ai.metadata import (
    DESCRIPTION_MAX,
    TAG_MAX_LEN,
    TAGS_MAX_COUNT,
    TITLE_MAX,
    MetadataGenerationError,
    draft_to_meta,
    generate_metadata,
)
from shorts_factory.ai.providers import ProviderError
from shorts_factory.api.main import create_app
from shorts_factory.config import Settings
from shorts_factory.db.database import Database
from shorts_factory.db.repos import (
    AiJobRepository,
    ArtifactRepository,
    CandidateRepository,
    CandidateRunRepository,
    ProjectRepository,
    ShortRepository,
    SourceVideoRepository,
)
from shorts_factory.media.ffmpeg import FFmpegService
from shorts_factory.narration.model import NarrationScript, NarrationSegment
from shorts_factory.pipeline.shorts import ShortDeps, _h_metadata
from shorts_factory.storage.layout import StorageLayout
from shorts_factory.youtube import oauth
from shorts_factory.youtube.client import GoogleYouTubeClient
from shorts_factory.youtube.errors import YouTubeApiError

# ---------------------------------------------------------------------------
# Fake provider
# ---------------------------------------------------------------------------


class FakeProvider:
    """Scripted LLMProvider. Pops one canned response per complete()."""

    name = "fake-qwen"

    def __init__(self, responses: list[str] | None = None,
                 error: Exception | None = None) -> None:
        self.responses = list(responses or [])
        self.error = error
        self.calls: list[tuple[str, str]] = []

    def complete(self, system: str, user: str) -> str:
        self.calls.append((system, user))
        if self.error is not None:
            raise self.error
        if not self.responses:
            raise AssertionError("FakeProvider ran out of responses")
        return self.responses.pop(0)


def _gen_payload(**overrides: Any) -> str:
    base: dict[str, Any] = {
        "title": "The Moment Everything Changed",
        "description": "A short breakdown of the clip.",
        "tags": ["clip", "analysis"],
    }
    base.update(overrides)
    return json.dumps(base)


def _gen_kwargs(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "language": "en",
        "tone": "energetic",
        "duration_s": 6.0,
        "narration_text": "This moment holds your attention. The payoff lands.",
        "transcript_text": "original speakers make their point here",
    }
    base.update(overrides)
    return base


# ---------------------------------------------------------------------------
# Generator unit tests
# ---------------------------------------------------------------------------


def test_generate_success_with_provenance() -> None:
    provider = FakeProvider([_gen_payload()])
    draft = generate_metadata(provider, provider_model="qwen-test",
                              **_gen_kwargs())
    assert draft.title == "The Moment Everything Changed"
    assert draft.description == "A short breakdown of the clip."
    assert draft.tags == ("clip", "analysis")
    assert draft.provider == "fake-qwen"
    assert draft.model == "qwen-test"
    assert draft.prompt_id == "youtube-metadata-generate"
    assert draft.prompt_version == 1
    # Content basis: the model only ever sees the short's own text.
    _, user = provider.calls[0]
    assert "This moment holds your attention" in user


def test_generate_clamps_title_and_cleans_tags() -> None:
    long_title = "  word  " * 40  # collapses + truncates
    messy = ["AI", "ai", "  Clip. ", "x" * (TAG_MAX_LEN + 1), "",
             "short-form"]
    provider = FakeProvider([_gen_payload(title=long_title, tags=messy)])
    draft = generate_metadata(provider, **_gen_kwargs())
    assert len(draft.title) <= TITLE_MAX
    assert "  " not in draft.title
    assert draft.tags == ("ai", "clip", "short-form")  # dedup, lower, no >30


def test_generate_rejects_empty_narration_without_calling_provider() -> None:
    provider = FakeProvider([_gen_payload()])
    with pytest.raises(MetadataGenerationError, match="refusing to invent"):
        generate_metadata(provider, **_gen_kwargs(narration_text="   "))
    assert provider.calls == []


def test_generate_retries_then_fails_never_fabricates() -> None:
    provider = FakeProvider(["not json at all"] * 3)
    with pytest.raises(MetadataGenerationError, match="after retries"):
        generate_metadata(provider, max_retries=2, **_gen_kwargs())
    assert len(provider.calls) == 3  # initial + 2 retries


def test_generate_provider_error_becomes_generation_error() -> None:
    provider = FakeProvider(error=ProviderError("gateway down"))
    with pytest.raises(MetadataGenerationError, match="gateway down"):
        generate_metadata(provider, max_retries=1, **_gen_kwargs())


def test_draft_to_meta_shape() -> None:
    provider = FakeProvider([_gen_payload()])
    draft = generate_metadata(provider, **_gen_kwargs())
    meta = draft_to_meta(draft, at="2024-01-01T00:00:00+00:00")
    assert meta["title"] == draft.title
    assert meta["tags"] == list(draft.tags)
    prov = meta["metadata"]
    assert prov["state"] == "generated"
    assert prov["error"] is None
    assert prov["at"] == "2024-01-01T00:00:00+00:00"


# ---------------------------------------------------------------------------
# Worker handler tests (real DB rows, mocked job/queue)
# ---------------------------------------------------------------------------


def make_deps(db: Database, storage: Any, settings: Settings) -> ShortDeps:
    return ShortDeps(
        sources=SourceVideoRepository(db),
        artifacts=ArtifactRepository(db),
        runs=CandidateRunRepository(db),
        candidates=CandidateRepository(db),
        shorts=ShortRepository(db),
        ai_jobs=AiJobRepository(db),
        storage=storage,
        settings=settings,
        media=FFmpegService(),
    )


@pytest.fixture
def world(db: Database, storage: StorageLayout,
                  settings: Settings) -> dict:
    """Project → source → selected candidate → short, unreviewed."""
    from shorts_factory.candidates.model import Candidate

    project = ProjectRepository(db).create("meta-test", storage_path="")
    source = SourceVideoRepository(db).register(
        project.id, "v.mp4", storage_path="/nonexistent/v.mp4",
        media_info={"has_audio": True})
    run = CandidateRunRepository(db).create(
        project_id=project.id, source_id=source.id, source_sha256="a" * 64,
        requirements={"count": 1}, requirements_fingerprint="meta_fp")
    cand = Candidate(
        candidate_id="cand-meta", run_id=run["id"], project_id=project.id,
        source_id=source.id, source_sha256="a" * 64, start_s=0.0, end_s=6.0,
        duration_s=6.0, transcript_segment_ids=["s1"],
        text="the original transcript excerpt",
        generation_method="transcript_window", generation_config={},
        source_analysis_version={},
        created_at=datetime(2024, 1, 1, tzinfo=UTC),
        status="selected", final_score=0.9, rank=1)
    CandidateRepository(db).insert_many([cand])
    short = ShortRepository(db).create(
        project_id=project.id, source_id=source.id,
        candidate_id=cand.candidate_id, run_id=run["id"],
        requirements={"count": 1})
    return {"db": db, "settings": settings, "short": short,
            "shorts": ShortRepository(db), "storage": storage}


def _approve_world(world: dict, *, narration: bool = True) -> str:
    short_id = world["short"]["id"]
    meta: dict[str, Any] = {"review": {
        "status": "approved", "reviewer": "alice",
        "created_at": "2024-01-01T00:00:00+00:00",
        "updated_at": "2024-01-01T00:00:00+00:00",
        "approved_at": "2024-01-01T00:00:00+00:00"}}
    world["shorts"].set_stage_output(short_id, meta=meta)
    if narration:
        script = NarrationScript(
            script_id="narr_m1", candidate_id="cand-meta",
            project_id=world["short"]["project_id"],
            source_id=world["short"]["source_id"], language="en",
            narration_disabled=False,
            segments=[NarrationSegment(
                segment_id="s1", text="The hook line.", role="hook",
                relative_start_s=0.0, relative_end_s=5.5, word_count=3)],
            estimated_duration_s=6.0, candidate_duration_s=6.0,
            origin="generated", words_per_minute=150.0)
        payload = script.model_dump(mode="json")
        payload["full_text"] = " ".join(s["text"] for s in payload["segments"])
        payload["tone"] = "energetic"
        world["shorts"].set_stage_output(short_id, narration=payload)
    return short_id


def _run_handler(world: dict, short_id: str,
                 ai_provider: str = "mock") -> tuple[MagicMock, Any, Any]:
    settings = world["settings"].model_copy(
        update={"ai_provider": ai_provider, "ai_model": "qwen-test"})
    deps = make_deps(world["db"], world["storage"], settings)
    job = MagicMock()
    job.id = "job-meta"
    job.input = {"short_id": short_id}
    queue = MagicMock()
    queue.is_cancelled.return_value = False
    return queue, deps, job


def test_handler_generates_and_persists(
    world: dict, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from shorts_factory.pipeline import shorts as shorts_mod

    short_id = _approve_world(world)
    monkeypatch.setattr(shorts_mod, "make_provider",
                        lambda *a, **k: FakeProvider([_gen_payload()]))
    queue, deps, job = _run_handler(world, short_id)
    _h_metadata(job, queue, deps)
    queue.fail.assert_not_called()
    queue.complete.assert_called_once()
    stored = world["shorts"].get(short_id)
    assert stored["meta"]["title"] == "The Moment Everything Changed"
    assert stored["meta"]["metadata"]["state"] == "generated"
    assert stored["meta"]["metadata"]["provider"] == "fake-qwen"


def test_handler_refuses_unapproved(world: dict) -> None:
    short_id = _approve_world(world)
    # Wipe the approval: fresh short without review meta.
    other = ShortRepository(world["db"]).create(
        project_id=world["short"]["project_id"],
        source_id=world["short"]["source_id"],
        candidate_id="cand-meta",
        run_id=world["short"]["run_id"], requirements={"count": 1})
    queue, deps, job = _run_handler(world, other["id"])
    _h_metadata(job, queue, deps)
    assert short_id == world["short"]["id"]  # sanity: we ran the OTHER short
    reason = queue.fail.call_args[0][1]
    assert "not approved" in reason
    queue.complete.assert_not_called()


def test_handler_refuses_no_narration(world: dict) -> None:
    short_id = _approve_world(world, narration=False)
    queue, deps, job = _run_handler(world, short_id)
    _h_metadata(job, queue, deps)
    reason = queue.fail.call_args[0][1]
    assert "no narration" in reason


def test_handler_no_provider_fails(world: dict) -> None:
    short_id = _approve_world(world)
    queue, deps, job = _run_handler(world, short_id,
                                    ai_provider="none")
    _h_metadata(job, queue, deps)
    reason = queue.fail.call_args[0][1]
    assert "unavailable" in reason


def test_handler_records_error_never_fabricates(
    world: dict, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from shorts_factory.pipeline import shorts as shorts_mod

    short_id = _approve_world(world)
    monkeypatch.setattr(shorts_mod, "make_provider",
                        lambda *a, **k: FakeProvider(["garbage"] * 3))
    queue, deps, job = _run_handler(world, short_id)
    _h_metadata(job, queue, deps)
    queue.fail.assert_called_once()
    stored = world["shorts"].get(short_id)
    prov = stored["meta"]["metadata"]
    assert prov["state"] == "error"
    assert "after retries" in prov["error"]
    assert "title" not in stored["meta"] or not stored["meta"]["title"]


# ---------------------------------------------------------------------------
# API tests
# ---------------------------------------------------------------------------

PIPELINE_STAGES = [
    "narrating", "timing", "tts", "composing", "rendering", "validating",
    "completed",
]


def _api_settings(tmp_path: Path, ai_provider: str) -> Settings:
    return Settings(
        _env_file=None, app_env="test",
        db_path=tmp_path / "db" / "metaapi.db",
        media_root=tmp_path / "media", temp_dir=tmp_path / "tmp",
        ai_provider=ai_provider, yt_client="fake",
        yt_web_url="http://localhost:3000")


def _api_env(tmp_path: Path, ai_provider: str):  # noqa: ANN202
    """Fresh API stack (own DB/media under tmp_path) + completed short."""
    settings = _api_settings(tmp_path, ai_provider)
    db = Database(settings.resolved_db_path())
    db.migrate()
    from shorts_factory.storage.layout import StorageLayout

    storage = StorageLayout(settings.resolved_media_root(),
                            settings.resolved_temp_dir())
    storage.ensure_root()
    with TestClient(create_app(settings)) as client:
        project = ProjectRepository(db).create("meta-api", storage_path="")
        storage.create_project_layout(project.id)
        source = SourceVideoRepository(db).register(
            project.id, "v.mp4", storage_path="/nonexistent/v.mp4",
            media_info={"has_audio": True})
        run = CandidateRunRepository(db).create(
            project_id=project.id, source_id=source.id,
            source_sha256="b" * 64, requirements={"count": 1},
            requirements_fingerprint="meta_api_fp")
        from shorts_factory.candidates.model import Candidate

        cand = Candidate(
            candidate_id="cand-meta-api", run_id=run["id"],
            project_id=project.id, source_id=source.id,
            source_sha256="b" * 64, start_s=0.0, end_s=2.0, duration_s=2.0,
            transcript_segment_ids=["s1"], text="Test transcript.",
            generation_method="transcript_window", generation_config={},
            source_analysis_version={},
            created_at=datetime(2024, 1, 1, tzinfo=UTC),
            status="selected", final_score=0.8, rank=1)
        CandidateRepository(db).insert_many([cand])
        short = ShortRepository(db).create(
            project_id=project.id, source_id=source.id,
            candidate_id=cand.candidate_id, run_id=run["id"],
            requirements={"count": 1})
        for stage in PIPELINE_STAGES:
            ShortRepository(db).set_status(short["id"], stage)
        yield {"client": client, "db": db, "short": short,
               "settings": settings, "storage": storage}


@pytest.fixture
def api(tmp_path: Path) -> dict:
    """API stack with a configured (mock) AI provider."""
    yield from _api_env(tmp_path / "mock", "mock")


@pytest.fixture
def api_noai(tmp_path: Path) -> dict:
    """API stack with ai_provider=none — generation must be refused."""
    yield from _api_env(tmp_path / "noai", "none")


def _approve_via_api(env: dict) -> None:
    short_id = env["short"]["id"]
    client: TestClient = env["client"]
    r = client.post(f"/shorts/{short_id}/review/start", json={})
    assert r.status_code == 200, r.text
    checklist = {k: True for k in (
        "narration_clear", "narration_matches_moment", "hook_strong",
        "framing_ok", "audio_balanced", "no_render_errors", "duration_ok",
        "requirements_met", "captions_readable", "captions_safe_area",
        "thumbnail_ok")}
    r = client.post(f"/shorts/{short_id}/review/approve",
                    json={"checklist": checklist})
    assert r.status_code == 200, r.text


def test_get_metadata_none_state(api: dict) -> None:
    r = api["client"].get(f"/shorts/{api['short']['id']}/metadata")
    assert r.status_code == 200
    assert r.json()["state"] == "none"
    assert r.json()["title"] is None


def test_generate_409_when_not_approved(api: dict) -> None:
    r = api["client"].post(f"/shorts/{api['short']['id']}/metadata/generate")
    assert r.status_code == 409
    assert "approved" in r.json()["detail"]


def test_generate_409_when_no_provider(api_noai: dict) -> None:
    """Gate is server-side on settings — approval alone is not enough."""
    _approve_via_api(api_noai)
    r = api_noai["client"].post(
        f"/shorts/{api_noai['short']['id']}/metadata/generate")
    assert r.status_code == 409
    assert "provider" in r.json()["detail"]


def test_generate_queues_and_blocks_duplicates(api: dict) -> None:
    _approve_via_api(api)
    short_id = api["short"]["id"]

    # The approval hook already queued a generation — a manual request
    # while that job is active is a duplicate, not a second provider call.
    held = api["client"].post(f"/shorts/{short_id}/metadata/generate")
    assert held.status_code == 409

    # Free the idempotency key the way a finished job would.
    with api["db"].connect() as conn:
        conn.execute(
            "UPDATE jobs SET status='CANCELLED' WHERE idempotency_key=?",
            (f"metadata:{short_id}",))
        conn.commit()

    r = api["client"].post(f"/shorts/{short_id}/metadata/generate")
    assert r.status_code == 202
    body = r.json()
    assert body["state"] == "queued"

    dup = api["client"].post(f"/shorts/{short_id}/metadata/generate")
    assert dup.status_code == 409

    # Exactly one active job, keyed for this short.
    with api["db"].connect() as conn:
        rows = conn.execute(
            "SELECT id FROM jobs WHERE idempotency_key=? AND status NOT IN"
            " ('COMPLETED','FAILED','CANCELLED')",
            (f"metadata:{short_id}",)).fetchall()
    assert len(rows) == 1

    got = api["client"].get(f"/shorts/{short_id}/metadata").json()
    assert got["state"] == "queued"
    assert got["job_state"] == "pending"


def test_approval_hook_enqueues_metadata(api: dict) -> None:
    """Approval itself queues the draft — reviewer finds it waiting."""
    _approve_via_api(api)
    got = api["client"].get(
        f"/shorts/{api['short']['id']}/metadata").json()
    assert got["state"] == "queued"
    assert got["job_state"] == "pending"


def test_approval_hook_skipped_without_provider(api_noai: dict) -> None:
    """ai_provider=none → approval must NOT queue a doomed job."""
    _approve_via_api(api_noai)
    got = api_noai["client"].get(
        f"/shorts/{api_noai['short']['id']}/metadata").json()
    assert got["state"] == "none"


def test_put_edits_persist_as_manual(api: dict) -> None:
    short_id = api["short"]["id"]
    r = api["client"].put(f"/shorts/{short_id}/metadata", json={
        "title": "My   Own   Title",
        "description": "human written",
        "tags": ["Shorts", "TEST", ""],
    })
    assert r.status_code == 200
    body = r.json()
    assert body["title"] == "My Own Title"  # whitespace collapsed
    assert body["tags"] == ["shorts", "test"]  # cleaned, blanks dropped
    assert body["state"] == "manual"

    got = api["client"].get(f"/shorts/{short_id}/metadata").json()
    assert got["title"] == "My Own Title"
    assert got["description"] == "human written"
    assert got["state"] == "manual"


@pytest.mark.parametrize(("patch", "why"), [
    ({"title": "   "}, "blank title"),
    ({"title": "x" * (TITLE_MAX + 1)}, "title over 100"),
    ({"description": "y" * (DESCRIPTION_MAX + 1)}, "description over 5000"),
    ({"tags": [f"t{i}" for i in range(TAGS_MAX_COUNT + 1)]}, "too many"),
    ({"tags": ["z" * (TAG_MAX_LEN + 1)]}, "tag too long"),
    ({}, "empty update"),
])
def test_put_rejects_invalid(api: dict, patch: dict, why: str) -> None:
    r = api["client"].put(f"/shorts/{api['short']['id']}/metadata",
                          json=patch)
    assert r.status_code == 422, why


def _connect_fake(client: TestClient) -> None:
    auth_url = client.get("/youtube/connect").json()["auth_url"]
    state = auth_url.split("state=")[1].split("&")[0]
    r = client.get("/youtube/callback",
                   params={"code": "FAKE_CODE", "state": state},
                   follow_redirects=False)
    assert r.status_code == 302


def _make_publishable(env: dict) -> None:
    """Approved + real output file on disk → is_publishable passes."""
    _approve_via_api(env)
    video = env["storage"].media_root / "out.mp4"
    video.parent.mkdir(parents=True, exist_ok=True)
    video.write_bytes(b"\x00\x00\x00 \x66typeisom" + b"\x00" * 2048)
    ShortRepository(env["db"]).set_stage_output(
        env["short"]["id"], output_path=str(video))


def test_upload_uses_stored_edited_metadata(api: dict) -> None:
    _connect_fake(api["client"])
    _make_publishable(api)
    short_id = api["short"]["id"]
    api["client"].put(f"/shorts/{short_id}/metadata", json={
        "title": "Edited By Human", "description": "desc from editor",
        "tags": ["edited"]})
    r = api["client"].post(f"/shorts/{short_id}/youtube/upload")
    assert r.status_code in (200, 202), r.text
    upload_id = r.json()["upload_id"]
    rec = api["client"].get(f"/youtube/uploads/{upload_id}").json()
    assert rec["title"] == "Edited By Human"
    assert rec["description"] == "desc from editor"
    assert rec["tags"] == ["edited"]
    # Matches configured yt_default_privacy
    assert rec["privacy_status"] in ("public", "private")


def test_status_reports_client_mode(api: dict) -> None:
    data = api["client"].get("/youtube/status").json()
    assert data["client_mode"] == "fake"  # honesty: fake never uploads


# ---------------------------------------------------------------------------
# Real Google client — OAuth failure surface (network mocked, client real)
# ---------------------------------------------------------------------------


def _http_error(code: int, body: bytes) -> urllib.error.HTTPError:
    return urllib.error.HTTPError(
        "https://oauth2.googleapis.com/token", code, "Bad Request",
        hdrs=None, fp=io.BytesIO(body))  # type: ignore[arg-type]


def test_real_client_exchange_failure_is_auth_error_without_secrets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secret = "supersecretclientsidevalue0123456789abcdef"

    def boom(req, timeout=None):  # noqa: ANN001
        raise _http_error(400, json.dumps(
            {"error": "invalid_client",
             "error_description": f"secret {secret} is invalid"}
        ).encode())

    monkeypatch.setattr(oauth.urllib.request, "urlopen", boom)
    client = GoogleYouTubeClient(client_id="cid", client_secret=secret)
    with pytest.raises(YouTubeApiError) as excinfo:
        client.exchange_code("code", "http://localhost/callback")
    assert excinfo.value.kind == "auth"
    assert secret not in str(excinfo.value)


def test_real_client_refresh_failure_kind(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def boom(req, timeout=None):  # noqa: ANN001
        raise _http_error(400, b'{"error": "invalid_grant"}')

    monkeypatch.setattr(oauth.urllib.request, "urlopen", boom)
    client = GoogleYouTubeClient(client_id="cid", client_secret="sec")
    with pytest.raises(YouTubeApiError) as excinfo:
        client.refresh("old-refresh-token")
    assert excinfo.value.kind == "token_refresh"


def test_real_client_network_failure_kind(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def boom(req, timeout=None):  # noqa: ANN001
        raise urllib.error.URLError("connection refused")

    monkeypatch.setattr(oauth.urllib.request, "urlopen", boom)
    client = GoogleYouTubeClient(client_id="cid", client_secret="sec")
    with pytest.raises(YouTubeApiError) as excinfo:
        client.exchange_code("code", "http://localhost/callback")
    assert excinfo.value.kind == "network"


def test_service_get_access_token_preserves_network_error(
    world: dict, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Network failure during token refresh must stay kind='network' (retryable)."""
    from shorts_factory.db.repos import YouTubeConnectionRepository, YouTubeUploadRepository
    from shorts_factory.jobs.queue import JobQueue
    from shorts_factory.youtube.keystore import TokenKeyStore
    from shorts_factory.youtube.service import YouTubeUploadService

    db = world["db"]
    s = world["settings"]
    svc = YouTubeUploadService(
        db=db,
        queue=JobQueue(db, s),
        settings=s,
        client=world.get("client") or MagicMock(),
        upload_repo=YouTubeUploadRepository(db),
        conn_repo=YouTubeConnectionRepository(db),
        keystore=TokenKeyStore(s, tmp_path),
    )
    # Store expired connection
    cred_blob = svc.keystore.encrypt({"access_token": "expired", "refresh_token": "refr"})
    svc.conn_repo.set_connected(
        credential_blob=cred_blob,
        key_source="keyfile",
        scopes=["https://www.googleapis.com/auth/youtube.upload"],
        access_token_expires_at="2020-01-01T00:00:00Z",
        channel_id="c1",
        channel_title="Chan",
        channel_thumbnail_url="",
    )

    def mock_refresh(refr):  # noqa: ANN001
        raise YouTubeApiError("unreachable", kind="network")

    monkeypatch.setattr(svc.client, "refresh", mock_refresh)
    with pytest.raises(YouTubeApiError) as exc:
        svc.get_access_token()
    assert exc.value.kind == "network"
    assert exc.value.retryable is True


def test_handler_supports_original_audio_candidate_dialogue(
    world: dict, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Shorts with narration_preference='original_audio' use candidate dialogue for AI metadata."""
    from shorts_factory.pipeline import shorts as shorts_mod

    short_id = _approve_world(world, narration=False)
    # Update requirements to original_audio
    with world["db"].connect() as conn:
        conn.execute(
            "UPDATE shorts SET requirements_json = ? WHERE id = ?",
            (json.dumps({"narration_preference": "original_audio", "category": "popular_dialogue"}),
             short_id),
        )
    monkeypatch.setattr(shorts_mod, "make_provider",
                        lambda *a, **k: FakeProvider([_gen_payload()]))
    queue, deps, job = _run_handler(world, short_id)
    _h_metadata(job, queue, deps)
    queue.fail.assert_not_called()
    queue.complete.assert_called_once()
    stored = world["shorts"].get(short_id)
    assert stored["meta"]["title"] == "The Moment Everything Changed"
    assert stored["meta"]["metadata"]["state"] == "generated"

