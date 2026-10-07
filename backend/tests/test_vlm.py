"""Phase 12: VLM semantic understanding — comprehensive tests."""

from __future__ import annotations

import json

import pytest

from shorts_factory.vlm.matching import match_requirement
from shorts_factory.vlm.model import (
    VLM_FRAME_SCHEMA_VERSION,
    ActionClaim,
    ClaimType,
    ObjectClaim,
    RelationshipClaim,
    SemanticEvidence,
    SemanticSubjects,
    SettingClaim,
    UncertaintyNote,
    VisualEventClaim,
    VisualSemanticEvidence,
    VLMAnalysisResult,
    VLMFrameRef,
)
from shorts_factory.vlm.prompts import (
    PromptError,
    VLEvalPromptSpec,
    load_vlm_prompt,
)
from shorts_factory.vlm.providers import (
    HTTP_TIMEOUT_S,
    GeminiVLMProvider,
    MockVLMProvider,
    OpenAICompatibleVLMProvider,
    VLMProviderError,
    make_vlm_provider,
    require_structured_json_capability,
    require_vision_capability,
)
from shorts_factory.vlm.sampling import (
    VLMSamplingConfig,
    sample_timestamps,
)
from shorts_factory.vlm.scoring import (
    SemanticSignalName,
    compute_semantic_signals,
    get_semantic_score,
)
from shorts_factory.vlm.select import (
    SemanticBonusResult,
    SemanticSelectionContext,
    build_semantic_profile,
    compute_semantic_diversity_bonus,
    profile_similarity,
)

# ---------------------------------------------------------------------------
# Model schemas
# ---------------------------------------------------------------------------

class TestClaimType:
    def test_values(self) -> None:
        assert ClaimType.OBSERVED == "observed"
        assert ClaimType.INFERRED == "inferred"
        assert ClaimType.UNCERTAIN == "uncertain"

    def test_is_string(self) -> None:
        assert isinstance(ClaimType.OBSERVED, str)


class TestVLMFrameRef:
    def test_valid(self) -> None:
        frame = VLMFrameRef(
            frame_id="frame_001",
            timestamp_s=5.0,
            path="/tmp/frame.jpg",
            sha256="a" * 64,
            width=1920,
            height=1080,
        )
        assert frame.frame_id == "frame_001"
        assert frame.width == 1920

    def test_sha256_exact_length(self) -> None:
        with pytest.raises(ValueError):
            VLMFrameRef(
                frame_id="f", timestamp_s=1.0, path="/p",
                sha256="abc", width=100, height=100,
            )


class TestSemanticSubjects:
    def test_valid(self) -> None:
        s = SemanticSubjects(
            label="person",
            approximate_screen_region=[0.1, 0.2, 0.9, 0.8],
            confidence=0.9,
            evidence_frame_ids=["frame_001"],
        )
        assert s.label == "person"
        assert s.approximate_screen_region == [0.1, 0.2, 0.9, 0.8]

    def test_no_region(self) -> None:
        s = SemanticSubjects(
            label="dog",
            confidence=0.9,
            evidence_frame_ids=["frame_001"],
        )
        assert s.approximate_screen_region is None

    def test_label_required(self) -> None:
        with pytest.raises(ValueError):
            SemanticSubjects(
                label="",  # type: ignore[arg-type]
                confidence=0.9,
                evidence_frame_ids=["frame_001"],
            )

    def test_evidence_required(self) -> None:
        with pytest.raises(ValueError):
            SemanticSubjects(
                label="dog",
                confidence=0.9,
                evidence_frame_ids=[],  # min_length=1
            )


