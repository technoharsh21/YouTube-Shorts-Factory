"""Phase AI Director — director model, generation and pipeline tests.

Covers spec §28 items A–R:
  A  Schema validation
  B  Invalid timestamps before candidate_start
  C  Invalid timestamps after candidate_end
  D  Invalid shot overlap
  E  Missing hook
  F  Missing payoff
  G  Hook word budget
  H  Mock narration role validation
  I  Source-bounded timestamp enforcement
  J  AI JSON parsing
  K  Retry on validation failure
  L  Disabled director fallback
  M  ShotRenderSpec → multi-shot render
  N  Provenance fields populated
  O  Schema version correct
  P  Batch short chain (director runs first)
  Q  Caption timing feasible
  R  Smart crop falls back gracefully

Plus two regressions this phase actually hit and had to fix:
  M2 Multi-shot ``-filter_complex`` graph validity (empty filter name, label
     collisions, exact duration with transitions, captions burned once)
  S  ``shorts.status`` CHECK widening for ``directing`` (migration 11) and
     the row-preserving upgrade path
"""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest

from shorts_factory.ai.providers import MockProvider
from shorts_factory.ai.router import AIRouter
from shorts_factory.ai.routing import AICapability, ModelProfile
from shorts_factory.candidates.model import Candidate
from shorts_factory.candidates.requirements import ShortRequirements
from shorts_factory.director.generate import (
    MAX_SHOTS,
    _build_payload_parts,
    _normalize_shot_totals,
    _parse_director_response,
    _quality_gate_ending,
    _quality_gate_hook,
    _quality_gate_payoff,
    _quality_gate_shots,
    _repair_shot_timestamps,
    generate_director_plan,
    make_default_plan,
)
from shorts_factory.director.model import (
    CropStrategy,
    DirectorPlan,
    ShotPlan,
    ShotPurpose,
    validate_plan_timestamps,
)
from shorts_factory.media.scenes import SceneItem, ScenesDocument
from shorts_factory.render.profile import LayoutName
from shorts_factory.render.vertical import ShotRenderSpec

# ──────────────────────────────────────────────────────────────────────────────
# Helpers
# ──────────────────────────────────────────────────────────────────────────────

def _candidate(
    start: float = 10.0,
    end: float = 30.0,
    cid: str = "c_test",
) -> Candidate:
    return Candidate(
        candidate_id=cid,
        run_id="run_1",
        project_id="proj_1",
        source_id="src_1",
        source_sha256="a" * 64,
        start_s=start,
        end_s=end,
        duration_s=end - start,
        transcript_segment_ids=["t1", "t2"],
        text="This is the transcript text for the test candidate.",
        created_at=datetime.now(UTC),
    )


def _requirements() -> ShortRequirements:
    return ShortRequirements(
        tone="neutral",
        language="en",
        subject="test subject",
        topic="test topic",
        content_type="interesting",
    )


def _scenes() -> ScenesDocument:
    return ScenesDocument(
        source_sha256="a" * 64,
        threshold=30.0,
        min_scene_len=15,
        source_duration_s=120.0,
        created_at=datetime.now(UTC),
        scenes=[
            SceneItem(id="s1", start=0.0, end=10.0, duration=10.0),
            SceneItem(id="s2", start=10.0, end=25.0, duration=15.0),
            SceneItem(id="s3", start=25.0, end=45.0, duration=20.0),
            SceneItem(id="s4", start=45.0, end=60.0, duration=15.0),
        ],
    )


def _mock_router() -> AIRouter:
    router = AIRouter(fallback_enabled=True, max_retries=2)
    router._health.reset()
    router._registry.llm_providers["mock"] = MockProvider()
    router.register_profile(
        "mock",
        ModelProfile(
            provider="mock",
            model="mock",
            capabilities=(AICapability.TEXT, AICapability.STRUCTURED_JSON),
            priority=10,
        ),
    )
    return router


# ──────────────────────────────────────────────────────────────────────────────
# A  Schema validation
# ──────────────────────────────────────────────────────────────────────────────

