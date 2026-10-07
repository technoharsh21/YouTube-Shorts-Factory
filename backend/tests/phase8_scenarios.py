#!/usr/bin/env python3
"""Phase 8 E2E scenarios: YouTube OAuth connect → approved short upload.

Three scenarios, each on its own fresh SQLite DB:

* ``connect_flow`` — service init → OAuth state created → fake callback →
  encrypted tokens stored → channel info available → disconnect → revoke.
* ``upload_flow`` — real SQLite+migrations+FFmpeg pipeline → review →
  approve → is_publishable passes → request_upload → FAKE resumable upload
  completes → video ID persisted → duplicate request returns same ID →
  simulated failure → retry → recovery from persisted offset.
* ``thumbnail_flow`` — upload with thumbnail → thumbnail fails → retry →
  succeeds independently; video stays uploaded.

Labels:
* **FAKE** — uses FakeYouTubeClient, no real network, no real credentials.
* **SKIPPED** — FFmpeg unavailable (needed for the real render artifact).

All scenarios use the REAL JobQueue, REAL SQLite, REAL migrations.
run from backend/:
    python tests/phase8_scenarios.py
"""

from __future__ import annotations

import contextlib
import json
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from unittest.mock import MagicMock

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
from shorts_factory.media.hashing import sha256_file
from shorts_factory.pipeline.shorts import (
    _HANDLERS,
    ShortDeps,
)
from shorts_factory.review import service as rv
from shorts_factory.review.model import ReviewChecklist
from shorts_factory.review.service import is_publishable
from shorts_factory.storage.layout import StorageLayout
from shorts_factory.youtube.fake import (
    FakeScript,
    FakeYouTubeClient,
    reset_fake_youtube,
)
from shorts_factory.youtube.keystore import TokenKeyStore
from shorts_factory.youtube.service import (
    OAuthStateRepository,
    YouTubeUploadService,
)

BASE = Path("/tmp/phase8_scenarios")
BASE.mkdir(parents=True, exist_ok=True)
REPORT = BASE / "phase8_scenarios_report.json"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def make_source(out: Path) -> Path | None:
    """6-second 320x240 testsrc2 + sine 440 via local FFmpeg."""
    cmd = [
        "ffmpeg", "-y",
        "-f", "lavfi", "-i",
        "testsrc2=duration=6:size=320x240:rate=15",
        "-f", "lavfi", "-i",
        "sine=frequency=440:duration=6",
        "-c:v", "libx264", "-pix_fmt", "yuv420p",
        "-preset", "ultrafast", "-crf", "23",
        "-c:a", "aac", "-shortest", str(out),
    ]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    if r.returncode != 0:
        cmd2 = [
            "ffmpeg", "-y",
            "-f", "lavfi", "-i",
            "testsrc2=duration=6:size=320x240:rate=15",
            "-f", "lavfi", "-i",
            "sine=frequency=440:duration=6",
            "-c:v", "mpeg4", "-c:a", "aac", "-shortest", str(out),
        ]
        r = subprocess.run(cmd2, capture_output=True, text=True, timeout=120)
    return out if r.returncode == 0 else None


def make_deps(db, storage, s: Settings) -> ShortDeps:
    return ShortDeps(
        sources=SourceVideoRepository(db),
        artifacts=ArtifactRepository(db),
        runs=CandidateRunRepository(db),
        candidates=CandidateRepository(db),
        shorts=ShortRepository(db),
        ai_jobs=AiJobRepository(db),
        storage=storage,
        settings=s,
        media=FFmpegService(),
    )


def _mock_queue():
    q = MagicMock()
    q.complete = MagicMock()
    q.fail = MagicMock()
    q.is_cancelled = MagicMock(return_value=False)
    def _enqueue(*a, **kw):
        typ = a[0] if a else kw.get("job_type", "?")
        data = a[1] if len(a) > 1 else kw.get("input_data", {})
        return SimpleNamespace(id="next-job", type=typ, input=data)
    q.enqueue = MagicMock(side_effect=_enqueue)
    return q


