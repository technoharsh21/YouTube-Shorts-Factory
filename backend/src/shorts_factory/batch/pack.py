"""Phase 15: 1-Click Multi-Format Omni-Production Pack Orchestrator.

Generates a complete coordinated suite of Shorts from a single video source:
- Hindi highlight moments (5x) with Hindi voiceover & Devanagari subtitles
- English highlight moments (5x) with English voiceover & styled subtitles
- Hindi whole-episode story recap (1x, 75s)
- English whole-episode story recap (1x, 75s)
- Popular dialogue / punchline shorts (2x)
- Promotional teaser / hook shorts (2x)

Coordinates candidates, creates Shorts with custom GenerationConfig,
links them under a single Batch, and enqueues pipeline jobs atomically.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..api.schemas import PackShortItem, ProductionPackCreate, ProductionPackResponse
from ..candidates.dedup import (
    ExistingSceneRange,
    check_candidate_scene_overlap,
    existing_episode_recap,
    get_existing_scene_ranges,
    suppress_previously_created_candidates,
)
from ..candidates.model import Candidate
from ..candidates.recap import generate_episode_recap_candidate
from ..candidates.requirements import ShortRequirements
from ..candidates.scoring import score_candidate
from ..candidates.signals import compute_signals
from ..candidates.windows import WindowConfig, generate_windows
from ..config import Settings
from ..db.database import Database
from ..db.repos import (
    ArtifactRepository,
    CandidateRepository,
    CandidateRunRepository,
    ShortRepository,
    SourceVideoRepository,
)
from ..generation import GENERATION_KEY, GenerationConfig
from ..jobs.queue import JobQueue
from ..media.hashing import stable_fingerprint
from ..media.scenes import ScenesDocument
from ..media.transcript import TranscriptDocument
from .model import BatchItemSelection, BatchRequirements, BatchSelectionConfig
from .repo import BatchItemRepository, BatchRepository
from .select import select_diverse_candidates


def _resolve_default_hindi_voice(settings: Settings, custom_voice: str | None) -> str:
    if custom_voice:
        return custom_voice
    voices_dir = Path(settings.piper_voices_dir)
    if voices_dir.is_dir():
        for voice_stem in ("hi_IN-pratham-medium", "hi_IN-rohan-medium", "hi_IN-priyamvada-medium"):
            if (voices_dir / f"{voice_stem}.onnx").is_file():
                return voice_stem
    return "hi_IN-pratham-medium"


def _resolve_default_english_voice(settings: Settings, custom_voice: str | None) -> str:
    if custom_voice:
        return custom_voice
    voices_dir = Path(settings.piper_voices_dir)
    if voices_dir.is_dir():
        for voice_stem in ("en_US-ryan-high", "en_US-lessac-medium"):
            if (voices_dir / f"{voice_stem}.onnx").is_file():
                return voice_stem
    return "en_US-ryan-high"


def build_production_pack(
    db: Database,
    queue: JobQueue,
    source_id: str,
    req: ProductionPackCreate,
    settings: Settings,
) -> ProductionPackResponse:
    """Build and enqueue a multi-format Omni-Production Pack from a source video."""
    if queue._db is not db:
        raise ValueError("pack queue must share the repository database handle")
    with db.transaction():
        return _build_production_pack(db, queue, source_id, req, settings)


def _build_production_pack(
    db: Database,
    queue: JobQueue,
    source_id: str,
    req: ProductionPackCreate,
    settings: Settings,
) -> ProductionPackResponse:
    shared_config = req.config.model_dump(exclude_none=True) if req.config else {}
    if req.config:
        req.config.apply_to(settings)  # Validate shared voice references before writes.

    def pack_config(**overrides: Any) -> GenerationConfig:
        return GenerationConfig.model_validate({**shared_config, **overrides})

    src_repo = SourceVideoRepository(db)
    src = src_repo.get(source_id)
    if src is None:
        raise ValueError("source not found")

    art_repo = ArtifactRepository(db)
    trans_art = art_repo.latest_for_source(source_id, "transcript")
    if not trans_art or not trans_art.storage_path or not Path(trans_art.storage_path).is_file():
        raise ValueError(
            "Source must be analyzed (transcript missing) before generating a production pack"
        )

    transcript = TranscriptDocument.model_validate_json(
        Path(trans_art.storage_path).read_text(encoding="utf-8")
    )
    scenes: ScenesDocument | None = None
    scene_art = art_repo.latest_for_source(source_id, "scene-list")
    if scene_art and scene_art.storage_path and Path(scene_art.storage_path).is_file():
        try:
            scenes = ScenesDocument.model_validate_json(
                Path(scene_art.storage_path).read_text(encoding="utf-8")
            )
        except Exception:
            scenes = None

    hindi_voice = _resolve_default_hindi_voice(settings, req.hindi_voice)
    english_voice = _resolve_default_english_voice(settings, req.english_voice)
    if settings.tts_provider == "piper":
        if req.include_hindi_moments or req.include_hindi_recap:
            GenerationConfig(narration_voice=hindi_voice).apply_to(settings)
        if (
            req.include_english_recap
            or req.include_promo_teasers
            or (req.include_english_moments and req.narration_preference != "original_audio")
        ):
            GenerationConfig(narration_voice=english_voice).apply_to(settings)

    run_repo = CandidateRunRepository(db)
    cand_repo = CandidateRepository(db)
    short_repo = ShortRepository(db)
    batch_repo = BatchRepository(db)
    batch_item_repo = BatchItemRepository(db)

    # 1. Create a Candidate Run for the Pack Moments
    run_reqs = {
        "mode": "production_pack",
        "intro_skip_s": req.intro_skip_s,
        "outro_skip_s": req.outro_skip_s,
        "timeline_cuts": [c.model_dump() for c in getattr(req, "timeline_cuts", [])],
    }
    run = run_repo.create(
        source_id=source_id,
        project_id=src.project_id,
        source_sha256=src.sha256 or "",
        requirements=run_reqs,
        requirements_fingerprint=stable_fingerprint(run_reqs),
    )
    run_id = run["id"]

    # 2. Extract and score candidate windows for moments
    cuts = getattr(req, "timeline_cuts", [])
    w_cfg = WindowConfig(
        target_duration_s=min(settings.candidate_target_duration_s,
                              min(58.0, settings.candidate_max_duration_s)),
        min_duration_s=settings.candidate_min_duration_s,
        max_duration_s=min(58.0, settings.candidate_max_duration_s),
        intro_skip_s=req.intro_skip_s,
        outro_skip_s=req.outro_skip_s,
        timeline_cuts=cuts,
    )
    windows = generate_windows(transcript, scenes, w_cfg)
    short_req = ShortRequirements(
        min_duration_s=settings.candidate_min_duration_s,
        max_duration_s=min(58.0, settings.candidate_max_duration_s),
        intro_skip_s=req.intro_skip_s,
        outro_skip_s=req.outro_skip_s,
        timeline_cuts=cuts,
    )

    scored_candidates: list[Candidate] = []
    for i, win in enumerate(windows):
        seg_ids = [s.id for s in win.segments]
        win_text = " ".join(s.text for s in win.segments)
        c = Candidate(
            candidate_id=f"{run_id}_w{i + 1}",
            run_id=run_id,
            project_id=src.project_id,
            source_id=source_id,
            source_sha256=src.sha256 or "",
            start_s=win.start_s,
            end_s=win.end_s,
            duration_s=win.duration_s,
            transcript_segment_ids=seg_ids,
            text=win_text,
            generation_method="transcript_window",
            created_at=datetime.now(UTC),
            scene_ids=win.scene_ids,
        )
        c.signals = compute_signals(win, transcript, scenes, short_req, audio_available=True)
        score_candidate(c, short_req.scoring_weights)
        c.status = "scored"
        scored_candidates.append(c)

    # Creation-time deduplication against previously created/uploaded scenes
    existing_scenes = get_existing_scene_ranges(
        db,
        source_id=source_id,
        source_sha256=src.sha256,
    )
    if existing_scenes:
        suppress_previously_created_candidates(scored_candidates, existing_scenes, threshold=0.40)

    cand_repo.insert_many(scored_candidates)
    run_repo.set_status(run_id, "completed")
    run_repo.set_counts(run_id, {"total": len(scored_candidates), "scored": len(scored_candidates)})

    # Filter out duplicate candidates for moments selection
    available_candidates = [c for c in scored_candidates if c.status != "duplicate"]

    # Select diverse top moments across both Hindi and English
    total_moments_count = (req.hindi_moments_count if req.include_hindi_moments else 0) + (
        req.english_moments_count if req.include_english_moments else 0
    )
    sel_cfg = BatchSelectionConfig(iou_threshold=0.25, scene_reuse_penalty=0.15)
    cand_map = {c.candidate_id: c for c in scored_candidates}
    selected_moments: list[Candidate] = []
    if available_candidates:
        sel_result = select_diverse_candidates(available_candidates, total_moments_count, sel_cfg)
        selected_moments = [
            cand_map[item.candidate_id]
            for item in sel_result.selected
            if item.candidate_id in cand_map
        ]
    if len(selected_moments) < total_moments_count and available_candidates:
        selected_ids = {c.candidate_id for c in selected_moments}
        for c in available_candidates:
            if len(selected_moments) >= total_moments_count:
                break
            if c.candidate_id not in selected_ids:
                selected_moments.append(c)
                selected_ids.add(c.candidate_id)

    created_shorts: list[dict[str, Any]] = []
    pack_items: list[PackShortItem] = []
    used_pack_scenes: list[ExistingSceneRange] = list(existing_scenes)
    used_cand_ids: set[str] = set()

    # 3. Create Hindi Moments
    cand: Candidate | None
    if req.include_hindi_moments:
        for idx in range(min(req.hindi_moments_count, len(selected_moments))):
            cand = selected_moments[idx]
            overlaps, _, _ = check_candidate_scene_overlap(
                cand.start_s,
                cand.end_s,
                used_pack_scenes,
                threshold=0.35,
                cand_text=cand.text,
                text_threshold=0.50,
            )
            if overlaps:
                continue
            used_cand_ids.add(cand.candidate_id)
            used_pack_scenes.append(
                ExistingSceneRange(
                    short_id=f"pack_{cand.candidate_id}",
                    source_id=source_id,
                    source_sha256=src.sha256 or "",
                    candidate_id=cand.candidate_id,
                    start_s=cand.start_s,
                    end_s=cand.end_s,
                    status="selected",
                    text=cand.text,
                )
            )
            g_cfg = pack_config(
                render_framing=req.render_framing,
                render_encoder=req.render_encoder,
                captions_enabled=req.captions_enabled,
                output_language="hi",
                narration_voice=hindi_voice,
                narration_preference="narrated",
                speech_rate=1.12,
                min_duration_s=min(cand.duration_s, 57.0),
                max_duration_s=min(58.0, cand.duration_s + 5.0),
            )
            reqs = {
                "language": "hi",
                "output_language": "hi",
                "narration_preference": "narrated",
                "intro_skip_s": req.intro_skip_s,
                "outro_skip_s": req.outro_skip_s,
                "category": "hindi_moment",
                "title": f"Hindi Highlight #{idx + 1}",
                GENERATION_KEY: g_cfg.model_dump(mode="json", exclude_none=True),
            }
            sh = short_repo.create(
                project_id=src.project_id,
                source_id=source_id,
                candidate_id=cand.candidate_id,
                run_id=run_id,
                requirements=g_cfg.merged_requirements(reqs),
            )
            created_shorts.append(sh)
            pack_items.append(
                PackShortItem(
                    short_id=sh["id"],
                    category="hindi_moment",
                    language="hi",
                    duration_s=cand.duration_s,
                    start_s=cand.start_s,
                    end_s=cand.end_s,
                    title=f"Hindi Highlight #{idx + 1}",
                )
            )

    # 4. Create English Moments (guaranteed disjoint non-overlapping scenes from Hindi moments)
    if req.include_english_moments:
        eng_offset = req.hindi_moments_count if req.include_hindi_moments else 0
        for idx in range(req.english_moments_count):
            target_idx = eng_offset + idx
            cand = None
            if (
                target_idx < len(selected_moments)
                and selected_moments[target_idx].candidate_id not in used_cand_ids
            ):
                c = selected_moments[target_idx]
                is_ov, _, _ = check_candidate_scene_overlap(
                    c.start_s,
                    c.end_s,
                    used_pack_scenes,
                    threshold=0.35,
                    cand_text=c.text,
                    text_threshold=0.50,
                )
                if not is_ov:
                    cand = c
            if cand is None:
                for c in available_candidates:
                    if c.candidate_id in used_cand_ids:
                        continue
                    is_ov, _, _ = check_candidate_scene_overlap(
                        c.start_s,
                        c.end_s,
                        used_pack_scenes,
                        threshold=0.35,
                        cand_text=c.text,
                        text_threshold=0.50,
                    )
                    if not is_ov:
                        cand = c
                        break
            if cand is None:
                break
            used_cand_ids.add(cand.candidate_id)
            used_pack_scenes.append(
                ExistingSceneRange(
                    short_id=f"pack_{cand.candidate_id}",
                    source_id=source_id,
                    source_sha256=src.sha256 or "",
                    candidate_id=cand.candidate_id,
                    start_s=cand.start_s,
                    end_s=cand.end_s,
                    status="selected",
                    text=cand.text,
                )
            )
            use_orig = getattr(req, "narration_preference", "any") == "original_audio"
            g_cfg = pack_config(
                render_framing=req.render_framing,
                render_encoder=req.render_encoder,
                captions_enabled=req.captions_enabled,
                output_language="en",
                narration_voice=english_voice if not use_orig else None,
                narration_preference="original_audio" if use_orig else "narrated",
                speech_rate=1.08,
                source_audio_volume=0.85 if use_orig else 0.20,
                narration_audio_volume=0.0 if use_orig else 1.0,
                min_duration_s=min(cand.duration_s, 57.0),
                max_duration_s=min(58.0, cand.duration_s + 5.0),
            )
            reqs = {
                "language": "en",
                "output_language": "en",
                "narration_preference": "original_audio" if use_orig else "narrated",
                "intro_skip_s": req.intro_skip_s,
                "outro_skip_s": req.outro_skip_s,
                "category": "english_moment",
                "title": f"English Highlight #{idx + 1}",
                GENERATION_KEY: g_cfg.model_dump(mode="json", exclude_none=True),
            }
            sh = short_repo.create(
                project_id=src.project_id,
                source_id=source_id,
                candidate_id=cand.candidate_id,
                run_id=run_id,
                requirements=g_cfg.merged_requirements(reqs),
            )
            created_shorts.append(sh)
            pack_items.append(
                PackShortItem(
                    short_id=sh["id"],
                    category="english_moment",
                    language="en",
                    duration_s=cand.duration_s,
                    start_s=cand.start_s,
                    end_s=cand.end_s,
                    title=f"English Highlight #{idx + 1}",
                )
            )

    # 5. Whole Episode Story Recaps (Hindi & English). A macro-candidate
    # spans the episode; deduplicate recaps by source + language instead of
    # treating that range as a duplicate of every individual moment.
    need_hindi_recap = req.include_hindi_recap and not existing_episode_recap(
        db, source_id=source_id, source_sha256=src.sha256, language="hi")
    need_english_recap = req.include_english_recap and not existing_episode_recap(
        db, source_id=source_id, source_sha256=src.sha256, language="en")
    if need_hindi_recap or need_english_recap:
        recap_cand = generate_episode_recap_candidate(
            run_id=run_id,
            project_id=src.project_id,
            source_id=source_id,
            source_sha256=src.sha256 or "",
            transcript=transcript,
            scenes=scenes,
            target_duration_s=req.recap_duration_s,
            intro_skip_s=req.intro_skip_s,
            outro_skip_s=req.outro_skip_s,
            timeline_cuts=cuts,
        )
        cand_repo.insert_many([recap_cand])

        if need_hindi_recap:
            g_cfg = pack_config(
                render_framing=req.render_framing,
                render_encoder=req.render_encoder,
                captions_enabled=req.captions_enabled,
                output_language="hi",
                narration_voice=hindi_voice,
                narration_preference="narrated",
                speech_rate=1.12,
                source_audio_volume=0.0,
                narration_audio_volume=1.0,
            )
            reqs = {
                "mode": "episode_recap",
                "language": "hi",
                "output_language": "hi",
                "target_duration_s": req.recap_duration_s,
                "narration_preference": "narrated",
                "intro_skip_s": req.intro_skip_s,
                "outro_skip_s": req.outro_skip_s,
                "category": "hindi_recap",
                "title": f"Hindi Story Recap ({int(req.recap_duration_s)}s)",
                GENERATION_KEY: g_cfg.model_dump(mode="json", exclude_none=True),
            }
            sh = short_repo.create(
                project_id=src.project_id,
                source_id=source_id,
                candidate_id=recap_cand.candidate_id,
                run_id=run_id,
                requirements=g_cfg.merged_requirements(reqs),
            )
            created_shorts.append(sh)
            pack_items.append(
                PackShortItem(
                    short_id=sh["id"],
                    category="hindi_recap",
                    language="hi",
                    duration_s=req.recap_duration_s,
                    start_s=recap_cand.start_s,
                    end_s=recap_cand.end_s,
                    title=f"Hindi Story Recap ({int(req.recap_duration_s)}s)",
                )
            )

        if need_english_recap:
            g_cfg = pack_config(
                render_framing=req.render_framing,
                render_encoder=req.render_encoder,
                captions_enabled=req.captions_enabled,
                output_language="en",
                narration_voice=english_voice,
                narration_preference="narrated",
                speech_rate=1.08,
                source_audio_volume=0.0,
                narration_audio_volume=1.0,
            )
            reqs = {
                "mode": "episode_recap",
                "language": "en",
                "output_language": "en",
                "target_duration_s": req.recap_duration_s,
                "narration_preference": "narrated",
                "intro_skip_s": req.intro_skip_s,
                "outro_skip_s": req.outro_skip_s,
                "category": "english_recap",
                "title": f"English Story Recap ({int(req.recap_duration_s)}s)",
                GENERATION_KEY: g_cfg.model_dump(mode="json", exclude_none=True),
            }
            sh = short_repo.create(
                project_id=src.project_id,
                source_id=source_id,
                candidate_id=recap_cand.candidate_id,
                run_id=run_id,
                requirements=g_cfg.merged_requirements(reqs),
            )
            created_shorts.append(sh)
            pack_items.append(
                PackShortItem(
                    short_id=sh["id"],
                    category="english_recap",
                    language="en",
                    duration_s=req.recap_duration_s,
                    start_s=recap_cand.start_s,
                    end_s=recap_cand.end_s,
                    title=f"English Story Recap ({int(req.recap_duration_s)}s)",
                )
            )

    # 6. Popular Dialogues (Dialogue-dense windows with preserved original audio)
    dialogue_pool: list[Candidate] = []
    if req.include_popular_dialogues and scored_candidates:
        # Sort by speech rate and word count / dialogue density
        dialogue_candidates = sorted(
            scored_candidates,
            key=lambda c: (
                ((c.signals.speech_rate_wpm or 0.0) if c.signals else 0.0)
                + ((c.signals.word_count or 0) if c.signals else 0) * 2.0
                + (c.final_score or 0.0) * 50.0
            ),
            reverse=True,
        )
        for c in dialogue_candidates:
            if c.status == "duplicate" or c.candidate_id in used_cand_ids:
                continue
            is_ov, _, _ = check_candidate_scene_overlap(
                c.start_s,
                c.end_s,
                used_pack_scenes,
                threshold=0.35,
                cand_text=c.text,
                text_threshold=0.50,
            )
            if not is_ov:
                dialogue_pool.append(c)
                used_cand_ids.add(c.candidate_id)
                used_pack_scenes.append(
                    ExistingSceneRange(
                        short_id=f"pack_{c.candidate_id}",
                        source_id=source_id,
                        source_sha256=src.sha256 or "",
                        candidate_id=c.candidate_id,
                        start_s=c.start_s,
                        end_s=c.end_s,
                        status="selected",
                        text=c.text,
                    )
                )
                if len(dialogue_pool) >= req.dialogues_count:
                    break
        for idx in range(min(req.dialogues_count, len(dialogue_pool))):
            cand = dialogue_pool[idx]
            g_cfg = pack_config(
                render_framing=req.render_framing,
                render_encoder=req.render_encoder,
                captions_enabled=req.captions_enabled,
                narration_preference="original_audio",
                source_audio_volume=0.85,
                narration_audio_volume=0.20,
                tone="dialogue punchline, preserved audio with punchline subtitle emphasis",
                min_duration_s=min(cand.duration_s, 57.0),
                max_duration_s=min(58.0, cand.duration_s + 5.0),
            )
            reqs = {
                "narration_preference": "original_audio",
                "intro_skip_s": req.intro_skip_s,
                "outro_skip_s": req.outro_skip_s,
                "category": "popular_dialogue",
                "title": f"Popular Dialogue #{idx + 1}",
                GENERATION_KEY: g_cfg.model_dump(mode="json", exclude_none=True),
            }
            sh = short_repo.create(
                project_id=src.project_id,
                source_id=source_id,
                candidate_id=cand.candidate_id,
                run_id=run_id,
                requirements=g_cfg.merged_requirements(reqs),
            )
            created_shorts.append(sh)
            pack_items.append(
                PackShortItem(
                    short_id=sh["id"],
                    category="popular_dialogue",
                    language="original",
                    duration_s=cand.duration_s,
                    start_s=cand.start_s,
                    end_s=cand.end_s,
                    title=f"Popular Dialogue #{idx + 1}",
                )
            )

    # 7. Promo Teasers (High-energy fast-paced cliffhangers)
    if req.include_promo_teasers and scored_candidates:
        # Sort by visual interest and motion / score
        teaser_candidates = sorted(
            scored_candidates,
            key=lambda c: (
                ((c.signals.motion_score or 0.0) if c.signals else 0.0)
                + ((c.signals.visual_interest or 0.0) if c.signals else 0.0)
                + (c.final_score or 0.0)
            ),
            reverse=True,
        )
        teaser_pool: list[Candidate] = []
        for c in teaser_candidates:
            if c.status == "duplicate" or c.candidate_id in used_cand_ids:
                continue
            is_ov, _, _ = check_candidate_scene_overlap(
                c.start_s,
                c.end_s,
                used_pack_scenes,
                threshold=0.35,
                cand_text=c.text,
                text_threshold=0.50,
            )
            if not is_ov:
                teaser_pool.append(c)
                used_cand_ids.add(c.candidate_id)
                used_pack_scenes.append(
                    ExistingSceneRange(
                        short_id=f"pack_{c.candidate_id}",
                        source_id=source_id,
                        source_sha256=src.sha256 or "",
                        candidate_id=c.candidate_id,
                        start_s=c.start_s,
                        end_s=c.end_s,
                        status="selected",
                        text=c.text,
                    )
                )
                if len(teaser_pool) >= req.teasers_count:
                    break
        for idx in range(min(req.teasers_count, len(teaser_pool))):
            cand = teaser_pool[idx]
            # Teasers need their own speech-boundary window. A config maximum
            # alone does not shorten the candidate used for narration/rendering.
            teaser_segments = [segment for segment in transcript.segments
                               if segment.start >= cand.start_s
                               and segment.end <= min(cand.end_s, cand.start_s + 30.0)]
            if not teaser_segments:
                continue
            end_s = max(segment.end for segment in teaser_segments)
            cand = Candidate.model_validate({
                **cand.model_dump(),
                "candidate_id": f"{run_id}_teaser{idx + 1}",
                "end_s": end_s,
                "duration_s": end_s - cand.start_s,
                "transcript_segment_ids": [segment.id for segment in teaser_segments],
                "text": " ".join(segment.text for segment in teaser_segments),
            })
            cand_repo.insert_many([cand])
            g_cfg = pack_config(
                render_framing=req.render_framing,
                render_encoder=req.render_encoder,
                captions_enabled=req.captions_enabled,
                output_language="en",
                narration_voice=english_voice,
                narration_preference="narrated",
                speech_rate=1.15,
                tone="fast-paced, high energy, cliffhanger teaser hook, watch full episode",
                min_duration_s=min(cand.duration_s / 2.0, 20.0),
                max_duration_s=min(cand.duration_s, 30.0),
            )
            reqs = {
                "language": "en",
                "output_language": "en",
                "narration_preference": "narrated",
                "intro_skip_s": req.intro_skip_s,
                "outro_skip_s": req.outro_skip_s,
                "category": "promo_teaser",
                "title": f"Promo Teaser #{idx + 1}",
                GENERATION_KEY: g_cfg.model_dump(mode="json", exclude_none=True),
            }
            sh = short_repo.create(
                project_id=src.project_id,
                source_id=source_id,
                candidate_id=cand.candidate_id,
                run_id=run_id,
                requirements=g_cfg.merged_requirements(reqs),
            )
            created_shorts.append(sh)
            pack_items.append(
                PackShortItem(
                    short_id=sh["id"],
                    category="promo_teaser",
                    language="en",
                    duration_s=min(cand.duration_s, 30.0),
                    start_s=cand.start_s,
                    end_s=cand.end_s,
                    title=f"Promo Teaser #{idx + 1}",
                )
            )

    # 8. Create Unified Batch Record & Link Items
    if not created_shorts:
        raise ValueError("no eligible non-duplicate scenes for the requested pack")
    batch_reqs = BatchRequirements(
        min_duration_s=15.0,
        max_duration_s=180.0,
        content_type="interesting",
        language="en",
        tone="Omni-Production Pack",
    )
    batch = batch_repo.create(
        project_id=src.project_id,
        source_id=source_id,
        run_id=run_id,
        requested_count=len(created_shorts),
        requirements=batch_reqs.model_dump(),
        requirements_fingerprint=stable_fingerprint(req.model_dump()),
        selection_config={"mode": "production_pack"},
    )
    batch_repo.set_status(batch["id"], "selecting")
    batch_repo.set_status(batch["id"], "generating")

    # Link created shorts to batch items and enqueue pipeline jobs
    batch_selections = [
        BatchItemSelection(
            candidate_id=sh["candidate_id"],
            base_score=1.0,
            start_s=pack_items[i].start_s,
            end_s=pack_items[i].end_s,
            duration_s=pack_items[i].duration_s,
            selection_score=1.0,
            selection_reason=f"Production Pack: {pack_items[i].category} ({pack_items[i].title})",
        )
        for i, sh in enumerate(created_shorts)
    ]
    short_ids = [sh["id"] for sh in created_shorts]
    batch_item_repo.create_many(
        batch_id=batch["id"],
        selections=batch_selections,
        short_ids=short_ids,
    )

    for sh in created_shorts:
        queue.enqueue(
            job_type="narrate",
            input_data={"short_id": sh["id"], "pipeline": True},
            project_id=src.project_id,
            idempotency_key=f"short:{sh['id']}:narrate",
        )

    requested = {
        "hindi_moment": req.hindi_moments_count if req.include_hindi_moments else 0,
        "english_moment": req.english_moments_count if req.include_english_moments else 0,
        "hindi_recap": int(req.include_hindi_recap),
        "english_recap": int(req.include_english_recap),
        "popular_dialogue": req.dialogues_count if req.include_popular_dialogues else 0,
        "promo_teaser": req.teasers_count if req.include_promo_teasers else 0,
    }
    shortages = {
        category: count - sum(item.category == category for item in pack_items)
        for category, count in requested.items()
        if count > sum(item.category == category for item in pack_items)
    }
    return ProductionPackResponse(
        batch_id=batch["id"],
        source_id=source_id,
        project_id=src.project_id,
        total_shorts_queued=len(created_shorts),
        items=pack_items,
        created_at=datetime.now(UTC).isoformat(),
        shortages=shortages,
    )
