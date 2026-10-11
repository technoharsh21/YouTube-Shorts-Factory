"""Unit tests for YouTube metadata builder and SEO optimizer."""

from __future__ import annotations

from pathlib import Path

from shorts_factory.db.database import Database
from shorts_factory.db.repos import ProjectRepository, ShortRepository, SourceVideoRepository
from shorts_factory.youtube.metadata_builder import (
    build_youtube_upload_metadata,
    clean_series_title,
    generate_pinned_comment,
    generate_youtube_description,
    generate_youtube_tags,
    get_short_category_label,
)


def test_clean_series_title() -> None:
    test_cases = [
        ("Avengers Assemble S01E16 [RareToonsIndia].mkv", "Avengers Assemble S01E16"),
        (
            "[Erai-raws] Jujutsu Kaisen 2nd Season - 15 [1080p][HEVC].mkv",
            "Jujutsu Kaisen 2nd Season - 15",
        ),
        ("One.Piece.E1071.1080p.CR.WEB-DL.AAC2.0.H.264-VARYG.mkv", "One Piece E1071"),
        ("Naruto Shippuden 167 (1080p Dual Audio).mp4", "Naruto Shippuden 167"),
        (
            "Demon Slayer - Kimetsu no Yaiba - S03E01 [Dual-Audio] [1080p] [x265].mkv",
            "Demon Slayer - Kimetsu no Yaiba - S03E01",
        ),
        ("ep1.mp4", "ep1"),
        ("", "Short"),
    ]
    for raw, expected in test_cases:
        assert clean_series_title(raw) == expected


def test_get_short_category_label() -> None:
    badge, cat, tag = get_short_category_label("hindi_recap", "hi")
    assert badge == "[Hindi Recap]"
    assert "Hindi" in cat

    badge, cat, tag = get_short_category_label("english_recap", "en")
    assert badge == "[Story Explainer]"
    assert "English" in cat

    badge, cat, tag = get_short_category_label("action_clip", "original")
    assert badge == "[Action Climax]"


def test_generate_youtube_tags() -> None:
    tags = generate_youtube_tags("Avengers Assemble S01E16", "hindi_recap", "hi")
    assert "shorts" in tags
    assert "viral" in tags
    assert "avengers assemble s01e16" in tags
    assert "avengers assemble" in tags
    assert "hindi recap" in tags
    assert len(tags) <= 20


def test_generate_youtube_description() -> None:
    desc = generate_youtube_description(
        title="[Story Explainer] Avengers Assemble S01E16 #shorts",
        series_title="Avengers Assemble S01E16",
        short_type="english_recap",
        language="en",
        hook="Red Skull and the Cabal launch a devastating assault on Washington D.C.!",
        payoff="The Avengers celebrate saving the Tri-Carrier, blind to the true danger.",
    )
    assert "[Story Explainer] Avengers Assemble S01E16 #shorts" in desc
    assert "Red Skull and the Cabal launch a devastating assault" in desc
    assert "Avengers Assemble S01E16" in desc
    assert "English" in desc
    assert "#shorts" in desc
    assert len(desc) <= 5000