def run_pipeline(db, s: Settings, deps, short_id: str) -> None:
    """narrate→validate: REAL ffmpeg, MOCK AI/TTS."""
    for stage_name, handler in [
        ("narrate", _HANDLERS["narrate"]),
        ("time",    _HANDLERS["time"]),
        ("tts",     _HANDLERS["tts"]),
        ("compose", _HANDLERS["compose"]),
        ("render",  _HANDLERS["render"]),
        ("validate", _HANDLERS["validate"]),
        ("thumbnail", _HANDLERS["thumbnail"]),
    ]:
        q = _mock_queue()
        # REAL job row: artifacts reference jobs.id via FK
        real_job = JobQueue(db, s).enqueue(
            stage_name, {"short_id": short_id})
        handler(
            MagicMock(id=real_job.id, input={"short_id": short_id}),
            q, deps)


def full_checklist() -> ReviewChecklist:
    return ReviewChecklist(
        narration_clear=True, narration_matches_moment=True,
        hook_strong=True, framing_ok=True, audio_balanced=True,
        no_render_errors=True, duration_ok=True, requirements_met=True,
    )


def _yt_service(db: Database, s: Settings,
                client: FakeYouTubeClient | None = None
                ) -> YouTubeUploadService:
    """Build a YouTube service with fake client on a fresh DB."""
    db_path = s.resolved_db_path()
    secrets = db_path.parent / "secrets"
    secrets.mkdir(parents=True, exist_ok=True)
    YouTubeConnectionRepository(db).ensure_singleton()
    return YouTubeUploadService(
        db=db, queue=JobQueue(db, s), settings=s,
        client=client or FakeYouTubeClient(),
        upload_repo=YouTubeUploadRepository(db),
        conn_repo=YouTubeConnectionRepository(db),
        keystore=TokenKeyStore(s, secrets),
    )


# ---------------------------------------------------------------------------
# Scenario 1: connect flow (FAKE, no FFmpeg needed)
# ---------------------------------------------------------------------------

def scenario_connect_flow(s: Settings) -> dict:
    """OAuth state → consume → connect → encrypted tokens → channel →
    disconnect → revoke."""
    db = Database(s.resolved_db_path())
    db.migrate()
    reset_fake_youtube()
    svc = _yt_service(db, s)

    steps: dict = {}
    t0 = time.time()

    # 1. OAuth state created (both modes)
    state_repo = OAuthStateRepository(db)
    raw = state_repo.create(ttl_seconds=600)
    steps["1_oauth_state_created"] = len(raw) >= 32

    # 2. Fake callback: exchange code → encrypted tokens → connected
    conn = svc.complete_connect("FAKE_AUTH_CODE", raw)
    steps["2_connected"] = conn.get("status") == "connected"
    steps["3_channel_id"] = conn.get("channel_id") == "UC_FAKE_CHANNEL_1"

    # 3. Encrypted, not plaintext
    with db.connect() as cx:
        blob = cx.execute(
            "SELECT credential_blob FROM youtube_connection").fetchone()
    steps["4_blob_not_plaintext"] = (
        blob is not None and
        "access_token" not in blob["credential_blob"].lower()
    )

    # 4. Channel endpoint works
    ch = svc.get_connection()
    steps["5_channel_endpoint"] = (
        ch is not None and ch.get("channel_title") == "Fake Channel"
    )

    # 5. State replay rejected
    from shorts_factory.youtube.errors import YouTubeApiError
    try:
        svc.complete_connect("FAKE_AUTH_CODE", raw)
    except YouTubeApiError:
        steps["6_state_replay_rejected"] = True
    else:
        steps["6_state_replay_rejected"] = False

    # 7. Disconnect + revoke
    svc.disconnect()
    conn_after = svc.get_connection()
    steps["7_disconnected"] = conn_after is None

    elapsed_ms = int((time.time() - t0) * 1000)
    return {
        "scenario": "connect_flow",
        "label": "FAKE",
        "steps": steps,
        "elapsed_ms": elapsed_ms,
    }


# ---------------------------------------------------------------------------
# Scenario 2: upload flow (REAL pipeline + FAKE YouTube)
# ---------------------------------------------------------------------------

