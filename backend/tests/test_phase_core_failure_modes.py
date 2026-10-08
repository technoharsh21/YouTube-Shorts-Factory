"""Phase Core — failure-mode coverage at the Short-pipeline boundary.

The brief requires failures to be VISIBLE and ACTIONABLE — never a silent
Mock fallback or a half-built artifact marked "completed". These tests drive
the real stage handlers (real DB, real repositories) with broken inputs and
assert the short lands in ``failed`` with an actionable error, or the error
surfaces honestly.

Scenario map (10 required):
- AI unavailable ................ test_narrate_ai_unavailable_marks_short_failed
- Malformed AI JSON ............. test_narrate_malformed_ai_json_fails_after_retries
- Timeout / retry / backoff ..... covered: test_queue.py (claim/heartbeat/retry),
                                  test_provider_stream.py (stream timeout),
                                  test_phase13_routing.py (fallback chains)
- TTS failure ................... test_tts_missing_piper_executable_fails_honestly
                                  (+ test_phase4_units.py::test_missing_exe_raises_tts_error)
- FFmpeg render failure ......... test_render_ffmpeg_error_marks_short_failed
- Invalid render output ......... test_validate_corrupt_output_marks_short_failed
- Missing output artifact ....... test_validate_missing_output_marks_short_failed
- Captions silently skipped ..... test_render_without_caption_artifacts_fails
- Cancelled job ................. covered: test_queue.py, test_pipeline.py,
                                  phase6/7/8 scenario suites (cancel mid-chain)
- Duplicate / retry idempotency . covered: test_phase4_pipeline.py reuse guards
                                  (crash-after-tts/render), test_queue.py
                                  (idempotent enqueue), phase14 E2E fingerprint reuse
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from shorts_factory.candidates.model import Candidate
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
from shorts_factory.pipeline import shorts as shorts_mod
from shorts_factory.pipeline.shorts import (
    ShortDeps,
    _h_narrate,
    _h_render,
    _h_tts,
    _h_validate,
)
from shorts_factory.render.vertical import RenderError
from shorts_factory.storage.layout import StorageLayout


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,
        app_env="test",
        db_path=tmp_path / "db" / "ssf.db",
        media_root=tmp_path / "media",
        temp_dir=tmp_path / "tmp",
        ai_provider="mock",
        tts_provider="mock",
        ai_max_retries=1,
        render_width=270,
        render_height=480,
        render_fps=15,
    )


@pytest.fixture
def db(settings: Settings) -> Database:
    d = Database(settings.resolved_db_path())
    d.migrate()
    return d


@pytest.fixture
def storage(settings: Settings) -> StorageLayout:
    layout = StorageLayout(settings.resolved_media_root(),
                           settings.resolved_temp_dir())
    layout.ensure_root()
    return layout


@pytest.fixture
def short_row(db: Database, storage: StorageLayout, settings: Settings,
              tmp_path: Path):
    """Pending short on a real project/source/candidate."""
    project = ProjectRepository(db).create("failure-modes", storage_path="")
    storage.create_project_layout(project.id)
    src = SourceVideoRepository(db).register(
        project.id, "fake.mp4", storage_path=str(tmp_path / "fake.mp4"),
        media_info={"has_audio": True})
    run = CandidateRunRepository(db).create(
        project_id=project.id, source_id=src.id, source_sha256="a" * 64,
        requirements={"count": 1}, requirements_fingerprint="fp")
    cand = Candidate(
        candidate_id="cand_fail_001", run_id=run["id"],
        project_id=project.id, source_id=src.id, source_sha256="a" * 64,
        start_s=0.0, end_s=6.0, duration_s=6.0,
        transcript_segment_ids=["seg_1"],
        text="A test transcript for failure probes.",
        created_at=datetime(2024, 1, 1, tzinfo=UTC),
        status="selected", final_score=0.9, rank=1)
    CandidateRepository(db).insert_many([cand])
    s = ShortRepository(db).create(
        project_id=project.id, source_id=src.id,
        candidate_id=cand.candidate_id, run_id=run["id"],
        requirements={"count": 1})
    return s


def make_deps(db: Database, storage: StorageLayout,
              settings: Settings) -> ShortDeps:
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


def make_job(short_id: str) -> MagicMock:
    j = MagicMock()
    j.id = "job-fail-001"
    j.input = {"short_id": short_id}
    return j


def mock_queue() -> MagicMock:
    q = MagicMock()
    q.is_cancelled = MagicMock(return_value=False)
    q.enqueue = MagicMock(return_value=MagicMock(id="next-job"))
    return q


_ORDER = ["pending", "narrating", "timing", "tts",
          "composing", "rendering", "validating", "completed"]


def _advance_to(shorts: ShortRepository, short_id: str, target: str) -> None:
    """Walk status through legal transitions up to ``target``."""
    current = shorts.get(short_id)["status"]
    idx, tgt = _ORDER.index(current), _ORDER.index(target)
    for step in _ORDER[idx + 1:tgt + 1]:
        shorts.set_status(short_id, step)


def timed_script(project_id: str, source_id: str) -> dict[str, Any]:
    return NarrationScript(
        script_id="narr_fail_001", candidate_id="cand_fail_001",
        project_id=project_id, source_id=source_id, language="en",
        segments=[NarrationSegment(
            segment_id="s1", text="Failure probe narration line.",
            role="hook", relative_start_s=0.0, relative_end_s=2.0,
            word_count=4)],
        full_text="Failure probe narration line.", word_count=4,
        estimated_duration_s=6.0, candidate_duration_s=6.0,
        origin="generated", words_per_minute=150.0,
    ).model_dump(mode="json")


# ── 1. AI unavailable — honest failure, never a silent Mock ───────────────────

def test_narrate_ai_unavailable_marks_short_failed(
    db: Database, storage: StorageLayout, settings: Settings, short_row,
) -> None:
    broken = settings.model_copy(update={"ai_provider": "none"})
    deps = make_deps(db, storage, broken)
    _h_narrate(make_job(short_row["id"]), mock_queue(), deps)

    short = ShortRepository(db).get(short_row["id"])
    assert short["status"] == "failed"
    assert "unavailable" in (short["error"] or "").lower()
    assert short["narration"] is None, "must NOT fake a narration"


# ── 2. Malformed AI JSON — retried, then honest failure ───────────────────────

class GarbageProvider:
    name = "garbage"
    model = "garbage-model"

    def __init__(self) -> None:
        self.calls = 0

    def complete(self, system: str, user: str) -> str:  # noqa: ARG002
        self.calls += 1
        return "this is definitely not json <<<<>>>>"


def test_narrate_malformed_ai_json_fails_after_retries(
    db: Database, storage: StorageLayout, settings: Settings, short_row,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    garbage = GarbageProvider()
    monkeypatch.setattr(shorts_mod, "make_provider",
                        lambda *a, **k: garbage)
    # Direct provider path (no fallback router) so the broken provider is
    # exactly what narration sees — same as ai_fallback_enabled=false.
    direct = settings.model_copy(update={"ai_fallback_enabled": False})
    deps = make_deps(db, storage, direct)
    queue = mock_queue()
    _h_narrate(make_job(short_row["id"]), queue, deps)

    short = ShortRepository(db).get(short_row["id"])
    assert short["status"] == "failed"
    assert short["error"], "failure reason must be recorded"
    assert garbage.calls == settings.ai_max_retries + 1, (
        f"expected {settings.ai_max_retries + 1} attempts, got {garbage.calls}")
    assert short["narration"] is None
    payload = queue.complete.call_args.args[1]
    assert payload["status"] == "failed"


# ── 3. TTS failure — broken piper executable surfaces ─────────────────────────

def test_tts_missing_piper_executable_fails_honestly(
    db: Database, storage: StorageLayout, settings: Settings, short_row,
) -> None:
    shorts = ShortRepository(db)
    s = shorts.get(short_row["id"])
    shorts.set_stage_output(
        short_row["id"], narration=timed_script(
            s["project_id"], s["source_id"]),
        narration_fingerprint="fp-narr")
    _advance_to(shorts, short_row["id"], "timing")

    broken = settings.model_copy(update={
        "tts_provider": "piper",
        "piper_executable": "/nonexistent/bin/piper",
        "piper_model": "/nonexistent/voice.onnx",
    })
    deps = make_deps(db, storage, broken)
    queue = mock_queue()
    _h_tts(make_job(short_row["id"]), queue, deps)

    short = shorts.get(short_row["id"])
    assert short["status"] == "failed"
    assert (short["error"] or "").startswith("TTS:"), (
        "TTS failure must record an actionable error")
    assert short["tts_fingerprint"] is None
    assert queue.complete.call_args.args[1]["status"] == "failed"


# ── 4. FFmpeg render failure — RenderError → failed short ─────────────────────

def test_render_ffmpeg_error_marks_short_failed(
    db: Database, storage: StorageLayout, settings: Settings, short_row,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def boom(*a: Any, **k: Any) -> Path:
        raise RenderError("ffmpeg exited 1 while rendering")

    monkeypatch.setattr(shorts_mod, "render_vertical", boom)
    deps = make_deps(db, storage, settings)
    shorts = ShortRepository(db)
    s = shorts.get(short_row["id"])
    _advance_to(shorts, s["id"], "composing")
    shorts.set_stage_output(s["id"], render_fingerprint=None)

    _h_render(make_job(s["id"]), mock_queue(), deps)

    short = shorts.get(s["id"])
    assert short["status"] == "failed"
    assert "render:" in (short["error"] or "")
    assert not short["output_path"], "failed render must not record an output"


# ── 5. Invalid render output — validation rejects corrupt bytes ───────────────

def test_validate_corrupt_output_marks_short_failed(
    db: Database, storage: StorageLayout, settings: Settings, short_row,
    tmp_path: Path,
) -> None:
    shorts = ShortRepository(db)
    s = shorts.get(short_row["id"])
    junk = tmp_path / "junk.mp4"
    junk.write_bytes(b"not a real mp4" * 100)
    shorts.set_stage_output(s["id"], output_path=str(junk))
    _advance_to(shorts, s["id"], "composing")

    deps = make_deps(db, storage, settings)
    _h_validate(make_job(s["id"]), mock_queue(), deps)

    short = shorts.get(s["id"])
    assert short["status"] == "failed"
    assert (short["error"] or "").startswith("validation:"), (
        "corrupt output must fail with an actionable validation error")


# ── 6. Missing output artifact — validate refuses phantom path ────────────────

def test_validate_missing_output_marks_short_failed(
    db: Database, storage: StorageLayout, settings: Settings, short_row,
    tmp_path: Path,
) -> None:
    shorts = ShortRepository(db)
    s = shorts.get(short_row["id"])
    missing = tmp_path / "gone.mp4"
    shorts.set_stage_output(s["id"], output_path=str(missing))
    _advance_to(shorts, s["id"], "composing")

    deps = make_deps(db, storage, settings)
    _h_validate(make_job(s["id"]), mock_queue(), deps)

    short = shorts.get(s["id"])
    assert short["status"] == "failed"
    assert "output missing" in (short["error"] or "")


# ── 7. Captions enabled but artifacts absent — no silent uncaptioned render ───

def test_render_without_caption_artifacts_fails(
    db: Database, storage: StorageLayout, settings: Settings, short_row,
) -> None:
    captions_on = settings.model_copy(update={"captions_enabled": True})
    deps = make_deps(db, storage, captions_on)
    shorts = ShortRepository(db)
    s = shorts.get(short_row["id"])
    _advance_to(shorts, s["id"], "composing")

    _h_render(make_job(s["id"]), mock_queue(), deps)

    short = shorts.get(s["id"])
    assert short["status"] == "failed"
    assert "caption" in (short["error"] or "").lower()


# ── 8. Caption line wrapping never overflows the safe area (Phase Core fix) ──

def test_wrap_lines_balances_instead_of_merging_overflow_tail() -> None:
    """Old bug: greedy wrap producing > max_lines blindly merged the tail,
    creating one over-long line (a real short failed at the caption stage
    with 'estimated text width 913px exceeds safe area 888px')."""
    from shorts_factory.subtitles.grouping import wrap_lines
    from shorts_factory.subtitles.model import CaptionGroupingConfig

    cfg = CaptionGroupingConfig()  # line_chars=20, max_lines=2
    texts = ["Whatever", "they", "said", "about", "the", "coin"]
    lines = wrap_lines(texts, cfg)
    assert len(lines) <= cfg.max_lines
    assert " ".join(lines) == " ".join(texts)
    assert all(len(line) <= cfg.line_chars for line in lines), lines

    # Unlucky word lengths that previously forced 3 greedy lines → merge.
    texts2 = ["abcdefghij", "klmnopqrst", "uvwxyzabcd"]  # 3×10, total 32
    lines2 = wrap_lines(texts2, cfg)
    assert len(lines2) <= cfg.max_lines
    # 32 chars over ≤2 lines: word boundaries force ≥21 on one line — the
    # old bug produced 32 on one line instead.
    assert all(len(line) <= 21 for line in lines2), lines2
    assert " ".join(lines2) == " ".join(texts2)

    # A single word longer than line_chars must survive on its own line.
    lines3 = wrap_lines(["antidisestablishmentarianism", "small"], cfg)
    assert lines3 == ["antidisestablishmentarianism", "small"]


def test_grouping_never_produces_a_line_wider_than_line_chars() -> None:
    """Grouping must break a caption BEFORE it becomes unwrappable: every
    display line fits line_chars (except a lone word longer than the
    budget — words are never broken)."""
    from shorts_factory.subtitles.grouping import group_timed_words
    from shorts_factory.subtitles.model import CaptionGroupingConfig
    from shorts_factory.subtitles.timing import TimedWord

    cfg = CaptionGroupingConfig()  # line_chars=20, max_lines=2, max_words=6
    # 12/12/12: no 2-line wrap of all three fits 20 chars/line.
    words = [
        TimedWord(text="abcdefghijkl", start_s=i * 0.3, end_s=i * 0.3 + 0.2,
                  segment_id="seg-01", origin="narration-segment-word-split")
        for i in range(3)
    ]
    caps = group_timed_words(words, cfg, source="narration", duration_s=5.0)
    joined = " ".join(" ".join(c.lines) for c in caps)
    assert joined == " ".join(w.text for w in words)  # nothing dropped
    for cap in caps:
        assert len(cap.lines) <= cfg.max_lines
        for line in cap.lines:
            assert len(line) <= cfg.line_chars or " " not in line, (
                f"unsafe line {line!r}")
