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


def test_pure_hindi_narration_routing_avoids_hinglish() -> None:
    mock_provider = MagicMock()
    mock_provider.name = "mock"
    mock_provider.complete.return_value = json.dumps({
        "candidate_id": "cand_hi_1",
        "segments": [
            {
                "segment_id": "s1",
                "role": "hook",
                "text": "रिक ने एक गलती से पूरी दुनिया को खतरे में डाल दिया और सब कुछ बदल गया।",
            },
            {
                "segment_id": "s2",
                "role": "commentary",
                "text": "हालात तेजी से बिगड़ते गए और कोई भी रास्ता नहीं बचा था।",
            },
            {
                "segment_id": "s3",
                "role": "ending",
                "text": "आखिरकार मॉर्टी की सूझबूझ से यह बड़ा संकट टल गया और सब बच गए।",
            },
        ],
        "notes": "",
    })

    cand = Candidate(
        candidate_id="cand_hi_1",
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

    for tone, expected_prompt in [
        ("funny", "moment-narration/generate"),
        ("viral_hook", "moment-narration/viral-hook"),
        ("recap", "moment-narration/anime-recap"),
    ]:
        mock_provider.reset_mock()
        reqs = ShortRequirements(language="hi", tone=tone)
        result = generate_narration(cand, reqs, mock_provider)
        assert result.script is not None
        assert result.metadata["prompt_id"] == expected_prompt
        called_system = mock_provider.complete.call_args[0][0]
        assert "STRICT PURE HINDI RULE" in called_system


def test_generate_narration_includes_initial_retry_error_on_first_attempt() -> None:
    mock_provider = MagicMock()
    mock_provider.name = "mock"
    mock_provider.complete.return_value = json.dumps({
        "candidate_id": "cand_retry_1",
        "segments": [
            {
                "segment_id": "s1",
                "role": "hook",
                "text": "Rick made one huge mistake that immediately put the entire room in total danger.",
            },
            {
                "segment_id": "s2",
                "role": "commentary",
                "text": "Nobody expected the device to backfire so fast while Morty tried to stop him before everything collapsed.",
            },
            {
                "segment_id": "s3",
                "role": "ending",
                "text": "In the end they barely escaped the explosion and learned never to push that button again.",
            },
        ],
        "notes": "",
    })

    cand = Candidate(
        candidate_id="cand_retry_1",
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
    reqs = ShortRequirements(language="en", tone="viral_hook")
    prev_err = "narration too short: 25 words is too brief for a 20.0s video (minimum 40 words)"

    result = generate_narration(cand, reqs, mock_provider, initial_errors=[prev_err])
    assert result.script is not None
    assert result.attempts == 1
    called_user = mock_provider.complete.call_args[0][1]
    assert "Your previous response FAILED validation:" in called_user
    assert prev_err in called_user


def test_generate_narration_includes_previous_draft_on_validation_retry() -> None:
    short_draft = json.dumps({
        "candidate_id": "cand_retry_2",
        "segments": [
            {"segment_id": "s1", "role": "hook", "text": "Too short hook line."},
            {"segment_id": "s2", "role": "ending", "text": "Too short ending line."},
        ],
        "notes": "",
    })
    expanded_draft = json.dumps({
        "candidate_id": "cand_retry_2",
        "segments": [
            {
                "segment_id": "s1",
                "role": "hook",
                "text": "Rick made one huge mistake that immediately put the entire room in total danger.",
            },
            {
                "segment_id": "s2",
                "role": "commentary",
                "text": "Nobody expected the device to backfire so fast while Morty tried to stop him before everything collapsed.",
            },
            {
                "segment_id": "s3",
                "role": "ending",
                "text": "In the end they barely escaped the explosion and learned never to push that button again.",
            },
        ],
        "notes": "",
    })
    mock_provider = MagicMock()
    mock_provider.name = "mock"
    mock_provider.complete.side_effect = [short_draft, expanded_draft]

    cand = Candidate(
        candidate_id="cand_retry_2",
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
    reqs = ShortRequirements(language="en", tone="viral_hook")

    result = generate_narration(cand, reqs, mock_provider)
    assert result.script is not None
    assert result.attempts == 2
    second_call_user = mock_provider.complete.call_args_list[1][0][1]
    assert "Your previous draft was:" in second_call_user
    assert "Too short hook line." in second_call_user
    assert "Expand or adjust that draft" in second_call_user


def test_narration_retry_after_too_short_relaxes_floor_and_allows_extra_commentary() -> None:
    # 43.9s viral_hook clip -> target ~105 words, normal min 89 words (85%), retry min 63 words (60%).
    # Build a 68-word script: rejected in normal flow, accepted on short-narration retry.
    segments = [
        {"segment_id": "s1", "role": "hook", "text": " ".join(["word"] * 22) + "."},
        {"segment_id": "s2", "role": "commentary", "text": " ".join(["word"] * 24) + "."},
        {"segment_id": "s3", "role": "ending", "text": " ".join(["word"] * 22) + "."},
    ]
    payload = json.dumps({"candidate_id": "cand_floor_1", "segments": segments, "notes": ""})
    cand = Candidate(
        candidate_id="cand_floor_1",
        run_id="run_1",
        project_id="proj_1",
        source_id="src_1",
        source_sha256="0" * 64,
        start_s=0.0,
        end_s=43.9,
        duration_s=43.9,
        transcript_segment_ids=["seg_1"],
        text="Sample transcript",
        created_at=datetime.now(UTC),
    )
    reqs = ShortRequirements(language="en", tone="viral_hook")

    mock_normal = MagicMock()
    mock_normal.name = "mock"
    mock_normal.complete.return_value = payload
    normal_res = generate_narration(cand, reqs, mock_normal, max_retries=0)
    assert normal_res.script is None
    assert "narration too short" in (normal_res.error or "")

    mock_retry = MagicMock()
    mock_retry.name = "mock"
    mock_retry.complete.return_value = payload
    retry_res = generate_narration(
        cand,
        reqs,
        mock_retry,
        max_retries=0,
        initial_errors=["narration too short: 67 words is too brief for a 43.9s video"],
    )
    assert retry_res.script is not None
    called_user = mock_retry.complete.call_args[0][1]
    assert "OKAY to add extra commentary" in called_user
