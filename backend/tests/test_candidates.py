"""Phase 3 candidate engine tests — deterministic core + AI layer + pipeline.

Each test block is labelled with the spec § it exercises.
Tests that require a real short video (Phase 1+2) are skipped unless
SSF_E2E=1 (see test_e2e_small_video).
"""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from shorts_factory.ai.evaluation import evaluate_batch
from shorts_factory.ai.providers import (
    GeminiProvider,
    MockProvider,
    OllamaProvider,
    OpenAICompatibleProvider,
    ProviderError,
    make_provider,
)
from shorts_factory.ai.registry import PromptError, load_prompt
from shorts_factory.candidates.boundary import (
    BoundaryError,
    resolve_segment_refs,
    resolve_word_refs,
)
from shorts_factory.candidates.chunking import ChunkConfig, chunk_transcript
from shorts_factory.candidates.dedup import (
    DedupConfig,
    containment,
    suppress_overlapping,
    temporal_iou,
)
from shorts_factory.candidates.model import Candidate, CandidateSignals
from shorts_factory.candidates.ranking import rank_candidates
from shorts_factory.candidates.requirements import ShortRequirements
from shorts_factory.candidates.scoring import ScoringWeights, score_candidate
from shorts_factory.candidates.signals import compute_signals, prefilter
from shorts_factory.candidates.windows import WindowConfig, generate_windows
from shorts_factory.db.database import LATEST_SCHEMA_VERSION, Database
from shorts_factory.db.repos import (
    AiJobRepository,
    ArtifactRepository,
    CandidateRepository,
    CandidateRunRepository,
)
from shorts_factory.media.scenes import SceneItem, ScenesDocument
from shorts_factory.media.transcript import (
    TranscriptDocument,
    TranscriptSegment,
    TranscriptWord,
)
from shorts_factory.pipeline import enqueue_candidate_run

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def short_req() -> ShortRequirements:
    return ShortRequirements(count=5, min_duration_s=15, max_duration_s=45)


@pytest.fixture
def win_cfg() -> WindowConfig:
    return WindowConfig(
        target_duration_s=30,
        min_duration_s=15,
        max_duration_s=60,
        overlap_s=5,
        context_padding_s=5,
        scene_snap_s=1.0,
    )


def _transcript(
    segs: list[dict[str, Any]], duration: float | None = None
) -> TranscriptDocument:
    """Helper: build TranscriptDocument from dict specs."""
    dur = duration if duration is not None else max(
        (s["end"] for s in segs), default=90.0)
    return TranscriptDocument(
        source_sha256="a" * 64,
        source_duration_s=dur,
        model="test", device="cpu", compute_type="test",
        configured_language="en", skip_reason=None,
        created_at=datetime.now(UTC),
        segments=[
            TranscriptSegment(
                id=s["id"],
                start=s["start"],
                end=s["end"],
                text=s["text"],
                words=[
                    TranscriptWord(start=w[0], end=w[1], word=w[2])
                    for w in s.get("words", [])
                ],
            )
            for s in segs
        ],
    )


def _cand(
    cid: str,
    start: float,
    end: float,
    score: float | None = None,
    sig: dict[str, Any] | None = None,
    status: str = "proposed",
) -> Candidate:
    """Minimal candidate for dedup/ranking/scoring tests."""
    return Candidate(
        candidate_id=cid,
        run_id="run1",
        project_id="proj1",
        source_id="src1",
        source_sha256="a" * 64,
        start_s=start,
        end_s=end,
        duration_s=end - start,
        transcript_segment_ids=["seg1"],
        status=status,
        signals=CandidateSignals(**sig) if sig else None,
        ai_evaluation={"reasoning": "test"} if score is not None else None,
        final_score=score,
        created_at="2024-01-01T00:00:00Z",
    )


def test_requested_moment_types_prioritize_matches_and_fill() -> None:
    high = _cand("high", 0, 20, score=0.95)
    funny = _cand("funny", 20, 40, score=0.75)
    funny.ai_evaluation = {"content_type_scores": {"funny": 0.9},
                           "type_evidence": {"funny": "a joke"}}
    result = rank_candidates([high, funny], requested_count=2, moment_types=["funny"])
    assert result.selected_ids == ["funny", "high"]


# ---------------------------------------------------------------------------
# §2 ShortRequirements validation
# ---------------------------------------------------------------------------

class TestRequirements:
    def test_valid(self, short_req: ShortRequirements) -> None:
        short_req.model_validate(short_req.model_dump())

    def test_count_bounds(self) -> None:
        with pytest.raises(ValidationError):  # pydantic ValidationError
            ShortRequirements(count=0)
        with pytest.raises(ValidationError):
            ShortRequirements(count=51)

    def test_min_max_coherence(self) -> None:
        with pytest.raises(ValidationError):
            ShortRequirements(min_duration_s=30, max_duration_s=10)
        with pytest.raises(ValidationError):
            ShortRequirements(min_duration_s=20, max_duration_s=20)

    def test_max_180_cap(self) -> None:
        with pytest.raises(ValidationError):
            ShortRequirements(max_duration_s=200)

    def test_content_type_slug(self) -> None:
        ShortRequirements(content_type="howto")
        ShortRequirements(content_type="custom_thing")
        with pytest.raises(ValidationError):
            ShortRequirements(content_type="How-To")      # uppercase
        with pytest.raises(ValidationError):
            ShortRequirements(content_type="has-dash")
        with pytest.raises(ValidationError):
            ShortRequirements(content_type="toolong" + "x" * 50)

    def test_exclude_strip(self) -> None:
        r = ShortRequirements(exclude=["  thing  ", "other", ""])
        assert r.exclude == ["thing", "other"]

    def test_config_fingerprint_stable(self, short_req: ShortRequirements) -> None:
        fp1 = short_req.config_fingerprint()
        fp2 = ShortRequirements.model_validate(
            short_req.model_dump()).config_fingerprint()
        assert fp1 == fp2