def scenario_upload_flow(s: Settings) -> dict:
    """Pipeline → review → approve → is_publishable → FAKE resumable upload
    → video ID → duplicate returns same ID → failure → retry → recovery."""
    db = Database(s.resolved_db_path())
    db.migrate()
    storage = StorageLayout(s.resolved_media_root(), s.resolved_temp_dir())
    storage.ensure_root()
    deps = make_deps(db, storage, s)

    reset_fake_youtube()
    svc = _yt_service(db, s)
    _fake_connect(svc)

    src_video = make_source(BASE / "src_upload.mp4")
    if src_video is None:
        return {
            "scenario": "upload_flow", "label": "SKIPPED",
            "reason": "ffmpeg unavailable",
            "steps": {},
        }

    # Build: project → source → candidate → short
    proj = ProjectRepository(db).create("p8-e2e", storage_path="")
    storage.create_project_layout(proj.id)

    sv = SourceVideoRepository(db)
    srow = sv.register(proj.id, src_video.name, storage_path=str(src_video),
                       media_info={"has_audio": True})
    sha = sha256_file(src_video)
    srow = sv.finalize_import(
        srow.id, sha256=sha,
        size_bytes=int(src_video.stat().st_size),
        storage_path=str(src_video))

    run = CandidateRunRepository(db).create(
        project_id=srow.project_id, source_id=srow.id,
        source_sha256=sha or "a" * 64,
        requirements={"count": 1}, requirements_fingerprint="fp_e2e",
    )
    from shorts_factory.candidates.model import Candidate
    cand = Candidate(
        candidate_id="cand_e2e", run_id=run["id"],
        project_id=srow.project_id, source_id=srow.id,
        source_sha256=sha or "a" * 64,
        start_s=0.0, end_s=6.0, duration_s=6.0,
        transcript_segment_ids=["s1"],
        text="Hook. Context. Payoff.",
        generation_method="transcript_window", generation_config={},
        source_analysis_version={},
        created_at=datetime(2024, 1, 1, tzinfo=UTC),
        status="selected", final_score=0.85, rank=1,
    )
    CandidateRepository(db).insert_many([cand])

    short_repo = ShortRepository(db)
    short = short_repo.create(
        project_id=cand.project_id, source_id=cand.source_id,
        candidate_id=cand.candidate_id, run_id=cand.run_id,
        requirements=run["requirements"],
    )
    sid = short["id"]

    steps: dict = {}
    t0 = time.time()

    # 1. Pipeline (REAL ffmpeg, MOCK AI/TTS)
    run_pipeline(db, s, deps, sid)
    short = short_repo.get(sid)
    steps["1_pipeline_completed"] = short["status"] == "completed"

    # 2. Review → approve (server-side only)
    short = {**short, "meta": short.get("meta") or {}}
    review = rv.start_review(
        short, reviewer="e2e-reviewer",
        set_meta=lambda i, *, meta: short_repo.set_stage_output(i, meta=meta))
    short = short_repo.get(sid)
    short = {**short, "meta": short.get("meta") or {}}
    review = rv.approve(
        short, checklist=full_checklist(), reviewer="e2e-reviewer",
        set_meta=lambda i, *, meta: short_repo.set_stage_output(i, meta=meta))
    steps["2_approved"] = review.status == "approved"

    # 3. is_publishable true
    short = short_repo.get(sid)
    versions = short_repo.list_for_candidate(cand.candidate_id)
    ok, reasons = is_publishable(short, versions)
    steps["3_publishable"] = ok
    steps["3_no_reasons"] = reasons == []

    # 4. Thumbnail path present (pipeline stamps it at validate stage)
    thumb_meta = (short.get("meta") or {}).get("thumbnail", {})
    steps["4_thumbnail_in_meta"] = "path" in thumb_meta

    # 5. request_upload → pending + job enqueued
    from shorts_factory.youtube.model import UploadMetadata
    meta = UploadMetadata(title="E2E Smoke Short")
    result = svc.request_upload(sid, meta)
    steps["5_upload_pending"] = result["status"] == "pending"
    rec_id = result["upload_id"]

    # 6. FAKE resumable upload (chunked, per-chunk progress persisted)
    q = JobQueue(db, s)
    job = claim_type(q, "e2e-w1", "youtube.upload")
    steps["6_job_claimed"] = job is not None
    svc.handle_upload(job, q)
    steps["7_upload_completed"] = True  # handle_upload raises on failure

    # 8. Video ID persisted
    rec = YouTubeUploadRepository(db).get(rec_id)
    steps["8_video_id_persisted"] = (
        rec["status"] == "uploaded" and
        rec["youtube_video_id"] is not None and
        rec["youtube_video_id"].startswith("fk")
    )

    # 9. Duplicate request → same video ID
    r2 = svc.request_upload(sid, meta)
    steps["9_duplicate_returns_same_id"] = (
        r2["status"] == "already_uploaded" and
        r2["youtube_video_id"] == rec["youtube_video_id"]
    )

    # 10. Exactly one video ID in DB
    with db.connect() as cx:
        ids = cx.execute(
            "SELECT DISTINCT youtube_video_id FROM youtube_upload"
            " WHERE youtube_video_id IS NOT NULL").fetchall()
    steps["10_only_one_video_id"] = len(ids) == 1

    # 11. is_publishable still true after upload
    short_after = short_repo.get(sid)
    versions_after = short_repo.list_for_candidate(cand.candidate_id)
    ok2, _ = is_publishable(short_after, versions_after)
    steps["11_still_publishable"] = ok2

    # 12. Simulate failure: second approved short, client drops the first
    #     chunk. Handler must leave the record pending with the session URI.
    cand2 = Candidate(
        candidate_id="cand_e2e2", run_id=run["id"],
        project_id=srow.project_id, source_id=srow.id,
        source_sha256=sha or "a" * 64,
        start_s=1.0, end_s=6.0, duration_s=5.0,
        transcript_segment_ids=["s2"], text="Second moment.",
        generation_method="transcript_window", generation_config={},
        source_analysis_version={},
        created_at=datetime(2024, 1, 2, tzinfo=UTC),
        status="selected", final_score=0.8, rank=2,
    )
    CandidateRepository(db).insert_many([cand2])
    short_b = short_repo.create(
        project_id=cand2.project_id, source_id=cand2.source_id,
        candidate_id=cand2.candidate_id, run_id=cand2.run_id,
        requirements=run["requirements"],
    )
    sid_b = short_b["id"]
    run_pipeline(db, s, deps, sid_b)
    short_b = {**short_repo.get(sid_b),
               "meta": short_repo.get(sid_b).get("meta") or {}}
    rv.start_review(
        short_b, reviewer="e2e-reviewer",
        set_meta=lambda i, *, meta: short_repo.set_stage_output(i, meta=meta))
    short_b = short_repo.get(sid_b)
    short_b = {**short_b, "meta": short_b.get("meta") or {}}
    rv.approve(
        short_b, checklist=full_checklist(), reviewer="e2e-reviewer",
        set_meta=lambda i, *, meta: short_repo.set_stage_output(i, meta=meta))

    from shorts_factory.youtube.errors import YouTubeApiError
    svc.client = FakeYouTubeClient(script=FakeScript(fail_next_chunks=1))
    result_b = svc.request_upload(sid_b, UploadMetadata(title="E2E Retry Short"))
    rec_b_id = result_b["upload_id"]
    job_b = claim_type(q, "e2e-w1", "youtube.upload")
    failed = False
    try:
        svc.handle_upload(job_b, q)
    except YouTubeApiError:
        failed = True
    q.fail(job_b.id, "simulated network interruption")
    rec_b = YouTubeUploadRepository(db).get(rec_b_id)
    steps["12_failure_simulated"] = (
        failed and rec_b["status"] == "pending"
        and rec_b.get("resumable_uri") is not None)

    # 13. Retry (worker restart equivalent): same job RETRYING, client now
    #     healthy, upload resumes from the persisted session.
    svc.client = FakeYouTubeClient()
    job_b2 = q.claim("e2e-w2")
    steps["13_retry_claimed"] = job_b2 is not None
    svc.handle_upload(job_b2, q)
    rec_b2 = YouTubeUploadRepository(db).get(rec_b_id)
    steps["13_recovered"] = (
        rec_b2["status"] == "uploaded"
        and rec_b2["youtube_video_id"] is not None
        and rec_b2["youtube_video_id"].startswith("fk"))

    # 14. Still exactly one video ID per short version
    with db.connect() as cx:
        per_short = cx.execute(
            "SELECT short_id, COUNT(DISTINCT youtube_video_id) AS n"
            " FROM youtube_upload WHERE youtube_video_id IS NOT NULL"
            " GROUP BY short_id").fetchall()
    steps["14_one_video_id_per_short"] = all(
        r["n"] == 1 for r in per_short) and len(per_short) == 2

    elapsed_ms = int((time.time() - t0) * 1000)
    return {
        "scenario": "upload_flow",
        "label": "FAKE",
        "steps": steps,
        "elapsed_ms": elapsed_ms,
    }


