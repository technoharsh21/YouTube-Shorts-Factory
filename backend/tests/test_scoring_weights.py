"""Scoring weights configurability (Stabilize phase, Bug 1).

``_scoring_weights()`` used to ignore its input and always return fresh
defaults — user-configurable weights did not exist. These tests prove:

1. default requirements produce the historical default scoring,
2. custom weights change the score,
3. custom weights change the ranking,
4. invalid weights are rejected,
5. stored requirements without weights stay valid and score identically.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from shorts_factory.candidates.model import Candidate, CandidateSignals
from shorts_factory.candidates.requirements import ShortRequirements
from shorts_factory.candidates.scoring import ScoringWeights, score_candidate
from shorts_factory.config import Settings
from shorts_factory.db.database import Database
from shorts_factory.db.repos import (
    CandidateRepository,
    CandidateRunRepository,
    ProjectRepository,
    SourceVideoRepository,
)
from shorts_factory.jobs.queue import JobQueue
from shorts_factory.pipeline.candidates import CandidateDeps

#: The historical (Phase 3) constants. If these ever change, the ranking
#: changed — this test is the tripwire, and defaults must never drift.
HISTORICAL_DEFAULTS = {
    "hook_strength": 0.25,
    "visual_interest": 0.10,
    "audio_clarity": 0.10,
    "context_completeness": 0.15,
    "novelty": 0.10,
    "narration_fit": 0.05,
    "duration_fit": 0.25,
    "duplicate_penalty": 0.20,
}


# ---------------------------------------------------------------------------
# 1 + 4 + 5 — requirements-level validation
# ---------------------------------------------------------------------------


class TestRequirementsWeights:
    def test_defaults_are_the_historical_constants(self) -> None:
        assert ShortRequirements().scoring_weights.model_dump() == (
            HISTORICAL_DEFAULTS)

    def test_legacy_stored_requirements_stay_valid(self) -> None:
        """Pre-Stabilize requirement blobs (no scoring_weights key)."""
        legacy: dict[str, Any] = {
            "count": 5, "min_duration_s": 15.0, "max_duration_s": 60.0,
            "content_type": "interesting", "language": "en", "subject": "",
            "topic": "", "custom_instruction": "",
            "narration_preference": "any", "tone": "", "exclude": [],
        }
        req = ShortRequirements.model_validate(legacy)
        assert req.scoring_weights == ScoringWeights()

    def test_defaults_score_byte_identically(self) -> None:
        c = _candidate("a", hook=0.9, duration_fit=0.4)
        expected = _score_copy(c, ScoringWeights())
        got = _score_copy(_candidate("a", hook=0.9, duration_fit=0.4),
                          ShortRequirements().scoring_weights)
        assert got == expected

    @pytest.mark.parametrize("bad", [
        {"hook_strength": -0.1},                     # negative
        {k: 0.0 for k in HISTORICAL_DEFAULTS
         if k != "duplicate_penalty"},               # all signal weights zero
        {"duration_fit": 11.0},                      # absurd magnitude
        {"duplicate_penalty": 1.5},                  # penalty > 1
    ])
    def test_invalid_weights_rejected(self, bad: dict[str, float]) -> None:
        with pytest.raises(ValidationError):
            ShortRequirements(scoring_weights=bad)

    def test_custom_weights_round_trip(self) -> None:
        req = ShortRequirements(
            scoring_weights=ScoringWeights(hook_strength=3.0,
                                           duration_fit=0.25))
        again = ShortRequirements.model_validate(req.model_dump())
        assert again.scoring_weights.hook_strength == 3.0


# ---------------------------------------------------------------------------
# 2 + 3 — the score stage actually uses the requirements weights
# ---------------------------------------------------------------------------


def _candidate(cid: str, *, hook: float | None = None,
               duration_fit: float = 0.5) -> Candidate:
    ai: dict[str, Any] | None = (
        {"hook_strength": hook, "reasoning": "t"} if hook is not None
        else None)
    return Candidate(
        candidate_id=cid, run_id="run1", project_id="proj1",
        source_id="src1", source_sha256="a" * 64,
        start_s=0.0, end_s=30.0, duration_s=30.0,
        transcript_segment_ids=["seg1"], status="proposed",
        signals=CandidateSignals(duration_fit=duration_fit,
                                 audio_available=True),
        ai_evaluation=ai,
        created_at=datetime.now(UTC),
    )


def _score_copy(c: Candidate, w: ScoringWeights) -> dict[str, Any]:
    score_candidate(c, w)
    assert c.score_breakdown is not None
    return dict(c.score_breakdown)


def _seed(tmp_path: Path, requirements: ShortRequirements) -> tuple[
        JobQueue, CandidateDeps, str, str, str]:
    settings = Settings(_env_file=None, db_path=tmp_path / "db.sqlite",
                        media_root=tmp_path / "m", temp_dir=tmp_path / "t")
    db = Database(settings.resolved_db_path())
    db.migrate()
    proj = ProjectRepository(db).create("p", storage_path="/tmp/p")
    src = SourceVideoRepository(db).register(
        proj.id, "v.mp4", "/tmp/v.mp4", {"has_audio": True})
    runs = CandidateRunRepository(db)
    run = runs.create(
        project_id=proj.id, source_id=src.id, source_sha256="a" * 64,
        requirements=requirements.model_dump(),
        requirements_fingerprint=requirements.config_fingerprint())
    queue = JobQueue(db, settings, make_runner=lambda: None)
    deps = CandidateDeps(
        sources=SourceVideoRepository(db),
        artifacts=None,  # type: ignore[arg-type] — score stage does not use it
        runs=runs,
        candidates=CandidateRepository(db),
        ai_jobs=None,  # type: ignore[arg-type]
        settings=settings,
    )
    return queue, deps, run["id"], proj.id, src.id


def _run_score_stage(tmp_path: Path, requirements: ShortRequirements,
                     cands: list[Candidate]) -> dict[str, float]:
    from shorts_factory.pipeline.candidates import handle_score

    queue, deps, run_id, proj_id, src_id = _seed(tmp_path, requirements)
    for c in cands:
        c.run_id, c.project_id, c.source_id = run_id, proj_id, src_id
    deps.candidates.insert_many(cands)
    job = queue.enqueue("score", {"run_id": run_id},
                        idempotency_key=f"score:{run_id}")
    claimed = queue.claim("w1")
    assert claimed is not None and claimed.id == job.id
    handle_score(claimed, queue, deps)
    return {c.candidate_id: c.final_score or 0.0
            for c in deps.candidates.list_for_run(run_id)}


class TestScoreStageUsesWeights:
    def test_default_requirements_reproduce_default_scoring(
        self, tmp_path: Path
    ) -> None:
        """The stage output must equal direct scoring with the historical
        weights — configurability must not silently re-rank anything."""
        expected = {
            "a": _score_copy(_candidate("a", hook=0.9, duration_fit=0.2),
                             ScoringWeights())["final_score"],
            "b": _score_copy(_candidate("b", hook=0.6, duration_fit=0.6),
                             ScoringWeights())["final_score"],
        }
        got = _run_score_stage(
            tmp_path, ShortRequirements(),
            [_candidate("a", hook=0.9, duration_fit=0.2),
             _candidate("b", hook=0.6, duration_fit=0.6)])
        assert got == pytest.approx(expected)

    def test_custom_weights_change_the_score(self, tmp_path: Path) -> None:
        cands_default = [_candidate("a", hook=0.9, duration_fit=0.2)]
        base = _run_score_stage(tmp_path / "d", ShortRequirements(),
                                cands_default)
        custom = ShortRequirements(scoring_weights=ScoringWeights(
            hook_strength=0.25, visual_interest=0.0, audio_clarity=0.0,
            context_completeness=0.0, novelty=0.0, narration_fit=0.0,
            duration_fit=3.0))
        moved = _run_score_stage(tmp_path / "c", custom,
                                 [_candidate("a", hook=0.9,
                                             duration_fit=0.2)])
        assert base["a"] != moved["a"]
        # duration-dominated weights must pull the score toward duration_fit.
        assert moved["a"] < base["a"]

    def test_custom_weights_change_the_ranking(self, tmp_path: Path) -> None:
        default_order = _run_score_stage(
            tmp_path / "d", ShortRequirements(),
            [_candidate("a", hook=0.9, duration_fit=0.2),
             _candidate("b", hook=0.6, duration_fit=0.6)])
        assert default_order["b"] > default_order["a"]

        hook_heavy = ShortRequirements(scoring_weights=ScoringWeights(
            hook_strength=3.0, visual_interest=0.0, audio_clarity=0.0,
            context_completeness=0.0, novelty=0.0, narration_fit=0.0,
            duration_fit=0.05))
        flipped = _run_score_stage(
            tmp_path / "h", hook_heavy,
            [_candidate("a", hook=0.9, duration_fit=0.2),
             _candidate("b", hook=0.6, duration_fit=0.6)])
        assert flipped["a"] > flipped["b"]

    def test_legacy_run_without_weights_scores_like_defaults(
        self, tmp_path: Path
    ) -> None:
        """A run stored BEFORE scoring_weights existed (raw dict without the
        key) must score exactly like a default-weights run."""
        legacy_blob: dict[str, Any] = {
            "count": 5, "min_duration_s": 15.0, "max_duration_s": 60.0,
            "content_type": "interesting", "language": "en", "subject": "",
            "topic": "", "custom_instruction": "",
            "narration_preference": "any", "tone": "", "exclude": [],
        }
        # Validate the legacy blob the way the score stage does.
        req = ShortRequirements.model_validate(legacy_blob)
        got = _run_score_stage(tmp_path / "l", req,
                               [_candidate("a", hook=0.9, duration_fit=0.2)])
        expected = _score_copy(_candidate("a", hook=0.9, duration_fit=0.2),
                               ScoringWeights())["final_score"]
        assert got["a"] == pytest.approx(expected)
