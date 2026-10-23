"""Unit tests for Viral Hook Headline Banner & Series Badge System."""

from __future__ import annotations

import json
import tempfile
from datetime import UTC, datetime
from pathlib import Path

import pytest

from shorts_factory.generation import GenerationConfig
from shorts_factory.subtitles.ass import write_ass
from shorts_factory.subtitles.model import (
    Caption,
    CaptionDocument,
    CaptionGroupingConfig,
    CaptionStyle,
    CaptionWord,
)
from shorts_factory.subtitles.service import caption_fingerprint


def test_generation_config_hook_and_series_fields() -> None:
    cfg = GenerationConfig(
        hook_headline="WAIT FOR THE END 💀",
        hook_headline_duration_s=5.0,
        series_badge="PART 1",
        production_style="viral_hook",
        bgm_track="suspense",
        bgm_volume=0.18,
    )
    assert cfg.hook_headline == "WAIT FOR THE END 💀"
    assert cfg.hook_headline_duration_s == 5.0
    assert cfg.series_badge == "PART 1"
    assert cfg.production_style == "viral_hook"
    assert cfg.bgm_track == "suspense"
    assert cfg.bgm_volume == 0.18

    # Merged requirements
    base: dict[str, object] = {"tone": "default"}
    merged = cfg.merged_requirements(base)
    assert merged["hook_headline"] == "WAIT FOR THE END 💀"
    assert merged["hook_headline_duration_s"] == 5.0
    assert merged["series_badge"] == "PART 1"
    assert merged["production_style"] == "viral_hook"
    assert merged["bgm_track"] == "suspense"
    assert merged["bgm_volume"] == 0.18


def test_caption_fingerprint_includes_hook_and_badge() -> None:
    grouping = CaptionGroupingConfig()
    style = CaptionStyle()

    fp_base = caption_fingerprint(
        caption_source="source",
        language="en",
        duration_s=30.0,
        timing_fingerprint="abc123",
        grouping=grouping,
        style=style,
        canvas_width=1080,
        canvas_height=1920,
    )

    fp_hook = caption_fingerprint(
        caption_source="source",
        language="en",
        duration_s=30.0,
        timing_fingerprint="abc123",
        grouping=grouping,
        style=style,
        canvas_width=1080,
        canvas_height=1920,
        text_hook="RICK ASKS MORTY TO DO WHAT?! 💀",
        hook_duration_s=30.0,
        series_badge="PART 1",
    )

    # Different fingerprints
    assert fp_hook != fp_base

    # Deterministic repeatability
    fp_hook_repeat = caption_fingerprint(
        caption_source="source",
        language="en",
        duration_s=30.0,
        timing_fingerprint="abc123",
        grouping=grouping,
        style=style,
        canvas_width=1080,
        canvas_height=1920,
        text_hook="RICK ASKS MORTY TO DO WHAT?! 💀",
        hook_duration_s=30.0,
        series_badge="PART 1",
    )
    assert fp_hook == fp_hook_repeat


def test_write_ass_outputs_hook_banner_and_series_badge() -> None:
    words = [
        CaptionWord(text="Wait", start_s=0.0, end_s=0.5),
        CaptionWord(text="for", start_s=0.5, end_s=1.0),
        CaptionWord(text="it", start_s=1.0, end_s=1.5),
    ]
    caption = Caption(
        caption_id="c1",
        start_s=0.0,
        end_s=1.5,
        lines=["Wait for it"],
        source="source",
        timing_origin="transcript-word-timestamps",
        segment_id="s1",
        words=words,
    )
    doc = CaptionDocument(
        short_id="short123",
        candidate_id="cand123",
        caption_source="source",
        language="en",
        duration_s=25.0,
        timing_fingerprint="timingfp",
        grouping_fingerprint="groupfp",
        style_fingerprint="stylefp",
        captions=[caption],
        word_timing_derived=False,
        created_at=datetime.now(UTC),
    )
    style = CaptionStyle(font="DejaVu Sans")

    with tempfile.TemporaryDirectory() as tmpdir:
        out_ass = Path(tmpdir) / "test.ass"
        write_ass(
            doc,
            style,
            str(out_ass),
            canvas_width=1080,
            canvas_height=1920,
            text_hook="RICK ASKS MORTY TO DO WHAT?! THE MOST UNHINGED REQUEST EVER! 💀",
            hook_duration_s=25.0,
            series_badge="PART 1",
        )

        content = out_ass.read_text(encoding="utf-8")
        assert "Style: HookBanner,DejaVu Sans" in content
        assert "Style: SeriesBadge,DejaVu Sans" in content
        assert "Dialogue: 2,0:00:00.00,0:00:25.00,SeriesBadge,,0,0,0,,[PART 1]" in content
        assert "Dialogue: 1,0:00:00.00,0:00:25.00,HookBanner" in content
        assert "RICK ASKS MORTY" in content
        # Balanced newline should be inserted for long title
        assert "\\N" in content