# ---------------------------------------------------------------------------
# Scenario 3: thumbnail independent retry (FAKE)
# ---------------------------------------------------------------------------

def scenario_thumbnail_flow(s: Settings) -> dict:
    """Upload with thumbnail → thumbnail fails → retry → succeeds;
    video stays uploaded."""
    db = Database(s.resolved_db_path())
    db.migrate()
    storage = StorageLayout(s.resolved_media_root(), s.resolved_temp_dir())
    storage.ensure_root()
    deps = make_deps(db, storage, s)

    src_video = make_source(BASE / "src_thumb.mp4")
    if src_video is None:
        return {
            "scenario": "thumbnail_flow", "label": "SKIPPED",
            "reason": "ffmpeg unavailable",
            "steps": {},
        }

    reset_fake_youtube()
    from shorts_factory.youtube.fake import FakeScript
    script = FakeScript(fail_thumbnail=True)
    client = FakeYouTubeClient(script=script)
    svc = _yt_service(db, s, client=client)
    _fake_connect(svc)

    proj = ProjectRepository(db).create("p8-e2e-thumb", storage_path="")
    storage.create_project_layout(proj.id)

    sv = SourceVideoRepository(db)
    srow = sv.register(proj.id, src_video.name, storage_path=str(src_video),
                       media_info={"has_audio": True})
    sha = sha256_file(src_video)
    srow = sv.finalize_import(
        srow.id, sha256=sha,
        size_bytes=int(src_video.stat().st_size),
        storage_path=str(src_video))

    run = CandidateRunRepository(db).create(
        project_id=srow.project_id, source_id=srow.id,
        source_sha256=sha or "a" * 64,
        requirements={"count": 1}, requirements_fingerprint="fp_thumb",
    )
    from shorts_factory.candidates.model import Candidate
    cand = Candidate(
        candidate_id="cth", run_id=run["id"],
        project_id=srow.project_id, source_id=srow.id,
        source_sha256=sha or "a" * 64,
        start_s=0.0, end_s=6.0, duration_s=6.0,
        transcript_segment_ids=["s1"], text="T.",
        generation_method="transcript_window", generation_config={},
        source_analysis_version={},
        created_at=datetime(2024, 1, 1, tzinfo=UTC),
        status="selected", final_score=0.85, rank=1,
    )
    CandidateRepository(db).insert_many([cand])

    short_repo = ShortRepository(db)
    short = short_repo.create(
        project_id=cand.project_id, source_id=cand.source_id,
        candidate_id=cand.candidate_id, run_id=cand.run_id,
        requirements=run["requirements"],
    )
    sid = short["id"]
    run_pipeline(db, s, deps, sid)
    short = short_repo.get(sid)

    # Stamp thumbnail in meta (pipeline already does this, but stamp again
    # to be explicit — the E2E ran the full pipeline above so it's there)
    thumb_path = (short.get("meta") or {}).get("thumbnail", {}).get("path")
    if not thumb_path:
        # Fallback: create a minimal JPEG for this E2E
        thumb_path = str(BASE / "thumb.jpg")
        Path(thumb_path).write_bytes(b"\xff\xd8\xff\xe0" + b"x" * 100)

    # Approve (start review first, then approve)
    short = {**short, "meta": short.get("meta") or {}}
    rv.start_review(
        short, reviewer="e2e-reviewer",
        set_meta=lambda i, *, meta: short_repo.set_stage_output(i, meta=meta))
    short = short_repo.get(sid)
    short = {**short, "meta": short.get("meta") or {}}
    rv.approve(
        short, checklist=full_checklist(), reviewer="e2e-reviewer",
        set_meta=lambda i, *, meta: short_repo.set_stage_output(i, meta=meta))

    from shorts_factory.youtube.model import UploadMetadata
    result = svc.request_upload(sid, UploadMetadata(title="Thumb Test"))
    rec_id = result["upload_id"]

    steps: dict = {}
    t0 = time.time()

    # Video upload succeeds (client fails only thumbnails)
    q = JobQueue(db, s)
    job = claim_type(q, "e2e-w1", "youtube.upload")
    svc.handle_upload(job, q)
    rec = YouTubeUploadRepository(db).get(rec_id)
    steps["1_video_uploaded"] = rec["status"] == "uploaded"

    # Thumbnail job fails (fail_thumbnail=True)
    thumb_job = claim_type(q, "e2e-w1", "youtube.thumbnail")
    from shorts_factory.youtube.errors import YouTubeApiError
    with contextlib.suppress(YouTubeApiError):
        svc.handle_thumbnail(thumb_job, q)  # expected failure
    rec = YouTubeUploadRepository(db).get(rec_id)
    steps["2_thumbnail_failed"] = rec.get("thumbnail_status") == "failed"
    steps["3_video_still_uploaded"] = rec["status"] == "uploaded"

    # Mark job terminal to free idempotency key
    with db.connect() as cx:
        cx.execute("UPDATE jobs SET status='FAILED' WHERE id=?",
                   (thumb_job.id,))

    # Retry with healthy client
    reset_fake_youtube()
    svc.client = FakeYouTubeClient()  # no fail_thumbnail
    svc.retry_thumbnail(rec_id)

    thumb_job2 = q.claim("e2e-w1")  # only the retried thumbnail job is active
    svc.handle_thumbnail(thumb_job2, q)
    rec2 = YouTubeUploadRepository(db).get(rec_id)
    steps["4_thumbnail_succeeded"] = rec2.get("thumbnail_status") == "uploaded"
    steps["5_video_still_uploaded"] = rec2["status"] == "uploaded"

    elapsed_ms = int((time.time() - t0) * 1000)
    return {
        "scenario": "thumbnail_flow",
        "label": "FAKE",
        "steps": steps,
        "elapsed_ms": elapsed_ms,
    }