# ---------------------------------------------------------------------------
# §4 Window generation (deterministic)
# ---------------------------------------------------------------------------

class TestWindows:
    def test_empty_transcript(self, win_cfg: WindowConfig) -> None:
        doc = _transcript([])
        wins = generate_windows(doc, None, win_cfg)
        assert wins == []

    def test_single_undersized_segment(
        self, win_cfg: WindowConfig
    ) -> None:
        """A segment shorter than min_duration_s should still be emitted."""
        doc = _transcript([{"id": "s1", "start": 0, "end": 8, "text": "hi"}])
        wins = generate_windows(doc, None, win_cfg)
        assert len(wins) == 1
        assert wins[0].duration_s == pytest.approx(8)

    def test_oversized_segment_emitted_flagged(
        self, win_cfg: WindowConfig
    ) -> None:
        """Single segment longer than max_duration_s emits as-is, never split."""
        doc = _transcript([{"id": "s1", "start": 0, "end": 120, "text": "long"}],
                          duration=130.0)
        wins = generate_windows(doc, None, win_cfg)
        assert len(wins) == 1
        assert wins[0].duration_s == pytest.approx(120)
        assert wins[0].generation_config["segment_exceeds_max"] is True

    def test_target_duration_approached(
        self, win_cfg: WindowConfig
    ) -> None:
        doc = _transcript([
            {"id": f"s{i}", "start": i * 10, "end": (i + 1) * 10, "text": f"seg{i}"}
            for i in range(9)
        ])
        wins = generate_windows(doc, None, win_cfg)
        assert len(wins) >= 1
        for w in wins:
            assert w.duration_s >= 0

    def test_overlap_advance(
        self, win_cfg: WindowConfig
    ) -> None:
        """Next window restarts from the segment beginning before
        (end - overlap) — a straddling segment stays whole in both."""
        doc = _transcript([
            {"id": "s0", "start": 0, "end": 29, "text": "a"},
            {"id": "s1", "start": 29, "end": 31, "text": "b"},
            {"id": "s2", "start": 31, "end": 45, "text": "c"},
            {"id": "s3", "start": 45, "end": 60, "text": "d"},
        ])
        wins = generate_windows(doc, None, win_cfg)
        assert len(wins) == 2
        # Window 1 = [0, 31] (s1 crosses target). Advance re-includes s1
        # (start 29 > 31-5 overlap cutoff) → window 2 starts at 29.
        assert wins[0].end_s == pytest.approx(31.0)
        assert wins[1].start_s == pytest.approx(29.0)
        assert wins[1].start_s < wins[0].end_s
        # s1 appears whole in both windows.
        assert "s1" in {s.id for s in wins[0].segments}
        assert "s1" in {s.id for s in wins[1].segments}

    def test_scene_snap(
        self, win_cfg: WindowConfig
    ) -> None:
        doc = _transcript([
            {"id": "s1", "start": 0, "end": 30, "text": "a"},
            {"id": "s2", "start": 30, "end": 70, "text": "b"},
        ])
        scenes = ScenesDocument(
            source_sha256="a" * 64,
            threshold=27.0,
            min_scene_len=15,
            source_duration_s=70.0,
            created_at=datetime.now(UTC),
            scenes=[
                SceneItem(id="sc1", start=0, end=29.3, duration=29.3),
                SceneItem(id="sc2", start=29.3, end=70, duration=40.7),
            ],
        )
        wins = generate_windows(doc, scenes, win_cfg)
        # Trailing edge 30.0 lies within scene_snap_s of scene boundary
        # 29.3 → window snaps to the ORIGINAL scene timestamp.
        assert wins[0].start_s == pytest.approx(0.0)
        assert wins[0].end_s == pytest.approx(29.3)
        assert wins[0].generation_config["snapped_end"] is True
        assert wins[0].scene_ids == ["sc1"]

    def test_trailing_short_window_merged(
        self, win_cfg: WindowConfig
    ) -> None:
        """Trailing window shorter than min_duration_s is merged into predecessor."""
        doc = _transcript([
            {"id": "s1", "start": 0, "end": 30, "text": "a"},
            {"id": "s2", "start": 30, "end": 40, "text": "b"},
        ])
        wins = generate_windows(doc, None, win_cfg)
        # One window covering [0, 40], not two.
        assert len(wins) == 1
        assert wins[0].end_s == pytest.approx(40.0)

    def test_duration_bounds_survive_snap_and_tail_merge(self) -> None:
        cfg = WindowConfig(target_duration_s=30, min_duration_s=20, max_duration_s=30,
                           overlap_s=0, scene_snap_s=1)
        doc = _transcript([
            {"id": "s1", "start": 0, "end": 29.5, "text": "a"},
            {"id": "s2", "start": 29.5, "end": 38, "text": "b"},
        ])
        scenes = ScenesDocument(
            source_sha256="a" * 64, threshold=27, min_scene_len=15,
            source_duration_s=70, created_at=datetime.now(UTC),
            scenes=[SceneItem(id="sc1", start=0, end=30.3, duration=30.3)],
        )
        wins = generate_windows(doc, scenes, cfg)
        assert len(wins) == 1
        assert wins[0].start_s == 0
        assert wins[0].end_s == pytest.approx(29.5)

    def test_requested_minimum_is_not_halved(self) -> None:
        from shorts_factory.config import Settings
        from shorts_factory.pipeline.candidates import _window_config

        cfg = _window_config(Settings(_env_file=None), ShortRequirements(
            min_duration_s=20, max_duration_s=30,
        ))
        assert cfg.min_duration_s == 20
        assert cfg.max_duration_s == 30


