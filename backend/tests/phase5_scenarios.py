#!/usr/bin/env python3
"""Phase 5 synthetic 6-scenario comparison (spec Part 29).

Generates distinct lavfi sources per scenario, runs vision analysis + reframing
plan + render in centered + smart mode, reports timing and plan-outcome per
scenario. Uses only REAL FFmpeg (no mocks) and minimal DB (no candidates).

Labels: REAL | MOCK | SKIPPED

Run from backend/:
    python tests/phase5_scenarios.py
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from shorts_factory.config import Settings
from shorts_factory.db.database import Database
from shorts_factory.db.repos import ArtifactRepository, ProjectRepository, SourceVideoRepository
from shorts_factory.jobs.queue import JobQueue
from shorts_factory.media.ffmpeg import FFmpegService
from shorts_factory.media.hashing import sha256_file
from shorts_factory.media.scenes import (
    PySceneDetectDetector,
    SceneError,
    build_scenes_document,
)
from shorts_factory.render.vertical import RenderConfig, render_vertical
from shorts_factory.storage.layout import StorageLayout
from shorts_factory.vision.model import ReframingPlan
from shorts_factory.vision.reframing import ReframingConfig
from shorts_factory.vision.service import build_reframing_plan, run_vision_analysis

BASE = Path("/tmp/phase5_scenarios")
SOURCES = BASE / "sources"
RENDERS = BASE / "renders"
REPORT = BASE / "phase5_scenarios_report.json"
STATE = BASE / "state.json"

# Six distinct scenarios. Subjects = animated testsrc2 patches overlaid on a
# plain background (drawbox `t` expressions evaluate only at init in this
# ffmpeg build, so overlay is used — its x/y expressions are per-frame).
# MotionDetector absdiff sees the genuinely moving patch:
#   - centered:     patch oscillates horizontally near frame center
#   - left_right:   patch moves left→right
#   - right_left:   patch moves right→left
#   - two_subjects: two patches moving in opposite directions
#   - scene_cut:    concat of two 3s segments with different backgrounds
#   - no_subject:   plain gray bg (no motion → absdiff returns nothing)
GRAY = "color=c=0x404040:size=1920x1080:rate=15:duration=6"
WHITE = "color=c=white:size=1920x1080:rate=15:duration=3"
GRAY_3S = "color=c=0x404040:size=1920x1080:rate=15:duration=3"
PATCH = "testsrc2=s=400x400:r=15:d=6"
PATCH_SM = "testsrc2=s=250x300:r=15:d=6"

SCENARIOS = [
    ("centered", "Centered box oscillating horizontally"),
    ("left_right", "Box moving left→right"),
    ("right_left", "Box moving right→left"),
    ("two_subjects", "Two boxes, opposite directions"),
    ("scene_cut", "Scene cut at t=3s, subject each side"),
    ("no_subject", "Plain gray background (no motion)"),
]



def run_ffmpeg(cmd: list[str]) -> subprocess.CompletedProcess:
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    if r.returncode != 0:
        raise RuntimeError(f"ffmpeg failed: {r.stderr[-300:]}")
    return r


def make_source(name: str, out: Path) -> Path:
    """Generate one synthetic lavfi source MP4 (REAL ffmpeg).

    Subjects are animated ``testsrc2`` patches positioned with ``overlay``
    (per-frame x/y expressions). Plain static ``drawbox`` is not usable:
    its x/y expressions are evaluated once at init in this ffmpeg build,
    so they never move — verified empirically before writing this.
    """
    enc = ["-c:v", "libx264", "-pix_fmt", "yuv420p",
           "-preset", "ultrafast", "-crf", "23"]
    if name == "no_subject":
        cmd = ["ffmpeg", "-y",
               "-f", "lavfi", "-i", GRAY,
               "-f", "lavfi", "-i", "sine=frequency=440:duration=6",
               "-map", "0:v", "-map", "1:a", *enc,
               "-c:a", "aac", "-shortest", str(out)]
    elif name == "scene_cut":
        # Two 3s segments (different backgrounds), each with an oscillating
        # patch, concat'd → hard cut at t=3s.
        cmd = ["ffmpeg", "-y",
               "-f", "lavfi", "-i", GRAY_3S,
               "-f", "lavfi", "-i", WHITE,
               "-f", "lavfi", "-i", PATCH,
               "-f", "lavfi", "-i", "sine=frequency=440:duration=6",
               "-filter_complex",
               ("[0:v][2:v]overlay=x='760+40*sin(2*PI*t)':y=340:"
                "eof_action=pass[s1];"
                "[1:v][2:v]overlay=x='760+40*sin(2*PI*t)':y=340:"
                "eof_action=pass[s2];"
                "[s1][s2]concat=n=2:v=1:a=0[vid]"),
               "-map", "[vid]", "-map", "3:a", *enc,
               "-c:a", "aac", "-shortest", str(out)]
    elif name == "two_subjects":
        cmd = ["ffmpeg", "-y",
               "-f", "lavfi", "-i", GRAY,
               "-f", "lavfi", "-i", PATCH_SM,
               "-f", "lavfi", "-i", PATCH_SM,
               "-f", "lavfi", "-i", "sine=frequency=440:duration=6",
               "-filter_complex",
               ("[0:v][1:v]overlay=x='100+t*200':y=100[t1];"
                "[t1][2:v]overlay=x='1570-t*200':y=650[vid]"),
               "-map", "[vid]", "-map", "3:a", *enc,
               "-c:a", "aac", "-shortest", str(out)]
    else:
        expr = {
            "centered": "760+40*sin(2*PI*t)",
            "left_right": "t*270",
            "right_left": "1620-t*270",
        }[name]
        cmd = ["ffmpeg", "-y",
               "-f", "lavfi", "-i", GRAY,
               "-f", "lavfi", "-i", PATCH,
               "-f", "lavfi", "-i", "sine=frequency=440:duration=6",
               "-filter_complex",
               f"[0:v][1:v]overlay=x='{expr}':y=340[vid]",
               "-map", "[vid]", "-map", "2:a", *enc,
               "-c:a", "aac", "-shortest", str(out)]
    run_ffmpeg(cmd)
    return out


def main() -> None:
    BASE.mkdir(exist_ok=True)
    SOURCES.mkdir(exist_ok=True)
    RENDERS.mkdir(exist_ok=True)

    s = Settings(
        _env_file=None, app_env="test",
        db_path=str(BASE / "test.db"),
        media_root=str(BASE / "media"),
        temp_dir=str(BASE / "tmp"),
        ai_provider="mock", tts_provider="mock",
        render_width=1080, render_height=1920, render_fps=30,
        render_crf=22, render_preset="ultrafast", render_gblur_sigma=20.0,
        vision_enabled=True, vision_detector="basic",
        vision_min_confidence=0.05,
        vision_sample_fps=2.0, vision_max_frames=30,
        scene_threshold=27.0, scene_min_scene_len=15,
    )

    db = Database(s.resolved_db_path())
    db.migrate()
    storage = StorageLayout(s.resolved_media_root(), s.resolved_temp_dir())
    storage.ensure_root()

    # One project for all scenarios.
    proj_repo = ProjectRepository(db)
    proj = proj_repo.create("phase5-scenarios", storage_path="")
    storage.create_project_layout(proj.id)

    q = JobQueue(db, s)
    ffmpeg = FFmpegService()
    art_repo = ArtifactRepository(db)
    sv_repo = SourceVideoRepository(db)
    refr_cfg = ReframingConfig(ema_alpha=0.6, max_center_velocity=0.25, min_track_frames=2)
    rc = RenderConfig(
        width=s.render_width, height=s.render_height,
        fps=s.render_fps, crf=s.render_crf,
        preset=s.render_preset, gblur_sigma=s.render_gblur_sigma,
    )

    results: list[dict] = []

    # Load or init scenario source-ID state.
    existing: dict = {}
    if STATE.exists():
        try:
            existing = {k: v for k, v in json.loads(STATE.read_text()).items()}
        except Exception:
            existing = {}
    new_source_ids: dict[str, str] = {}

    for name, desc in SCENARIOS:
        src_path = SOURCES / f"src_{name}.mp4"

        # --- Generate source (skip if file exists to stabilize sha256) ---
        if src_path.exists():
            gen_ms = 0
        else:
            t0 = time.monotonic()
            make_source(name, src_path)
            gen_ms = (time.monotonic() - t0) * 1000

        sha = sha256_file(src_path)

        # Reuse existing source row if sha matches.
        prev = existing.get(name)
        if prev and prev.get("sha") == sha:
            src_id = prev["source_id"]
            src_reuse = True
        else:
            src = sv_repo.register(
                proj.id, src_path.name, storage_path=str(src_path),
                media_info={"has_audio": True,
                            "video": {"width": 1920, "height": 1080}},
            )
            src = sv_repo.finalize_import(
                src.id, sha256=sha,
                size_bytes=int(src_path.stat().st_size),
                storage_path=str(src_path),
            )
            src_id = src.id
            src_reuse = False
        new_source_ids[name] = {"sha": sha, "source_id": src_id}

        # Real job row for artifact FKs.
        vis_job = q.enqueue("visualize", {"scenario": name},
                            project_id=proj.id, source_id=src_id)

        paths = storage.project_paths(proj.id)
        vis_dir = paths.analysis / "vision" / f"sc_{name}"
        vis_dir.mkdir(parents=True, exist_ok=True)

        # --- Scene detection (REAL) ---
        scene_doc = None
        scene_outcome = "n/a"
        t0 = time.monotonic()
        try:
            detector = PySceneDetectDetector(s.scene_threshold, s.scene_min_scene_len)
            raw = detector.detect(src_path)
            scene_doc = build_scenes_document(
                raw,
                source_sha256=sha,
                threshold=s.scene_threshold,
                min_scene_len=s.scene_min_scene_len,
                source_duration_s=6.0,
                created_at=datetime.now(UTC),
            )
            scene_outcome = f"{len(scene_doc.scenes)}scenes"
        except SceneError as exc:
            scene_outcome = f"error:{exc}"
        scene_ms = (time.monotonic() - t0) * 1000

        # --- Vision analysis (REAL FFmpeg + basic MotionDetector) ---
        t0 = time.monotonic()
        analysis = run_vision_analysis(
            ffmpeg,
            video_path=src_path,
            source_id=src_id,
            source_sha256=sha,
            candidate_id=f"sc_{name}",
            start_s=0.0, end_s=6.0,
            settings=s, scenes=scene_doc,
            project_id=proj.id, job_id=vis_job.id,
            artifact_repo=art_repo,
            analysis_meta={"scenario": name},
            art_dir=vis_dir,
        )
        vis_ms = (time.monotonic() - t0) * 1000
        frame_count = len(analysis.frames)
        track_count = len({t.track_id for t in analysis.tracks})
        motion_frames = len({d.frame_id for d in analysis.detections})

        # --- Reframing plan (REAL) ---
        plan: ReframingPlan | None = None
        plan_outcome = "no-track"
        t0 = time.monotonic()
        try:
            plan = build_reframing_plan(
                analysis,
                source_width=1920, source_height=1080,
                output_width=1080, output_height=1920,
                scenes=scene_doc, cfg=refr_cfg,
                project_id=proj.id, job_id=vis_job.id,
                source_id=src_id, source_sha256=sha,
                artifact_repo=art_repo,
                plan_dir=vis_dir,
            )
            plan_outcome = ("no-eligible-track" if plan is None
                            else f"plan-{len(plan.keyframes)}kf")
        except Exception as exc:
            plan_outcome = f"error:{exc}"
        plan_ms = (time.monotonic() - t0) * 1000

        # --- Centered render (REAL FFmpeg) ---
        t0 = time.monotonic()
        centered_out = RENDERS / f"centered_{name}.mp4"
        render_vertical(
            ffmpeg,
            source_path=src_path,
            start_s=0.0, end_s=6.0, audio_wav=None,
            out_path=centered_out, cfg=rc, plan=None,
        )
        centered_ms = (time.monotonic() - t0) * 1000
        c_info = ffmpeg.probe(centered_out)

        # --- Smart render (REAL FFmpeg with plan) ---
        t0 = time.monotonic()
        smart_out = RENDERS / f"smart_{name}.mp4"
        smart_outcome = "smart"
        try:
            render_vertical(
                ffmpeg,
                source_path=src_path,
                start_s=0.0, end_s=6.0, audio_wav=None,
                out_path=smart_out, cfg=rc, plan=plan,
            )
        except Exception as exc:
            smart_outcome = f"fallback:{exc}"
            render_vertical(
                ffmpeg,
                source_path=src_path,
                start_s=0.0, end_s=6.0, audio_wav=None,
                out_path=smart_out, cfg=rc, plan=None,
            )
        smart_ms = (time.monotonic() - t0) * 1000
        s_info = ffmpeg.probe(smart_out)

        row = {
            "scenario": name,
            "description": desc,
            "reuse": src_reuse,
            "scene_outcome": scene_outcome,
            "frames_analyzed": frame_count,
            "motion_frames": motion_frames,
            "tracks_found": track_count,
            "vision_ms": round(vis_ms),
            "scene_ms": round(scene_ms),
            "gen_ms": round(gen_ms),
            "plan_ms": round(plan_ms),
            "plan_outcome": plan_outcome,
            "plan_keyframes": len(plan.keyframes) if plan else 0,
            "plan_fp": plan.fingerprint if plan else None,
            "crop_x_range": ([min(k.crop_x for k in plan.keyframes),
                              max(k.crop_x for k in plan.keyframes)]
                             if plan else None),
            "centered_sha": sha256_file(centered_out)[:16],
            "smart_sha": sha256_file(smart_out)[:16],
            "centered": {
                "file": str(centered_out),
                "dims": f"{c_info.video.width}x{c_info.video.height}",
                "codec": c_info.video.codec,
                "fps": c_info.video.frame_rate,
                "ms": round(centered_ms),
            },
            "smart": {
                "file": str(smart_out),
                "dims": f"{s_info.video.width}x{s_info.video.height}",
                "codec": s_info.video.codec,
                "fps": s_info.video.frame_rate,
                "ms": round(smart_ms),
                "outcome": smart_outcome,
            },
        }
        results.append(row)
        STATE.write_text(json.dumps(new_source_ids, indent=2))

        print(f"\n{'='*60}")
        print(f"SCENARIO: {name} — {desc}")
        print(f"{'='*60}")
        print(f"  scene:     {scene_outcome} ({scene_ms:.0f}ms)")
        print(f"  vision:    {frame_count} frames, {motion_frames} motion, "
              f"{track_count} tracks ({vis_ms:.0f}ms)")
        print(f"  plan:      {plan_outcome} ({plan_ms:.0f}ms)")
        cv = c_info.video
        sv = s_info.video
        print(f"  centered:  {cv.width}x{cv.height} {cv.codec} "
              f"({centered_ms:.0f}ms)")
        print(f"  smart:     {sv.width}x{sv.height} {sv.codec} "
              f"({smart_ms:.0f}ms) [{smart_outcome}]")

    # --- Summary table ---
    print(f"\n{'='*75}")
    print("SUMMARY")
    print(f"{'='*75}")
    hdr = (f"{'Scenario':<14} {'Scenes':>7} {'Frames':>6} {'Motion':>6} "
           f"{'Tracks':>6} {'Plan':>10} {'CropX range':>12} "
           f"{'Ctr ms':>7} {'Smrt ms':>8} {'Smart≠Ctr':>10}")
    print(hdr)
    print("-" * len(hdr))
    for r in results:
        crop = (f"{r['crop_x_range'][0]}-{r['crop_x_range'][1]}"
                if r["crop_x_range"] else "-")
        differs = r["smart_sha"] != r["centered_sha"]
        print(
            f"{r['scenario']:<14} "
            f"{r['scene_outcome']:>7} "
            f"{r['frames_analyzed']:>6} "
            f"{r['motion_frames']:>6} "
            f"{r['tracks_found']:>6} "
            f"{r['plan_outcome']:>10} "
            f"{crop:>12} "
            f"{r['centered']['ms']:>6}ms "
            f"{r['smart']['ms']:>7}ms "
            f"{'YES' if differs else 'identical':>10}"
        )

    # --- A/B comparison: identical bytes ⇒ centered fallback, else tracked ---
    differ = sum(1 for r in results
                 if r["smart_sha"] != r["centered_sha"])
    plans_generated = sum(1 for r in results if r["plan_keyframes"] > 0)
    print(f"\nSmart render content differs from centered: {differ}/6")
    print(f"Plans generated: {plans_generated}/6")

    REPORT.write_text(json.dumps(results, indent=2))
    print(f"\nReport: {REPORT}")
    print(f"Renders: {RENDERS}")


if __name__ == "__main__":
    main()
