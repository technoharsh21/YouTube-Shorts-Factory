"""Phase 7 pipeline integration: review stamping, versioning, publishability.

Covers:
* validate stamps ready_for_review (only when review absent).
* validate retry does NOT clobber an in-flight review.
* create_version increments version_number and records lineage.
* regenerate_short starts v2 at pending (narrate job enqueued).
* edit_script starts v2 at narrating (skips narrate).
* approved short is_publishable; rejected is not.
* approved v1 becomes non-publishable when an unapproved v2 exists.
* TTS artifact reused when narration content is unchanged.
"""

from __future__ import annotations

import subprocess
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from shorts_factory.candidates.model import Candidate
from shorts_factory.config import Settings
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
from shorts_factory.narration.model import (
    NarrationScript,
    NarrationSegment,
    count_words,
)
from shorts_factory.pipeline.shorts import (
    _HANDLERS,
    ShortDeps,
    build_edited_script,
    edit_script,
    regenerate_short,
)
from shorts_factory.review.model import ReviewChecklist
from shorts_factory.review.service import is_publishable

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def make_deps(db, storage, settings):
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


def job_id(db, settings, short_id, job_type):
    return JobQueue(db, settings).enqueue(
        job_type, {"short_id": short_id}).id


def mock_queue():
    from types import SimpleNamespace
    q = MagicMock()
    q.complete = MagicMock()
    q.fail = MagicMock()
    q.is_cancelled = MagicMock(return_value=False)

    def _enqueue(job_type, input_data, **kw):  # noqa: ANN001, ARG001
        return SimpleNamespace(id="next-job", type=job_type, input=input_data)
    q.enqueue = MagicMock(side_effect=_enqueue)
    return q


#: (segment_id, role, text) — MockProvider's fixed lines, in order (it emits
#: these truncated to the payload's ``max_words``, so a short candidate yields
#: fewer segments; this helper always seeds the full set).
_SCRIPT_LINES: list[tuple[str, str, str]] = [
    ("s1", "hook", "This moment holds one idea worth your full attention."),
    ("s2", "context", "In this clip, the speakers build the point step by step."),
    ("s3", "commentary", "What matters is not the detail but how the point is framed."),
    ("s4", "payoff", "The final seconds land the takeaway, so watch the ending closely."),
]


def script(candidate_id: str, project_id: str, source_id: str):
    """A seeded narration script matching what MockProvider always produces.

    Handlers after narrate (time/tts/compose/render) need a real
    NarrationScript dict; ``word_count``/``full_text`` are consistency-checked
    (never recomputed) by the model, so they are derived here.
    """
    return NarrationScript(
        script_id="narr_p7", candidate_id=candidate_id,
        project_id=project_id, source_id=source_id,
        language="en", narration_disabled=False,
        segments=[
            NarrationSegment(
                segment_id=sid, text=text, role=role,
                relative_start_s=0.0, relative_end_s=0.0,
                word_count=count_words(text))
            for sid, role, text in _SCRIPT_LINES
        ],
        full_text=" ".join(text for _, _, text in _SCRIPT_LINES),
        word_count=sum(count_words(text) for _, _, text in _SCRIPT_LINES),
        estimated_duration_s=0.0,
        candidate_duration_s=6.0,
        origin="generated",
        words_per_minute=150.0,
    ).model_dump(mode="json")


def full_checklist():
    return ReviewChecklist(
        narration_clear=True, narration_matches_moment=True,
        hook_strong=True, framing_ok=True, audio_balanced=True,
        no_render_errors=True, duration_ok=True, requirements_met=True,
    )