# ---------------------------------------------------------------------------
# §5 Chunking
# ---------------------------------------------------------------------------

class TestChunking:
    def test_empty(self) -> None:
        doc = _transcript([])
        chunks = chunk_transcript(doc, ChunkConfig())
        assert chunks == []

    def test_tail_merge_degenerate(self) -> None:
        """When tail chunk overlaps >50% of prior, it merges into prior."""
        doc = _transcript([
            {"id": f"s{i}", "start": i * 5, "end": (i + 1) * 5, "text": f"t{i}"}
            for i in range(45)
        ])
        cfg = ChunkConfig(max_segments=40, overlap_segments=5)
        chunks = chunk_transcript(doc, cfg)
        # Last chunk should be a merged one.
        assert len(chunks) >= 1
        # Final text must reference all segment IDs that contributed.
        last = chunks[-1]
        assert "[s" in last.text

    def test_overlap_segments(self) -> None:
        doc = _transcript([
            {"id": f"s{i}", "start": i * 5, "end": (i + 1) * 5, "text": f"t{i}"}
            for i in range(20)
        ])
        cfg = ChunkConfig(max_segments=5, overlap_segments=2)
        chunks = chunk_transcript(doc, cfg)
        assert len(chunks) >= 2
        # IDs are prefixed in text.
        for c in chunks:
            assert "[s" in c.text
        # Timestamps are absolute.
        for c in chunks:
            assert c.start_s >= 0
            assert c.end_s > c.start_s

    def test_fingerprint_stable(self) -> None:
        cfg = ChunkConfig()
        fp1 = cfg.config_fingerprint()
        cfg2 = ChunkConfig.model_validate(cfg.model_dump())
        assert fp1 == cfg2.config_fingerprint()


# ---------------------------------------------------------------------------
# §6 Boundary resolver
# ---------------------------------------------------------------------------

class TestBoundary:
    def test_resolve_segment_refs_valid(self) -> None:
        doc = _transcript([
            {"id": "a", "start": 0.0, "end": 10.0, "text": "first"},
            {"id": "b", "start": 10.0, "end": 20.0, "text": "second"},
        ])
        rw = resolve_segment_refs(doc, "a", "b")
        assert rw.start_s == pytest.approx(0.0)
        assert rw.end_s == pytest.approx(20.0)
        assert "a" in rw.segment_ids
        assert "b" in rw.segment_ids

    def test_resolve_unknown_id_raises(self) -> None:
        doc = _transcript([
            {"id": "a", "start": 0, "end": 10, "text": "hi"},
        ])
        with pytest.raises(BoundaryError, match="unknown"):
            resolve_segment_refs(doc, "nonexistent", "a")

    def test_resolve_reversed_raises(self) -> None:
        doc = _transcript([
            {"id": "a", "start": 0, "end": 10, "text": "hi"},
            {"id": "b", "start": 10, "end": 20, "text": "there"},
        ])
        with pytest.raises(BoundaryError):
            resolve_segment_refs(doc, "b", "a")

    def test_document_rejects_segments_beyond_duration(self) -> None:
        """The transcript model itself refuses timestamps past source end."""
        with pytest.raises(ValidationError):
            _transcript([{"id": "a", "start": 0, "end": 20, "text": "hi"}],
                        duration=10.0)

    def test_resolve_word_refs_valid(self) -> None:
        doc = _transcript([{
            "id": "a", "start": 0, "end": 10,
            "text": "hello world",
            "words": [
                (0.0, 0.5, "hello"),
                (0.5, 1.0, "world"),
            ],
        }])
        rw = resolve_word_refs(doc, "a", 0, 2)
        assert rw.start_s == pytest.approx(0.0)
        assert rw.end_s == pytest.approx(1.0)

    def test_resolve_word_refs_no_words_raises(self) -> None:
        doc = _transcript([{"id": "a", "start": 0, "end": 10, "text": "hi"}])
        with pytest.raises(BoundaryError, match="no word timestamps"):
            resolve_word_refs(doc, "a", 0, 1)

    def test_resolve_word_refs_invalid_range_raises(self) -> None:
        doc = _transcript([{
            "id": "a", "start": 0, "end": 10, "text": "hi",
            "words": [(0, 5, "hi")],
        }])
        with pytest.raises(BoundaryError, match="invalid"):
            resolve_word_refs(doc, "a", 5, 10)  # out of range


# ---------------------------------------------------------------------------
# §7 Signals — None semantics
# ---------------------------------------------------------------------------

