#!/usr/bin/env python3
"""Phase 7 E2E scenarios: full review/approval/versioning lifecycle (spec §14/§16).

Three scenarios, each on its own fresh SQLite DB:

* ``approve_flow`` — pipeline → ``ready_for_review`` stamped → start →
  request-changes → regenerate (v2, feedback into ``custom_instruction``) →
  run v2 → start → approve → ``is_publishable`` true for v2 and false for the
  superseded v1 → lineage traceable to v1.
* ``reject_flow`` — pipeline → start → reject (reason required) → not
  publishable, reasons explained.
* ``edit_script_flow`` — pipeline → human edits the words → v2 pre-seeded and
  started at ``time`` (narrate skipped) → re-render → approve v2; v1's narration
  and rendered file are untouched (history never mutated).

Labels: REAL = real FFmpeg render + real SQLite migrations, with MOCK AI/TTS
provider output (labelled honestly — no real model was called). SKIPPED when
FFmpeg is unavailable.

Run from backend/:
    python tests/phase7_scenarios.py
"""

from __future__ import annotations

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
)
from shorts_factory.jobs.queue import JobQueue
from shorts_factory.media.ffmpeg import FFmpegService
from shorts_factory.media.hashing import sha256_file
from shorts_factory.pipeline.shorts import (
    _HANDLERS,
    ShortDeps,
    build_edited_script,
    edit_script,
    regenerate_short,
)
from shorts_factory.review.model import ReviewChecklist
from shorts_factory.review.service import is_publishable
from shorts_factory.storage.layout import StorageLayout

BASE = Path("/tmp/phase7_scenarios")
BASE.mkdir(parents=True, exist_ok=True)
REPORT = BASE / "phase7_scenarios_report.json"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def run_ffmpeg(cmd: list[str]) -> subprocess.CompletedProcess:
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    if r.returncode != 0:
        raise RuntimeError(f"ffmpeg failed: {r.stderr[-300:]}")
    return r


def make_source(out: Path) -> Path | None:
    """6-second 320x240 testsrc2 + sine 440."""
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
    res = run_ffmpeg(cmd)
    if res.returncode != 0:
        cmd2 = [
            "ffmpeg", "-y",
            "-f", "lavfi", "-i",
            "testsrc2=duration=6:size=320x240:rate=15",
            "-f", "lavfi", "-i",
            "sine=frequency=440:duration=6",
            "-c:v", "mpeg4", "-c:a", "aac", "-shortest", str(out),
        ]
        res = run_ffmpeg(cmd2)
    return out if res.returncode == 0 else None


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

    def _enqueue(job_type, input_data, **kw):  # noqa: ANN001, ARG001
        return SimpleNamespace(id="next-job", type=job_type, input=input_data)
    q.enqueue = MagicMock(side_effect=_enqueue)
    return q


def job_id(db, s: Settings, short_id: str, job_type: str) -> str:
    return JobQueue(db, s).enqueue(job_type, {"short_id": short_id}).id


def full_checklist() -> ReviewChecklist:
    return ReviewChecklist(
        narration_clear=True, narration_matches_moment=True,
        hook_strong=True, framing_ok=True, audio_balanced=True,
        no_render_errors=True, duration_ok=True, requirements_met=True,
    )


def run_pipeline(db, s: Settings, deps, short_id: str) -> None:
    """Walk narrate→validate with MOCK AI/TTS + REAL ffmpeg."""
    for stage_name, handler in [
        ("narrate", _HANDLERS["narrate"]),
        ("time",    _HANDLERS["time"]),
        ("tts",     _HANDLERS["tts"]),
        ("compose", _HANDLERS["compose"]),
        ("render",  _HANDLERS["render"]),
        ("validate", _HANDLERS["validate"]),
    ]:
        q = _mock_queue()
        handler(
            MagicMock(id=job_id(db, s, short_id, stage_name),
                      input={"short_id": short_id}),
            q, deps)


# ---------------------------------------------------------------------------
# Scenarios
# ---------------------------------------------------------------------------