def run_handlers(db, settings, deps, short_id: str) -> None:
    """Walk narrate→validate with real handlers (MOCK AI/TTS, REAL ffmpeg)."""
    for stage_name, handler in [
        ("narrate", _HANDLERS["narrate"]),
        ("time",    _HANDLERS["time"]),
        ("tts",     _HANDLERS["tts"]),
        ("compose", _HANDLERS["compose"]),
        ("render",  _HANDLERS["render"]),
        ("validate", _HANDLERS["validate"]),
    ]:
        q = mock_queue()
        handler(
            MagicMock(id=job_id(db, settings, short_id, stage_name),
                      input={"short_id": short_id}),
            q, deps)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def settings(tmp_path):
    return Settings(
        _env_file=None, app_env="test",
        db_path=tmp_path / "db" / "p7pipe.db",
        media_root=tmp_path / "media", temp_dir=tmp_path / "tmp",
        ai_provider="mock", tts_provider="mock",
        render_width=270, render_height=480, render_fps=15,
        render_crf=30, render_preset="ultrafast",
        render_gblur_sigma=5.0,
    )


@pytest.fixture(scope="session")
def src6(tmp_path_factory):
    root = tmp_path_factory.mktemp("p7src")
    out = root / "src6.mp4"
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
        cmd2 = [
            "ffmpeg", "-y",
            "-f", "lavfi", "-i",
            "testsrc2=duration=6:size=320x240:rate=15",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=6",
            "-c:v", "mpeg4", "-c:a", "aac", "-shortest", str(out),
        ]
        res = subprocess.run(cmd2, capture_output=True, text=True)
    if res.returncode != 0:
        pytest.skip("SKIPPED: ffmpeg not available")
    return out


@pytest.fixture
def proj(db, storage, settings):
    p = ProjectRepository(db).create("p7", storage_path="")
    storage.create_project_layout(p.id)
    return p.id


@pytest.fixture
def src_row(db, proj, src6):
    sv = SourceVideoRepository(db)
    s = sv.register(proj, src6.name, storage_path=str(src6),
                    media_info={"has_audio": True})
    sha = sha256_file(src6)
    return sv.finalize_import(s.id, sha256=sha,
                              size_bytes=int(src6.stat().st_size),
                              storage_path=str(src6))


@pytest.fixture
def cand_row(db, src_row):
    run = CandidateRunRepository(db).create(
        project_id=src_row.project_id, source_id=src_row.id,
        source_sha256=src_row.sha256 or "a" * 64,
        requirements={"count": 3}, requirements_fingerprint="fp_p7",
    )
    cand = Candidate(
        candidate_id="c7", run_id=run["id"],
        project_id=src_row.project_id, source_id=src_row.id,
        source_sha256=src_row.sha256 or "a" * 64,
        start_s=0.0, end_s=6.0, duration_s=6.0,
        transcript_segment_ids=["s1"], text="Hook. Context. Payoff.",
        generation_method="transcript_window", generation_config={},
        source_analysis_version={},
        created_at=datetime(2024, 1, 1, tzinfo=UTC),
        status="selected", final_score=0.8, rank=1,
    )
    CandidateRepository(db).insert_many([cand])
    return cand, run


@pytest.fixture
def short_row(db, cand_row):
    cand, run = cand_row
    return ShortRepository(db).create(
        project_id=cand.project_id, source_id=cand.source_id,
        candidate_id=cand.candidate_id, run_id=cand.run_id,
        requirements=run["requirements"],
    )


@pytest.fixture
def short_completed(db, short_row, storage, settings):
    """Short through narrate→validate → completed (MOCK AI/TTS, REAL ffmpeg)."""
    deps = make_deps(db, storage, settings)
    run_handlers(db, settings, deps, short_row["id"])
    return ShortRepository(db).get(short_row["id"])


# ---------------------------------------------------------------------------
# validate stamps ready_for_review
# ---------------------------------------------------------------------------