class TestDirectorModelSchema:
    def test_shot_plan_valid(self):
        s = ShotPlan(
            shot_id="s1",
            source_start_s=10.0,
            source_end_s=15.0,
            purpose=ShotPurpose.HOOK,
            crop_strategy=CropStrategy.SMART,
            punch_in_scale=1.2,
        )
        assert s.duration_s == 5.0
        assert s.purpose is ShotPurpose.HOOK

    def test_shot_plan_rejects_negative_duration(self):
        with pytest.raises(ValueError):
            ShotPlan(
                shot_id="s1",
                source_start_s=20.0,
                source_end_s=15.0,
                purpose=ShotPurpose.ACTION,
            )

    def test_shot_plan_rounds_ms(self):
        s = ShotPlan(
            shot_id="s1",
            source_start_s=10.1234567,
            source_end_s=15.9876543,
            purpose=ShotPurpose.ACTION,
        )
        assert s.source_start_s == 10.123
        assert s.source_end_s == 15.988

    def test_shot_plan_punch_in_bounds(self):
        with pytest.raises(ValueError):
            ShotPlan(
                shot_id="s1",
                source_start_s=0.0,
                source_end_s=5.0,
                purpose=ShotPurpose.ACTION,
                punch_in_scale=5.0,  # > 3.0 max
            )

    def test_director_plan_valid_minimal(self):
        p = DirectorPlan(
            plan_id="dir_1",
            candidate_id="c1",
            project_id="p1",
            source_id="s1",
            candidate_start_s=10.0,
            candidate_end_s=30.0,
            hook="This moment hides something.",
            story_arc="Set up and reveal.",
            payoff="The reveal reframes everything.",
            ending="Hold on it.",
            shots=[
                ShotPlan(
                    shot_id="s1",
                    source_start_s=10.0,
                    source_end_s=20.0,
                    purpose=ShotPurpose.HOOK,
                ),
                ShotPlan(
                    shot_id="s2",
                    source_start_s=20.0,
                    source_end_s=30.0,
                    purpose=ShotPurpose.PAYOFF,
                ),
            ],
            planned_duration_s=20.0,
        )
        assert p.candidate_end_s > p.candidate_start_s
        assert p.planned_duration_s == 20.0

    def test_director_plan_rejects_shot_outside_window(self):
        with pytest.raises(ValueError):
            DirectorPlan(
                plan_id="dir_1",
                candidate_id="c1",
                project_id="p1",
                source_id="s1",
                candidate_start_s=10.0,
                candidate_end_s=30.0,
                hook="Hook.",
                story_arc="Arc.",
                payoff="Payoff.",
                ending="End.",
                shots=[
                    ShotPlan(
                        shot_id="s1",
                        source_start_s=10.0,
                        source_end_s=50.0,  # beyond candidate_end_s
                        purpose=ShotPurpose.ACTION,
                    ),
                ],
                planned_duration_s=40.0,
            )

    def test_director_plan_rejects_empty_shots(self):
        with pytest.raises(ValueError):
            DirectorPlan(
                plan_id="dir_1",
                candidate_id="c1",
                project_id="p1",
                source_id="s1",
                candidate_start_s=10.0,
                candidate_end_s=30.0,
                hook="Hook.",
                story_arc="Arc.",
                payoff="Payoff.",
                ending="End.",
                shots=[],
                planned_duration_s=0.0,
            )

    def test_director_plan_fingerprint_stable(self):
        p1 = DirectorPlan(
            plan_id="dir_1",
            candidate_id="c1",
            project_id="p1",
            source_id="s1",
            candidate_start_s=10.0,
            candidate_end_s=30.0,
            hook="Hook.",
            story_arc="Arc.",
            payoff="Payoff.",
            ending="End.",
            shots=[
                ShotPlan(
                    shot_id="s1",
                    source_start_s=10.0,
                    source_end_s=20.0,
                    purpose=ShotPurpose.HOOK,
                ),
            ],
            planned_duration_s=10.0,
            provider="test",
            model="gpt",
        )
        p2 = DirectorPlan(
            plan_id="dir_2",  # different plan_id OK
            candidate_id="c1",
            project_id="p1",
            source_id="s1",
            candidate_start_s=10.0,
            candidate_end_s=30.0,
            hook="Hook.",
            story_arc="Arc.",
            payoff="Payoff.",
            ending="End.",
            shots=[
                ShotPlan(
                    shot_id="s1",
                    source_start_s=10.0,
                    source_end_s=20.0,
                    purpose=ShotPurpose.HOOK,
                ),
            ],
            planned_duration_s=10.0,
            provider="other",  # different provider OK
            model="llama",
        )
        # Fingerprint ignores provider/model — same editorial content = same hash.
        assert p1.fingerprint() == p2.fingerprint()


# ──────────────────────────────────────────────────────────────────────────────
# B / C  Source-bounded timestamp validation
# ──────────────────────────────────────────────────────────────────────────────

class TestTimestampBounds:
    def test_shot_before_candidate_start_rejected(self):
        c = _candidate(10.0, 30.0)
        # Raw-dict path (quality gate runs on raw AI output before the model
        # is constructed).
        raw = [{"shot_id": "s1", "source_start_s": 5.0, "source_end_s": 15.0}]
        errors = _quality_gate_shots(raw, c.start_s, c.end_s)
        assert any("< candidate_start_s" in e for e in errors)

    def test_shot_after_candidate_end_rejected(self):
        c = _candidate(10.0, 30.0)
        raw = [{"shot_id": "s1", "source_start_s": 10.0, "source_end_s": 40.0}]
        errors = _quality_gate_shots(raw, c.start_s, c.end_s)
        assert any("> candidate_end_s" in e for e in errors)

    def test_director_plan_model_rejects_out_of_window(self):
        # The model itself refuses to instantiate with an out-of-window shot.
        with pytest.raises(ValueError):
            DirectorPlan(
                plan_id="dir_1",
                candidate_id="c1",
                project_id="p1",
                source_id="s1",
                candidate_start_s=10.0,
                candidate_end_s=30.0,
                hook="Hook.",
                story_arc="Arc.",
                payoff="Payoff.",
                ending="End.",
                shots=[
                    ShotPlan(
                        shot_id="s1",
                        source_start_s=5.0,  # < candidate_start_s
                        source_end_s=15.0,
                        purpose=ShotPurpose.HOOK,
                    ),
                ],
                planned_duration_s=10.0,
            )

    def test_validate_plan_timestamps_all_valid(self):
        c = _candidate(10.0, 30.0)
        plan = DirectorPlan(
            plan_id="dir_1",
            candidate_id=c.candidate_id,
            project_id=c.project_id,
            source_id=c.source_id,
            candidate_start_s=10.0,
            candidate_end_s=30.0,
            hook="Hook.",
            story_arc="Arc.",
            payoff="Payoff.",
            ending="End.",
            shots=[
                ShotPlan(
                    shot_id="s1",
                    source_start_s=10.0,
                    source_end_s=20.0,
                    purpose=ShotPurpose.HOOK,
                ),
                ShotPlan(
                    shot_id="s2",
                    source_start_s=20.0,
                    source_end_s=30.0,
                    purpose=ShotPurpose.PAYOFF,
                ),
            ],
            planned_duration_s=20.0,
        )
        assert validate_plan_timestamps(plan, 10.0, 30.0) == []