def scenario_approve_flow(s: Settings) -> dict:
    """Happy path: generate → request-changes → regenerate → approve."""
    db = Database(s.resolved_db_path())
    db.migrate()
    storage = StorageLayout(s.resolved_media_root(), s.resolved_temp_dir())
    storage.ensure_root()
    deps = make_deps(db, storage, s)

    proj = ProjectRepository(db).create("phase7-e2e-approve", storage_path="")
    storage.create_project_layout(proj.id)

    src_video = make_source(BASE / "src_approve.mp4")
    if src_video is None:
        return {"scenario": "approve_flow", "label": "SKIPPED",
                "reason": "ffmpeg unavailable", "steps": {}}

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
        source_sha256=srow.sha256 or "a" * 64,
        requirements={"count": 1}, requirements_fingerprint="fp_e2e",
    )
    from shorts_factory.candidates.model import Candidate
    cand = Candidate(
        candidate_id="cand_e2e", run_id=run["id"],
        project_id=srow.project_id, source_id=srow.id,
        source_sha256=srow.sha256 or "a" * 64,
        start_s=0.0, end_s=6.0, duration_s=6.0,
        transcript_segment_ids=["s1"], text="Hook. Context. Payoff.",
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

    # 1. narrate → validate (REAL ffmpeg, MOCK AI/TTS)
    run_pipeline(db, s, deps, sid)
    short = short_repo.get(sid)
    steps["1_completed"] = short["status"] == "completed"
    steps["2_ready_for_review"] = (
        (short.get("meta") or {}).get("review", {}).get("status")
        == "ready_for_review")

    # 3. Start review
    from shorts_factory.review import service as rv
    short = {**short, "meta": short.get("meta") or {}}
    review = rv.start_review(
        short, reviewer="e2e-reviewer",
        set_meta=lambda sid, *, meta: short_repo.set_stage_output(sid, meta=meta))
    steps["3_started"] = review.status == "reviewing"

    # 4. Request changes
    short = short_repo.get(sid)
    short = {**short, "meta": short.get("meta") or {}}
    review = rv.request_changes(
        short, requested_changes="Rewrite the hook — it is too weak.",
        reviewer="e2e-reviewer",
        set_meta=lambda sid, *, meta: short_repo.set_stage_output(sid, meta=meta))
    steps["4_needs_changes"] = review.status == "needs_changes"
    steps["4_has_requested_changes"] = bool(review.requested_changes)

    # 5. Regenerate (v2)
    short = short_repo.get(sid)
    q = _mock_queue()
    v2, _ = regenerate_short(
        q, short_repo, short,
        requested_changes="Rewrite the hook — it is too weak.")
    steps["5_v2_created"] = v2["meta"]["version"]["version_number"] == 2
    steps["5_v2_parent"] = v2["meta"]["version"]["parent_short_id"] == sid
    steps["5_v2_status"] = v2["status"] == "pending"

    # Advance v2 through pipeline
    run_pipeline(db, s, deps, v2["id"])
    v2 = short_repo.get(v2["id"])
    steps["5_v2_completed"] = v2["status"] == "completed"

    # 6. Start v2 review
    v2 = {**v2, "meta": v2.get("meta") or {}}
    review2 = rv.start_review(
        v2, reviewer="e2e-reviewer",
        set_meta=lambda sid, *, meta: short_repo.set_stage_output(sid, meta=meta))
    steps["6_v2_reviewing"] = review2.status == "reviewing"

    # 7. Approve v2
    v2 = short_repo.get(v2["id"])
    v2 = {**v2, "meta": v2.get("meta") or {}}
    review2 = rv.approve(
        v2, checklist=full_checklist(), reviewer="e2e-reviewer",
        set_meta=lambda sid, *, meta: short_repo.set_stage_output(sid, meta=meta))
    steps["7_v2_approved"] = review2.status == "approved"
    steps["7_has_approved_at"] = review2.approved_at is not None

    # 8. Verify publishability
    v2 = short_repo.get(v2["id"])
    v1 = short_repo.get(sid)
    versions = short_repo.list_for_candidate(cand.candidate_id)
    ok_v2, reasons_v2 = is_publishable(v2, versions)
    ok_v1, reasons_v1 = is_publishable(v1, versions)
    steps["8_v2_publishable"] = ok_v2
    steps["8_v1_not_publishable"] = not ok_v1
    steps["8_v2_no_reasons"] = reasons_v2 == []
    steps["8_v1_has_reasons"] = len(reasons_v1) > 0

    # 9. Traceability
    steps["9_v2_lineage"] = v2["meta"]["version"]["lineage"] == [sid]
    steps["10_old_version_traceable"] = v1["id"] == sid

    elapsed_ms = int((time.time() - t0) * 1000)
    return {
        "scenario": "approve_flow",
        "label": "REAL",
        "steps": steps,
        "elapsed_ms": elapsed_ms,
        "v1_id": sid,
        "v2_id": v2["id"],
    }


def scenario_reject_flow(s: Settings) -> dict:
    """Reject path: short → start → reject → not publishable."""
    db = Database(s.resolved_db_path())
    db.migrate()
    storage = StorageLayout(s.resolved_media_root(), s.resolved_temp_dir())
    storage.ensure_root()
    deps = make_deps(db, storage, s)

    proj = ProjectRepository(db).create("phase7-e2e-reject", storage_path="")
    storage.create_project_layout(proj.id)

    src_video = make_source(BASE / "src_reject.mp4")
    if src_video is None:
        return {"scenario": "reject_flow", "label": "SKIPPED",
                "reason": "ffmpeg unavailable", "steps": {}}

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
        source_sha256=srow.sha256 or "a" * 64,
        requirements={"count": 1}, requirements_fingerprint="fp_rjct",
    )
    from shorts_factory.candidates.model import Candidate
    cand = Candidate(
        candidate_id="cand_reject", run_id=run["id"],
        project_id=srow.project_id, source_id=srow.id,
        source_sha256=srow.sha256 or "a" * 64,
        start_s=0.0, end_s=6.0, duration_s=6.0,
        transcript_segment_ids=["s1"], text="Hook. Context. Payoff.",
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

    from shorts_factory.review import service as rv

    # Capture state after pipeline (ready_for_review stamped by validate).
    short_after_pipeline = short_repo.get(sid)
    ready_at_start = (
        (short_after_pipeline.get("meta") or {}).get("review", {}).get("status")
        == "ready_for_review")

    # Start → reject
    short = {**short_after_pipeline, "meta": short_after_pipeline.get("meta") or {}}
    review_started = rv.start_review(
        short, reviewer="e2e-reviewer",
        set_meta=lambda sid, *, meta: short_repo.set_stage_output(sid, meta=meta))

    short = {**short_repo.get(sid), "meta": short_repo.get(sid).get("meta") or {}}
    review = rv.reject(
        short, reason="Audio is badly distorted.",
        reviewer="e2e-reviewer",
        set_meta=lambda sid, *, meta: short_repo.set_stage_output(sid, meta=meta))

    short = short_repo.get(sid)
    versions = short_repo.list_for_candidate(cand.candidate_id)
    ok, reasons = is_publishable(short, versions)

    return {
        "scenario": "reject_flow",
        "label": "REAL",
        "steps": {
            "1_completed": short["status"] == "completed",
            "2_ready_for_review": ready_at_start,
            "3_started": review_started.status == "reviewing",
            "4_rejected": review.status == "rejected",
            "5_has_reason": bool(review.reason),
            "6_not_publishable": not ok,
            "7_has_reasons": len(reasons) > 0,
        },
        "v1_id": sid,
    }


def scenario_edit_script_flow(s: Settings) -> dict:
    """Edit-script path: human edits words → v2 skips narrate → re-render."""
    db = Database(s.resolved_db_path())
    db.migrate()
    storage = StorageLayout(s.resolved_media_root(), s.resolved_temp_dir())
    storage.ensure_root()
    deps = make_deps(db, storage, s)

    proj = ProjectRepository(db).create("phase7-e2e-edit", storage_path="")
    storage.create_project_layout(proj.id)

    src_video = make_source(BASE / "src_edit.mp4")
    if src_video is None:
        return {"scenario": "edit_script_flow", "label": "SKIPPED",
                "reason": "ffmpeg unavailable", "steps": {}}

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
        source_sha256=srow.sha256 or "a" * 64,
        requirements={"count": 1}, requirements_fingerprint="fp_edit",
    )
    from shorts_factory.candidates.model import Candidate
    cand = Candidate(
        candidate_id="cand_edit", run_id=run["id"],
        project_id=srow.project_id, source_id=srow.id,
        source_sha256=srow.sha256 or "a" * 64,
        start_s=0.0, end_s=6.0, duration_s=6.0,
        transcript_segment_ids=["s1"], text="Hook. Context. Payoff.",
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

    run_pipeline(db, s, deps, sid)
    v1 = short_repo.get(sid)
    steps["1_completed"] = v1["status"] == "completed"

    # Human edits the words: same beats, new text on the first segment.
    old_texts = [seg["text"] for seg in v1["narration"]["segments"]]
    new_texts = list(old_texts)
    new_texts[0] = "Reviewer rewrite: a sharper, punchier opening line."
    edited = build_edited_script(v1, new_texts)
    v2_row, job = edit_script(_mock_queue(), short_repo, v1, narration=edited)
    steps["2_job_starts_at_time"] = job.type == "time"
    steps["3_preseeded_narrating"] = v2_row["status"] == "narrating"
    steps["4_text_edited"] = (
        v2_row["narration"]["segments"][0]["text"] == new_texts[0])

    run_pipeline(db, s, deps, v2_row["id"])
    v2 = short_repo.get(v2_row["id"])
    steps["5_v2_completed"] = v2["status"] == "completed"

    # History preserved: v1 row and its narration are untouched.
    v1_after = short_repo.get(sid)
    steps["6_v1_narration_intact"] = (
        [seg["text"] for seg in v1_after["narration"]["segments"]] == old_texts)
    steps["7_v1_file_still_exists"] = bool(v1_after["output_path"]) and Path(
        v1_after["output_path"]).is_file()

    # Approve v2 → publishable; v1 superseded.
    from shorts_factory.review import service as rv
    v2 = {**v2, "meta": v2.get("meta") or {}}
    rv.start_review(
        v2, reviewer="e2e-reviewer",
        set_meta=lambda sid, *, meta: short_repo.set_stage_output(sid, meta=meta))
    v2 = {**short_repo.get(v2["id"]),
          "meta": short_repo.get(v2["id"]).get("meta") or {}}
    rv.approve(
        v2, checklist=full_checklist(), reviewer="e2e-reviewer",
        set_meta=lambda sid, *, meta: short_repo.set_stage_output(sid, meta=meta))

    versions = short_repo.list_for_candidate(cand.candidate_id)
    ok2, _ = is_publishable(short_repo.get(v2["id"]), versions)
    ok1, _ = is_publishable(short_repo.get(sid), versions)
    steps["8_v2_publishable"] = ok2
    steps["9_v1_not_publishable"] = not ok1

    return {
        "scenario": "edit_script_flow",
        "label": "REAL",
        "steps": steps,
        "elapsed_ms": int((time.time() - t0) * 1000),
        "v1_id": sid,
        "v2_id": v2["id"],
    }


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> int:
    results: list[dict] = []

    base_settings = Settings(
        _env_file=None, app_env="test",
        media_root=str(BASE / "media"),
        temp_dir=str(BASE / "tmp"),
        ai_provider="mock", tts_provider="mock",
        render_width=270, render_height=480, render_fps=15,
        render_crf=30, render_preset="ultrafast",
        render_gblur_sigma=5.0,
    )

    for scenario_fn, name in [
        (scenario_approve_flow, "approve_flow"),
        (scenario_reject_flow, "reject_flow"),
        (scenario_edit_script_flow, "edit_script_flow"),
    ]:
        print(f"\n{'=' * 60}")
        print(f"SCENARIO: {name}")
        print(f"{'=' * 60}")
        # Fresh, isolated DB per scenario (including WAL sidecars).
        db_file = BASE / f"{name}.db"
        for stale in (db_file, Path(str(db_file) + "-wal"),
                      Path(str(db_file) + "-shm")):
            stale.unlink(missing_ok=True)
        s = base_settings.model_copy(update={"db_path": db_file})
        result = scenario_fn(s)
        results.append(result)
        label = result.get("label", "SKIPPED")
        print(f"  label: {label}")
        for step, passed in result.get("steps", {}).items():
            icon = "PASS" if passed else "FAIL"
            print(f"  [{icon}] {step}")
        if "elapsed_ms" in result:
            print(f"  elapsed: {result['elapsed_ms']}ms")

    # Summary
    print(f"\n{'=' * 70}")
    print("SUMMARY")
    print(f"{'=' * 70}")
    hdr = f"{'Scenario':<30} {'Label':<12} {'Steps':<6}"
    print(hdr)
    print("-" * len(hdr))
    for r in results:
        total = len(r.get("steps", {}))
        passed = sum(1 for v in r["steps"].values() if v)
        print(f"{r['scenario']:<30} {r.get('label', '?'):<12} {passed}/{total}")
        for step, ok in r["steps"].items():
            if not ok:
                print(f"  FAIL: {step}")

    all_pass = all(
        all(r["steps"].values())
        for r in results
        if r.get("label") == "REAL"
    )
    REPORT.write_text(json.dumps(results, indent=2))
    print(f"\nAll REAL scenarios passed: {all_pass}")
    print(f"Report: {REPORT}")
    return 0 if all_pass else 1


if __name__ == "__main__":
    sys.exit(main())