def test_write_ass_custom_hook_y_and_caption_y() -> None:
    words = [CaptionWord(text="Hello", start_s=0.0, end_s=1.0)]
    caption = Caption(
        caption_id="c1",
        start_s=0.0,
        end_s=1.0,
        lines=["Hello"],
        source="source",
        timing_origin="transcript-word-timestamps",
        segment_id="s1",
        words=words,
    )
    doc = CaptionDocument(
        short_id="short123",
        candidate_id="cand123",
        caption_source="source",
        language="en",
        duration_s=10.0,
        timing_fingerprint="tfp",
        grouping_fingerprint="gfp",
        style_fingerprint="sfp",
        captions=[caption],
        word_timing_derived=False,
        created_at=datetime.now(UTC),
    )
    style = CaptionStyle(font="DejaVu Sans")

    with tempfile.TemporaryDirectory() as tmpdir:
        out_ass = Path(tmpdir) / "test_coords.ass"
        # hook_y = 220, caption_y = 1350 (MarginV from bottom: 1920 - 1350 = 570)
        write_ass(
            doc,
            style,
            str(out_ass),
            canvas_width=1080,
            canvas_height=1920,
            text_hook="CUSTOM BANNER 💀",
            series_badge="PART 2",
            hook_y=220,
            caption_y=1350,
        )

        content = out_ass.read_text(encoding="utf-8")
        # Default style MarginV should be 570
        assert ",570,-1" in content
        # HookBanner top_mv should be 220
        assert ",220,-1" in content
        # SeriesBadge top_mv should be 220
        assert (
            "Style: SeriesBadge,DejaVu Sans,38,&H00FFFFFF&,&H00FFFFFF&,&H00000000&,"
            "&H80000000&,-1,0,0,0,0,0,3,3,1,7,48,48,220,-1"
            in content
        )


def test_write_ass_free_independent_hook_and_series_badge_coords() -> None:
    words = [
        CaptionWord(text="Independent", start_s=0.0, end_s=1.0),
        CaptionWord(text="positioning", start_s=1.0, end_s=2.0),
    ]
    caption = Caption(
        caption_id="c1",
        start_s=0.0,
        end_s=2.0,
        lines=["Independent positioning"],
        source="source",
        timing_origin="transcript-word-timestamps",
        segment_id="s1",
        words=words,
    )
    doc = CaptionDocument(
        short_id="short123",
        candidate_id="cand123",
        caption_source="source",
        language="en",
        duration_s=2.0,
        timing_fingerprint="tfp",
        grouping_fingerprint="gfp",
        style_fingerprint="sfp",
        captions=[caption],
        word_timing_derived=False,
        created_at=datetime.now(UTC),
    )
    style = CaptionStyle(font="DejaVu Sans")

    with tempfile.TemporaryDirectory() as tmpdir:
        out_ass = Path(tmpdir) / "test_independent.ass"
        # Hook banner at X: 450, Y: 300
        # Series badge at X: 120, Y: 180 (completely independent from hook_y!)
        write_ass(
            doc,
            style,
            str(out_ass),
            canvas_width=1080,
            canvas_height=1920,
            text_hook="INDEPENDENT HOOK",
            series_badge="PART 1",
            hook_x=450,
            hook_y=300,
            series_badge_x=120,
            series_badge_y=180,
            caption_y=1400,
        )

        content = out_ass.read_text(encoding="utf-8")
        # SeriesBadge Style top_mv is 180 (independent from hook_y 300)
        assert ",180,-1" in content
        # HookBanner top_mv is 300
        assert ",300,-1" in content
        # Dialogue events contain explicit position tags
        assert r"{\an7\pos(120,180)}[PART 1]" in content
        assert r"{\an8\pos(450,300)}INDEPENDENT HOOK" in content