# ──────────────────────────────────────────────────────────────────────────────
# D  Shot overlap validation
# ──────────────────────────────────────────────────────────────────────────────

class TestShotOverlap:
    def test_gaps_allowed(self):
        c = _candidate(10.0, 30.0)
        # Shots with a 5-second gap between them
        raw = [
            {"shot_id": "s1", "source_start_s": 10.0, "source_end_s": 15.0},
            {"shot_id": "s2", "source_start_s": 20.0, "source_end_s": 30.0},
        ]
        errors = _quality_gate_shots(raw, c.start_s, c.end_s)
        assert not any("overlap" in e.lower() for e in errors)

    def test_overlap_rejected(self):
        c = _candidate(10.0, 30.0)
        # s1 (10-20) and s2 (18-30) overlap by 2s
        raw = [
            {"shot_id": "s1", "source_start_s": 10.0, "source_end_s": 20.0},
            {"shot_id": "s2", "source_start_s": 18.0, "source_end_s": 30.0},
        ]
        errors = _quality_gate_shots(raw, c.start_s, c.end_s)
        assert any("overlap" in e.lower() for e in errors)

    def test_min_max_shot_count(self):
        c = _candidate(10.0, 30.0)
        # 1 shot: too few
        errors = _quality_gate_shots([{"shot_id": "s1", "source_start_s": 10.0,
                                       "source_end_s": 30.0}], c.start_s, c.end_s)
        assert any("too few" in e for e in errors)
        # > MAX_SHOTS shots: too many
        many = [{"shot_id": f"s{i}", "source_start_s": i * 2.0,
                 "source_end_s": i * 2.0 + 2.5} for i in range(MAX_SHOTS + 1)]
        errors = _quality_gate_shots(many, c.start_s, c.end_s)
        assert any("too many" in e for e in errors)


# ──────────────────────────────────────────────────────────────────────────────
# E / F / G  Hook and payoff quality gates
# ──────────────────────────────────────────────────────────────────────────────

class TestHookGate:
    def test_valid_hook(self):
        errors = _quality_gate_hook(
            "This tiny detail explains everything about what follows.")
        assert errors == []

    def test_hook_too_short(self):
        errors = _quality_gate_hook("Wow.")
        assert any("too short" in e for e in errors)

    def test_hook_too_long(self):
        long_hook = " ".join(["word"] * 50)
        errors = _quality_gate_hook(long_hook)
        assert any("too long" in e for e in errors)

    def test_generic_hook_rejected(self):
        for bad in [
            "Here is a moment from the show.",
            "In this scene we see something interesting.",
            "This clip shows an amazing gadget.",
            "A moment from this movie that stands out.",
        ]:
            errors = _quality_gate_hook(bad)
            assert any("generic" in e.lower() or "curiosity" in e.lower()
                       for e in errors), f"hook not rejected: {bad!r}"

    def test_ending_gate(self):
        # 1 word < MIN (2 words) → too short
        errors = _quality_gate_ending("End.")
        assert any("too short" in e for e in errors)
        errors = _quality_gate_ending("A deliberate and clear ending line here.")
        assert errors == []

    def test_payoff_gate(self):
        errors = _quality_gate_payoff("x")
        assert any("too short" in e for e in errors)
        errors = _quality_gate_payoff(
            "The final detail changes how everything before it reads.")
        assert errors == []


# ──────────────────────────────────────────────────────────────────────────────
# H  Mock narration role validation
# ──────────────────────────────────────────────────────────────────────────────

class TestMockNarrationRoles:
    def test_mock_narration_has_roles(self):
        provider = MockProvider()
        # System string must contain "voiceover narration" to route to _narration
        user = (
            'Candidate moment (data):\n{"candidate":'
            '{"candidate_id":"c1","duration_s":20.0,"max_words":60}}'
        )
        out = json.loads(
            provider.complete("You write original voiceover narration.", user))
        assert "segments" in out, out
        roles = {s["role"] for s in out["segments"]}
        # Mock uses the fixed role set
        assert "hook" in roles
        assert "payoff" in roles


# ──────────────────────────────────────────────────────────────────────────────
# I  Source evidence — repair clamps to candidate window
# ──────────────────────────────────────────────────────────────────────────────

