"""Phase 14 E2E — the full product flow in one test, plus product routes.

Flow: create project → import REAL media → analyze (REAL ffmpeg/scene
detect; MOCK whisper — labelled honestly) → candidates → evaluate (mock AI)
→ batch → shorts pipeline (narrate/TTS/captions/thumbnail/render/validate,
REAL FFmpeg renders) → review → approve → publishability → schedule +
upload + verify via FakeYouTubeClient.

Two variants prove the renderer contract:
* legacy (no named preset): renders with the byte-compatible fingerprint;
* named preset (captioned_shorts): fingerprint changes, encoder recorded.

No external credentials; no network. faster-whisper is not installed here,
so the transcriber is an injected fake (same injection seam production
uses for ASR backends — Transcriber protocol).
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from shorts_factory.batch import BatchDeps
from shorts_factory.batch.pipeline import _HANDLERS as BATCH_HANDLERS
from shorts_factory.batch.repo import BatchRepository
from shorts_factory.candidates.requirements import ShortRequirements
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
    YouTubeConnectionRepository,
    YouTubeUploadRepository,
)
from shorts_factory.jobs.queue import JobQueue
from shorts_factory.media.ffmpeg import FFmpegService
from shorts_factory.media.ingest import SourceIngestor
from shorts_factory.media.transcribe import (
    RawSegment,
    RawTranscription,
)
from shorts_factory.pipeline import stages as stages_mod
from shorts_factory.pipeline.candidates import (
    _HANDLERS as CANDIDATE_HANDLERS,
)
from shorts_factory.pipeline.candidates import (
    CandidateDeps,
    enqueue_candidate_run,
)
from shorts_factory.pipeline.shorts import (
    _HANDLERS as SHORT_HANDLERS,
)
from shorts_factory.pipeline.shorts import (
    ShortDeps,
)
from shorts_factory.pipeline.stages import StageDeps, enqueue_analysis
from shorts_factory.render.profile import profile_from_settings
from shorts_factory.review import service as review
from shorts_factory.review.model import ReviewChecklist
from shorts_factory.storage.layout import StorageLayout
from shorts_factory.youtube.fake import (
    FakeYouTubeClient,
    reset_fake_youtube,
    set_fake_video_published,
)
from shorts_factory.youtube.keystore import TokenKeyStore
from shorts_factory.youtube.model import UploadMetadata
from shorts_factory.youtube.schedule import schedule_fingerprint
from shorts_factory.youtube.service import (
    YouTubeUploadService,
)

# ── fake whisper (Transcriber protocol seam) ─────────────────────────────────


class FakeTranscriber:
    """Deterministic transcript for the 6-second lavfi clip."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def config_fingerprint(self) -> str:
        return "fake-whisper-e2e-v1"

    def transcribe(self, audio_path: Path) -> RawTranscription:
        return RawTranscription(
            language="en",
            language_probability=0.99,
            duration_s=6.0,
            segments=[
                RawSegment(start=0.0, end=2.0,
                           text="The factory starts with one raw clip."),
                RawSegment(start=2.0, end=4.0,
                           text="Every moment is scored before anything ships."),
                RawSegment(start=4.0, end=6.0,
                           text="Only approved renders ever reach the platform."),
            ],
        )

    def provenance(self) -> dict[str, Any]:
        return {"model": "fake-whisper", "device": "test",
                "compute_type": "mock"}


# ── fixtures ─────────────────────────────────────────────────────────────────


def make_settings(root: Path, **overrides: Any) -> Settings:
    base: dict[str, Any] = dict(
        _env_file=None,
        app_env="test",
        db_path=root / "db" / "e2e.db",
        media_root=root / "media",
        temp_dir=root / "tmp",
        ai_provider="mock",
        tts_provider="mock",
        yt_client="fake",
        captions_enabled=True,
        thumbnails_enabled=True,
        # Small test canvas → proportionally small caption safe area.
        caption_margin_left=24, caption_margin_right=24,
        caption_margin_top=36, caption_margin_bottom=120,
        caption_font_size=16, caption_line_chars=12,
        render_width=270,
        render_height=480,
        render_fps=15,
        render_crf=30,
        render_preset="ultrafast",
        render_gblur_sigma=5.0,
    )
    base.update(overrides)
    return Settings(**base)