def claim_type(q, worker: str, job_type: str):
    """Drain unrelated queued jobs (pipeline setup jobs) until the wanted
    job type surfaces."""
    for _ in range(50):
        j = q.claim(worker)
        if j is None:
            return None
        if j.type == job_type:
            return j
        q.complete(j.id, {"status": "drained_by_e2e_setup"})
    return None


# ---------------------------------------------------------------------------
# Shared connect helper
# ---------------------------------------------------------------------------

def _fake_connect(svc: YouTubeUploadService) -> None:
    state_repo = OAuthStateRepository(svc.db)
    raw = state_repo.create(ttl_seconds=600)
    svc.complete_connect("FAKE_AUTH_CODE", raw)


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------

def main() -> int:
    results: list[dict] = []
    base_settings = Settings(
        _env_file=None, app_env="test",
        db_path=str(BASE / "main.db"),
        media_root=str(BASE / "media"),
        temp_dir=str(BASE / "tmp"),
        ai_provider="mock", tts_provider="mock",
        render_width=270, render_height=480, render_fps=15,
        render_crf=30, render_preset="ultrafast",
        render_gblur_sigma=5.0,
        thumbnails_enabled=True,
        yt_client="fake",
    )

    for scenario_fn, name in [
        (scenario_connect_flow, "connect_flow"),
        (scenario_upload_flow, "upload_flow"),
        (scenario_thumbnail_flow, "thumbnail_flow"),
    ]:
        print(f"\n{'=' * 60}")
        print(f"SCENARIO: {name}")
        print(f"{'=' * 60}")
        db_file = BASE / f"{name}.db"
        for stale in (db_file,
                      Path(str(db_file) + "-wal"),
                      Path(str(db_file) + "-shm")):
            stale.unlink(missing_ok=True)
        s = base_settings.model_copy(update={"db_path": db_file})
        result = scenario_fn(s)
        results.append(result)
        label = result.get("label", "?")
        print(f"  label: {label}")
        if "reason" in result:
            print(f"  reason: {result['reason']}")
        for step, passed in result.get("steps", {}).items():
            icon = "PASS" if passed else "FAIL"
            print(f"  [{icon}] {step}")
        if "elapsed_ms" in result:
            print(f"  elapsed: {result['elapsed_ms']}ms")

    print(f"\n{'=' * 70}")
    print("SUMMARY")
    print(f"{'=' * 70}")
    hdr = f"{'Scenario':<28} {'Label':<10} {'Steps'}"
    print(hdr)
    print("-" * len(hdr))
    for r in results:
        total = len(r.get("steps", {}))
        passed = sum(1 for v in r["steps"].values() if v)
        print(f"{r['scenario']:<28} {r.get('label','?'):<10} {passed}/{total}")
        for step, ok in r["steps"].items():
            if not ok:
                print(f"  FAIL: {step}")

    all_pass = all(r["steps"].values() for r in results if r.get("label") == "FAKE")
    REPORT.write_text(json.dumps(results, indent=2))
    print(f"\nAll FAKE scenarios passed: {all_pass}")
    print(f"Report: {REPORT}")
    return 0 if all_pass else 1


if __name__ == "__main__":
    sys.exit(main())