class TestValidateStampsReview:
    def test_validate_stamps_ready_for_review(self, short_completed):
        assert short_completed["status"] == "completed"
        assert "review" in (short_completed.get("meta") or {})
        assert short_completed["meta"]["review"]["status"] == "ready_for_review"

    def test_validate_retry_does_not_clobber_inflight(
        self, db, short_completed, storage, settings,
    ):
        """A validate retry on an in-review short does NOT reset review."""
        shorts = ShortRepository(db)
        # Simulate: someone clicked Start while we retry validate.
        meta = dict(short_completed["meta"])
        meta["review"] = {
            "status": "reviewing",
            "reviewer": "alice",
            "created_at": "2024-01-01T00:00:00+00:00",
            "updated_at": "2024-01-01T00:00:00+00:00",
        }
        shorts.set_stage_output(short_completed["id"], meta=meta)

        # Re-run validate (simulating a worker retry).
        deps = make_deps(db, storage, settings)
        q = mock_queue()
        _HANDLERS["validate"](
            MagicMock(
                id=job_id(db, settings, short_completed["id"], "validate"),
                input={"short_id": short_completed["id"]}),
            q, deps)

        refreshed = shorts.get(short_completed["id"])
        assert refreshed["meta"]["review"]["status"] == "reviewing"


# ---------------------------------------------------------------------------
# Versioning
# ---------------------------------------------------------------------------

class TestVersioning:
    def test_create_version_increments(self, db, short_completed):
        shorts = ShortRepository(db)
        v2 = shorts.create_version(short_completed)
        assert v2["meta"]["version"]["version_number"] == 2
        assert v2["meta"]["version"]["parent_short_id"] == short_completed["id"]
        assert v2["meta"]["version"]["lineage"] == [short_completed["id"]]

    def test_regenerate_starts_at_pending(self, db, settings, short_completed):
        shorts = ShortRepository(db)
        q = mock_queue()
        new_row, job = regenerate_short(
            q, shorts, short_completed,
            requested_changes="Make the hook punchier.")
        assert new_row["meta"]["version"]["version_number"] == 2
        assert new_row["status"] == "pending"       # pipeline re-entered
        assert job.input["short_id"] == new_row["id"]
        # A new version has no stored plan, so it re-plans the edit from
        # scratch (reviewer feedback included) instead of reusing v1's cut.
        assert job.type == "direct"

    def test_edit_script_starts_at_narrating(self, db, settings, short_completed):
        shorts = ShortRepository(db)
        scr = script(
            short_completed["candidate_id"],
            short_completed["project_id"],
            short_completed["source_id"],
        )
        shorts.set_stage_output(short_completed["id"], narration=scr)

        # Reload so build_edited_script sees the seeded narration (the fixture
        # return value is stale after set_stage_output).
        refreshed = shorts.get(short_completed["id"])
        assert len(refreshed["narration"]["segments"]) == len(_SCRIPT_LINES)
        edited = build_edited_script(
            refreshed,
            [
                "A sharper hook to grab attention.",
                "In this clip, the speakers build the point step by step.",
                "What matters is not the detail but how the point is framed.",
                "The final seconds land the takeaway, so watch the ending closely.",
            ])
        q = mock_queue()
        new_row, job = edit_script(q, shorts, refreshed, narration=edited)
        assert new_row["meta"]["version"]["version_number"] == 2
        assert new_row["status"] == "narrating"     # pre-seeded → job starts at `time`
        assert new_row["narration"]["segments"][0]["text"] == \
            "A sharper hook to grab attention."

    def test_list_for_candidate_ordered(self, db, short_completed):
        shorts = ShortRepository(db)
        v2 = shorts.create_version(short_completed)
        all_v = shorts.list_for_candidate(short_completed["candidate_id"])
        assert [s["id"] for s in all_v] == [short_completed["id"], v2["id"]]


# ---------------------------------------------------------------------------
# Publishability gate
# ---------------------------------------------------------------------------