@pytest.mark.parametrize("outcome", ["disabled", "valid", "invalid", "failure"])
def test_suggest_candidate_hooks_endpoint(db, settings, storage, monkeypatch, outcome) -> None:
    from fastapi.testclient import TestClient

    from shorts_factory.ai.providers import ProviderError
    from shorts_factory.ai.router import AIRouter
    from shorts_factory.ai.routing import AICapability, ModelProfile
    from shorts_factory.api.main import create_app
    from shorts_factory.api.routes import set_state
    from shorts_factory.candidates.model import Candidate, CandidateSignals
    from shorts_factory.db.repos import (
        CandidateRepository,
        CandidateRunRepository,
        ProjectRepository,
        SourceVideoRepository,
    )
    from shorts_factory.jobs.queue import JobQueue

    calls = []

    class HookProvider:
        name = "hook-test"

        def complete(self, system, user):
            calls.append(user)
            if outcome == "failure":
                raise ProviderError("invalid api key secret-do-not-return")
            if outcome == "invalid":
                return '{"suggestions": [{"headline": " "}]}'
            return json.dumps(
                {
                    "suggestions": [
                        {
                            "angle": angle,
                            "headline": f"THE SEEDS: {i}",
                            "title": f"[PART 1] Seeds at customs {i}",
                            "description_hook": "Morty faces interdimensional customs.",
                        }
                        for i, angle in enumerate(
                            ["Curiosity Gap", "Shock & Drama", "Comedic Punchline"]
                        )
                    ]
                }
            )

    settings = settings.model_copy(
        update={
            "ai_provider": "none" if outcome == "disabled" else "hook-test",
            "ai_max_retries": 1,
        }
    )
    router = AIRouter(
        llm_providers={"hook-test": HookProvider()},
        profiles={
            "hook-test": ModelProfile(
                provider="hook-test",
                model="hook-model",
                capabilities=(AICapability.TEXT, AICapability.STRUCTURED_JSON),
            )
        },
    )
    monkeypatch.setattr(type(settings), "build_router", lambda self: router)

    queue = JobQueue(db, settings)
    set_state(db, queue, storage, settings=settings, ffmpeg_available=True)
    app = create_app(settings=settings)
    client = TestClient(app)

    proj = ProjectRepository(db).create(
        "Rick & Morty Project", storage_path=str(storage.media_root / "p1")
    )
    sha = "deadbeef" * 8
    src = SourceVideoRepository(db).register(
        project_id=proj.id,
        filename="rick_and_morty_s01e01.mp4",
        storage_path=str(storage.media_root / "s1.mp4"),
    )
    SourceVideoRepository(db).finalize_import(
        source_id=src.id,
        sha256=sha,
        size_bytes=1000,
        storage_path=str(storage.media_root / "s1.mp4"),
    )
    run = CandidateRunRepository(db).create(
        project_id=proj.id,
        source_id=src.id,
        source_sha256=sha,
        requirements={},
        requirements_fingerprint="reqfp",
    )

    cand = Candidate(
        candidate_id="cand_test_viral_123",
        run_id=run["id"],
        project_id=proj.id,
        source_id=src.id,
        source_sha256=sha,
        start_s=10.0,
        end_s=40.0,
        duration_s=30.0,
        transcript_segment_ids=["seg1"],
        scene_ids=[],
        text=("Rick told Morty to take the mega seeds through interdimensional customs. "
              "It was totally insane."),
        generation_method="transcript_window",
        signals=CandidateSignals(),
        created_at=datetime.now(UTC),
    )
    CandidateRepository(db).insert_many([cand])

    res = client.post(
        "/candidates/cand_test_viral_123/suggest-hooks",
        json={"series_part": 1, "total_parts": 3},
    )
    assert res.status_code == 200
    data = res.json()
    assert data["candidate_id"] == "cand_test_viral_123"
    assert len(data["suggestions"]) == 3
    assert data["source"] == ("ai" if outcome == "valid" else "heuristic")
    assert data["provider"] == ("hook-test" if outcome == "valid" else "")
    assert data["model"] == ("hook-model" if outcome == "valid" else "")
    assert "secret-do-not-return" not in res.text
    if outcome == "valid":
        assert data["fallback_reason"] is None
        assert len(calls) == 1
        assert "mega seeds" in calls[0]
    elif outcome == "disabled":
        assert not calls
        assert data["fallback_reason"] == "ai_not_configured"
    else:
        assert data["fallback_reason"] == (
            "invalid_response" if outcome == "invalid" else "provider_failed"
        )
        assert len(calls) <= 2
    # Check that angles and headlines are populated
    angles = [s["angle"] for s in data["suggestions"]]
    assert "Curiosity Gap" in angles
    for s in data["suggestions"]:
        assert s["headline"]
        assert s["title"]
        assert s["description_hook"]
        assert "[PART 1]" in s["title"]


