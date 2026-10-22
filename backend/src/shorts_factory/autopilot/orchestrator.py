"""Autonomous sequential episode orchestrator.

Coordinates sequential processing of episodes from a folder, generating chosen
Short types (Narrated Recaps + Original Audio Clips) and scheduling them for publication.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..candidates.dedup import (
    DedupConfig,
    ExistingSceneRange,
    check_candidate_scene_overlap,
    existing_episode_recap,
    get_existing_scene_ranges,
    suppress_overlapping,
    suppress_previously_created_candidates,
)
from ..config import Settings, get_settings
from ..db.database import Database
from ..db.repos import (
    ArtifactRepository,
    CandidateRepository,
    CandidateRunRepository,
    ProjectRepository,
    ShortRepository,
    SourceVideoRepository,
)
from ..jobs.queue import JobQueue
from ..logging_setup import get_logger
from ..media.ffmpeg import FFmpegService
from .model import (
    AutopilotConfig,
    AutopilotState,
    EpisodeScanItem,
    ShortTypeSelection,
)
from .scanner import scan_episodes_directory

log = get_logger("autopilot.orchestrator")


class AutopilotOrchestrator:
    """Coordinates folder-to-channel autopilot execution."""

    def __init__(
        self,
        db: Database,
        queue: JobQueue,
        settings: Settings | None = None,
        ffmpeg: FFmpegService | None = None,
    ) -> None:
        self.db = db
        self.queue = queue
        self.settings = settings or get_settings()
        self.ffmpeg = ffmpeg or FFmpegService(
            ffmpeg_path=self.settings.ffmpeg_path,
            ffprobe_path=self.settings.ffprobe_path,
        )

    def initialize_run(self, config: AutopilotConfig) -> AutopilotState:
        """Scan folder, initialize project, and prepare AutopilotState."""
        scan_result = scan_episodes_directory(
            config.folder_path,
            config=config,
            ffmpeg=self.ffmpeg,
        )

        if not scan_result.is_valid_dir or not scan_result.episodes:
            raise ValueError(f"Directory '{config.folder_path}' contains no valid video files")

        proj_repo = ProjectRepository(self.db)
        project_name = config.project_name.strip() or "Autopilot Channel"

        # Check if an active autopilot project already exists for this folder
        existing_project_id: str | None = None
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT id FROM projects WHERE status = 'active'"
                " AND json_extract(settings_json, '$.autopilot') = 1"
                " AND json_extract(settings_json, '$.folder_path') = ?"
                " ORDER BY created_at DESC LIMIT 1",
                (config.folder_path,),
            ).fetchone()
            if row:
                existing_project_id = str(row["id"])

        if existing_project_id:
            project_id = existing_project_id
            log.info(
                "reusing existing autopilot project from database", extra={"project_id": project_id}
            )
        else:
            project_id = f"proj_auto_{uuid.uuid4().hex[:8]}"
            proj = proj_repo.create(
                name=project_name,
                storage_path=str(Path(self.settings.media_root) / "projects" / project_id),
                settings={
                    "autopilot": True,
                    "folder_path": config.folder_path,
                    "daily_target": config.daily_target,
                    "timezone": config.timezone,
                    "intro_skip_s": config.intro_skip_s,
                    "outro_skip_s": config.outro_skip_s,
                    "short_types": config.short_types.model_dump(mode="json"),
                    "auto_publish": config.auto_publish,
                    "playlist_id": config.playlist_id,
                },
            )
            project_id = proj.id

        run_id = f"auto_{uuid.uuid4().hex[:10]}"
        state = AutopilotState(
            run_id=run_id,
            project_id=project_id,
            status="running",
            config=config,
            episodes=scan_result.episodes,
            total_episodes=len(scan_result.episodes),
            current_episode_index=0,
            current_episode_name=scan_result.episodes[0].filename,
            shorts_generated_count=0,
            shorts_scheduled_count=0,
        )

        log.info(
            "initialized autopilot run",
            extra={
                "run_id": run_id,
                "project_id": project_id,
                "episodes_count": len(scan_result.episodes),
            },
        )
        return state

    def register_episode_source(
        self,
        project_id: str,
        episode: EpisodeScanItem,
        subtitle_preference: str = "english",
    ) -> str:
        """Register an episode SourceVideo and configure subtitle selection."""
        src_repo = SourceVideoRepository(self.db)
        path = Path(episode.filepath)

        # Check if source video is already registered in this project
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT id FROM source_videos WHERE project_id = ? "
                "AND (filename = ? OR storage_path = ?)",
                (project_id, path.name, str(path)),
            ).fetchone()
            if row:
                return str(row["id"])

        probe_info: dict[str, Any] = {}
        try:
            probe_result = self.ffmpeg.probe(path)
            probe_info = probe_result.to_dict()
        except Exception as exc:
            log.warning("probe failed during episode registration", extra={"error": str(exc)})

        src = src_repo.register(
            project_id=project_id,
            filename=path.name,
            storage_path=str(path),
            media_info=probe_info,
        )
        from ..media.hashing import sha256_file

        try:
            file_sha = sha256_file(path)
            src = src_repo.finalize_import(
                src.id, sha256=file_sha, size_bytes=path.stat().st_size, storage_path=str(path)
            )
        except Exception as exc:
            log.warning(
                "failed to compute source hash during registration", extra={"error": str(exc)}
            )

        src_repo.set_status(src.id, "validated")

        # Automatically resolve and configure subtitle selection
        from ..subtitles.detect import (
            SubtitleSelection,
            detect_subtitle_tracks,
            match_subtitle_track,
        )

        tracks = detect_subtitle_tracks(src)
        matched_track = match_subtitle_track(tracks, subtitle_preference)
        if matched_track:
            sel = SubtitleSelection(
                method="subtitle_track",
                track=matched_track,
                auto=True,
                selected_at=datetime.now(UTC).isoformat(),
            )
            src_repo.set_subtitle_selection(src.id, sel.model_dump(mode="json"))
            log.info(
                "configured subtitle track for episode",
                extra={
                    "source_id": src.id,
                    "track_id": matched_track.id,
                    "language": matched_track.language,
                    "codec": matched_track.codec,
                },
            )
        else:
            sel = SubtitleSelection(
                method="transcription",
                track=None,
                auto=True,
                selected_at=datetime.now(UTC).isoformat(),
            )
            src_repo.set_subtitle_selection(src.id, sel.model_dump(mode="json"))
            log.info(
                "configured whisper transcription fallback for episode",
                extra={"source_id": src.id},
            )

        return src.id


def on_episode_analysis_completed(
    db: Database,
    queue: JobQueue,
    source_id: str,
    project_id: str,
    settings: Settings,
) -> list[str]:
    """Generate configured Shorts after episode scene detection finishes."""
    proj_repo = ProjectRepository(db)
    proj = proj_repo.get(project_id)
    if not proj:
        return []
    proj_settings = proj.settings or {}
    if not proj_settings.get("autopilot"):
        return []

    src = SourceVideoRepository(db).get(source_id)
    if not src:
        return []

    # Check database history for shorts already generated for this episode
    short_repo = ShortRepository(db)
    existing_types: set[str] = set()
    existing_ids: list[str] = []
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT s.id, s.requirements_json, s.status FROM shorts s"
            " JOIN source_videos sv ON sv.id = s.source_id"
            " WHERE (s.source_id = ? OR sv.filename = ? OR (sv.sha256 = ? AND sv.sha256 != ''))"
            " AND s.status != 'failed'",
            (source_id, src.filename, src.sha256 or ""),
        ).fetchall()
        for r in rows:
            existing_ids.append(str(r["id"]))
            try:
                req = json.loads(r["requirements_json"] or "{}")
                stype = req.get("short_type")
                if stype:
                    existing_types.add(stype)
            except Exception:
                pass

    types_dict = proj_settings.get("short_types") or {}
    short_types = ShortTypeSelection(**types_dict) if types_dict else ShortTypeSelection()

    # If all configured short types already exist in database history, skip duplicate generation
    configured_types: set[str] = set()
    if short_types.enable_hindi_recap:
        configured_types.add("hindi_recap")
    if short_types.enable_english_recap:
        configured_types.add("english_recap")
    if short_types.enable_action_clips:
        configured_types.add("action_clip")
    if short_types.enable_comedy_clips:
        configured_types.add("comedy_clip")
    if short_types.enable_dialogue_punchlines:
        configured_types.add("dialogue_punchline")

    if configured_types and configured_types.issubset(existing_types):
        log.info(
            "all configured short types already exist in database history for episode",
            extra={
                "source_id": source_id,
                "filename": src.filename,
                "existing_types": list(existing_types),
            },
        )
        return existing_ids

    art_repo = ArtifactRepository(db)
    trans_art = art_repo.latest_for_source(source_id, "transcript")
    if not trans_art or not trans_art.storage_path or not Path(trans_art.storage_path).is_file():
        log.warning("transcript missing for autopilot episode", extra={"source_id": source_id})
        return existing_ids

    from ..candidates.model import Candidate
    from ..candidates.recap import generate_episode_recap_candidate
    from ..candidates.requirements import ShortRequirements
    from ..candidates.scoring import score_candidate
    from ..candidates.signals import compute_signals
    from ..candidates.windows import WindowConfig, generate_windows
    from ..generation import GENERATION_KEY, GenerationConfig
    from ..media.hashing import stable_fingerprint
    from ..media.scenes import ScenesDocument
    from ..media.transcript import TranscriptDocument
    from ..pipeline import enqueue_short
    from ..youtube.metadata_builder import clean_series_title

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

    series_title = clean_series_title(src.filename)
    intro_skip_s = float(proj_settings.get("intro_skip_s", 90.0))
    outro_skip_s = float(proj_settings.get("outro_skip_s", 30.0))
    timeline_cuts = proj_settings.get("timeline_cuts", [])

    run_repo = CandidateRunRepository(db)
    cand_repo = CandidateRepository(db)

    run_reqs = {
        "mode": "autopilot_episode",
        "intro_skip_s": intro_skip_s,
        "outro_skip_s": outro_skip_s,
        "timeline_cuts": timeline_cuts,
    }
    run = run_repo.create(
        source_id=source_id,
        project_id=project_id,
        source_sha256=src.sha256 or "",
        requirements=run_reqs,
        requirements_fingerprint=stable_fingerprint(run_reqs),
    )
    run_id = run["id"]
    run_repo.set_status(run_id, "completed")

    created_shorts: list[dict[str, Any]] = []

    # 1. Hindi Story Recap
    if (short_types.enable_hindi_recap and "hindi_recap" not in existing_types
            and not existing_episode_recap(
                db, source_id=source_id, source_sha256=src.sha256, language="hi")):
        try:
            cand = generate_episode_recap_candidate(
                run_id=run_id,
                project_id=project_id,
                source_id=source_id,
                source_sha256=src.sha256 or "",
                transcript=transcript,
                scenes=scenes,
                target_duration_s=short_types.recap_duration_s,
                intro_skip_s=intro_skip_s,
                outro_skip_s=outro_skip_s,
                timeline_cuts=timeline_cuts,
            )
            cand_repo.insert_many([cand])
            g_cfg = GenerationConfig(
                render_profile="anime_recap",
                narration_voice="hi_IN-pratham-medium",
                output_language="hi",
                speech_rate=1.15,
                source_audio_volume=0.0,
                narration_audio_volume=1.0,
                captions_enabled=True,
            )
            reqs = {
                "language": "hi",
                "output_language": "hi",
                "short_type": "hindi_recap",
                "narration_preference": "narrated",
                "intro_skip_s": intro_skip_s,
                "outro_skip_s": outro_skip_s,
                "title": f"[Hindi Recap] {series_title}",
                GENERATION_KEY: g_cfg.model_dump(mode="json", exclude_none=True),
            }
            sh = short_repo.create(
                project_id=project_id,
                source_id=source_id,
                candidate_id=cand.candidate_id,
                run_id=run_id,
                requirements=reqs,
            )
            enqueue_short(queue, sh)
            created_shorts.append(sh)
        except Exception as exc:
            log.warning("failed to generate hindi recap short", extra={"error": str(exc)})

    # 2. English Story Recap
    if (short_types.enable_english_recap and "english_recap" not in existing_types
            and not existing_episode_recap(
                db, source_id=source_id, source_sha256=src.sha256, language="en")):
        try:
            cand = generate_episode_recap_candidate(
                run_id=run_id,
                project_id=project_id,
                source_id=source_id,
                source_sha256=src.sha256 or "",
                transcript=transcript,
                scenes=scenes,
                target_duration_s=short_types.recap_duration_s,
                intro_skip_s=intro_skip_s,
                outro_skip_s=outro_skip_s,
            )
            cand_repo.insert_many([cand])
            g_cfg = GenerationConfig(
                render_profile="anime_recap",
                narration_voice="en_US-ryan-high",
                output_language="en",
                speech_rate=1.10,
                source_audio_volume=0.0,
                narration_audio_volume=1.0,
                captions_enabled=True,
            )
            reqs = {
                "language": "en",
                "output_language": "en",
                "short_type": "english_recap",
                "narration_preference": "narrated",
                "intro_skip_s": intro_skip_s,
                "outro_skip_s": outro_skip_s,
                "title": f"[Story Explainer] {series_title}",
                GENERATION_KEY: g_cfg.model_dump(mode="json", exclude_none=True),
            }
            sh = short_repo.create(
                project_id=project_id,
                source_id=source_id,
                candidate_id=cand.candidate_id,
                run_id=run_id,
                requirements=reqs,
            )
            enqueue_short(queue, sh)
            created_shorts.append(sh)
        except Exception as exc:
            log.warning("failed to generate english recap short", extra={"error": str(exc)})

    # 3. Action / Comedy Moments / Punchlines (Original Audio Clips)
    needed_clips = (
        (
            short_types.action_clips_count
            if (short_types.enable_action_clips and "action_clip" not in existing_types)
            else 0
        )
        + (
            short_types.comedy_clips_count
            if (short_types.enable_comedy_clips and "comedy_clip" not in existing_types)
            else 0
        )
        + (
            short_types.dialogue_punchlines_count
            if (
                short_types.enable_dialogue_punchlines
                and "dialogue_punchline" not in existing_types
            )
            else 0
        )
    )
    if needed_clips > 0:
        w_cfg = WindowConfig(
            min_duration_s=15.0,
            max_duration_s=short_types.clip_duration_s,
            intro_skip_s=intro_skip_s,
            outro_skip_s=outro_skip_s,
            timeline_cuts=timeline_cuts,
        )
        windows = generate_windows(transcript, scenes, w_cfg)
        short_req = ShortRequirements(
            min_duration_s=15.0,
            max_duration_s=short_types.clip_duration_s,
            intro_skip_s=intro_skip_s,
            outro_skip_s=outro_skip_s,
            timeline_cuts=timeline_cuts,
        )
        scored: list[Candidate] = []
        safe_sha = src.sha256 if (src.sha256 and len(src.sha256) == 64) else "0" * 64
        for i, win in enumerate(windows):
            c = Candidate(
                candidate_id=f"{run_id}_clip_{i + 1}",
                run_id=run_id,
                project_id=project_id,
                source_id=source_id,
                source_sha256=safe_sha,
                start_s=win.start_s,
                end_s=win.end_s,
                duration_s=win.duration_s,
                transcript_segment_ids=[s.id for s in win.segments],
                text=" ".join(s.text for s in win.segments),
                generation_method="transcript_window",
                created_at=datetime.now(UTC),
                scene_ids=win.scene_ids,
            )
            c.signals = compute_signals(win, transcript, scenes, short_req, audio_available=True)
            score_candidate(c, short_req.scoring_weights)
            c.status = "scored"
            scored.append(c)

        # Intra-candidate deduplication to collapse overlapping sliding windows
        suppress_overlapping(
            scored,
            DedupConfig(iou_threshold=0.50, containment_threshold=0.80),
            score_key="final_score",
        )

        # Deduplicate against existing scenes, including other projects.
        existing_scenes = get_existing_scene_ranges(
            db,
            source_id=source_id,
            source_sha256=src.sha256 if src else None,
            current_project_id=project_id,
            include_ranked_candidates=False,
        )
        if existing_scenes:
            suppress_previously_created_candidates(scored, existing_scenes, threshold=0.40)

        scored.sort(key=lambda x: x.final_score if x.final_score is not None else 0.0, reverse=True)
        cand_repo.insert_many(scored)

        scored_pool = [c for c in scored if c.status != "duplicate"]

        used_scenes: list[ExistingSceneRange] = list(existing_scenes)
        used_cand_ids: set[str] = set()

        def _pick_next_candidate() -> Candidate | None:
            for c in scored_pool:
                if c.candidate_id in used_cand_ids:
                    continue
                is_ov, _, _ = check_candidate_scene_overlap(
                    c.start_s,
                    c.end_s,
                    used_scenes,
                    threshold=0.35,
                    cand_text=c.text,
                    text_threshold=0.50,
                )
                if not is_ov:
                    used_cand_ids.add(c.candidate_id)
                    used_scenes.append(
                        ExistingSceneRange(
                            short_id=f"auto_{c.candidate_id}",
                            source_id=source_id,
                            source_sha256=src.sha256 or "",
                            candidate_id=c.candidate_id,
                            start_s=c.start_s,
                            end_s=c.end_s,
                            status="selected",
                            text=c.text,
                        )
                    )
                    return c
            return None

        # Action Clips
        if short_types.enable_action_clips and "action_clip" not in existing_types:
            for idx in range(short_types.action_clips_count):
                picked = _pick_next_candidate()
                if picked is None:
                    log.warning(
                        "no distinct non-overlapping candidate found for action clip",
                        extra={"clip_index": idx + 1, "source_id": source_id},
                    )
                    break
                cand = picked
                g_cfg = GenerationConfig(
                    render_framing="presentation",
                    captions_enabled=True,
                    source_audio_volume=1.0,
                    narration_audio_volume=0.0,
                )
                reqs = {
                    "language": "original",
                    "short_type": "action_clip",
                    "narration_preference": "original_audio",
                    "intro_skip_s": intro_skip_s,
                    "outro_skip_s": outro_skip_s,
                    "title": f"[Action Climax #{idx + 1}] {series_title}",
                    GENERATION_KEY: g_cfg.model_dump(mode="json", exclude_none=True),
                }
                sh = short_repo.create(
                    project_id=project_id,
                    source_id=source_id,
                    candidate_id=cand.candidate_id,
                    run_id=run_id,
                    requirements=reqs,
                )
                enqueue_short(queue, sh)
                created_shorts.append(sh)

        # Comedy Clips
        if short_types.enable_comedy_clips and "comedy_clip" not in existing_types:
            for idx in range(short_types.comedy_clips_count):
                picked = _pick_next_candidate()
                if picked is None:
                    log.warning(
                        "no distinct non-overlapping candidate found for comedy clip",
                        extra={"clip_index": idx + 1, "source_id": source_id},
                    )
                    break
                cand = picked
                g_cfg = GenerationConfig(
                    render_profile="captioned_shorts",
                    captions_enabled=True,
                    source_audio_volume=1.0,
                    narration_audio_volume=0.0,
                )
                reqs = {
                    "language": "original",
                    "short_type": "comedy_clip",
                    "narration_preference": "original_audio",
                    "intro_skip_s": intro_skip_s,
                    "outro_skip_s": outro_skip_s,
                    "title": f"[Funny Scene #{idx + 1}] {series_title}",
                    GENERATION_KEY: g_cfg.model_dump(mode="json", exclude_none=True),
                }
                sh = short_repo.create(
                    project_id=project_id,
                    source_id=source_id,
                    candidate_id=cand.candidate_id,
                    run_id=run_id,
                    requirements=reqs,
                )
                enqueue_short(queue, sh)
                created_shorts.append(sh)

        # Dialogue Punchlines
        if short_types.enable_dialogue_punchlines and "dialogue_punchline" not in existing_types:
            for idx in range(short_types.dialogue_punchlines_count):
                picked = _pick_next_candidate()
                if picked is None:
                    log.warning(
                        "no distinct non-overlapping candidate found for dialogue punchline",
                        extra={"clip_index": idx + 1, "source_id": source_id},
                    )
                    break
                cand = picked
                g_cfg = GenerationConfig(
                    render_profile="captioned_shorts",
                    captions_enabled=True,
                    source_audio_volume=1.0,
                    narration_audio_volume=0.0,
                    tone="dialogue punchline, original voice audio",
                )
                reqs = {
                    "language": "original",
                    "short_type": "dialogue_punchline",
                    "narration_preference": "original_audio",
                    "intro_skip_s": intro_skip_s,
                    "outro_skip_s": outro_skip_s,
                    "title": f"[Dialogue #{idx + 1}] {series_title}",
                    GENERATION_KEY: g_cfg.model_dump(mode="json", exclude_none=True),
                }
                sh = short_repo.create(
                    project_id=project_id,
                    source_id=source_id,
                    candidate_id=cand.candidate_id,
                    run_id=run_id,
                    requirements=reqs,
                )
                enqueue_short(queue, sh)
                created_shorts.append(sh)

    log.info(
        "autopilot episode analysis finished: queued shorts",
        extra={"source_id": source_id, "count": len(created_shorts)},
    )
    return [str(s["id"]) for s in created_shorts]