class TestVisualSemanticEvidence:
    def test_empty(self) -> None:
        ev = VisualSemanticEvidence()
        assert ev.subjects == []
        assert ev.actions == []
        assert ev.objects == []
        assert ev.setting is None
        assert ev.tone is None
        assert ev.uncertainties == []

    def test_with_subjects_and_actions(self) -> None:
        ev = VisualSemanticEvidence(
            subjects=[
                SemanticSubjects(
                    label="person",
                    confidence=0.9,
                    evidence_frame_ids=["frame_001"],
                ),
            ],
            actions=[
                ActionClaim(
                    label="running",
                    confidence=0.85,
                    evidence_frame_ids=["frame_001"],
                    claim_type=ClaimType.OBSERVED,
                ),
            ],
        )
        assert len(ev.subjects) == 1
        assert len(ev.actions) == 1

    def test_setting(self) -> None:
        ev = VisualSemanticEvidence(
            setting=SettingClaim(
                label="outdoor",
                confidence=0.95,
                evidence_frame_ids=["frame_001"],
                claim_type=ClaimType.OBSERVED,
            )
        )
        assert ev.setting is not None
        assert ev.setting.label == "outdoor"

    def test_object_claim(self) -> None:
        ev = VisualSemanticEvidence(
            objects=[
                ObjectClaim(
                    label="dog",
                    confidence=0.88,
                    evidence_frame_ids=["frame_001"],
                    claim_type=ClaimType.OBSERVED,
                )
            ]
        )
        assert len(ev.objects) == 1
        assert ev.objects[0].label == "dog"

    def test_relationship(self) -> None:
        ev = VisualSemanticEvidence(
            relationships=[
                RelationshipClaim(
                    subject="person",
                    relation="holding",
                    object="ball",
                    confidence=0.75,
                    evidence_frame_ids=["frame_001"],
                    claim_type=ClaimType.INFERRED,
                )
            ]
        )
        assert len(ev.relationships) == 1
        assert ev.relationships[0].relation == "holding"

    def test_uncertainty_note(self) -> None:
        ev = VisualSemanticEvidence(
            uncertainties=[
                UncertaintyNote(
                    note="face partially obscured",
                    evidence_frame_ids=["frame_001"],
                )
            ]
        )
        assert len(ev.uncertainties) == 1
        assert "obscured" in ev.uncertainties[0].note

    def test_has_evidence(self) -> None:
        ev = VisualSemanticEvidence()
        assert ev.has_evidence() is False
        ev.subjects.append(SemanticSubjects(
            label="cat", confidence=0.9, evidence_frame_ids=["f1"],
        ))
        assert ev.has_evidence() is True

    def test_primary_subjects(self) -> None:
        ev = VisualSemanticEvidence(
            subjects=[
                SemanticSubjects(label="dog", confidence=0.7,
                                 evidence_frame_ids=["f1"]),
                SemanticSubjects(label="dog", confidence=0.9,
                                 evidence_frame_ids=["f1"]),
                SemanticSubjects(label="cat", confidence=0.8,
                                 evidence_frame_ids=["f1"]),
            ]
        )
        primary = ev.primary_subjects()
        assert primary[0] == "dog"

    def test_primary_events(self) -> None:
        ev = VisualSemanticEvidence(
            visual_events=[
                VisualEventClaim(label="run", confidence=0.7,
                                 evidence_frame_ids=["f1"], claim_type=ClaimType.OBSERVED),
                VisualEventClaim(label="jump", confidence=0.9,
                                 evidence_frame_ids=["f1"], claim_type=ClaimType.OBSERVED),
            ]
        )
        primary = ev.primary_events()
        assert primary[0] == "jump"


class TestSemanticEvidenceWrapper:
    def test_visual_wrapped(self) -> None:
        visual = VisualSemanticEvidence(
            subjects=[SemanticSubjects(
                label="person", confidence=0.9, evidence_frame_ids=["f1"],
            )]
        )
        wrapper = SemanticEvidence(visual=visual, requirement_match_score=0.85)
        assert wrapper.visual is not None
        assert wrapper.requirement_match_score == 0.85

    def test_empty_wrapper(self) -> None:
        wrapper = SemanticEvidence()
        assert wrapper.visual is None