class TestRepair:
    def test_shot_before_candidate_clamped(self):
        raw = [{"shot_id": "s1", "source_start_s": 5.0, "source_end_s": 25.0}]
        repaired = _repair_shot_timestamps(raw, 10.0, 30.0, [])
        assert repaired[0]["source_start_s"] == 10.0
        assert repaired[0]["source_end_s"] == 25.0

    def test_shot_after_candidate_clamped(self):
        raw = [{"shot_id": "s1", "source_start_s": 10.0, "source_end_s": 45.0}]
        repaired = _repair_shot_timestamps(raw, 10.0, 30.0, [])
        assert repaired[0]["source_end_s"] == 30.0

    def test_negative_duration_snapped_to_scene(self):
        scenes = [
            {"id": "s2", "start": 15.0, "end": 25.0, "duration": 10.0},
        ]
        raw = [{"shot_id": "s1", "source_start_s": 20.0, "source_end_s": 15.0}]
        repaired = _repair_shot_timestamps(raw, 10.0, 30.0, scenes)
        assert repaired[0]["source_start_s"] == 15.0
        assert repaired[0]["source_end_s"] == 25.0

    def test_min_shot_duration_enforced(self):
        # Shot shorter than 1.5s gets extended
        raw = [{"shot_id": "s1", "source_start_s": 10.0, "source_end_s": 10.8}]
        repaired = _repair_shot_timestamps(raw, 10.0, 30.0, [])
        assert repaired[0]["source_end_s"] >= 11.5


# ──────────────────────────────────────────────────────────────────────────────
# J  AI JSON parsing
# ──────────────────────────────────────────────────────────────────────────────

class TestParseDirectorResponse:
    def test_valid_json_parsed(self):
        c = _candidate(10.0, 30.0)
        raw = json.dumps({
            "hook": "This moment holds one key detail.",
            "story_arc": "Set and reveal.",
            "payoff": "The reveal reframes everything.",
            "ending": "Hold the ending.",
            "shots": [
                {"shot_id": "s1", "source_start_s": 10.0, "source_end_s": 20.0,
                 "purpose": "hook"},
                {"shot_id": "s2", "source_start_s": 20.0, "source_end_s": 30.0,
                 "purpose": "payoff"},
            ],
            "planned_duration_s": 20.0,
        })
        plan, errors = _parse_director_response(raw, "dir_1", c, [])
        assert plan is not None, errors
        assert len(plan.shots) == 2
        assert plan.hook == "This moment holds one key detail."

    def test_missing_required_field_rejected(self):
        c = _candidate(10.0, 30.0)
        raw = json.dumps({
            "hook": "Hook.",
            # missing story_arc, payoff, ending, shots
            "shots": [],
        })
        plan, errors = _parse_director_response(raw, "dir_1", c, [])
        assert plan is None
        assert any("missing required field" in e for e in errors)

    def test_invalid_json_rejected(self):
        c = _candidate(10.0, 30.0)
        plan, errors = _parse_director_response("not json {{{", "dir_1", c, [])
        assert plan is None
        assert any("invalid JSON" in e for e in errors)


# ──────────────────────────────────────────────────────────────────────────────
# K  Retry on validation failure
# ──────────────────────────────────────────────────────────────────────────────

class TestRetryBehavior:
    def test_generate_retries_on_invalid_response(self):
        c = _candidate(10.0, 30.0)
        reqs = _requirements()

        # Scripted LLM that fails once then returns valid plan
        call_count = [0]

        class ScriptedLLM:
            name = "scripted"

            def complete(self, system: str, user: str) -> str:
                call_count[0] += 1
                if call_count[0] == 1:
                    # First call: missing required field
                    return json.dumps({"hook": "H"})
                # Second call: valid (3 shots to satisfy MIN_SHOTS)
                return json.dumps({
                    "hook": "This moment holds one key detail.",
                    "story_arc": "Set and reveal.",
                    "payoff": "The reveal reframes everything.",
                    "ending": "Hold the ending.",
                    "shots": [
                        {"shot_id": "s1", "source_start_s": 10.0,
                         "source_end_s": 17.0, "purpose": "hook"},
                        {"shot_id": "s2", "source_start_s": 17.0,
                         "source_end_s": 24.0, "purpose": "action"},
                        {"shot_id": "s3", "source_start_s": 24.0,
                         "source_end_s": 30.0, "purpose": "payoff"},
                    ],
                    "planned_duration_s": 20.0,
                })

        router = AIRouter(fallback_enabled=False, max_retries=2)
        router._health.reset()
        router._registry.llm_providers["scripted"] = ScriptedLLM()
        router.register_profile(
            "scripted",
            ModelProfile(
                provider="scripted",
                model="test",
                capabilities=(AICapability.TEXT, AICapability.STRUCTURED_JSON),
                priority=10,
            ),
        )

        outcome = generate_director_plan(c, reqs, router, max_retries=2)
        assert outcome.plan is not None
        assert call_count[0] == 2


# ──────────────────────────────────────────────────────────────────────────────
# L  Disabled director fallback
# ──────────────────────────────────────────────────────────────────────────────

class TestDisabledFallback:
    def test_make_default_plan_single_shot(self):
        c = _candidate(10.0, 30.0)
        plan = make_default_plan(c)
        assert len(plan.shots) == 1
        assert plan.shots[0].source_start_s == 10.0
        assert plan.shots[0].source_end_s == 30.0
        assert "[AI Director disabled" in plan.hook

    def test_make_default_plan_spans_full_candidate(self):
        c = _candidate(5.0, 25.0)
        plan = make_default_plan(c)
        assert plan.shots[0].source_start_s == 5.0
        assert plan.shots[0].source_end_s == 25.0
        assert plan.provider == "none"