def test_episodic_series_prompt_spec() -> None:
    from shorts_factory.ai.registry import EPISODIC_SERIES_PROMPT_PATH, load_prompt

    spec = load_prompt(EPISODIC_SERIES_PROMPT_PATH)
    assert spec.id == "moment-narration/episodic-series"
    assert spec.version == 2
    assert "Finish the current beat" in spec.body
    assert "READING PARAGRAPHS" in spec.body


def test_evaluate_prompt_spec_editorial_rubrics() -> None:
    from shorts_factory.ai.registry import EVALUATE_PROMPT_PATH, load_prompt

    spec = load_prompt(EVALUATE_PROMPT_PATH)
    assert spec.id == "moment-selection/evaluate"
    assert "EDITORIAL SCORING CRITERIA FOR VIRAL SHORT-FORM RETENTION" in spec.body
    assert "ELITE HOOK" in spec.body
    assert "relevance_score" in spec.body
    assert spec.version == 2
    assert "reaction/punchline" in spec.body


def test_episodic_series_routing_by_badge() -> None:
    from shorts_factory.ai.providers import LLMProvider
    from shorts_factory.candidates.model import Candidate
    from shorts_factory.candidates.requirements import ShortRequirements
    from shorts_factory.narration.generate import generate_narration

    class DummyProvider(LLMProvider):
        name = "dummy"

        def complete(self, system: str, user: str) -> str:
            return (
                '{"candidate_id":"c1","segments":[{"segment_id":"s1","role":"hook",'
                '"text":"Whatever you do do not look away from this screen right now '
                'because what Rick is holding in his hands will change everything forever."},'
                '{"segment_id":"s2","role":"context","text":"Morty thought this was an '
                'ordinary day until the countdown reached zero and the portal opened '
                'into the void."},{"segment_id":"s3","role":"ending","text":"Wait until '
                'you see how Morty tries to escape this trap in Part two."}],"notes":""}')

    cand = Candidate(
        candidate_id="c1",
        run_id="r1",
        project_id="p1",
        source_id="s1",
        source_sha256="a" * 64,
        start_s=0.0,
        end_s=30.0,
        duration_s=30.0,
        transcript_segment_ids=["seg1"],
        scene_ids=[],
        text="Rick and Morty dialogue text",
        created_at=datetime.now(UTC),
    )
    reqs = ShortRequirements(series_badge="PART 1")
    outcome = generate_narration(cand, reqs, DummyProvider(), words_per_minute=150.0)
    assert outcome.script is not None
    assert outcome.script.prompt_id == "moment-narration/episodic-series"