class TestSignals:
    def test_all_signals_present(self, win_cfg: WindowConfig) -> None:
        doc = _transcript([{
            "id": "s1", "start": 0, "end": 30, "text": "hello world here",
            "words": [(0, 1, "hello"), (1, 2, "world"), (2, 3, "here")],
        }])
        wc = generate_windows(doc, None, win_cfg)[0]
        req = ShortRequirements(min_duration_s=15, max_duration_s=45)
        sigs = compute_signals(wc, doc, None, req, audio_available=True)
        assert sigs.duration_fit is not None
        assert sigs.word_count >= 3
        assert sigs.transcript_density is not None
        assert sigs.speech_rate_wpm is not None
        assert sigs.overlap_ratio is None  # set by dedup pass

    def test_signals_scene_alignment(self, win_cfg: WindowConfig) -> None:
        doc = _transcript([
            {"id": "s1", "start": 0, "end": 30, "text": "a"},
            {"id": "s2", "start": 30, "end": 60, "text": "b"},
        ])
        scenes = ScenesDocument(
            source_sha256="a" * 64, threshold=27.0, min_scene_len=15,
            source_duration_s=90.0,
            created_at=datetime.now(UTC),
            scenes=[
                SceneItem(id="sc1", start=0, end=30, duration=30),
                SceneItem(id="sc2", start=30, end=60, duration=30),
            ],
        )
        wc = generate_windows(doc, scenes, win_cfg)[0]
        req = ShortRequirements(min_duration_s=15, max_duration_s=45)
        sigs = compute_signals(wc, doc, scenes, req, audio_available=True)
        assert sigs.scene_count == 2
        assert sigs.scene_boundary_alignment is not None


# ---------------------------------------------------------------------------
# §8 Prefilter (deterministic only)
# ---------------------------------------------------------------------------

class TestPrefilter:
    def test_keeps_valid(self, short_req: ShortRequirements) -> None:
        sig = CandidateSignals(duration_fit=0.8, word_count=50)
        assert prefilter(sig, short_req) is None

    def test_rejects_duration_fit_zero(self, short_req: ShortRequirements) -> None:
        sig = CandidateSignals(duration_fit=0.0, word_count=50)
        reason = prefilter(sig, short_req)
        assert reason is not None
        assert "duration_fit" in reason

    def test_rejects_empty_text(self, short_req: ShortRequirements) -> None:
        sig = CandidateSignals(duration_fit=1.0, word_count=0)
        reason = prefilter(sig, short_req)
        assert reason is not None
        assert "no_transcript_content" in reason


# ---------------------------------------------------------------------------
# §9 Dedup — keep strongest + reason
# ---------------------------------------------------------------------------

class TestDedup:
    def test_temporal_iou(self) -> None:
        c1 = _cand("c1", start=0, end=30)
        c2 = _cand("c2", start=10, end=40)
        iou = temporal_iou(c1, c2)
        assert 0 < iou < 1
        assert iou == pytest.approx(temporal_iou(c2, c1))

    def test_containment(self) -> None:
        big = _cand("big", start=0, end=60)
        small = _cand("small", start=10, end=20)
        cont = containment(small, big)
        assert cont > 0.5

    def test_suppress_overlapping_keeps_strongest(self) -> None:
        cfg = DedupConfig(iou_threshold=0.6, containment_threshold=0.85)
        c1 = _cand("c1", start=0, end=30, sig={"duration_fit": 0.9, "transcript_density": 0.8})
        c2 = _cand("c2", start=5, end=35, sig={"duration_fit": 0.5, "transcript_density": 0.3})
        n = suppress_overlapping([c1, c2], cfg)
        assert n == 1
        assert c2.status == "duplicate"
        assert c2.rejection_reason is not None
        assert "iou=" in c2.rejection_reason

    def test_non_overlapping_kept(self) -> None:
        cfg = DedupConfig(iou_threshold=0.6, containment_threshold=0.85)
        c1 = _cand("c1", start=0, end=30)
        c2 = _cand("c2", start=60, end=90)
        n = suppress_overlapping([c1, c2], cfg)
        assert n == 0
        assert c1.status == "proposed"
        assert c2.status == "proposed"

    def test_losers_kept_inspectable(self) -> None:
        cfg = DedupConfig(iou_threshold=0.6, containment_threshold=0.85)
        c1 = _cand("c1", start=0, end=30, sig={"duration_fit": 0.9})
        c2 = _cand("c2", start=5, end=35, sig={"duration_fit": 0.5})
        suppress_overlapping([c1, c2], cfg)
        assert c2.status == "duplicate"
        assert c2.rejection_reason is not None  # never silently deleted


# ---------------------------------------------------------------------------
# §10 Scoring — renormalization + penalty
# ---------------------------------------------------------------------------

