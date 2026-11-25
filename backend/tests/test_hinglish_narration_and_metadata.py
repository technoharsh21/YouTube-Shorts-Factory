from __future__ import annotations

from datetime import UTC, datetime
import json
from unittest.mock import MagicMock

import pytest

from shorts_factory.ai.metadata import generate_metadata
from shorts_factory.ai.registry import (
    HINGLISH_FUNNY_PROMPT_PATH,
    METADATA_BILINGUAL_PROMPT_PATH,
    load_prompt,
)
from shorts_factory.candidates.model import Candidate
from shorts_factory.candidates.requirements import ShortRequirements
from shorts_factory.generation import GenerationConfig
from shorts_factory.narration.generate import generate_narration


def test_prompts_are_loadable_and_valid() -> None:
    hinglish_prompt = load_prompt(HINGLISH_FUNNY_PROMPT_PATH)
    assert hinglish_prompt.id == "moment-narration/hinglish-funny"
    assert "Hinglish" in hinglish_prompt.purpose

    bilingual_prompt = load_prompt(METADATA_BILINGUAL_PROMPT_PATH)
    assert bilingual_prompt.id == "youtube-metadata-bilingual"
    assert "Hinglish" in bilingual_prompt.purpose


def test_metadata_prompt_auto_selection() -> None:
    mock_provider = MagicMock()
    mock_provider.name = "mock"
    mock_provider.complete.return_value = json.dumps({
        "title": "Bhai Ye Kya Ho Gaya 😱 | Shocking Ending",
        "title_suggestions": ["T1", "T2", "T3", "T4", "T5", "T6"],
        "description": "Desi hook\n\nEnglish desc\n\n#Viral #Shorts",
        "tags": ["tag1", "tag2"],
    })

    # When language is 'hi', should use bilingual prompt
    draft_hi = generate_metadata(
        mock_provider,
        language="hi",
        tone="funny",
        duration_s=30.0,
        narration_text="Yeh ek bahut hi funny video hai",
        transcript_text="",
    )
    assert draft_hi.title == "Bhai Ye Kya Ho Gaya 😱 | Shocking Ending"
    assert mock_provider.complete.called
    called_user_text = mock_provider.complete.call_args[0][1]
    assert "Hinglish" in called_user_text or "Indian audiences" in called_user_text

    # When language is 'en' and bilingual=False, should use standard prompt
    mock_provider.reset_mock()
    generate_metadata(
        mock_provider,
        language="en",
        tone="funny",
        duration_s=30.0,
        narration_text="This is a test narration",
        transcript_text="",
        bilingual=False,
    )
    called_user_text_en = mock_provider.complete.call_args[0][1]
    assert "Hinglish" not in called_user_text_en


def test_hinglish_narration_routing_and_wpm() -> None:
    mock_provider = MagicMock()
    mock_provider.name = "mock"
    mock_provider.complete.return_value = json.dumps({
        "candidate_id": "cand_1",
        "segments": [
            {
                "segment_id": "s1",
                "role": "hook",
                "text": "Bhai ye banda literally apni poori duniya barbaad karne ke liye tayyar ho gaya tha bina soche samjhe bilkul pagalpan mein! 💀",
            },
            {
                "segment_id": "s2",
                "role": "ending",
                "text": "Aur yahi par poora scene bilkul shock mein badal gaya aur sab log hairan reh gaye! 😂",
            },
        ],
        "notes": "",
    })

    cand = Candidate(
        candidate_id="cand_1",
        run_id="run_1",
        project_id="proj_1",
        source_id="src_1",
        source_sha256="0" * 64,
        start_s=0.0,
        end_s=20.0,
        duration_s=20.0,
        transcript_segment_ids=["seg_1"],
        text="Sample transcript",
        created_at=datetime.now(UTC),
    )
    reqs = ShortRequirements(language="hi", tone="hinglish_funny")

    result = generate_narration(cand, reqs, mock_provider)
    assert result.script is not None
    assert len(result.script.segments) == 2
    assert "Bhai" in result.script.segments[0].text
    assert result.metadata["prompt_id"] == "moment-narration/hinglish-funny"
    assert result.metadata["words_per_minute"] == 140.0

    called_user_text = mock_provider.complete.call_args[0][1]
    assert "Hinglish" in called_user_text or "Indian audiences" in called_user_text


def test_generation_config_companion_and_bilingual_fields() -> None:
    config = GenerationConfig(
        generate_hindi_companion=True,
        bilingual_metadata=True,
    )
    base_reqs = {"language": "en", "tone": "viral"}
    merged = config.merged_requirements(base_reqs)

    assert merged["generate_hindi_companion"] is True
    assert merged["bilingual_metadata"] is True

    # Disabled companion
    config_disabled = GenerationConfig(
        generate_hindi_companion=False,
    )
    merged_disabled = config_disabled.merged_requirements(base_reqs)
    assert merged_disabled["generate_hindi_companion"] is False


def test_metadata_thumbnail_hook_and_draft_to_meta() -> None:
    from shorts_factory.ai.metadata import draft_to_meta, generate_metadata, generate_thumbnail_hook

    mock_provider = MagicMock()
    mock_provider.name = "mock"
    mock_provider.complete.return_value = json.dumps({
        "title": "One Mistake Cost Him Everything 😱",
        "thumbnail_hook": "ONE FATAL MISTAKE 😱",
        "title_suggestions": ["One Mistake Cost Him Everything 😱"],
        "description": "Watch what went wrong.\n\n#Shorts #Drama",
        "tags": ["mistake", "drama"],
    })
    draft = generate_metadata(
        mock_provider,
        language="en",
        tone="dramatic",
        duration_s=30.0,
        narration_text="He trusted the wrong ally and lost it all.",
        transcript_text="",
    )
    assert draft.thumbnail_hook == "ONE FATAL MISTAKE 😱"
    meta = draft_to_meta(draft, at="2026-11-25T00:00:00Z")
    assert meta["thumbnail_hook"] == "ONE FATAL MISTAKE 😱"
    assert meta["metadata"]["thumbnail_hook"] == "ONE FATAL MISTAKE 😱"

    mock_hook_prov = MagicMock()
    mock_hook_prov.complete.return_value = '{"thumbnail_hook": "DON\'T TRUST HIM 💀"}'
    hook = generate_thumbnail_hook(mock_hook_prov, language="en", narration_text="Sample narration")
    assert hook == "DON'T TRUST HIM 💀"


def test_designed_thumbnail_hero_composition(tmp_path) -> None:
    import cv2
    import numpy as np
    from shorts_factory.thumbnails.design import compose_designed_thumbnail

    # Blurry frame vs sharp high-contrast frame
    blurry = np.full((720, 1280, 3), 100, dtype=np.uint8)
    sharp = np.zeros((720, 1280, 3), dtype=np.uint8)
    cv2.rectangle(sharp, (200, 100), (900, 500), (255, 255, 255), 8)
    p1 = tmp_path / "f1.jpg"
    p2 = tmp_path / "f2.jpg"
    cv2.imwrite(str(p1), blurry)
    cv2.imwrite(str(p2), sharp)

    out = tmp_path / "thumb.jpg"
    compose_designed_thumbnail(
        frame_paths=[p1, p2],
        out_path=out,
        target_width=720,
        target_height=1280,
        title="ONE FATAL MISTAKE",
    )
    assert out.is_file()
    rendered = cv2.imread(str(out))
    assert rendered is not None
    assert rendered.shape == (1280, 720, 3)