class TestVLMAnalysisResult:
    def test_valid(self) -> None:
        result = VLMAnalysisResult(
            result_id="r1",
            candidate_id="c1",
            source_id="s1",
            source_sha256="a" * 64,
            provider="mock",
            model="mock-vlm",
            prompt_id="vision-semantic/analyze",
            prompt_version=1,
            frames=[
                VLMFrameRef(
                    frame_id="f1", timestamp_s=1.0, path="/p",
                    sha256="b" * 64, width=640, height=480,
                )
            ],
            semantic=VisualSemanticEvidence(),
            fingerprint="fp1",
            created_at="2024-01-01T00:00:00Z",
        )
        assert result.provider == "mock"
        assert len(result.frames) == 1

    def test_to_candidate_evidence(self) -> None:
        result = VLMAnalysisResult(
            result_id="r1",
            candidate_id="c1",
            source_id="s1",
            source_sha256="a" * 64,
            provider="mock",
            model="mock-vlm",
            prompt_id="p",
            prompt_version=1,
            frames=[
                VLMFrameRef(
                    frame_id="f1", timestamp_s=1.0, path="/p",
                    sha256="b" * 64, width=640, height=480,
                )
            ],
            semantic=VisualSemanticEvidence(
                subjects=[SemanticSubjects(
                    label="cat", confidence=0.9, evidence_frame_ids=["f1"],
                )]
            ),
            fingerprint="fp1",
            created_at="2024-01-01T00:00:00Z",
        )
        evidence = result.to_candidate_evidence()
        assert evidence.visual is not None
        assert evidence.visual.subjects[0].label == "cat"


class TestSchemaVersion:
    def test_schema_version(self) -> None:
        assert VLM_FRAME_SCHEMA_VERSION == 1


# ---------------------------------------------------------------------------
# Sampling
# ---------------------------------------------------------------------------

class TestVLMSamplingConfig:
    def test_defaults(self) -> None:
        cfg = VLMSamplingConfig()
        assert cfg.interval_s == 8.0
        assert cfg.max_frames == 10
        assert cfg.max_image_width == 1024
        assert cfg.jpeg_quality == 2
        assert cfg.max_frame_bytes == 2 * 1024 * 1024

    def test_fingerprint_stable(self) -> None:
        cfg = VLMSamplingConfig()
        fp = cfg.total_fingerprint()
        assert isinstance(fp, str)
        assert len(fp) == 64

    def test_custom(self) -> None:
        cfg = VLMSamplingConfig(interval_s=5.0, max_frames=20)
        assert cfg.interval_s == 5.0
        assert cfg.max_frames == 20


class TestSampleTimestamps:
    def test_two_samples(self) -> None:
        cfg = VLMSamplingConfig(interval_s=8.0, max_frames=10)
        timestamps = sample_timestamps(0.0, 10.0, cfg)
        assert len(timestamps) == 2

    def test_bounded_by_max_frames(self) -> None:
        cfg = VLMSamplingConfig(interval_s=1.0, max_frames=5)
        timestamps = sample_timestamps(0.0, 100.0, cfg)
        assert len(timestamps) == 5

    def test_single_sample(self) -> None:
        cfg = VLMSamplingConfig(interval_s=8.0, max_frames=10)
        timestamps = sample_timestamps(5.0, 10.0, cfg)
        assert len(timestamps) == 1

    def test_empty_window(self) -> None:
        cfg = VLMSamplingConfig()
        timestamps = sample_timestamps(10.0, 10.0, cfg)
        assert timestamps == []

    def test_negative_window(self) -> None:
        cfg = VLMSamplingConfig()
        timestamps = sample_timestamps(10.0, 5.0, cfg)
        assert timestamps == []

    def test_deterministic(self) -> None:
        cfg = VLMSamplingConfig(interval_s=3.0, max_frames=10)
        a = sample_timestamps(0.0, 30.0, cfg)
        b = sample_timestamps(0.0, 30.0, cfg)
        assert a == b

    def test_within_bounds(self) -> None:
        cfg = VLMSamplingConfig(interval_s=5.0, max_frames=10)
        timestamps = sample_timestamps(10.0, 40.0, cfg)
        for ts in timestamps:
            assert 10.0 <= ts <= 40.0


# ---------------------------------------------------------------------------
# Providers
# ---------------------------------------------------------------------------

