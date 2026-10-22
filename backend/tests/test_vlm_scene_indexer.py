"""Unit tests for VLM Scene Indexer and VLM-Enhanced Semantic Matcher."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from shorts_factory.candidates.recap import generate_episode_recap_candidate
from shorts_factory.director.semantic_matcher import build_semantic_recap_director_plan
from shorts_factory.media.scenes import SceneItem, ScenesDocument
from shorts_factory.narration.model import NarrationScript, NarrationSegment
from shorts_factory.vlm.scene_indexer import (
    VLMSceneIndexDocument,
    VLMSceneItem,
    build_fallback_scene_index,
    index_source_scenes_with_vlm,
)


def _sample_scenes() -> ScenesDocument:
    return ScenesDocument(
        source_sha256="a" * 64,
        threshold=27.0,
        min_scene_len=15,
        source_duration_s=1200.0,
        created_at=datetime.now(UTC),
        scenes=[
            SceneItem(id="sc1", start=0.0, end=50.0, duration=50.0),
            SceneItem(id="sc2", start=50.0, end=300.0, duration=250.0),
            SceneItem(id="sc3", start=300.0, end=700.0, duration=400.0),
            SceneItem(id="sc4", start=700.0, end=1200.0, duration=500.0),
        ],
    )


def test_vlm_scene_item_and_document() -> None:
    doc = VLMSceneIndexDocument(
        source_sha256="a" * 64,
        source_id="src_1",
        project_id="proj_1",
        model="gemini-flash-lite-latest",
        created_at=datetime.now(UTC),
        scenes=[
            VLMSceneItem(
                scene_id="sc1",
                start_s=0.0,
                end_s=50.0,
                duration_s=50.0,
                keyframe_timestamp_s=25.0,
                visual_summary="Nobita crying at desk in his bedroom.",
                characters=["Nobita"],
                visual_mood="comedy",
                action_intensity=4.0,
                is_visual_hook=False,
            ),
            VLMSceneItem(
                scene_id="sc2",
                start_s=50.0,
                end_s=300.0,
                duration_s=250.0,
                keyframe_timestamp_s=175.0,
                visual_summary="Doraemon reveals the shrinking hammer gadget with sparkles.",
                characters=["Doraemon", "Nobita"],
                visual_mood="action",
                action_intensity=8.5,
                is_visual_hook=True,
                hook_reason="Dramatic gadget reveal pose.",
            ),
        ],
    )

    assert doc.get_scene("sc1") is not None
    assert doc.get_scene("sc1").visual_summary == "Nobita crying at desk in his bedroom."
    assert doc.get_scene("sc_missing") is None

    covering = doc.find_scenes_covering(100.0, 200.0)
    assert len(covering) == 1
    assert covering[0].scene_id == "sc2"

    best_hook = doc.get_best_hook_scene(0.0, 300.0)
    assert best_hook is not None
    assert best_hook.scene_id == "sc2"
    assert best_hook.is_visual_hook is True


def test_build_fallback_scene_index() -> None:
    sc = _sample_scenes()
    fallback_doc = build_fallback_scene_index(
        sc,
        source_id="src_1",
        project_id="proj_1",
        source_sha256="a" * 64,
    )

    assert len(fallback_doc.scenes) == 4
    assert fallback_doc.scenes[0].scene_id == "sc1"
    assert fallback_doc.scenes[0].duration_s == 50.0
    assert fallback_doc.model == "fallback"


def test_semantic_matcher_with_vlm_scene_index() -> None:
    """Tests that VLM visual scene descriptions guide shot selection even without dialogue."""
    sc = _sample_scenes()
    cand = generate_episode_recap_candidate(
        transcript=None,
        scenes=sc,
        source_id="src_123",
        project_id="proj_123",
        source_sha256="a" * 64,
        target_duration_s=60.0,
    )

    # Narration describes visual events
    script = NarrationScript(
        script_id="scr_123",
        project_id="proj_123",
        source_id="src_123",
        candidate_id=cand.candidate_id,
        language="en",
        candidate_duration_s=60.0,
        words_per_minute=180.0,
        estimated_duration_s=60.0,
        full_text=("Nobita weeps over his failed homework. "
                   "Doraemon shows a magical gadget from pocket. "
                   "Giant goes on a rampage across town. "
                   "Everything returns back to peaceful neighborhood."),
        segments=[
            NarrationSegment(
                segment_id="seg1",
                role="hook",
                text="Nobita weeps over his failed homework.",
                relative_start_s=0.0,
                relative_end_s=15.0,
            ),
            NarrationSegment(
                segment_id="seg2",
                role="context",
                text="Doraemon shows a magical gadget from pocket.",
                relative_start_s=15.0,
                relative_end_s=30.0,
            ),
            NarrationSegment(
                segment_id="seg3",
                role="payoff",
                text="Giant goes on a rampage across town.",
                relative_start_s=30.0,
                relative_end_s=45.0,
            ),
            NarrationSegment(
                segment_id="seg4",
                role="ending",
                text="Everything returns back to peaceful neighborhood.",
                relative_start_s=45.0,
                relative_end_s=60.0,
            ),
        ],
    )

    # VLM visual index describes scenes visually
    vlm_index = VLMSceneIndexDocument(
        source_sha256="a" * 64,
        source_id="src_123",
        project_id="proj_123",
        model="gemini-flash-lite-latest",
        created_at=datetime.now(UTC),
        scenes=[
            VLMSceneItem(
                scene_id="sc1",
                start_s=0.0,
                end_s=50.0,
                duration_s=50.0,
                keyframe_timestamp_s=25.0,
                visual_summary="Nobita weeps in despair over homework on study desk.",
                characters=["Nobita"],
                visual_mood="comedy",
                action_intensity=4.0,
                is_visual_hook=True,
            ),
            VLMSceneItem(
                scene_id="sc2",
                start_s=50.0,
                end_s=300.0,
                duration_s=250.0,
                keyframe_timestamp_s=175.0,
                visual_summary="Doraemon reaches into pocket and reveals magical gadget.",
                characters=["Doraemon", "Nobita"],
                visual_mood="action",
                action_intensity=8.0,
            ),
            VLMSceneItem(
                scene_id="sc3",
                start_s=300.0,
                end_s=700.0,
                duration_s=400.0,
                keyframe_timestamp_s=500.0,
                visual_summary="Giant causes a wild rampage stomping across town streets.",
                characters=["Giant"],
                visual_mood="action",
                action_intensity=9.5,
            ),
            VLMSceneItem(
                scene_id="sc4",
                start_s=700.0,
                end_s=1200.0,
                duration_s=500.0,
                keyframe_timestamp_s=950.0,
                visual_summary="Sunset over the peaceful quiet residential neighborhood.",
                characters=["Nobita", "Doraemon"],
                visual_mood="calm",
                action_intensity=2.0,
            ),
        ],
    )

    plan = build_semantic_recap_director_plan(
        candidate=cand,
        script=script,
        transcript=None,  # No transcript available!
        scenes=sc,
        project_id="proj_123",
        source_id="src_123",
        vlm_scene_index=vlm_index,
    )

    assert len(plan.shots) == 4
    assert plan.narration_aligned is True

    # Shot 1 matched sc1 (0-50s) via "Nobita weeps"
    assert plan.shots[0].source_start_s < 50.0
    # Shot 2 matched sc2 (50-300s) via "Doraemon shows gadget"
    assert plan.shots[1].source_start_s >= 50.0 and plan.shots[1].source_start_s <= 300.0
    # Shot 3 matched sc3 (300-700s) via "Giant rampage"
    assert plan.shots[2].source_start_s >= 300.0 and plan.shots[2].source_start_s <= 700.0
    # Shot 4 matched sc4 (700-1200s) via "peaceful neighborhood"
    assert plan.shots[3].source_start_s >= 700.0


def test_index_source_scenes_with_vlm_caching(tmp_path: Path) -> None:
    sc = _sample_scenes()
    art_dir = tmp_path / "artifacts"
    art_dir.mkdir(parents=True)

    # Pre-create cached artifact
    cached_doc = VLMSceneIndexDocument(
        source_sha256="test_sha256",
        source_id="src_test",
        project_id="proj_test",
        model="cached_model",
        created_at=datetime.now(UTC),
        scenes=[
            VLMSceneItem(
                scene_id="sc1",
                start_s=0.0,
                end_s=50.0,
                duration_s=50.0,
                keyframe_timestamp_s=25.0,
                visual_summary="Cached scene summary.",
                characters=["Nobita"],
            )
        ],
    )
    cache_file = art_dir / "vlm_scene_index.json"
    cache_file.write_text(cached_doc.model_dump_json(indent=2), encoding="utf-8")

    loaded_doc = index_source_scenes_with_vlm(
        video_path=tmp_path / "dummy.mp4",
        scenes_doc=sc,
        source_id="src_test",
        project_id="proj_test",
        source_sha256="test_sha256",
        artifact_dir=art_dir,
    )

    assert loaded_doc.model == "cached_model"
    assert len(loaded_doc.scenes) == 1
    assert loaded_doc.scenes[0].visual_summary == "Cached scene summary."