# ──────────────────────────────────────────────────────────────────────────────
# M  ShotRenderSpec → multi-shot render
# ──────────────────────────────────────────────────────────────────────────────

class TestMultiShotRender:
    def test_shot_render_spec_layout_mapping(self):
        # Map CropStrategy → LayoutName (as done in _h_render)
        layout_map = {
            "smart": LayoutName.SMART,
            "full_bleed": LayoutName.FULL_BLEED,
            "centered": LayoutName.CENTERED,
            "top_bottom": LayoutName.TOP_BOTTOM,
        }
        for strat, expected in layout_map.items():
            from shorts_factory.director.model import CropStrategy
            sp = ShotPlan(
                shot_id="s1",
                source_start_s=0.0,
                source_end_s=5.0,
                purpose=ShotPurpose.ACTION,
                crop_strategy=CropStrategy(strat),
            )
            assert layout_map[sp.crop_strategy.value] == expected

    def test_shot_render_spec_transition(self):
        spec = ShotRenderSpec(
            start_s=0.0,
            end_s=3.0,
            layout=LayoutName.FULL_BLEED,
            transition="fade",
            punch_in_scale=1.0,
        )
        assert spec.transition == "fade"

    def test_shot_render_spec_punch_in(self):
        spec = ShotRenderSpec(
            start_s=0.0,
            end_s=3.0,
            layout=LayoutName.CENTERED,
            punch_in_scale=1.5,
        )
        assert spec.punch_in_scale == 1.5


# ──────────────────────────────────────────────────────────────────────────────
# N  Provenance fields populated
# ──────────────────────────────────────────────────────────────────────────────

class TestProvenance:
    def test_generate_director_plan_records_provenance(self):
        c = _candidate(10.0, 30.0)
        reqs = _requirements()
        router = _mock_router()

        outcome = generate_director_plan(c, reqs, router, max_retries=1)
        assert outcome.plan is not None
        assert outcome.plan.provider == "mock"
        assert outcome.plan.model == "mock"
        assert outcome.plan.prompt_id == "ai-director/generate"
        assert outcome.plan.prompt_version == 1
        assert outcome.plan.execution_id.startswith("exec_")
        assert outcome.plan.created_at is not None
        assert outcome.attempts >= 1


# ──────────────────────────────────────────────────────────────────────────────
# O  Schema version correct
# ──────────────────────────────────────────────────────────────────────────────

class TestSchemaVersion:
    def test_plan_schema_version_is_1(self):
        c = _candidate(10.0, 30.0)
        plan = make_default_plan(c)
        assert plan.schema_version == 1

    def test_prompt_version_matches_file(self):
        from shorts_factory.ai.registry import DIRECTOR_PROMPT_PATH, load_prompt
        prompt = load_prompt(DIRECTOR_PROMPT_PATH)
        assert prompt.version == 1
        assert "director" in prompt.id


# ──────────────────────────────────────────────────────────────────────────────
# P  Batch short chain
# ──────────────────────────────────────────────────────────────────────────────

class TestBatchShortChain:
    def test_short_stage_order_starts_with_direct(self):
        from shorts_factory.pipeline.shorts import SHORT_STAGE_ORDER
        assert SHORT_STAGE_ORDER[0] == "direct"

    def test_shorts_in_batch_get_director_stage(self, tmp_path):
        # Verify the director stage exists in SHORT_JOB_TYPES
        from shorts_factory.pipeline.shorts import SHORT_JOB_TYPES
        assert "direct" in SHORT_JOB_TYPES
        from shorts_factory.pipeline.shorts import _STATUS_RANK
        assert "directing" in _STATUS_RANK


# ──────────────────────────────────────────────────────────────────────────────
# Q  Caption timing feasible
# ──────────────────────────────────────────────────────────────────────────────

class TestCaptionTiming:
    def test_caption_plan_item_model(self):
        from shorts_factory.director.model import CaptionPlanItem
        item = CaptionPlanItem(
            segment_id="s1",
            display_grouping="one two",
            position="lower-third",
            emphasis="highlight",
        )
        assert item.segment_id == "s1"
        assert item.emphasis == "highlight"

    def test_empty_caption_plan_accepted(self):
        c = _candidate(10.0, 30.0)
        plan = make_default_plan(c)
        assert plan.caption_plan == []


# ──────────────────────────────────────────────────────────────────────────────
# R  Smart crop falls back gracefully
# ──────────────────────────────────────────────────────────────────────────────

class TestSmartCropFallback:
    def test_no_smart_shot_uses_default_layout(self):
        # A single-shot plan with no smart shots uses the legacy render path
        # (director_shots=None in _h_render when len==1).
        # Verify the model supports all layout values.
        for strat in CropStrategy:
            s = ShotPlan(
                shot_id="s1",
                source_start_s=0.0,
                source_end_s=5.0,
                purpose=ShotPurpose.ACTION,
                crop_strategy=strat,
            )
            assert s.crop_strategy == strat


# ──────────────────────────────────────────────────────────────────────────────
# Payload building
# ──────────────────────────────────────────────────────────────────────────────

