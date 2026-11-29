"""Tests for Core moment discovery (AI full-audio vs standard fallback)."""

from __future__ import annotations

import contextlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

from shorts_factory.ai.discovery import discover_moments
from shorts_factory.ai.providers import GeminiProvider
from shorts_factory.candidates.model import Candidate
from shorts_factory.candidates.requirements import ShortRequirements
from shorts_factory.core.batch import CoreBatchRepository, sync_batch
from shorts_factory.core.service import CoreRepository
from shorts_factory.core.style import CoreStyle
from shorts_factory.db.database import Database
from shorts_factory.db.repos import (
    ArtifactRepository,
    CandidateRepository,
    CandidateRunRepository,
    ProjectRepository,
    SourceVideoRepository,
)
from shorts_factory.jobs.queue import JobQueue
from shorts_factory.media.ffmpeg import FFmpegService
from shorts_factory.media.transcript import TranscriptDocument, TranscriptSegment


class _FakeGemini(GeminiProvider):
    def __init__(self, payload: dict[str, Any]) -> None:
        self.payload = payload
        self.last_user = ""

    @contextlib.contextmanager
    def uploaded_audio(self, path: Path):
        yield "files/fake-audio"

    def count_audio_file_tokens(self, prompt: str, file_uri: str) -> int:
        return 1000

    def complete_audio_file(self, system: str, user: str, file_uri: str) -> str:
        self.last_user = user
        return json.dumps(self.payload)


class _DummyMedia:
    ffmpeg_path = "ffmpeg"
    ffmpeg_timeout_s = 60.0


def test_discover_core_moments_snaps_and_allows_nonverbal(tmp_path: Path) -> None:
    audio = tmp_path / "audio.wav"
    audio.write_bytes(b"RIFF")
    transcript = TranscriptDocument(
        source_sha256="a" * 64,
        source_duration_s=120.0,
        created_at=datetime.now(UTC),
        segments=[
            TranscriptSegment(id="s1", start=10.0, end=14.0, text="Wait what did you just say?"),
            TranscriptSegment(id="s2", start=14.2, end=17.5, text="I said I ate the whole cake!"),
        ],
    )
    provider = _FakeGemini({
        "moments": [
            {
                "start_seconds": 10.3,  # within 0.6s of s1.start -> snaps to 10.0
                "end_seconds": 17.2,    # within 0.6s of s2.end -> snaps to 17.5
                "reason": "Cake confession",
                "hook_strength": 0.9,
                "context_completeness": 0.95,
                "novelty": 0.85,
                "confidence": 0.9,
                "content_type_scores": {"funny": 0.92},
                "type_evidence": {"funny": "I ate the whole cake!"},
            },
            {
                "start_seconds": 50.0,  # pure laughter / reaction with no speech segments
                "end_seconds": 55.0,
                "reason": "Uncontrollable laughter",
                "hook_strength": 0.85,
                "context_completeness": 0.8,
                "novelty": 0.8,
                "confidence": 0.85,
                "content_type_scores": {"funny": 0.88},
                "type_evidence": {},
            },
        ]
    })
    req = ShortRequirements(
        count=20,
        discovery_mode="gemini_audio",
        content_type="funny",
        moment_types=["funny"],
        production_style="core_compilation",
        narration_preference="original_audio",
        min_duration_s=3.0,
        max_duration_s=8.0,
    )
    results = discover_moments(
        provider,
        cast(FFmpegService, _DummyMedia()),
        audio,
        120.0,
        transcript,
        req,
        lambda: None,
    )
    assert "Core compilation" in provider.last_user
    assert len(results) == 2
    assert results[0][0].start_s == 10.0
    assert results[0][0].end_s == 17.75
    assert results[1][0].start_s == 50.0
    assert results[1][0].end_s == 55.0