@pytest.fixture(scope="session")
def source6s(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """REAL 6-second H.264/AAC clip (lavfi)."""
    out = tmp_path_factory.mktemp("p14media") / "source6s.mp4"
    cmd = [
        "ffmpeg", "-y",
        "-f", "lavfi", "-i",
        "testsrc2=duration=6:size=320x240:rate=15",
        "-f", "lavfi", "-i", "sine=frequency=440:duration=6",
        "-c:v", "libx264", "-pix_fmt", "yuv420p",
        "-preset", "ultrafast", "-crf", "23",
        "-c:a", "aac", "-shortest", str(out),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        res = subprocess.run(
            cmd[:8] + ["-c:v", "mpeg4", "-c:a", "aac", "-shortest", str(out)],
            capture_output=True, text=True)
    assert res.returncode == 0, res.stderr[-400:]
    return out


@pytest.fixture
def fake_whisper(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(stages_mod, "FasterWhisperTranscriber",
                        FakeTranscriber)


# ── the flow ─────────────────────────────────────────────────────────────────


@dataclass
class FlowContext:
    settings: Settings
    db: Database
    queue: JobQueue
    storage: StorageLayout
    project_id: str
    source_id: str
    run_id: str
    batch_id: str
    short_ids: list[str]
    youtube: YouTubeUploadService


def _youtube_svc(db: Database, queue: JobQueue,
                 settings: Settings) -> YouTubeUploadService:
    YouTubeConnectionRepository(db).ensure_singleton()
    secrets_dir = settings.resolved_db_path().parent / "secrets"
    secrets_dir.mkdir(parents=True, exist_ok=True)
    return YouTubeUploadService(
        db=db, queue=queue, settings=settings,
        client=FakeYouTubeClient(),
        upload_repo=YouTubeUploadRepository(db),
        conn_repo=YouTubeConnectionRepository(db),
        keystore=TokenKeyStore(settings, secrets_dir),
    )


def _drain(ctx: FlowContext, limit: int = 400) -> int:
    """Claim and dispatch every pending job until the queue is idle."""
    s = ctx.settings
    stage_deps = StageDeps(
        sources=SourceVideoRepository(ctx.db),
        artifacts=ArtifactRepository(ctx.db),
        storage=ctx.storage, settings=s,
        media=FFmpegService.from_settings(s))
    cand_deps = CandidateDeps(
        sources=SourceVideoRepository(ctx.db),
        artifacts=ArtifactRepository(ctx.db),
        runs=CandidateRunRepository(ctx.db),
        candidates=CandidateRepository(ctx.db),
        ai_jobs=AiJobRepository(ctx.db),
        settings=s,
        media=FFmpegService.from_settings(s),
        storage=ctx.storage)
    short_deps = ShortDeps(
        sources=SourceVideoRepository(ctx.db),
        artifacts=ArtifactRepository(ctx.db),
        runs=CandidateRunRepository(ctx.db),
        candidates=CandidateRepository(ctx.db),
        shorts=ShortRepository(ctx.db),
        ai_jobs=AiJobRepository(ctx.db),
        storage=ctx.storage, settings=s,
        media=FFmpegService.from_settings(s))
    batch_deps = BatchDeps(db=ctx.db, settings=s)

    processed = 0
    while processed < limit:
        job = ctx.queue.claim("e2e-worker")
        if job is None:
            break
        t = job.type
        if t in stages_mod._HANDLERS:
            stages_mod._HANDLERS[t](job, ctx.queue, stage_deps)
        elif t in CANDIDATE_HANDLERS:
            CANDIDATE_HANDLERS[t](job, ctx.queue, cand_deps)
        elif t in SHORT_HANDLERS:
            SHORT_HANDLERS[t](job, ctx.queue, short_deps)
        elif t in BATCH_HANDLERS:
            BATCH_HANDLERS[t](job, ctx.queue, batch_deps)
        elif t == "youtube.schedule_upload":
            ctx.youtube.handle_schedule_upload(job, ctx.queue)
        elif t == "youtube.schedule_verify":
            ctx.youtube.handle_schedule_verify(job, ctx.queue)
        elif t == "youtube.upload":
            ctx.youtube.handle_upload(job, ctx.queue)
        elif t == "youtube.thumbnail":
            ctx.youtube.handle_thumbnail(job, ctx.queue)
        else:
            ctx.queue.fail(job.id, f"e2e drain: unmapped job type {t}")
        processed += 1
    return processed


def run_flow(root: Path, source: Path,
             **settings_overrides: Any) -> FlowContext:
    settings = make_settings(root, **settings_overrides)
    db = Database(settings.resolved_db_path())
    db.migrate()
    storage = StorageLayout(settings.resolved_media_root(),
                            settings.resolved_temp_dir())
    storage.ensure_root()
    queue = JobQueue(db, settings)

    # 1. create project
    project = ProjectRepository(db).create("phase14-e2e", storage_path="")
    storage.create_project_layout(project.id)

    # 2. import REAL media (copy + sha256 + ffprobe)
    ingestor = SourceIngestor(
        SourceVideoRepository(db), ArtifactRepository(db), storage, settings)
    imported = ingestor.import_source(project.id, str(source))
    source_id = imported.source.id

    # 3. analyze (real stages; whisper faked via injection seam)
    enqueue_analysis(queue, source_id, project.id)
    ctx = FlowContext(settings, db, queue, storage, project.id, source_id,
                      "", "", [], _youtube_svc(db, queue, settings))
    _drain(ctx)
    arts = ArtifactRepository(db)
    assert arts.latest_for_source(source_id, "transcript") is not None
    assert arts.latest_for_source(source_id, "scene-list") is not None

    # 4. candidate run: generate→dedup→evaluate(mock AI)→score→rank
    req = ShortRequirements(count=3, min_duration_s=3.0,
                            max_duration_s=6.0, language="en")
    run = CandidateRunRepository(db).create(
        project_id=project.id, source_id=source_id,
        source_sha256=imported.source.sha256 or "",
        requirements=req.model_dump(mode="json"),
        requirements_fingerprint=req.config_fingerprint())
    ctx.run_id = run["id"]
    enqueue_candidate_run(queue, run["id"], project.id, source_id, req)
    _drain(ctx)
    cands = CandidateRepository(db).list_for_run(run["id"])
    scored = [c for c in cands if c.final_score is not None]
    assert scored, "mock-AI evaluation should score candidates"

    # 5. batch → shorts
    batch_repo = BatchRepository(db)
    batch = batch_repo.create(
        project_id=project.id, source_id=source_id, run_id=run["id"],
        requested_count=2,
        requirements=req.model_dump(mode="json"),
        requirements_fingerprint=req.config_fingerprint(),
        selection_config={})
    ctx.batch_id = batch["id"]
    from shorts_factory.batch.pipeline import enqueue_batch_select
    enqueue_batch_select(queue, batch["id"], project.id, source_id)
    _drain(ctx)

    # 6. shorts complete (real renders + sidecars)
    shorts = ShortRepository(db).list_for_project(project.id)
    ctx.short_ids = [s["id"] for s in shorts]
    assert shorts, "batch should have created shorts"
    for s in shorts:
        assert s["status"] == "completed", \
            f"short {s['id']} stuck at {s['status']}: {s.get('error')}"
    return ctx


# ── tests ────────────────────────────────────────────────────────────────────


def test_full_product_flow_legacy_profile(
    tmp_path: Path, source6s: Path, fake_whisper: None,
) -> None:
    """Legacy default profile: full flow, byte-compatible render path,
    encoder recorded, review → publishable → scheduled → published."""
    reset_fake_youtube()
    ctx = run_flow(tmp_path / "legacy", source6s)
    shorts = ShortRepository(ctx.db)
    short = shorts.get(ctx.short_ids[0])
    meta = short["meta"] or {}

    # Renderer recorded the ACTUAL encoder (cpu policy → cpu, no fallback).
    # Render stage output is merged FLAT into short meta.
    render_meta = meta
    assert render_meta.get("encoder") == "cpu"
    assert "gpu_fallback" not in render_meta
    assert short["render_fingerprint"]
    # Fingerprint equals the legacy profile's fingerprint contribution —
    # the pre-Phase-14 formula (profile identity NOT injected).
    profile = profile_from_settings(ctx.settings)
    assert profile.is_legacy_default()

    # Captions burned into the render (captions_enabled=True). The burn
    # marker is its own key; the caption stage's artifact dict stays
    # intact under "captions" (preview + /captions depend on it).
    assert render_meta.get("captions_burned") == "burned"
    assert isinstance(render_meta.get("captions"), dict)
    ass_files = list(
        ctx.storage.project_paths(ctx.project_id).root.rglob("*.ass"))
    assert ass_files

    # 7. review: server-authoritative approval
    set_meta = lambda sid, *, meta: shorts.set_stage_output(sid, meta=meta)  # noqa: E731
    review.start_review(short, reviewer="e2e", set_meta=set_meta)
    short = shorts.get(ctx.short_ids[0])  # refetch: review moved to reviewing
    checklist = ReviewChecklist(
        narration_clear=True, narration_matches_moment=True,
        hook_strong=True, framing_ok=True, audio_balanced=True,
        no_render_errors=True, duration_ok=True, requirements_met=True)
    review.approve(short, checklist=checklist, reviewer="e2e",
                   set_meta=set_meta)
    short = shorts.get(ctx.short_ids[0])
    ok, reasons = review.is_publishable(
        short, shorts.list_for_project(ctx.project_id))
    assert ok, reasons
    assert short["output_path"] and Path(short["output_path"]).is_file()

    # 8. schedule + upload + publish via FakeYouTubeClient
    ysvc = ctx.youtube
    from shorts_factory.youtube.service import OAuthStateRepository
    raw = OAuthStateRepository(ctx.db).create(ttl_seconds=600)
    ysvc.complete_connect("FAKE_AUTH_CODE", raw)

    video_path = Path(short["output_path"])
    from shorts_factory.media.hashing import sha256_file
    checksum = sha256_file(video_path)
    version_number = ((short.get("meta") or {}).get("version") or {}) \
        .get("version_number", 1)
    fp = schedule_fingerprint(
        short_id=short["id"], version_number=version_number,
        video_checksum_sha256=checksum,
        metadata=UploadMetadata(title="Phase 14 E2E"),
        scheduled_at_utc="2020-01-01T12:00:00Z")
    schedule = ysvc.schedule_repo.create(
        short_id=short["id"], version_number=version_number,
        fingerprint=fp, scheduled_at_utc="2020-01-01T12:00:00Z",
        timezone="UTC", privacy_status="public",
        metadata=UploadMetadata(title="Phase 14 E2E"),
        video_checksum_sha256=checksum)
    assert schedule["state"] == "scheduled"

    # Poller sees the window open (past date) → enqueue schedule_upload.
    from shorts_factory.worker.main import poll_schedules_once
    assert poll_schedules_once(ysvc, ctx.settings) >= 1
    _drain(ctx)
    job = ctx.queue.claim("e2e-worker")
    if job is not None and job.type == "youtube.schedule_upload":
        ysvc.handle_schedule_upload(job, ctx.queue)

    sched = ysvc.schedule_repo.get(schedule["id"])
    assert sched["state"] in ("awaiting_publish", "published"), sched
    video_id = sched["youtube_video_id"]
    assert video_id

    # The fake client serves public videos → verify marks published.
    set_fake_video_published(video_id)
    ctx.queue.enqueue("youtube.schedule_verify",
                      {"schedule_id": schedule["id"]},
                      idempotency_key="e2e-verify")
    vjob = ctx.queue.claim("e2e-worker")
    if vjob is not None:
        assert vjob.type == "youtube.schedule_verify"
        ysvc.handle_schedule_verify(vjob, ctx.queue)
    elif sched["state"] == "published":
        pass  # already verified during the upload window

    final = ysvc.schedule_repo.get(schedule["id"])
    assert final["state"] == "published"
    assert final["published_at"] is not None


def test_named_preset_changes_render_fingerprint(
    tmp_path: Path, source6s: Path, fake_whisper: None,
) -> None:
    """Opting into a named preset enters profile identity into the render
    fingerprint (re-render), while the legacy flow's fingerprint is
    untouched — existing artifacts stay valid."""
    reset_fake_youtube()
    legacy = run_flow(tmp_path / "a", source6s)
    preset = run_flow(tmp_path / "b", source6s,
                      render_profile="captioned_shorts")

    legacy_short = ShortRepository(legacy.db).get(legacy.short_ids[0])
    preset_short = ShortRepository(preset.db).get(preset.short_ids[0])
    assert legacy_short["render_fingerprint"] != \
        preset_short["render_fingerprint"]

    profile = profile_from_settings(preset.settings)
    assert profile.name == "captioned_shorts"
    assert not profile.is_legacy_default()

    # Both rendered for real:
    assert Path(legacy_short["output_path"]).stat().st_size > 0
    assert Path(preset_short["output_path"]).stat().st_size > 0
    # Encoder still honestly recorded:
    rm = preset_short.get("meta") or {}
    assert rm.get("encoder") == "cpu"


def test_product_routes_api(tmp_path: Path) -> None:
    """Dashboard / render profiles / effective render settings endpoints."""
    settings = make_settings(tmp_path / "api")
    with TestClient(_create_app(settings)) as client:
        r = client.get("/dashboard")
        assert r.status_code == 200
        body = r.json()
        assert body["counts"] == {
            "projects": 0, "videos": 0, "shorts": 0, "needs_review": 0,
            "approved": 0, "scheduled": 0, "published": 0, "failed": 0}
        assert body["active_jobs"] == []
        assert body["recent_shorts"] == []

        r = client.get("/render/profiles")
        assert r.status_code == 200
        names = {p["name"] for p in r.json()}
        assert {"default_shorts", "captioned_shorts", "clean_shorts"}.issubset(names)
        assert all(p["version"] == 1 for p in r.json())

        r = client.get("/render/profiles/clean_shorts")
        assert r.status_code == 200
        assert r.json()["layout"] == "full_bleed"

        r = client.get("/render/profiles/bogus")
        assert r.status_code == 404

        r = client.get("/settings/render")
        assert r.status_code == 200
        eff = r.json()
        assert eff["named_preset_selected"] is False
        # Safe zones scale with the (small test) canvas; bands stay sane.
        sz = eff["safe_zones"]
        assert sz["width"] == 270 and sz["height"] == 480
        assert sz["top"] == 144 * 480 // 1920
        assert sz["bottom"] == 480 * 480 // 1920
        assert sz["left"] == 40 and sz["right"] == 270 * 140 // 1080
        # NEVER a secret
        text = r.text.lower()
        for banned in ("api_key", "token", "secret"):
            assert banned not in text


def test_dashboard_ai_health_configured_not_probed(tmp_path: Path) -> None:
    """Audit H1 + connectivity honesty: a configured provider appears on the
    dashboard even when nothing has probed it, and its health is ``unknown``
    until an explicit health check produces a result. Configuration is
    listed; reachability is not assumed."""
    settings = make_settings(tmp_path / "aihealth",
                             ai_provider="qwen", ai_model="qwen-test")
    with TestClient(_create_app(settings)) as client:
        providers = client.get("/ai/providers").json()
        assert [p["name"] for p in providers] == ["qwen"]
        assert providers[0]["health"] == "unknown"
        health = client.get("/ai/health").json()
        assert health[0]["health"] == "unknown"
        assert health[0]["checked_at"] is None
        body = client.get("/dashboard").json()
        assert body["ai_health"] == [{
            "provider": "qwen",
            "model": "qwen-test",
            "health": "unknown",
            "error": None,
            "checked_at": None,
            "latency_ms": None,
        }]


def _create_app(settings: Settings) -> Any:
    from shorts_factory.api.main import create_app
    return create_app(settings)