def test_build_youtube_upload_metadata_integration(
    db: Database,
    small_video: Path,
) -> None:
    from datetime import UTC, datetime

    from shorts_factory.candidates.model import Candidate
    from shorts_factory.db.repos import CandidateRepository, CandidateRunRepository

    proj_repo = ProjectRepository(db)
    proj = proj_repo.create(name="Avengers Project", storage_path=str(small_video.parent))

    src_repo = SourceVideoRepository(db)
    src = src_repo.register(
        project_id=proj.id,
        filename="Avengers Assemble S01E16 [RareToonsIndia].mkv",
        storage_path=str(small_video),
        media_info={"duration_s": 1200.0},
    )

    sha = "0" * 64
    run_repo = CandidateRunRepository(db)
    run = run_repo.create(
        project_id=proj.id,
        source_id=src.id,
        source_sha256=sha,
        requirements={"target_duration_s": 60.0},
        requirements_fingerprint="rfp_123",
    )

    cand = Candidate(
        candidate_id="cand_123",
        run_id=run["id"],
        project_id=proj.id,
        source_id=src.id,
        source_sha256=sha,
        start_s=0.0,
        end_s=30.0,
        duration_s=30.0,
        transcript_segment_ids=["s1"],
        scene_ids=[],
        text="Sample transcript",
        generation_method="transcript_window",
        created_at=datetime.now(UTC),
        status="selected",
        final_score=0.9,
        rank=1,
    )
    CandidateRepository(db).insert_many([cand])

    short_repo = ShortRepository(db)
    short = short_repo.create(
        project_id=proj.id,
        source_id=src.id,
        candidate_id=cand.candidate_id,
        run_id=run["id"],
        requirements={
            "language": "hi",
            "short_type": "hindi_recap",
            "title": "[Hindi Recap] Avengers Assemble S01E16",
        },
    )

    meta_payload = {
        "director_plan": {
            "hook": "Red Skull invades Washington with stolen tech!",
            "payoff": "The Cabal secures Hyperion for their next strike.",
        }
    }
    short_repo.set_stage_output(short["id"], meta=meta_payload)

    # Fetch updated short
    updated_short = short_repo.get(short["id"])
    assert updated_short is not None

    upload_meta = build_youtube_upload_metadata(db, updated_short)

    assert upload_meta.title == "[Hindi Recap] Avengers Assemble S01E16 #shorts"
    assert "Red Skull invades Washington" in upload_meta.description
    assert "Avengers Assemble S01E16" in upload_meta.description
    assert "Audio / Language: Hindi" in upload_meta.description
    assert "hindi recap" in upload_meta.tags
    assert "avengers assemble" in upload_meta.tags
    assert upload_meta.category_id == "24"
    assert upload_meta.privacy_status == "public"


def test_enforces_english_metadata_when_hindi_input_provided(db: Database) -> None:
    """Ensure that if title/description contains Hindi Devanagari text, it is cleanly sanitized into English."""
    from shorts_factory.youtube.metadata_builder import build_youtube_upload_metadata

    short_payload = {
        "id": "short_hindi_test",
        "requirements": {
            "language": "hi",
            "short_type": "hindi_recap",
            "title": "[Hindi Recap] एवेंजर्स असेंबल एपिसोड १६",
        },
        "meta": {
            "title": "[Hindi Recap] एवेंजर्स असेंबल एपिसोड १६",
            "description": "यह एक बहुत ही रोमांचक एपिसोड है जहाँ रेड स्कल हमला करता है।",
        },
    }

    upload_meta = build_youtube_upload_metadata(db, short_payload)

    # Title must not contain Devanagari script
    assert not any("\u0900" <= c <= "\u097f" for c in upload_meta.title)
    assert "[Hindi Recap]" in upload_meta.title
    assert "#shorts" in upload_meta.title

    # Description must not contain Devanagari script
    assert not any("\u0900" <= c <= "\u097f" for c in upload_meta.description)
    assert "Audio / Language: Hindi" in upload_meta.description
    assert "#hindirecap" in upload_meta.description

    # Tags must all be English Latin words
    for tag in upload_meta.tags:
        assert not any("\u0900" <= c <= "\u097f" for c in tag)
        assert tag.isascii()


def test_generate_pinned_comment() -> None:
    comment = generate_pinned_comment("Avengers Assemble S01E16", hook="Did the Avengers make a mistake?")
    assert "Did the Avengers make a mistake?" in comment
    assert "Drop your thoughts below!" in comment

    fallback_comment = generate_pinned_comment("Avengers Assemble S01E16")
    assert "Avengers Assemble S01E16" in fallback_comment
    assert "Debate time:" in fallback_comment


def test_upload_metadata_includes_pinned_comment_and_related_video(db: Database) -> None:
    short_payload = {
        "id": "short_pinned_test",
        "requirements": {
            "language": "en",
            "short_type": "viral_hook",
            "title": "[Viral Hook] The Truth Revealed",
            "related_video_id": "dQw4w9WgXcQ",
        },
        "meta": {
            "title": "[Viral Hook] The Truth Revealed",
            "hook": "You will not believe what happened next!",
            "related_video_id": "dQw4w9WgXcQ",
        },
    }

    upload_meta = build_youtube_upload_metadata(db, short_payload)
    assert upload_meta.pinned_comment != ""
    assert "You will not believe what happened next!" in upload_meta.pinned_comment
    assert upload_meta.related_video_id == "dQw4w9WgXcQ"
    assert upload_meta.category_id == "24"
