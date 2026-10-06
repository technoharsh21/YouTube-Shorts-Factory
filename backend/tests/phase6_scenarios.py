#!/usr/bin/env python3
"""Phase 6 synthetic E2E comparison (spec Part 29 + A/B captions-off proof).

Generates distinct lavfi sources per scenario, runs the full pipeline
(captions off → A/B vs Phase 5; captions on → SRT+ASS+thumbnail validation),
and reports per-scenario outcomes + timing.

Labels: REAL | MOCK | SKIPPED

Run from backend/:
    python tests/phase6_scenarios.py
"""

from __future__ import annotations

import contextlib
import json
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from unittest.mock import MagicMock

from shorts_factory.config import Settings
from shorts_factory.db.database import Database
from shorts_factory.db.repos import (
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
from shorts_factory.narration.model import NarrationScript, NarrationSegment
from shorts_factory.pipeline.shorts import ShortDeps, _h_caption, _h_thumbnail
from shorts_factory.render.vertical import RenderConfig, render_vertical
from shorts_factory.storage.layout import StorageLayout
from shorts_factory.thumbnails.extract import validate_thumbnail_file
from shorts_factory.vision.reframing import ReframingConfig
from shorts_factory.vision.service import build_reframing_plan, run_vision_analysis

BASE = Path("/tmp/phase6_scenarios")
SOURCES = BASE / "sources"
RENDERS = BASE / "renders"
CAPTIONS_DIR = BASE / "captions"
THUMBS_DIR = BASE / "thumbs"
REPORT = BASE / "phase6_scenarios_report.json"
STATE = BASE / "state.json"

# Same scenarios as Phase 5, but with narration.
GRAY = "color=c=0x404040:size=1920x1080:rate=30:duration=6"
PATCH = "testsrc2=s=400x400:r=30:d=6"
SCENARIOS = [
    ("centered", "Centered box oscillating horizontally"),
    ("left_right", "Box moving left→right"),
    ("right_left", "Box moving right→left"),
    ("two_subjects", "Two boxes, opposite directions"),
    ("no_subject", "Plain gray background (no motion)"),
    ("single_word", "One word, long silence after"),
    ("long_sentences", "Long flowing sentences without breaks"),
    ("punctuation", "Heavy punctuation, many short beats"),
    ("very_short", "Only 2 seconds, 1 caption"),
    ("two_lines", "Captions that wrap to exactly two lines"),
]


def run_ffmpeg(cmd: list[str]) -> subprocess.CompletedProcess:
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    if r.returncode != 0:
        raise RuntimeError(f"ffmpeg failed: {r.stderr[-300:]}")
    return r


def make_source(name: str, out: Path) -> Path:
    enc = ["-c:v", "libx264", "-pix_fmt", "yuv420p",
           "-preset", "ultrafast", "-crf", "23"]
    if name == "no_subject":
        cmd = ["ffmpeg", "-y",
               "-f", "lavfi", "-i", GRAY,
               "-f", "lavfi", "-i", "sine=frequency=440:duration=6",
               "-map", "0:v", "-map", "1:a", *enc,
               "-c:a", "aac", "-shortest", str(out)]
    elif name == "two_subjects":
        cmd = ["ffmpeg", "-y",
               "-f", "lavfi", "-i", GRAY,
               "-f", "lavfi", "-i", PATCH,
               "-f", "lavfi", "-i", PATCH,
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
            # Narration-pattern scenarios reuse the centered video
            "single_word": "760+40*sin(2*PI*t)",
            "long_sentences": "760+40*sin(2*PI*t)",
            "punctuation": "760+40*sin(2*PI*t)",
            "very_short": "760+40*sin(2*PI*t)",
            "two_lines": "760+40*sin(2*PI*t)",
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


def narration_script(candidate_id: str, project_id: str,
                    source_id: str, scenario: str = "") -> dict:
    """Deterministic narration script (mock AI)."""
    return NarrationScript(
        script_id="narr_e2e",
        candidate_id=candidate_id,
        project_id=project_id,
        source_id=source_id,
        language="en",
        narration_disabled=False,
        segments=_segments_for(scenario),
        estimated_duration_s=2.0 if scenario == "very_short" else 6.0,
        candidate_duration_s=2.0 if scenario == "very_short" else 6.0,
        origin="generated",
        words_per_minute=150.0,
    ).model_dump(mode="json")


def _segments_for(scenario: str) -> list:
    """Scenario-specific narration: exercises caption grouping differently."""
    if scenario == "very_short":
        return [
            NarrationSegment(segment_id="s1", text="Quick hook.",
                             role="hook", relative_start_s=0.0,
                             relative_end_s=1.0, word_count=2),
            NarrationSegment(segment_id="s2", text="Done.",
                             role="payoff", relative_start_s=1.2,
                             relative_end_s=2.0, word_count=1),
        ]
    if scenario == "single_word":
        return [
            NarrationSegment(segment_id="s1", text="Stop.",
                             role="hook", relative_start_s=0.0,
                             relative_end_s=0.5, word_count=1),
            NarrationSegment(segment_id="s2", text="Now listen closely.",
                             role="context", relative_start_s=1.5,
                             relative_end_s=3.0, word_count=3),
            NarrationSegment(segment_id="s3", text="The payoff arrives here.",
                             role="payoff", relative_start_s=3.5,
                             relative_end_s=6.0, word_count=4),
        ]
    if scenario == "long_sentences":
        return [
            NarrationSegment(
                segment_id="s1",
                text=("This narration has a very long unbroken "
                      "stream of words that keeps going and going."),
                role="hook", relative_start_s=0.0,
                relative_end_s=3.0, word_count=15),
            NarrationSegment(
                segment_id="s2",
                text=("Another long sentence that flows straight through "
                      "without pausing for breath at all."),
                role="payoff", relative_start_s=3.0,
                relative_end_s=6.0, word_count=13),
        ]
    if scenario == "punctuation":
        return [
            NarrationSegment(segment_id="s1", text="Wait. What?",
                             role="hook", relative_start_s=0.0,
                             relative_end_s=1.0, word_count=2),
            NarrationSegment(segment_id="s2", text="Yes! Really. Okay.",
                             role="context", relative_start_s=1.2,
                             relative_end_s=2.5, word_count=3),
            NarrationSegment(segment_id="s3", text="Boom. Done. Fin.",
                             role="payoff", relative_start_s=2.8,
                             relative_end_s=6.0, word_count=3),
        ]
    if scenario == "two_lines":
        return [
            NarrationSegment(
                segment_id="s1",
                text=("This caption is quite long and it should "
                      "wrap onto two lines cleanly at the end"),
                role="hook", relative_start_s=0.0,
                relative_end_s=2.0, word_count=16),
            NarrationSegment(
                segment_id="s2",
                text=("Another very long sentence that also wraps "
                      "to exactly two lines for good measure"),
                role="context", relative_start_s=2.2,
                relative_end_s=4.5, word_count=14),
            NarrationSegment(segment_id="s3", text="Short close.",
                             role="payoff", relative_start_s=4.8,
                             relative_end_s=6.0, word_count=2),
        ]
    # Default (centered, left_right, right_left, two_subjects, no_subject)
    return [
        NarrationSegment(segment_id="s1", text="This is the hook.",
                         role="hook", relative_start_s=0.0,
                         relative_end_s=1.5, word_count=4),
        NarrationSegment(segment_id="s2", text="Here is the main point.",
                         role="context", relative_start_s=1.5,
                         relative_end_s=3.5, word_count=5),
        NarrationSegment(segment_id="s3", text="And the payoff lands here.",
                         role="payoff", relative_start_s=3.5,
                         relative_end_s=6.0, word_count=5),
    ]


def _mock_queue():
    q = MagicMock()
    q.complete = MagicMock()
    q.fail = MagicMock()
    q.enqueue = MagicMock(return_value=MagicMock(id="next-job"))
    q.is_cancelled = MagicMock(return_value=False)
    return q


def _real_job_id(queue: JobQueue, short_id: str, job_type: str) -> str:
    import uuid
    return queue.enqueue(
        job_type, {"short_id": short_id},
        idempotency_key=f"e2e-{job_type}-{short_id}-{uuid.uuid4().hex}").id


def main() -> None:
    BASE.mkdir(exist_ok=True)
    SOURCES.mkdir(exist_ok=True)
    RENDERS.mkdir(exist_ok=True)
    CAPTIONS_DIR.mkdir(exist_ok=True)
    THUMBS_DIR.mkdir(exist_ok=True)

    # ---- Settings (two variants: captions off / on) ----
    s_off = Settings(
        _env_file=None, app_env="test",
        db_path=str(BASE / "test_off.db"),
        media_root=str(BASE / "media"),
        temp_dir=str(BASE / "tmp"),
        ai_provider="mock", tts_provider="mock",
        render_width=320, render_height=480, render_fps=15,
        render_crf=30, render_preset="ultrafast", render_gblur_sigma=5.0,
        captions_enabled=False,
        vision_enabled=True, vision_detector="basic",
        vision_min_confidence=0.05,
        vision_sample_fps=2.0, vision_max_frames=30,
        scene_threshold=27.0, scene_min_scene_len=15,
    )

    # Captions ON + thumbnails ON settings
    s_on = Settings(
        _env_file=None, app_env="test",
        db_path=str(BASE / "test_on.db"),
        media_root=str(BASE / "media"),
        temp_dir=str(BASE / "tmp"),
        ai_provider="mock", tts_provider="mock",
        render_width=320, render_height=480, render_fps=15,
        render_crf=30, render_preset="ultrafast", render_gblur_sigma=5.0,
        captions_enabled=True,
        caption_source="narration",
        caption_language="en",
        caption_font_size=18,
        caption_margin_left=8,
        caption_margin_right=8,
        caption_margin_top=12,
        caption_margin_bottom=48,
        caption_line_chars=16,
        caption_max_chars=32,
        caption_max_words=4,
        thumbnails_enabled=True,
        thumbnail_width=320,
        thumbnail_height=180,
        vision_enabled=True, vision_detector="basic",
        vision_min_confidence=0.05,
        vision_sample_fps=2.0, vision_max_frames=30,
        scene_threshold=27.0, scene_min_scene_len=15,
    )

    for s in [s_off, s_on]:
        db = Database(s.resolved_db_path())
        db.migrate()

    storage_off = StorageLayout(s_off.resolved_media_root(), s_off.resolved_temp_dir())
    storage_on = StorageLayout(s_on.resolved_media_root(), s_on.resolved_temp_dir())
    for st in [storage_off, storage_on]:
        st.ensure_root()

    proj_off = ProjectRepository(Database(s_off.resolved_db_path()))
    proj_on = ProjectRepository(Database(s_on.resolved_db_path()))
    proj_off = ProjectRepository(Database(s_off.resolved_db_path()))
    proj_on = ProjectRepository(Database(s_on.resolved_db_path()))
    proj_off_row = proj_off.create("phase6-e2e-off", storage_path="")
    proj_on_row = proj_on.create("phase6-e2e-on", storage_path="")
    storage_off.create_project_layout(proj_off_row.id)
    storage_on.create_project_layout(proj_on_row.id)

    ffmpeg = FFmpegService()
    rc_off = RenderConfig(
        width=s_off.render_width, height=s_off.render_height,
        fps=s_off.render_fps, crf=s_off.render_crf,
        preset=s_off.render_preset, gblur_sigma=s_off.render_gblur_sigma,
    )
    rc_on = RenderConfig(
        width=s_on.render_width, height=s_on.render_height,
        fps=s_on.render_fps, crf=s_on.render_crf,
        preset=s_on.render_preset, gblur_sigma=s_on.render_gblur_sigma,
    )
    refr_cfg = ReframingConfig(ema_alpha=0.6, max_center_velocity=0.25, min_track_frames=2)

    results: list[dict] = []

    existing: dict = {}
    if STATE.exists():
        with contextlib.suppress(Exception):
            existing = json.loads(STATE.read_text())
    new_ids: dict[str, str] = {}

    for name, desc in SCENARIOS:
        print(f"\n{'='*60}")
        print(f"SCENARIO: {name} — {desc}")
        print(f"{'='*60}")

        src_path = SOURCES / f"src_{name}.mp4"
        t0 = time.monotonic()
        if not src_path.exists():
            make_source(name, src_path)
        gen_ms = round((time.monotonic() - t0) * 1000)
        sha = sha256_file(src_path)

        row: dict = {
            "scenario": name, "description": desc,
            "source_gen_ms": gen_ms,
        }

        # ---- Setup repos (shared for OFF variant) ----
        sv_off = SourceVideoRepository(Database(s_off.resolved_db_path()))
        if name in existing and existing[name].get("sha") == sha:
            src_off = sv_off.get(existing[name]["source_id_off"])
            src_off_id = existing[name]["source_id_off"] if src_off else None
            row["source_reused"] = True
        else:
            src_reg = sv_off.register(
                proj_off_row.id, src_path.name, storage_path=str(src_path),
                media_info={"has_audio": True,
                            "video": {"width": 1920, "height": 1080}},
            )
            src_final = sv_off.finalize_import(
                src_reg.id, sha256=sha,
                size_bytes=int(src_path.stat().st_size),
                storage_path=str(src_path),
            )
            src_off_id = src_final.id
            row["source_reused"] = False

        # ---- Vision analysis (REAL) ----
        paths_off = storage_off.project_paths(proj_off_row.id)
        cand_id = f"sc6_{name}"
        vis_dir = paths_off.analysis / "vision" / cand_id
        vis_dir.mkdir(parents=True, exist_ok=True)
        vis_job_id = _real_job_id(
            JobQueue(Database(s_off.resolved_db_path()), s_off),
            cand_id, "visualize")
        t0 = time.monotonic()
        try:
            analysis = run_vision_analysis(
                ffmpeg, video_path=src_path, source_id=src_off_id,
                source_sha256=sha, candidate_id=cand_id,
                start_s=0.0, end_s=6.0, settings=s_off, scenes=None,
                project_id=proj_off_row.id, job_id=vis_job_id,
                artifact_repo=ArtifactRepository(Database(s_off.resolved_db_path())),
                analysis_meta={"scenario": name}, art_dir=vis_dir,
            )
            vision_ms = round((time.monotonic() - t0) * 1000)
            row["vision_ms"] = vision_ms
            row["vision_frames"] = len(analysis.frames)
            row["vision_tracks"] = len({t.track_id for t in analysis.tracks})
            plan = build_reframing_plan(
                analysis, source_width=1920, source_height=1080,
                output_width=s_off.render_width, output_height=s_off.render_height,
                scenes=None, cfg=refr_cfg, project_id=proj_off_row.id,
                job_id=vis_job_id, source_id=src_off_id, source_sha256=sha,
                artifact_repo=ArtifactRepository(Database(s_off.resolved_db_path())),
                plan_dir=vis_dir,
            )
            plan_outcome = f"plan-{len(plan.keyframes)}kf" if plan else "no-track"
        except Exception as exc:
            vision_ms = round((time.monotonic() - t0) * 1000)
            row["vision_ms"] = vision_ms
            row["vision_frames"] = 0
            row["vision_tracks"] = 0
            plan = None
            plan_outcome = f"error:{exc}"
        row["plan_outcome"] = plan_outcome
        print(f"  vision: {row['vision_frames']} frames, {row['vision_tracks']} tracks "
              f"({vision_ms}ms) → {plan_outcome}")

        # ---- SHORT: captions OFF (A/B vs Phase 5) ----
        t0 = time.monotonic()
        run_off = CandidateRunRepository(Database(s_off.resolved_db_path())).create(
            project_id=proj_off_row.id, source_id=src_off_id,
            source_sha256=sha,
            requirements={"count": 1},
            requirements_fingerprint="fp_off",
        )
        cand_off_repo = CandidateRepository(Database(s_off.resolved_db_path()))
        from shorts_factory.candidates.model import Candidate
        cand_off = Candidate(
            candidate_id=cand_id, run_id=run_off["id"],
            project_id=proj_off_row.id, source_id=src_off_id,
            source_sha256=sha, start_s=0.0, end_s=6.0, duration_s=6.0,
            transcript_segment_ids=["s1"], text="Hook. Context. Payoff.",
            generation_method="transcript_window", generation_config={},
            source_analysis_version={},
            created_at=datetime.now(UTC),
            status="selected", final_score=0.8, rank=1,
        )
        with contextlib.suppress(Exception):
            cand_off_repo.insert_many([cand_off])

        shorts_off = ShortRepository(Database(s_off.resolved_db_path()))
        short_off = shorts_off.create(
            project_id=proj_off_row.id, source_id=src_off_id,
            candidate_id=cand_id, run_id=run_off["id"],
            requirements=run_off["requirements"],
        )
        script_off = narration_script(cand_id, proj_off_row.id, src_off_id, scenario=name)
        from shorts_factory.media.hashing import stable_fingerprint
        shorts_off.set_stage_output(
            short_off["id"], narration=script_off,
            narration_fingerprint=stable_fingerprint(script_off),
            meta={"origin": "generated"},
        )
        # Mark as composing (walk through valid statuses)
        for st in ["narrating", "timing", "tts", "composing"]:
            shorts_off.set_status(short_off["id"], st)
        # Render OFF
        out_off = RENDERS / f"off_{name}.mp4"
        render_vertical(
            ffmpeg, source_path=src_path, start_s=0.0, end_s=6.0,
            audio_wav=None, out_path=out_off, cfg=rc_off, plan=plan,
        )
        info_off = ffmpeg.probe(out_off)
        shorts_off.set_stage_output(
            short_off["id"],
            output_path=str(out_off),
            meta={"validation": {"duration_s": 6.0}},
        )
        for st in ["rendering", "validating", "completed"]:
            shorts_off.set_status(short_off["id"], st)
        off_sha = sha256_file(out_off)
        off_ms = round((time.monotonic() - t0) * 1000)
        row["render_off_ms"] = off_ms
        row["render_off_sha16"] = off_sha[:16]
        row["render_off_dims"] = f"{info_off.video.width}x{info_off.video.height}"
        print(f"  OFF:   {row['render_off_dims']} sha={row['render_off_sha16']} "
              f"({off_ms}ms) [A/B baseline]")

        # ---- SHORT: captions ON + thumbnails ON ----
        t0 = time.monotonic()
        sv_on = SourceVideoRepository(Database(s_on.resolved_db_path()))
        src_reg_on = sv_on.register(
            proj_on_row.id, src_path.name, storage_path=str(src_path),
            media_info={"has_audio": True,
                        "video": {"width": 1920, "height": 1080}},
        )
        src_on = sv_on.finalize_import(
            src_reg_on.id, sha256=sha,
            size_bytes=int(src_path.stat().st_size),
            storage_path=str(src_path),
        )
        run_on = CandidateRunRepository(Database(s_on.resolved_db_path())).create(
            project_id=proj_on_row.id, source_id=src_on.id,
            source_sha256=sha,
            requirements={"count": 1},
            requirements_fingerprint="fp_on",
        )
        cand_on = Candidate(
            candidate_id=cand_id, run_id=run_on["id"],
            project_id=proj_on_row.id, source_id=src_on.id,
            source_sha256=sha, start_s=0.0, end_s=6.0, duration_s=6.0,
            transcript_segment_ids=["s1"], text="Hook. Context. Payoff.",
            generation_method="transcript_window", generation_config={},
            source_analysis_version={},
            created_at=datetime.now(UTC),
            status="selected", final_score=0.8, rank=1,
        )
        with contextlib.suppress(Exception):
            CandidateRepository(Database(s_on.resolved_db_path())).insert_many([cand_on])

        shorts_on = ShortRepository(Database(s_on.resolved_db_path()))
        short_on = shorts_on.create(
            project_id=proj_on_row.id, source_id=src_on.id,
            candidate_id=cand_id, run_id=run_on["id"],
            requirements=run_on["requirements"],
        )
        script_on = narration_script(cand_id, proj_on_row.id, src_on.id, scenario=name)
        shorts_on.set_stage_output(
            short_on["id"], narration=script_on,
            narration_fingerprint=stable_fingerprint(script_on),
            meta={"origin": "generated"},
        )
        for st in ["narrating", "timing", "tts", "composing"]:
            shorts_on.set_status(short_on["id"], st)

        # Caption handler (MOCK: uses mock AI narration as script input)
        cap_job_id = _real_job_id(
            JobQueue(Database(s_on.resolved_db_path()), s_on),
            short_on["id"], "caption")
        deps_on = dict(
            sources=SourceVideoRepository(Database(s_on.resolved_db_path())),
            artifacts=ArtifactRepository(Database(s_on.resolved_db_path())),
            runs=CandidateRunRepository(Database(s_on.resolved_db_path())),
            candidates=CandidateRepository(Database(s_on.resolved_db_path())),
            shorts=ShortRepository(Database(s_on.resolved_db_path())),
            ai_jobs=None,
            storage=storage_on,
            settings=s_on,
            media=ffmpeg,
        )
        deps_on = ShortDeps(**deps_on)  # type: ignore[arg-type]

        # Record the vision analysis in the ON-side DB too so
        # _h_thumbnail can pick the visual-peak strategy (the real
        # pipeline has a single DB; here OFF/ON use separate DBs for a
        # clean byte-level A/B baseline, so we mirror the artifact).
        _analysis_json = vis_dir / "vision_analysis.json"
        if _analysis_json.is_file():
            deps_on.artifacts.record(
                kind="vision-analysis",
                storage_path=str(_analysis_json),
                project_id=proj_on_row.id, job_id=None,
                checksum_sha256=sha256_file(_analysis_json),
                size_bytes=_analysis_json.stat().st_size,
                source_id=src_on.id,
                meta={"fingerprint": analysis.fingerprint,
                      "candidate_id": cand_id, "detector": "mirror",
                      "sampling": analysis.sampling},
            )

        _h_caption(
            type("Job", (), {"id": cap_job_id, "input": {"short_id": short_on["id"]}})(),
            _mock_queue(), deps_on)

        cap_meta = shorts_on.get(short_on["id"])["meta"].get("captions") or {}
        row["caption_count"] = cap_meta.get("caption_count", 0)
        row["caption_source"] = cap_meta.get("source")
        row["caption_reused"] = cap_meta.get("reused", False)
        ass_path = cap_meta.get("ass_path")
        srt_path = cap_meta.get("srt_path")
        row["ass_exists"] = Path(ass_path).is_file() if ass_path else False
        row["srt_exists"] = Path(srt_path).is_file() if srt_path else False
        if ass_path:
            ass_text = Path(ass_path).read_text(encoding="utf-8")
            row["ass_has_styles"] = "[V4+ Styles]" in ass_text
            row["ass_has_events"] = "[Events]" in ass_text
            row["ass_has_dialogue"] = "Dialogue:" in ass_text
        if srt_path:
            srt_text = Path(srt_path).read_text(encoding="utf-8")
            row["srt_has_timestamps"] = "-->" in srt_text
            row["srt_lines"] = len(srt_text.strip().splitlines())

        # Render ON (with burned captions)
        out_on = RENDERS / f"on_{name}.mp4"
        render_vertical(
            ffmpeg, source_path=src_path, start_s=0.0, end_s=6.0,
            audio_wav=None, out_path=out_on, cfg=rc_on, plan=plan,
            subtitle_ass_path=Path(ass_path) if ass_path else None,
            subtitle_font_dir=s_on.caption_font_dir or None,
        )
        info_on = ffmpeg.probe(out_on)
        shorts_on.set_stage_output(
            short_on["id"],
            output_path=str(out_on),
            meta={"validation": {"duration_s": 6.0}},
        )
        for st in ["rendering", "validating", "completed"]:
            shorts_on.set_status(short_on["id"], st)
        on_sha = sha256_file(out_on)
        on_ms = round((time.monotonic() - t0) * 1000)
        row["render_on_ms"] = on_ms
        row["render_on_sha16"] = on_sha[:16]
        row["render_on_dims"] = f"{info_on.video.width}x{info_on.video.height}"
        row["captions_on_sha_differs"] = off_sha != on_sha
        print(f"  ON:    {row['render_on_dims']} sha={row['render_on_sha16']} "
              f"({on_ms}ms) captions={row['caption_count']}")
        print(f"  SRT:   exists={row['srt_exists']} timestamps={row.get('srt_has_timestamps')} "
              f"ASS: exists={row['ass_exists']} styles={row.get('ass_has_styles')}")
        print(f"  SHA diff (OFF vs ON): {row['captions_on_sha_differs']}")

        # Thumbnail handler
        thumb_job_id = _real_job_id(
            JobQueue(Database(s_on.resolved_db_path()), s_on),
            short_on["id"], "thumbnail")
        t0 = time.monotonic()
        _h_thumbnail(
            type("Job", (), {"id": thumb_job_id,
                             "input": {"short_id": short_on["id"]}})(),
            _mock_queue(), deps_on)
        thumb_meta = shorts_on.get(short_on["id"])["meta"].get("thumbnail") or {}
        row["thumb_strategy"] = thumb_meta.get("strategy")
        row["thumb_dims"] = f"{thumb_meta.get('width')}x{thumb_meta.get('height')}"
        row["thumb_generated"] = thumb_meta.get("generated", False)
        thumb_path = thumb_meta.get("path")
        row["thumb_exists"] = Path(thumb_path).is_file() if thumb_path else False
        if thumb_path and Path(thumb_path).is_file():
            issues = validate_thumbnail_file(
                ffmpeg, Path(thumb_path),
                target_width=s_on.thumbnail_width,
                target_height=s_on.thumbnail_height,
            )
            row["thumb_validation"] = issues if issues else "ok"
            row["thumb_size_kb"] = Path(thumb_path).stat().st_size // 1024
        else:
            row["thumb_validation"] = "file missing"
            row["thumb_size_kb"] = 0
        thumb_ms = round((time.monotonic() - t0) * 1000)
        row["thumb_ms"] = thumb_ms
        print(f"  THUMB: {row['thumb_strategy']} {row['thumb_dims']} "
              f"({thumb_ms}ms) valid={row['thumb_validation']}")

        results.append(row)
        new_ids[name] = {"sha": sha,
                          "source_id_off": src_off_id,
                          "source_id_on": src_on.id}

        STATE.write_text(json.dumps(new_ids))

    # ---- Summary ----
    print(f"\n{'='*75}")
    print("SUMMARY")
    print(f"{'='*75}")
    hdr = (f"{'Scenario':<14} {'Plan':>10} {'Frames':>6} {'Tracks':>6} "
           f"{'Caps':>4} {'Thumb':>10} {'SHA diff':>9} "
           f"{'Roff ms':>8} {'Ron ms':>8}")
    print(hdr)
    print("-" * len(hdr))
    for r in results:
        plan = r.get("plan_outcome", "-")
        diff = "YES" if r.get("captions_on_sha_differs") else "SAME"
        print(
            f"{r['scenario']:<14} "
            f"{plan:>10} "
            f"{r.get('vision_frames', 0):>6} "
            f"{r.get('vision_tracks', 0):>6} "
            f"{r.get('caption_count', 0):>4} "
            f"{r.get('thumb_strategy') or '-':>10} "
            f"{diff:>9} "
            f"{r.get('render_off_ms', 0):>7}ms "
            f"{r.get('render_on_ms', 0):>7}ms "
        )

    total_cap_ms = sum(r.get("render_on_ms", 0) - r.get("render_off_ms", 0)
                       for r in results)
    print(f"\nCaptions-on render overhead: {total_cap_ms}ms total "
          f"({total_cap_ms / max(len(results), 1):.0f}ms avg)")

    all_ass_ok = all(r.get("ass_exists") for r in results)
    all_srt_ok = all(r.get("srt_exists") for r in results)
    all_thumb_ok = all(r.get("thumb_exists") for r in results)
    all_sha_diff = all(r.get("captions_on_sha_differs") for r in results)
    print(f"\nSRT artifacts: {'ALL OK' if all_srt_ok else 'SOME MISSING'}")
    print(f"ASS artifacts: {'ALL OK' if all_ass_ok else 'SOME MISSING'}")
    print(f"Thumbnails:    {'ALL OK' if all_thumb_ok else 'SOME MISSING'}")
    print(f"SHA differs (captions change output): "
          f"{'CONFIRMED' if all_sha_diff else 'WARNING: captions may not be burned'}")

    REPORT.write_text(json.dumps(results, indent=2))
    print(f"\nReport: {REPORT}")


if __name__ == "__main__":
    main()