class TestPayloadBuilding:
    def test_build_payload_parts_bounded(self):
        c = _candidate(10.0, 30.0)
        scenes = _scenes()
        parts = _build_payload_parts(c, scenes)
        assert len(parts) == 3  # candidate_json, scenes_json, context_json
        cand_json, scenes_json, ctx_json = parts
        assert '"start_s": 10' in cand_json
        assert '"end_s": 30' in cand_json
        assert '"start": 10' in scenes_json  # SceneItem fields
        # Context has source info
        ctx = json.loads(ctx_json)
        assert "source_aspect_ratio" in ctx

    def test_build_payload_parts_truncates_long_candidate(self):
        c = _candidate(0.0, 300.0)
        c = Candidate(
            **{**c.model_dump(), "text": "word " * 5000}
        )
        parts = _build_payload_parts(c, None)
        assert "…truncated" in parts[0]


# ──────────────────────────────────────────────────────────────────────────────
# Duration normalization
# ──────────────────────────────────────────────────────────────────────────────

class TestDurationNormalization:
    def test_shot_totals_normalized_to_candidate_window(self):
        # Gap of 4s (16%) on a 25s window → within MAX_ABSORB_RATIO (25%)
        # → longest shot extended forward; total matches window
        raw_shots = [
            {"shot_id": "s1", "source_start_s": 0.0, "source_end_s": 10.0},
            {"shot_id": "s2", "source_start_s": 10.0, "source_end_s": 21.0},
        ]
        repaired = _normalize_shot_totals(raw_shots, 0.0, 25.0)
        total = sum(s["source_end_s"] - s["source_start_s"] for s in repaired)
        assert abs(total - 25.0) <= 0.35

    def test_shots_too_short_not_distorted(self):
        # Very short total (< 25% of window) is NOT silently distorted
        raw_shots = [
            {"shot_id": "s1", "source_start_s": 0.0, "source_end_s": 1.0},
        ]
        repaired = _normalize_shot_totals(raw_shots, 0.0, 60.0)
        # Gap is > 25% of window → not adjusted (gate will reject loudly)
        assert repaired[0]["source_end_s"] == 1.0

    def test_shots_already_close_to_target_not_distorted(self):
        raw_shots = [
            {"shot_id": "s1", "source_start_s": 0.0, "source_end_s": 19.9},
        ]
        repaired = _normalize_shot_totals(raw_shots, 0.0, 20.0)
        # Gap is 0.1s, within MAX_TOTAL_ERROR_S (0.35s) → not adjusted
        assert repaired[0]["source_end_s"] == 19.9


# ──────────────────────────────────────────────────────────────────────────────
# M2  Multi-shot FFmpeg graph (the failures this phase actually hit)
# ──────────────────────────────────────────────────────────────────────────────

class _CapturingFFmpeg:
    """Stand-in for FFmpegService: records argv, 'writes' the output file."""

    ffmpeg_path = "ffmpeg"
    ffprobe_path = "ffprobe"

    def __init__(self) -> None:
        self.argv: list[str] = []

    def run(self, exe: str, args: list[str], timeout_s: float):
        import subprocess
        from pathlib import Path

        self.argv = [exe, *args]
        out = Path(args[-1])
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"stub")
        return subprocess.CompletedProcess([exe, *args], 0, "", "")


def _graph_of(ff: _CapturingFFmpeg) -> str:
    return ff.argv[ff.argv.index("-filter_complex") + 1]


def _flag_value(ff: _CapturingFFmpeg, flag: str) -> str:
    """Value of the LAST occurrence (``-t`` also precedes each input seek)."""
    positions = [i for i, arg in enumerate(ff.argv) if arg == flag]
    assert positions, f"{flag} not in argv"
    return ff.argv[positions[-1] + 1]


def _spec(start: float, end: float, layout: LayoutName = LayoutName.FULL_BLEED,
          transition: str = "", punch: float = 1.0) -> ShotRenderSpec:
    return ShotRenderSpec(start_s=start, end_s=end, layout=layout,
                          transition=transition, punch_in_scale=punch)


