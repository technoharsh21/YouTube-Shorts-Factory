"""Grounded series context reaches direct and routed narration without badge dependence."""

import json
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from shorts_factory.ai.routed_narration import generate_narration_routed
from shorts_factory.ai.router import AIRouter
from shorts_factory.ai.routing import AICapability, ModelProfile
from shorts_factory.candidates.model import Candidate
from shorts_factory.candidates.requirements import SeriesContext, ShortRequirements
from shorts_factory.generation import GenerationConfig
from shorts_factory.narration.generate import generate_narration, series_ending_errors


def test_series_context_validation_and_persistence():
    with pytest.raises(ValidationError):
        SeriesContext(series_id="s", part=3, total_parts=2)
    context = SeriesContext(series_id="s", part=2, total_parts=2,
                            previous_excerpt="Morty entered the room.")
    stored = GenerationConfig(series_context=context).merged_requirements({})
    requirements = ShortRequirements.model_validate(stored)
    assert requirements.series_context == context
    assert series_ending_errors("Watch the next part!", requirements)
    assert not series_ending_errors("Morty finally leaves the room.", requirements)


@pytest.mark.parametrize("routed", [False, True])
def test_continuity_and_scene_tone_reach_narration_provider(routed):
    context = SeriesContext(series_id="series", part=2, total_parts=2,
                            previous_excerpt="Morty entered the room.")
    requirements = ShortRequirements(series_context=context)
    candidate = Candidate(
        candidate_id="c", run_id="r", project_id="p", source_id="s",
        source_sha256="a" * 64, start_s=0, end_s=15, duration_s=15,
        transcript_segment_ids=["t1"], text="Morty leaves the room safely.",
        created_at=datetime.now(UTC),
    )

    class Provider:
        name = "continuity-test"

        def complete(self, system, user):
            assert "match the actual scene" in system
            assert "FINAL PART" in system
            assert "Morty entered the room." in user
            return json.dumps({"candidate_id": "c", "segments": [{
                "segment_id": "n", "role": "ending",
                "text": ("Morty finally finds his way out of the room after a difficult "
                         "decision, and the escape brings this particular adventure to "
                         "a quiet and satisfying conclusion as he reaches safety."),
            }], "notes": ""})

    provider = Provider()
    if routed:
        router = AIRouter(
            llm_providers={provider.name: provider},
            profiles={provider.name: ModelProfile(
                provider=provider.name, model="test",
                capabilities=(AICapability.TEXT, AICapability.STRUCTURED_JSON))},
        )
        outcome = generate_narration_routed(candidate, requirements, router, max_retries=0)
    else:
        outcome = generate_narration(candidate, requirements, provider, max_retries=0)
    assert outcome.script is not None, outcome.error
    assert outcome.script.prompt_id == "moment-narration/episodic-series"