def test_core_suggestions_ai_vs_standard_fallback(tmp_path: Path) -> None:
    db = Database(tmp_path / "test.db")
    db.migrate()
    project = ProjectRepository(db).create("Test Project", str(tmp_path / "proj"))
    src = SourceVideoRepository(db).register(
        project_id=project.id,
        filename="ep1.mp4",
        storage_path=str(tmp_path / "ep1.mp4"),
        media_info={"duration_s": 300.0},
    )
    run = CandidateRunRepository(db).create(
        project_id=project.id,
        source_id=src.id,
        source_sha256="a" * 64,
        requirements={"production_style": "core_compilation", "language": "en"},
        requirements_fingerprint="fp1",
    )
    CandidateRunRepository(db).set_status(run["id"], "completed")

    c_ai = Candidate(
        candidate_id="cand_ai_1",
        run_id=run["id"],
        project_id=project.id,
        source_id=src.id,
        source_sha256="a" * 64,
        start_s=10.0,
        end_s=17.5,
        duration_s=7.5,  # <=8s allowed for Core moments
        transcript_segment_ids=["s1"],
        text="Chaos moment",
        status="selected",
        rank=1,
        final_score=0.88,
        ai_evaluation={
            "discovery": "gemini_audio",
            "discovery_rank": 1,
            "reasoning": "Great chaos",
            "hook_strength": 0.9,
            "context_completeness": 0.85,
            "content_type_scores": {"funny": 0.85, "surprise": 0.9},
        },
        created_at=datetime.now(UTC),
    )
    c_ai_unfunny = Candidate(
        candidate_id="cand_ai_unfunny",
        run_id=run["id"],
        project_id=project.id,
        source_id=src.id,
        source_sha256="a" * 64,
        start_s=20.0,
        end_s=26.0,
        duration_s=6.0,
        transcript_segment_ids=["s1b"],
        text="Action but not funny",
        status="selected",
        rank=1,
        final_score=0.80,
        ai_evaluation={
            "discovery": "gemini_audio",
            "discovery_rank": 2,
            "reasoning": "Just action",
            "hook_strength": 0.9,
            "context_completeness": 0.85,
            "content_type_scores": {"funny": 0.40, "action": 0.9},
        },
        created_at=datetime.now(UTC),
    )
    c_std_pass = Candidate(
        candidate_id="cand_std_pass",
        run_id=run["id"],
        project_id=project.id,
        source_id=src.id,
        source_sha256="a" * 64,
        start_s=30.0,
        end_s=38.0,
        duration_s=8.0,
        transcript_segment_ids=["s2"],
        text="Standard funny",
        status="ranked",
        rank=2,
        final_score=0.75,
        ai_evaluation={
            "reasoning": "Funny line",
            "content_type_scores": {"funny": 0.8},
        },
        created_at=datetime.now(UTC),
    )
    c_std_filtered = Candidate(
        candidate_id="cand_std_low",
        run_id=run["id"],
        project_id=project.id,
        source_id=src.id,
        source_sha256="a" * 64,
        start_s=50.0,
        end_s=58.0,
        duration_s=8.0,
        transcript_segment_ids=["s3"],
        text="Not funny enough",
        status="ranked",
        rank=3,
        final_score=0.5,
        ai_evaluation={
            "reasoning": "Mild",
            "content_type_scores": {"funny": 0.6},
        },
        created_at=datetime.now(UTC),
    )
    CandidateRepository(db).insert_many([c_ai, c_ai_unfunny, c_std_pass, c_std_filtered])

    core_repo = CoreRepository(db)
    comp = core_repo.create(project.id, [run["id"]])
    suggestions = core_repo.suggestions(comp)
    ids = [s["candidate_id"] for s in suggestions]
    assert "cand_ai_1" in ids
    assert "cand_ai_unfunny" not in ids
    assert "cand_std_pass" in ids
    assert "cand_std_low" not in ids


def test_core_batch_pool_claims_5_and_renders_leftovers(tmp_path: Path) -> None:
    db = Database(tmp_path / "batch.db")
    db.migrate()
    queue = JobQueue(db)
    project = ProjectRepository(db).create("Batch Project", str(tmp_path / "proj"))

    sources = []
    runs = []
    for idx in range(2):
        src_sha = chr(ord("b") + idx) * 64
        src = SourceVideoRepository(db).register(
            project_id=project.id,
            filename=f"ep{idx + 1}.mp4",
            storage_path=str(tmp_path / f"ep{idx + 1}.mp4"),
            media_info={"duration_s": 300.0},
        )
        # Mark analysis complete
        for kind in ("media-metadata", "audio-extract", "transcript", "scene-list"):
            ArtifactRepository(db).record(
                source_id=src.id,
                project_id=project.id,
                kind=kind,
                storage_path=str(tmp_path / f"{src.id}-{kind}.json"),
                checksum_sha256=src_sha,
                size_bytes=10,
            )
        with db.connect() as conn:
            conn.execute("UPDATE source_videos SET sha256=? WHERE id=?", (src_sha, src.id))
        sources.append(src)

        from shorts_factory.core.batch import _core_requirements
        from shorts_factory.media.hashing import stable_fingerprint

        req = _core_requirements("hi").model_dump(mode="json")
        run = CandidateRunRepository(db).create(
            project_id=project.id,
            source_id=src.id,
            source_sha256=src_sha,
            requirements=req,
            requirements_fingerprint=stable_fingerprint(req),
        )
        CandidateRunRepository(db).set_status(run["id"], "completed")
        runs.append(run)

        # 6 moments per video -> 12 total -> 5 + 5 + 2 leftover = 3 compilations!
        cands = [
            Candidate(
                candidate_id=f"c_{idx}_{m}",
                run_id=run["id"],
                project_id=project.id,
                source_id=src.id,
                source_sha256=src_sha,
                start_s=float(m * 10),
                end_s=float(m * 10 + 5),
                duration_s=5.0,
                transcript_segment_ids=[f"s{m}"],
                text=f"Joke {idx}-{m}",
                status="selected",
                rank=m + 1,
                final_score=0.9,
                ai_evaluation={
                    "discovery": "gemini_audio",
                    "discovery_rank": m + 1,
                    "reasoning": "Funny",
                    "hook_strength": 0.9,
                    "context_completeness": 0.9,
                    "content_type_scores": {"funny": 0.9},
                },
                created_at=datetime.now(UTC),
            )
            for m in range(6)
        ]
        CandidateRepository(db).insert_many(cands)

    batch = CoreBatchRepository(db).create(
        project.id,
        [s.id for s in sources],
        "SHINCHAN CORE :",
        "hi",
        5,
        CoreStyle(),
    )
    updated = sync_batch(db, queue, batch["id"])
    assert updated is not None
    assert updated["status"] == "completed"
    assert updated["pool_unused_count"] == 0
    assert updated["pool_used_count"] == 12
    assert [len(c["moments"]) for c in updated["compilations"]] == [5, 5, 2]