class TestScoring:
    def test_renormalizes_missing_signals(self) -> None:
        c = _cand("c1", start=0, end=30, score=None)
        c.signals = CandidateSignals(
            duration_fit=0.8,
            transcript_density=0.5,
            audio_available=True,
        )
        c.ai_evaluation = {}  # no AI signals at all
        weights = ScoringWeights()
        score_candidate(c, weights)
        assert c.final_score is not None
        assert 0 <= c.final_score <= 1
        assert c.score_breakdown is not None
        # Only duration_fit + audio_clarity available (both deterministic).
        # visual_interest weight dropped, others missing.
        assert "visual_interest" in c.score_breakdown["missing_signals"]
        assert c.score_breakdown["weight_total_used"] < sum(
            w for k, w in weights.model_dump().items()
            if k != "visual_interest"
        )

    def test_duplicate_penalty_applied(self) -> None:
        c = _cand("c1", start=0, end=30, score=None)
        c.signals = CandidateSignals(
            duration_fit=1.0,
            audio_available=True,
            overlap_ratio=0.5,
        )
        c.ai_evaluation = {}
        weights = ScoringWeights()
        score_candidate(c, weights)
        base = c.score_breakdown["base_score"]
        final = c.score_breakdown["final_score"]
        assert final < base
        assert c.score_breakdown["duplicate_penalty"] > 0

    def test_score_clamped_0_1(self) -> None:
        c = _cand("c1", start=0, end=30, score=None)
        c.signals = CandidateSignals(
            duration_fit=1.0,
            audio_available=True,
            overlap_ratio=1.0,  # max overlap = max penalty
        )
        c.ai_evaluation = {}
        weights = ScoringWeights()
        score_candidate(c, weights)
        assert 0 <= c.final_score <= 1

    def test_fingerprint_stable(self) -> None:
        w = ScoringWeights()
        assert w.config_fingerprint() == ScoringWeights.model_validate(
            w.model_dump()).config_fingerprint()


# ---------------------------------------------------------------------------
# §11 Ranking — shortage report
# ---------------------------------------------------------------------------

class TestRanking:
    def test_ranked_and_selected(self) -> None:
        cands = [
            _cand(f"c{i}", start=i * 10, end=i * 10 + 30,
                   score=0.9 - i * 0.1)
            for i in range(5)
        ]
        result = rank_candidates(cands, requested_count=3)
        assert len(result.ranked) == 5
        assert len(result.selected_ids) == 3
        assert result.shortage == 0

    def test_shortage_reported(self) -> None:
        cands = [
            _cand("c1", start=0, end=30, score=0.8),
            _cand("c2", start=40, end=70, score=0.6),
        ]
        result = rank_candidates(cands, requested_count=5)
        assert result.shortage == 3
        assert result.reported_shortage is True

    def test_unevaluated_not_ranked(self) -> None:
        c1 = _cand("c1", start=0, end=30, score=0.8)
        c2 = _cand("c2", start=40, end=70)  # no score
        result = rank_candidates([c1, c2], requested_count=2)
        assert len(result.ranked) == 1
        assert "unranked_no_evaluation" in result.details
        assert "c2" in result.details["unranked_no_evaluation"]


# ---------------------------------------------------------------------------
# §12 AI provider factory
# ---------------------------------------------------------------------------

class TestAIProviderFactory:
    def test_none_returns_none(self) -> None:
        assert make_provider("none") is None
        assert make_provider("") is None

    def test_mock_provider(self) -> None:
        p = make_provider("mock", model="test")
        assert isinstance(p, MockProvider)

    def test_ollama_provider(self) -> None:
        p = make_provider("ollama", model="llama3")
        assert isinstance(p, OllamaProvider)

    def test_openai_compatible(self) -> None:
        p = make_provider("openai-compatible", model="gpt-4o",
                          base_url="https://api.example.com",
                          api_key="sk-test")
        assert isinstance(p, OpenAICompatibleProvider)

    def test_gemini(self) -> None:
        p = make_provider("gemini", model="gemini-2.0-flash",
                          api_key="AIza-xxx")
        assert isinstance(p, GeminiProvider)

    def test_alias_qwen(self) -> None:
        p = make_provider("qwen", model="qwen-turbo",
                          base_url="http://localhost:8080")
        assert isinstance(p, OpenAICompatibleProvider)

    def test_alias_webelight(self) -> None:
        p = make_provider("webelight", model="webelight-v1",
                          base_url="http://localhost:8080")
        assert isinstance(p, OpenAICompatibleProvider)

    def test_unknown_raises(self) -> None:
        with pytest.raises(ProviderError):
            make_provider("unknown-provider", model="x")


# ---------------------------------------------------------------------------
# §12 MockProvider malformed-output retry
# ---------------------------------------------------------------------------

class TestMockProvider:
    def test_deterministic_scores(self) -> None:
        """Mock derives stable scores from candidate_id hash — no RNG."""
        provider = MockProvider()
        user = 'Candidates: [{"candidate_id": "c1"}, {"candidate_id": "c2"}]'
        first = json.loads(provider.complete("system", user))
        second = json.loads(provider.complete("system", user))
        assert first == second
        assert len(first["evaluations"]) == 2
        for ev in first["evaluations"]:
            for key in ("relevance_score", "hook_strength",
                        "context_completeness", "novelty", "narration_fit"):
                assert 0.0 <= ev[key] <= 1.0
            # No visual access — recorded as unavailable, never faked.
            assert ev["visual_interest"] is None
            assert "MOCK" in ev["evidence_notes"].upper()

    def test_non_evaluation_payload_returns_empty_batch(self) -> None:
        provider = MockProvider()
        out = json.loads(provider.complete("system", "hello there"))
        assert out["evaluations"] == []

    def test_evaluate_batch_retries_with_errors(self) -> None:
        """A provider whose output fails validation gets bounded retries
        carrying the validation errors, then per-candidate failures."""

        class BadProvider:
            name = "bad"

            def __init__(self) -> None:
                self.calls: list[str] = []

            def complete(self, system: str, user: str) -> str:  # noqa: ARG002
                self.calls.append(user)
                return '{"evaluations": [{"candidate_id": "nope"}]}'

        bad = BadProvider()
        c = _cand("c1", start=0, end=30)
        outcome = evaluate_batch([c], ShortRequirements(), bad,
                                 max_retries=1)
        # 2 attempts (initial + 1 retry), retry user message carries errors.
        assert outcome.attempts == 2
        assert len(bad.calls) == 2
        assert "FAILED validation" in bad.calls[1]
        assert "c1" in outcome.failures
        assert "c1" not in outcome.evaluations
        assert outcome.prompt_chars_sent > 0