class TestMockVLMProvider:
    def test_make_response(self) -> None:
        provider = MockVLMProvider()
        messages = [
            {
                "role": "user",
                "content": [
                    {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,/9j"}},
                    {"type": "text", "text": "Analyze."},
                ],
            }
        ]
        response = provider.analyze_images(messages, timeout_s=30.0)
        assert isinstance(response, str)
        data = json.loads(response)
        # MockVLMProvider returns VisualSemanticEvidence shape directly
        assert "subjects" in data
        assert "actions" in data

    def test_deterministic(self) -> None:
        provider = MockVLMProvider()
        img = {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,A"}}
        m = [{"role": "user", "content": [img]}]
        r1 = provider.analyze_images(m)
        r2 = provider.analyze_images(m)
        assert r1 == r2

    def test_different_image_counts(self) -> None:
        provider = MockVLMProvider()
        img = {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,A"}}
        m1 = [{"role": "user", "content": [img]}]
        img2 = {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,B"}}
        m2 = [{"role": "user", "content": [img, img2]}]
        r1 = provider.analyze_images(m1)
        r2 = provider.analyze_images(m2)
        assert r1 != r2

    def test_capabilities(self) -> None:
        provider = MockVLMProvider()
        caps = provider.capabilities()
        assert caps.vision is True
        assert caps.batch_vision is True
        assert caps.structured_json is True


class TestOpenAICompatibleVLMProvider:
    def test_capabilities(self) -> None:
        provider = OpenAICompatibleVLMProvider(
            model="gpt-4o",
            base_url="https://api.openai.com/v1",
            api_key="sk-test",
        )
        caps = provider.capabilities()
        assert caps.vision is True
        assert caps.batch_vision is True
        assert caps.structured_json is True

    def test_http_timeout(self) -> None:
        assert HTTP_TIMEOUT_S == 300.0


class TestGeminiVLMProvider:
    def test_capabilities(self) -> None:
        provider = GeminiVLMProvider(model="gemini-2.0-flash", api_key="key")
        caps = provider.capabilities()
        assert caps.vision is True
        assert caps.structured_json is True


class TestProviderHelpers:
    def test_require_vision(self) -> None:
        require_vision_capability(MockVLMProvider())

    def test_require_structured_json(self) -> None:
        require_structured_json_capability(MockVLMProvider())

    def test_make_mock(self) -> None:
        provider = make_vlm_provider("mock")
        assert isinstance(provider, MockVLMProvider)

    def test_make_unknown_raises(self) -> None:
        with pytest.raises(VLMProviderError):
            make_vlm_provider("nonexistent_provider")


# ---------------------------------------------------------------------------
# Prompts
# ---------------------------------------------------------------------------

class TestVLEvalPromptSpec:
    def test_render_variables(self) -> None:
        spec = VLEvalPromptSpec(
            id="test", version=1, purpose="Testing",
            input_schema="", output_schema="",
            body="Hello <<name>>, you are <<role>>.",
        )
        rendered = spec.render(name="Alice", role="analyst")
        assert "Alice" in rendered
        assert "<<name>>" not in rendered

    def test_render_no_variables(self) -> None:
        spec = VLEvalPromptSpec(
            id="test", version=1, purpose="", input_schema="", output_schema="",
            body="Static prompt.",
        )
        assert spec.render() == "Static prompt."


class TestLoadVLMPrompt:
    def test_load(self) -> None:
        spec = load_vlm_prompt("vision-semantic/analyze-v1.md")
        assert spec.id == "vision-semantic/analyze"
        assert spec.version == 1
        assert spec.purpose != ""
        assert spec.body != ""

    def test_nonexistent_raises(self) -> None:
        with pytest.raises(PromptError):
            load_vlm_prompt("nonexistent/prompt.md")


# ---------------------------------------------------------------------------
# Matching
# ---------------------------------------------------------------------------

class TestMatchRequirement:
    def test_no_evidence_score_zero(self) -> None:
        ev = VisualSemanticEvidence()
        score, reason, conf = match_requirement("person running", ev)
        assert score == 0.0

    def test_subject_match(self) -> None:
        ev = VisualSemanticEvidence(
            subjects=[SemanticSubjects(
                label="person", confidence=0.9,
                evidence_frame_ids=["frame_001"],
                claim_type=ClaimType.OBSERVED,
            )]
        )
        score, reason, conf = match_requirement("show a person", ev)
        assert score > 0.0

    def test_action_match(self) -> None:
        ev = VisualSemanticEvidence(
            actions=[ActionClaim(
                label="running", confidence=0.85,
                evidence_frame_ids=["frame_001"],
                claim_type=ClaimType.OBSERVED,
            )]
        )
        score, reason, conf = match_requirement("person running", ev)
        assert score > 0.0


# ---------------------------------------------------------------------------
# Scoring
# ---------------------------------------------------------------------------

def _semantic_evidence(**kwargs) -> SemanticEvidence:
    return SemanticEvidence(**kwargs)


class TestComputeSemanticSignals:
    def test_empty(self) -> None:
        signals = compute_semantic_signals(_semantic_evidence())
        assert isinstance(signals, dict)

    def test_action_richness(self) -> None:
        ev = _semantic_evidence(
            visual=VisualSemanticEvidence(
                actions=[
                    ActionClaim(label="running", confidence=0.8,
                                evidence_frame_ids=["f1"], claim_type=ClaimType.OBSERVED),
                    ActionClaim(label="jumping", confidence=0.7,
                                evidence_frame_ids=["f1"], claim_type=ClaimType.OBSERVED),
                ]
            )
        )
        signals = compute_semantic_signals(ev)
        val = signals[SemanticSignalName.ACTION_RICHNESS]["value"]
        assert val > 0.0

    def test_subject_clarity(self) -> None:
        ev = _semantic_evidence(
            visual=VisualSemanticEvidence(
                subjects=[SemanticSubjects(
                    label="dog", confidence=0.9,
                    evidence_frame_ids=["f1"], claim_type=ClaimType.OBSERVED,
                )]
            )
        )
        signals = compute_semantic_signals(ev)
        val = signals[SemanticSignalName.SUBJECT_CLARITY]["value"]
        assert val > 0.0

    def test_visual_event_score(self) -> None:
        ev = _semantic_evidence(
            visual=VisualSemanticEvidence(
                visual_events=[
                    VisualEventClaim(label="celebration", confidence=0.8,
                                    evidence_frame_ids=["f1"], claim_type=ClaimType.OBSERVED),
                ]
            )
        )
        signals = compute_semantic_signals(ev)
        val = signals[SemanticSignalName.VISUAL_EVENT_SCORE]["value"]
        assert val > 0.0

    def test_get_semantic_score(self) -> None:
        breakdown = {
            "semantic_signals": {
                SemanticSignalName.ACTION_RICHNESS: {
                    "value": 0.75, "confidence": 0.9, "source": "vlm",
                }
            }
        }
        val, conf, src = get_semantic_score(breakdown, SemanticSignalName.ACTION_RICHNESS)
        assert val == 0.75
        assert conf == 0.9
        assert src == "vlm"

    def test_get_semantic_score_missing(self) -> None:
        breakdown: dict = {}
        val, conf, src = get_semantic_score(breakdown, SemanticSignalName.ACTION_RICHNESS)
        assert val is None
        assert conf is None
        assert src is None


# ---------------------------------------------------------------------------
# Select
# ---------------------------------------------------------------------------

class TestBuildSemanticProfile:
    def test_none_for_empty(self) -> None:
        assert build_semantic_profile(_semantic_evidence()) is None

    def test_none_when_visual_none(self) -> None:
        assert build_semantic_profile(_semantic_evidence(visual=None)) is None

    def test_profile_with_subjects(self) -> None:
        ev = _semantic_evidence(
            visual=VisualSemanticEvidence(
                subjects=[SemanticSubjects(
                    label="dog", confidence=0.9,
                    evidence_frame_ids=["f1"], claim_type=ClaimType.OBSERVED,
                )]
            )
        )
        profile = build_semantic_profile(ev)
        assert profile is not None
        assert "dog" in profile["subjects"]

    def test_profile_with_actions(self) -> None:
        ev = _semantic_evidence(
            visual=VisualSemanticEvidence(
                actions=[ActionClaim(
                    label="running", confidence=0.8,
                    evidence_frame_ids=["f1"], claim_type=ClaimType.OBSERVED,
                )]
            )
        )
        profile = build_semantic_profile(ev)
        assert profile is not None
        assert "running" in profile["actions"]


class TestProfileSimilarity:
    def test_identical(self) -> None:
        ev = _semantic_evidence(
            visual=VisualSemanticEvidence(
                subjects=[SemanticSubjects(
                    label="dog", confidence=0.9,
                    evidence_frame_ids=["f1"], claim_type=ClaimType.OBSERVED,
                )]
            )
        )
        p1 = build_semantic_profile(ev)
        p2 = build_semantic_profile(ev)
        assert p1 is not None and p2 is not None
        assert profile_similarity(p1, p2) == 1.0

    def test_disjoint(self) -> None:
        ev1 = _semantic_evidence(
            visual=VisualSemanticEvidence(
                subjects=[SemanticSubjects(
                    label="dog", confidence=0.9,
                    evidence_frame_ids=["f1"], claim_type=ClaimType.OBSERVED,
                )]
            )
        )
        ev2 = _semantic_evidence(
            visual=VisualSemanticEvidence(
                subjects=[SemanticSubjects(
                    label="cat", confidence=0.9,
                    evidence_frame_ids=["f1"], claim_type=ClaimType.OBSERVED,
                )]
            )
        )
        p1 = build_semantic_profile(ev1)
        p2 = build_semantic_profile(ev2)
        assert p1 is not None and p2 is not None
        assert profile_similarity(p1, p2) == 0.0


class TestSemanticDiversityBonus:
    def test_returns_bonus_result(self) -> None:
        ev = _semantic_evidence(
            visual=VisualSemanticEvidence(
                subjects=[SemanticSubjects(
                    label="dog", confidence=0.9,
                    evidence_frame_ids=["f1"], claim_type=ClaimType.OBSERVED,
                )]
            )
        )
        ctx = SemanticSelectionContext(selected_profiles=frozenset())
        result = compute_semantic_diversity_bonus(ev, ctx)
        assert isinstance(result, SemanticBonusResult)


# ---------------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------------

class TestVLMErrors:
    def test_inheritance(self) -> None:
        from shorts_factory.vlm.service import VLMDisabledError, VLMError, VLMValidationError

        assert issubclass(VLMError, Exception)
        assert issubclass(VLMDisabledError, VLMError)
        assert issubclass(VLMValidationError, VLMError)


class TestComputeVLMFingerprint:
    def test_stable(self) -> None:
        from shorts_factory.vlm.service import compute_vlm_fingerprint

        fp1 = compute_vlm_fingerprint(
            source_sha256="a" * 64,
            candidate_id="c1",
            start_s=0.0,
            end_s=30.0,
            frame_shas=["f1" * 64, "f2" * 64],
            sampling_fp="cfg_fp",
            prompt_id="vision-semantic/analyze",
            prompt_version=1,
            provider="mock",
            model="mock-vlm",
        )
        fp2 = compute_vlm_fingerprint(
            source_sha256="a" * 64,
            candidate_id="c1",
            start_s=0.0,
            end_s=30.0,
            frame_shas=["f1" * 64, "f2" * 64],
            sampling_fp="cfg_fp",
            prompt_id="vision-semantic/analyze",
            prompt_version=1,
            provider="mock",
            model="mock-vlm",
        )
        assert fp1 == fp2

    def test_changes_with_input(self) -> None:
        from shorts_factory.vlm.service import compute_vlm_fingerprint

        fp1 = compute_vlm_fingerprint(
            source_sha256="a" * 64,
            candidate_id="c1",
            start_s=0.0, end_s=30.0,
            frame_shas=["f1" * 64],
            sampling_fp="cfg", prompt_id="p", prompt_version=1,
            provider="mock", model="v",
        )
        fp2 = compute_vlm_fingerprint(
            source_sha256="b" * 64,
            candidate_id="c1",
            start_s=0.0, end_s=30.0,
            frame_shas=["f1" * 64],
            sampling_fp="cfg", prompt_id="p", prompt_version=1,
            provider="mock", model="v",
        )
        assert fp1 != fp2


# ---------------------------------------------------------------------------
# End-to-end
# ---------------------------------------------------------------------------

class TestMockEndToEnd:
    def test_parse_response(self) -> None:
        provider = MockVLMProvider()
        messages = [
            {
                "role": "user",
                "content": [
                    {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,/9j"}},
                    {"type": "text", "text": "Analyze."},
                ],
            }
        ]
        raw = provider.analyze_images(messages)
        data = json.loads(raw)
        # MockVLMProvider returns VisualSemanticEvidence shape
        assert "subjects" in data
        assert "actions" in data

    def test_batch_consistency(self) -> None:
        provider = MockVLMProvider()
        m = [{"role": "user", "content": [
            {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,A"}},
        ]}]
        results = [provider.analyze_images(m) for _ in range(3)]
        assert len(set(results)) == 1