class TestPublishability:
    def _approve(self, db, short: dict) -> None:
        """Stamp an approval, keeping the short's REAL rendered output file.

        The publishability gate checks that the MP4 exists on disk, so the
        approval is stamped on the artifact validate actually produced.
        """
        ShortRepository(db).set_stage_output(short["id"], meta={
            "review": {
                "status": "approved",
                "reviewer": "alice",
                "created_at": "2024-01-01T00:00:00+00:00",
                "updated_at": "2024-01-01T00:00:00+00:00",
                "approved_at": "2024-01-01T00:00:00+00:00",
            }
        }, output_path=short["output_path"])

    def _reject(self, db, short_id):
        ShortRepository(db).set_stage_output(short_id, meta={
            "review": {
                "status": "rejected",
                "reviewer": "alice",
                "created_at": "2024-01-01T00:00:00+00:00",
                "updated_at": "2024-01-01T00:00:00+00:00",
                "reason": "Audio distorted.",
            }
        })

    def test_approved_is_publishable(self, db, short_completed):
        assert short_completed["output_path"] and Path(
            short_completed["output_path"]).is_file()
        self._approve(db, short_completed)
        shorts = ShortRepository(db)
        s = shorts.get(short_completed["id"])
        versions = shorts.list_for_candidate(short_completed["candidate_id"])
        ok, reasons = is_publishable(s, versions)
        assert ok is True
        assert reasons == []

    def test_rejected_not_publishable(self, db, short_completed):
        self._reject(db, short_completed["id"])
        shorts = ShortRepository(db)
        s = shorts.get(short_completed["id"])
        versions = shorts.list_for_candidate(short_completed["candidate_id"])
        ok, reasons = is_publishable(s, versions)
        assert ok is False
        assert any("rejected" in r for r in reasons)

    def test_approved_v1_not_publishable_when_v2_unapproved(
        self, db, short_completed,
    ):
        """v1 approval does not carry forward to an unapproved v2."""
        self._approve(db, short_completed)
        shorts = ShortRepository(db)
        v2 = shorts.create_version(short_completed)
        versions = shorts.list_for_candidate(short_completed["candidate_id"])
        ok1, _ = is_publishable(shorts.get(short_completed["id"]), versions)
        ok2, _ = is_publishable(shorts.get(v2["id"]), versions)
        assert ok1 is False   # superseded by newer unapproved v2
        assert ok2 is False   # v2 not approved

    def test_approved_v2_publishable_v1_not(
        self, db, short_completed, storage, settings,
    ):
        """Only the newest approved version is publishable: v2 is regenerated,
        re-rendered to completed, then approved — v1 (superseded, only
        ready_for_review) is not."""
        shorts = ShortRepository(db)
        deps = make_deps(db, storage, settings)
        v2_row, _ = regenerate_short(
            mock_queue(), shorts, short_completed, requested_changes="")
        run_handlers(db, settings, deps, v2_row["id"])
        v2 = shorts.get(v2_row["id"])
        assert v2["status"] == "completed"
        assert v2["meta"]["version"]["version_number"] == 2
        self._approve(db, v2)

        versions = shorts.list_for_candidate(short_completed["candidate_id"])
        ok1, _ = is_publishable(shorts.get(short_completed["id"]), versions)
        ok2, _ = is_publishable(shorts.get(v2["id"]), versions)
        assert ok1 is False
        assert ok2 is True


# ---------------------------------------------------------------------------
# Artifact reuse: unchanged narration → same fingerprint → TTS reused
# ---------------------------------------------------------------------------

class TestArtifactReuse:
    def test_regenerate_reuses_tts_when_narration_unchanged(
        self, db, settings, storage, short_completed,
    ):
        """Regenerate with zero feedback: MockProvider is deterministic per
        candidate_id → same full_text → same TTS/render fingerprints."""
        shorts = ShortRepository(db)
        deps = make_deps(db, storage, settings)

        v1 = shorts.get(short_completed["id"])

        # Regenerate with no feedback → v2 at pending (narrate enqueued).
        q = mock_queue()
        v2_row, _ = regenerate_short(q, shorts, v1, requested_changes="")

        # Run v2 through all stages (same Mock AI/TTS, same ffmpeg params).
        run_handlers(db, settings, deps, v2_row["id"])

        v2 = shorts.get(v2_row["id"])
        assert v2["status"] == "completed"
        # Fingerprint-keyed reuse: identical inputs → identical fingerprints.
        assert v2["tts_fingerprint"] == v1["tts_fingerprint"]
        assert v2["audio_fingerprint"] == v1["audio_fingerprint"]
        assert v2["render_fingerprint"] == v1["render_fingerprint"]