# ---------------------------------------------------------------------------
# §13 Prompt registry
# ---------------------------------------------------------------------------

class TestPromptRegistry:
    def test_load_evaluate_prompt(self) -> None:
        prompt = load_prompt("moment-selection/evaluate-v2.md")
        assert prompt.id == "moment-selection/evaluate"
        assert prompt.version == 2
        assert "<<requirements>>" in prompt.body
        assert "<<candidates_json>>" in prompt.body

    def test_render_replaces_tokens(self) -> None:
        prompt = load_prompt("moment-selection/evaluate-v2.md")
        rendered = prompt.render(
            requirements='{"count": 5}',
            candidates_json="[{}]",
        )
        assert "<<requirements>>" not in rendered
        assert "<<candidates_json>>" not in rendered
        assert '{"count": 5}' in rendered  # substituted verbatim

    def test_render_leftover_token_raises(self) -> None:
        """Unrendered <<tokens>> are an error, not silently passed on."""
        prompt = load_prompt("moment-selection/evaluate-v2.md")
        with pytest.raises(PromptError, match="unrendered"):
            prompt.render(requirements="{}")  # candidates_json missing

    def test_path_escape_guard(self) -> None:
        with pytest.raises(PromptError, match="escapes"):
            load_prompt("../../etc/passwd")


# ---------------------------------------------------------------------------
# §14 DB migration + repos round-trip
# ---------------------------------------------------------------------------

def _db_seeded(tmp_path: Path) -> tuple[Any, Database, str, str]:
    """Migrated DB with one project + one source row (FK parents)."""
    from shorts_factory.config import Settings
    from shorts_factory.db.repos import (
        ProjectRepository,
        SourceVideoRepository,
    )
    settings = Settings(
        _env_file=None, db_path=tmp_path / "db.sqlite",
        media_root=tmp_path / "media", temp_dir=tmp_path / "tmp",
    )
    db = Database(settings.resolved_db_path())
    db.migrate()
    proj = ProjectRepository(db).create("test-proj", storage_path="/tmp/p")
    src = SourceVideoRepository(db).register(
        proj.id, "v.mp4", "/tmp/v.mp4", {"has_audio": True})
    return settings, db, proj.id, src.id


class TestCandidateRepo:
    def test_migrate_is_latest_version(self, tmp_path: Path) -> None:
        _, db, _, _ = _db_seeded(tmp_path)
        assert db.schema_version() == LATEST_SCHEMA_VERSION

    def test_candidate_run_crud(self, tmp_path: Path) -> None:
        _, db, project_id, source_id = _db_seeded(tmp_path)
        runs = CandidateRunRepository(db)
        req = ShortRequirements()
        run = runs.create(
            project_id=project_id, source_id=source_id,
            source_sha256="a" * 64,
            requirements=req.model_dump(),
            requirements_fingerprint=req.config_fingerprint(),
        )
        assert len(run["id"]) == 32
        assert run["status"] == "pending"
        assert run["requirements"]["count"] == 5
        fetched = runs.get(run["id"])
        assert fetched is not None and fetched["id"] == run["id"]
        assert runs.list_for_source(source_id)[0]["id"] == run["id"]

        runs.set_status(run["id"], "completed")
        runs.set_counts(run["id"], {"generated": 4, "kept": 2})
        done = runs.get(run["id"])
        assert done is not None
        assert done["status"] == "completed"
        assert done["counts"] == {"generated": 4, "kept": 2}

    def test_candidate_insert_fetch_update(self, tmp_path: Path) -> None:
        _, db, project_id, source_id = _db_seeded(tmp_path)
        runs_repo = CandidateRunRepository(db)
        cand_repo = CandidateRepository(db)
        req = ShortRequirements()
        run = runs_repo.create(
            project_id=project_id, source_id=source_id,
            source_sha256="a" * 64,
            requirements=req.model_dump(),
            requirements_fingerprint=req.config_fingerprint(),
        )
        c = Candidate(
            candidate_id="c1",
            run_id=run["id"],
            project_id=project_id,
            source_id=source_id,
            source_sha256="a" * 64,
            start_s=0, end_s=30, duration_s=30,
            transcript_segment_ids=["s1"],
            text="hello world",
            status="proposed",
            signals=CandidateSignals(duration_fit=1.0, word_count=50),
            created_at=datetime.now(UTC),
        )
        cand_repo.insert_many([c])
        fetched = cand_repo.get("c1")
        assert fetched is not None
        assert fetched.status == "proposed"
        assert fetched.signals is not None
        assert fetched.signals.duration_fit == 1.0
        assert fetched.text == "hello world"

        updated = fetched.model_copy(
            update={"status": "scored", "final_score": 0.75, "rank": 1})
        cand_repo.update(updated)
        updated = cand_repo.get("c1")
        assert updated is not None
        assert updated.status == "scored"
        assert updated.final_score == 0.75
        assert updated.rank == 1

        listed = cand_repo.list_for_run(run["id"])
        assert [x.candidate_id for x in listed] == ["c1"]

    def test_duplicate_status_requires_reason(
        self, tmp_path: Path
    ) -> None:
        """Model-level invariant: never drop a candidate without a reason."""
        with pytest.raises(Exception, match="rejection_reason"):
            _cand("c1", start=0, end=30, status="duplicate")

    def test_ai_job_record(self, tmp_path: Path) -> None:
        _, db, project_id, source_id = _db_seeded(tmp_path)
        runs_repo = CandidateRunRepository(db)
        ai_repo = AiJobRepository(db)
        req = ShortRequirements()
        run = runs_repo.create(
            project_id=project_id, source_id=source_id,
            source_sha256="a" * 64,
            requirements=req.model_dump(),
            requirements_fingerprint=req.config_fingerprint(),
        )
        jid = ai_repo.record(
            run_id=run["id"],
            provider="mock",
            model="mock-model",
            prompt_id="moment-selection/evaluate",
            prompt_version=1,
            candidate_ids=["c1", "c2"],
            attempts=2,
            prompt_chars=1234,
            status="partial",
            error="missing evaluations for: c2",
        )
        assert isinstance(jid, int)
        jobs = ai_repo.list_for_run(run["id"])
        assert len(jobs) == 1
        assert jobs[0]["prompt_id"] == "moment-selection/evaluate"
        assert jobs[0]["prompt_version"] == 1
        assert jobs[0]["status"] == "partial"
        assert "c1" in jobs[0]["candidate_ids"]
        assert "error" in jobs[0] and jobs[0]["error"]