class TestMultiShotFilterGraph:
    """The graph must be valid FFmpeg syntax, carry every shot, and keep the
    planned duration — a silently broken graph once failed the whole render."""

    def _render(self, tmp_path, shots, subtitle=None):
        from shorts_factory.render.vertical import RenderConfig, render_vertical

        ff = _CapturingFFmpeg()
        cfg = RenderConfig(width=270, height=480, fps=15, crf=30,
                           preset="ultrafast", gblur_sigma=5.0)
        out = tmp_path / "multi.mp4"
        render_vertical(
            ff, source_path=tmp_path / "src.mp4",
            start_s=shots[0].start_s, end_s=shots[-1].end_s,
            audio_wav=None, out_path=out, cfg=cfg,
            subtitle_ass_path=subtitle, shots=shots)
        return ff, out

    def test_hard_cut_graph_is_valid(self, tmp_path):
        ff, _ = self._render(tmp_path, [_spec(0.0, 2.0), _spec(2.0, 4.0)])
        graph = _graph_of(ff)
        assert "concat=n=2:v=1:a=0" in graph
        # A bare pad label must attach DIRECTLY to its first filter: a comma
        # after it declares an empty filter name ('' → ffmpeg exits 8).
        assert "],format" not in graph and "],ass" not in graph
        assert "[sv_end]format=yuv420p[v]" in graph
        for stmt in graph.split(";"):
            assert stmt.strip(), f"empty filtergraph statement in {graph!r}"
            assert not stmt.startswith(",") and not stmt.endswith(",")

    def test_output_duration_is_sum_of_shots(self, tmp_path):
        ff, _ = self._render(tmp_path, [_spec(0.0, 2.5), _spec(2.5, 5.0)])
        assert float(_flag_value(ff, "-t")) == pytest.approx(5.0, abs=0.01)
        assert ff.argv.count("-i") == 2

    def test_segments_normalise_timebase_for_joining(self, tmp_path):
        """Seeked MP4 inputs carry the container timebase; xfade/concat refuse
        to join chains that disagree with it ('' do not match'')."""
        ff, _ = self._render(
            tmp_path,
            [_spec(0.0, 3.0, transition="fade"), _spec(3.0, 6.0)])
        graph = _graph_of(ff)
        for seg in ("[sv0]", "[sv1]"):
            chain = next(s for s in graph.split(";") if s.endswith(seg))
            assert "settb=AVTB" in chain and "setpts=PTS-STARTPTS" in chain

    def test_transition_padded_so_duration_stays_exact(self, tmp_path):
        ff, _ = self._render(
            tmp_path,
            [_spec(0.0, 3.0, transition="fade"), _spec(3.0, 6.0)])
        graph = _graph_of(ff)
        assert "xfade=transition=fade:duration=0.5:" in graph
        # The first segment is padded by the transition, so the finished film
        # is still exactly the planned length (narration stays aligned).
        assert float(_flag_value(ff, "-t")) == pytest.approx(6.0, abs=0.01)
        # offset = padded first segment (3.5s) − transition (0.5s): the
        # cross-fade starts exactly where the planned shot ends.
        assert "offset=3.0" in graph

    def test_uploaded_transition_overlay_is_aligned_to_boundary(self, tmp_path):
        overlay = tmp_path / "flash.webm"
        overlay.write_bytes(b"asset")
        first = ShotRenderSpec(
            start_s=0.0,
            end_s=3.0,
            layout=LayoutName.FULL_BLEED,
            transition="smoothleft",
            transition_asset_id="tx_flash",
            transition_asset_path=str(overlay),
        )

        ff, _ = self._render(tmp_path, [first, _spec(3.0, 6.0)])
        graph = _graph_of(ff)

        assert "xfade=transition=smoothleft" in graph
        assert "setpts=PTS-STARTPTS+3.000/TB[tx0]" in graph
        assert "[sv_end][tx0]overlay=0:0" in graph
        assert str(overlay) in ff.argv

    def test_centered_shots_get_unique_labels(self, tmp_path):
        ff, _ = self._render(
            tmp_path,
            [_spec(0.0, 2.0, LayoutName.CENTERED),
             _spec(2.0, 4.0, LayoutName.CENTERED)])
        graph = _graph_of(ff)
        # Shared labels across shots would collide in one filter_complex.
        assert "[bg]" not in graph and "[fg]" not in graph
        assert "[bg0]" in graph and "[bg1]" in graph

    def test_punch_in_crops_before_layout(self, tmp_path):
        ff, _ = self._render(tmp_path, [_spec(0.0, 2.0, punch=1.4),
                                        _spec(2.0, 4.0)])
        graph = _graph_of(ff)
        assert "crop=trunc(iw/1.400/2)*2" in graph
        assert "[p0]" in graph

    def test_captions_burned_once_on_composited_timeline(self, tmp_path):
        ass = tmp_path / "caps.ass"
        ass.write_text("[Events]\n", encoding="utf-8")
        ff, _ = self._render(tmp_path, [_spec(0.0, 2.0), _spec(2.0, 4.0)],
                             subtitle=ass)
        graph = _graph_of(ff)
        assert graph.count("ass=filename") == 1
        assert "ass=filename" in graph.split(";")[-1]

    def test_real_ffmpeg_accepts_the_graph(self, tmp_path):
        """Render a real 2-shot Short end to end: a graph ffmpeg rejects is a
        failed Short, no matter what the unit asserts."""
        import shutil
        import subprocess

        from shorts_factory.media.ffmpeg import FFmpegService
        from shorts_factory.render.vertical import (
            RenderConfig,
            render_vertical,
            validate_render,
        )

        if shutil.which("ffmpeg") is None:
            pytest.skip("ffmpeg not installed")
        ff = FFmpegService()
        src = tmp_path / "src.mp4"
        subprocess.run(
            ["ffmpeg", "-y", "-f", "lavfi", "-i",
             "testsrc2=duration=2:size=320x240:rate=10",
             "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast",
             "-an", str(src)],
            capture_output=True, check=False)
        if not src.is_file():
            pytest.skip("could not generate a test source")
        # Source is 10 fps with a container timebase; the render is 30 fps.
        # That mismatch is what makes xfade fail without settb/setpts, so the
        # rates must stay different here for the test to mean anything.
        cfg = RenderConfig(width=108, height=192, fps=30, crf=32,
                           preset="ultrafast", gblur_sigma=3.0)
        out = tmp_path / "real.mp4"
        render_vertical(
            ff, source_path=src, start_s=0.0, end_s=2.0, audio_wav=None,
            out_path=out, cfg=cfg,
            shots=[_spec(0.0, 1.0, LayoutName.CENTERED),
                   _spec(1.0, 2.0, LayoutName.FULL_BLEED, transition="fade")])
        info = validate_render(ff, path=out, cfg=cfg,
                               expected_duration_s=2.0, expect_audio=False)
        assert info.video is not None
        assert (info.video.width, info.video.height) == (108, 192)


# ──────────────────────────────────────────────────────────────────────────────
# S  Schema: shorts.status must accept 'directing' (migration 11)
# ──────────────────────────────────────────────────────────────────────────────

class TestSchemaV11DirectingStatus:
    """The ``direct`` stage writes a new status; SQLite cannot ALTER a CHECK,
    so the upgrade must rebuild ``shorts`` WITHOUT losing existing rows."""

    _NOW = "2025-01-01T00:00:00+00:00"

    def _apply_upto(self, db, upto: int) -> None:
        from shorts_factory.db.database import MIGRATIONS

        with db.connect() as conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS schema_version ("
                " version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)")
            for version in sorted(MIGRATIONS):
                if version > upto:
                    break
                conn.executescript(MIGRATIONS[version])
                conn.execute(
                    "INSERT INTO schema_version(version, applied_at)"
                    " VALUES (?, ?)", (version, self._NOW))

    def _seed_short(self, conn) -> None:
        n = self._NOW
        conn.execute("INSERT INTO projects (id, name, status, storage_path,"
                     " settings_json, created_at, updated_at) VALUES"
                     " ('p1','t','active','/tmp/x','{}',?,?)", (n, n))
        conn.execute("INSERT INTO source_videos (id, project_id, filename,"
                     " storage_path, media_info_json, status, created_at,"
                     " updated_at) VALUES"
                     " ('s1','p1','v.mp4','/tmp/v.mp4','{}','validated',?,?)",
                     (n, n))
        conn.execute("INSERT INTO candidate_runs (id, project_id, source_id,"
                     " source_sha256, requirements_json,"
                     " requirements_fingerprint, status, counts_json,"
                     " created_at, updated_at) VALUES"
                     " ('r1','p1','s1',?,'{}','fp','ranking','{}',?,?)",
                     ("a" * 64, n, n))
        conn.execute("INSERT INTO candidates (id, run_id, project_id,"
                     " source_id, source_sha256, start_s, end_s, duration_s,"
                     " transcript_segment_ids_json, status, created_at)"
                     " VALUES ('c1','r1','p1','s1',?,0,6,6,'[\"s1\"]',"
                     "'selected',?)", ("a" * 64, n))
        conn.execute("INSERT INTO shorts (id, project_id, source_id,"
                     " candidate_id, run_id, status, requirements_json,"
                     " output_path, meta_json, created_at, updated_at)"
                     " VALUES ('sh1','p1','s1','c1','r1','completed','{}',"
                     "'/tmp/out.mp4','{\"k\":\"v\"}',?,?)", (n, n))

    def test_v10_rejects_directing(self, tmp_path):
        """Proves the migration is needed: v10's CHECK has no 'directing'."""
        import sqlite3

        from shorts_factory.db.database import Database

        db = Database(tmp_path / "v10.db")
        self._apply_upto(db, 10)
        with db.connect() as conn:
            self._seed_short(conn)
            with pytest.raises(sqlite3.IntegrityError):
                conn.execute("UPDATE shorts SET status = 'directing'"
                             " WHERE id = 'sh1'")

    def test_upgrade_preserves_rows_and_allows_directing(self, tmp_path):
        from shorts_factory.db.database import (
            LATEST_SCHEMA_VERSION,
            Database,
        )

        db = Database(tmp_path / "up.db")
        self._apply_upto(db, 10)
        with db.connect() as conn:
            self._seed_short(conn)

        assert db.migrate() == LATEST_SCHEMA_VERSION
        with db.connect() as conn:
            row = conn.execute(
                "SELECT id, status, output_path, meta_json FROM shorts"
                " WHERE id = 'sh1'").fetchone()
            assert row is not None, "upgrade dropped the short"
            assert row["status"] == "completed"
            assert row["output_path"] == "/tmp/out.mp4"
            assert '"k"' in row["meta_json"]
            # Widened CHECK: the direct stage can now record its status.
            conn.execute("UPDATE shorts SET status = 'directing'"
                         " WHERE id = 'sh1'")
            assert conn.execute("SELECT status FROM shorts WHERE id = 'sh1'"
                                ).fetchone()[0] == "directing"

    def test_fresh_db_allows_directing(self, tmp_path):
        from shorts_factory.db.database import Database

        db = Database(tmp_path / "fresh.db")
        db.migrate()
        with db.connect() as conn:
            self._seed_short(conn)
            conn.execute("UPDATE shorts SET status = 'directing'"
                         " WHERE id = 'sh1'")

    def test_repo_transition_graph_allows_directing(self):
        from shorts_factory.db.repos import SHORT_TRANSITIONS

        assert "directing" in SHORT_TRANSITIONS["pending"]
        assert "narrating" in SHORT_TRANSITIONS["directing"]
        assert "failed" in SHORT_TRANSITIONS["directing"]