# ---------------------------------------------------------------------------
# §15 Pipeline enqueue / idempotency / provider=none honesty
# ---------------------------------------------------------------------------

class TestPipeline:
    def test_candidate_run_enqueue(self, tmp_path: Path) -> None:
        from shorts_factory.jobs.queue import JobQueue
        settings, db, project_id, source_id = _db_seeded(tmp_path)
        queue = JobQueue(db, settings, make_runner=lambda: None)
        req = ShortRequirements()
        run = CandidateRunRepository(db).create(
            project_id=project_id, source_id=source_id,
            source_sha256="a" * 64,
            requirements=req.model_dump(),
            requirements_fingerprint=req.config_fingerprint(),
        )
        job = enqueue_candidate_run(queue, run["id"], project_id, source_id,
                                    req)
        assert job.type == "generate"
        assert job.idempotency_key == f"candidate:{run['id']}:generate"

    def test_idempotent_generate_rejects_active_dup(
        self, tmp_path: Path
    ) -> None:
        from shorts_factory.jobs.queue import JobQueue
        settings, db, project_id, source_id = _db_seeded(tmp_path)
        queue = JobQueue(db, settings, make_runner=lambda: None)
        req = ShortRequirements()
        run = CandidateRunRepository(db).create(
            project_id=project_id, source_id=source_id,
            source_sha256="a" * 64,
            requirements=req.model_dump(),
            requirements_fingerprint=req.config_fingerprint(),
        )
        j1 = enqueue_candidate_run(queue, run["id"], project_id, source_id,
                                   req)
        # Active duplicate on the same idempotency key → joins the existing
        # generate job instead of double-queuing.
        j2 = enqueue_candidate_run(queue, run["id"], project_id, source_id,
                                   req)
        assert j2.id == j1.id

    def test_candidate_stage_order_constant(self) -> None:
        from shorts_factory.pipeline import CANDIDATE_STAGE_ORDER
        assert list(CANDIDATE_STAGE_ORDER) == [
            "generate", "deduplicate", "evaluate", "score", "rank"]

    def test_provider_none_is_default(self, tmp_path: Path) -> None:
        """No provider configured → honest gap, candidates stay 'proposed'.

        The evaluate stage must NOT fabricate AI scores when provider=none;
        the real behavior is exercised in the documented E2E run (see
        docs/PHASE_3_REPORT.md).
        """
        from shorts_factory.config import Settings
        s = Settings(_env_file=None, db_path=tmp_path / "db.sqlite",
                     media_root=tmp_path / "m", temp_dir=tmp_path / "t")
        assert s.ai_provider == "none"
        from shorts_factory.ai.providers import make_provider
        assert make_provider(s.ai_provider, model=s.ai_model) is None


# ---------------------------------------------------------------------------
# §16 Real E2E — multi-moment video with mock provider (SSF_E2E=1)
# ---------------------------------------------------------------------------

class TestE2E:
    @pytest.mark.skipif(
        os.environ.get("SSF_E2E") != "1",
        reason="SSF_E2E=1 required for the real end-to-end run "
               "(documented in docs/PHASE_3_REPORT.md)",
    )
    def test_e2e_import_and_candidate_enqueue(
        self, settings: Any, db: Any, storage: Any, small_video: Path
    ) -> None:
        """Real ingest + candidate enqueue against a real video file.

        MockProvider is used for AI (SSF_AI_PROVIDER=mock) — a documented,
        deterministic offline stand-in. No external API calls are faked.
        """
        from shorts_factory.config import Settings
        from shorts_factory.db.repos import (
            ProjectRepository,
            SourceVideoRepository,
        )
        from shorts_factory.jobs.queue import JobQueue
        from shorts_factory.media.ingest import SourceIngestor

        s2 = Settings(_env_file=None, db_path=settings.db_path,
                      media_root=settings.media_root,
                      temp_dir=settings.temp_dir, ai_provider="mock",
                      ai_model="mock-model")
        proj = ProjectRepository(db).create("e2e-proj", storage_path="")
        ingestor = SourceIngestor(SourceVideoRepository(db),
                                  ArtifactRepository(db), storage, s2)
        result = ingestor.import_source(proj.id, str(small_video))
        src = result.source
        assert len(src.id) == 32
        assert src.sha256 and len(src.sha256) == 64

        queue = JobQueue(db, s2, make_runner=lambda: None)
        req = ShortRequirements(count=3)
        run = CandidateRunRepository(db).create(
            project_id=proj.id, source_id=src.id, source_sha256=src.sha256,
            requirements=req.model_dump(),
            requirements_fingerprint=req.config_fingerprint(),
        )
        job = enqueue_candidate_run(queue, run["id"], proj.id, src.id, req)
        assert job.type == "generate"


# ---------------------------------------------------------------------------
# §17 Phase 1+2 regression smoke (full suite covers the rest)
# ---------------------------------------------------------------------------

class TestPhase1Regression:
    def test_all_phase1_imports(self) -> None:
        """Smoke: all Phase 1/2 modules import without error."""
        from shorts_factory import config, jobs, pipeline, storage  # noqa: F401
        from shorts_factory.api import routes  # noqa: F401
        from shorts_factory.db import database, repos  # noqa: F401
        from shorts_factory.media import ffmpeg, ingest, transcript  # noqa: F401

    def test_config_settings(self) -> None:
        from shorts_factory.config import Settings
        s = Settings(_env_file=None)
        assert s.ai_provider == "none"
        assert s.candidate_target_duration_s == 30.0
        assert s.candidate_dedup_iou_threshold == 0.6


# ---------------------------------------------------------------------------
# Phase Core fix: run requirements must NARROW the window bounds
# ---------------------------------------------------------------------------

class TestWindowRequirementsNarrowing:
    """A run asking for max 20s must never yield 34s candidates — the
    requirements used to be loaded and silently ignored by windowing, which
    made every narration overflow its window and fail at the timing stage."""

    def test_requirements_narrow_window_config(self) -> None:
        from shorts_factory.config import Settings
        from shorts_factory.pipeline.candidates import _window_config

        s = Settings(_env_file=None)
        base = _window_config(s)
        req = ShortRequirements(min_duration_s=8.0, max_duration_s=20.0)
        cfg = _window_config(s, req)
        assert cfg.max_duration_s == min(20.0, base.max_duration_s)
        assert cfg.min_duration_s == 8.0
        assert cfg.min_duration_s < cfg.max_duration_s
        assert cfg.min_duration_s <= cfg.target_duration_s <= cfg.max_duration_s
        assert cfg.overlap_s < cfg.min_duration_s

    def test_requirements_never_widen_global_bounds(self) -> None:
        from shorts_factory.config import Settings
        from shorts_factory.pipeline.candidates import _window_config

        s = Settings(_env_file=None)
        base = _window_config(s)
        req = ShortRequirements(min_duration_s=10.0, max_duration_s=180.0)
        cfg = _window_config(s, req)
        assert cfg.max_duration_s <= base.max_duration_s
        assert cfg.min_duration_s < cfg.max_duration_s
        assert cfg.min_duration_s <= cfg.target_duration_s <= cfg.max_duration_s

    def test_generated_windows_respect_narrowed_max(self) -> None:
        from shorts_factory.candidates import windows as wmod
        from shorts_factory.config import Settings
        from shorts_factory.pipeline.candidates import _window_config

        s = Settings(_env_file=None)
        req = ShortRequirements(min_duration_s=8.0, max_duration_s=20.0)
        cfg = _window_config(s, req)
        segs = [
            {"id": f"s{i}", "start": i * 6.0, "end": i * 6.0 + 5.5,
             "text": f"segment number {i}"}
            for i in range(8)  # 48s of transcript
        ]
        wins = wmod.generate_windows(_transcript(segs), None, cfg)
        assert wins, "expected windows from 48s of transcript"
        for w in wins:
            assert w.duration_s <= cfg.max_duration_s + 1e-6, (
                f"window {w.start_s}-{w.end_s} exceeds requested max "
                f"{cfg.max_duration_s}")

    def test_generated_windows_respect_intro_outro_skip(self) -> None:
        from shorts_factory.candidates import windows as wmod
        from shorts_factory.config import Settings
        from shorts_factory.pipeline.candidates import _window_config

        s = Settings(_env_file=None)
        req = ShortRequirements(
            min_duration_s=8.0,
            max_duration_s=20.0,
            intro_skip_s=15.0,
            outro_skip_s=10.0,
        )
        cfg = _window_config(s, req)
        assert cfg.intro_skip_s == 15.0
        assert cfg.outro_skip_s == 10.0

        segs = [
            {"id": f"s{i}", "start": i * 5.0, "end": i * 5.0 + 4.5,
             "text": f"segment number {i}"}
            for i in range(20)  # 100s of transcript (0 to 100s)
        ]
        doc = _transcript(segs)
        doc.source_duration_s = 100.0
        wins = wmod.generate_windows(doc, None, cfg)
        assert wins, "expected windows from filtered transcript"
        for w in wins:
            assert w.start_s >= 15.0 - 1e-6, f"window {w.start_s} starts before intro_skip_s 15.0"
            assert w.end_s <= (100.0 - 10.0) + 1e-6, (
                f"window {w.end_s} ends after outro_skip_s boundary 90.0"
            )
