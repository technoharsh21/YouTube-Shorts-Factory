"""Phase 3 candidate engine pipeline stages (spec §20).

Five job types chained via idempotency key ``candidate:{run_id}:{stage}``:

    generate  →  deduplicate  →  evaluate  →  score  →  rank

Each stage is independently retryable, cancellable, and idempotent.
A stage that completes with ``pipeline: true`` enqueues the next stage.
Restarting the worker resumes from the first incomplete stage per run.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..candidates import chunking, dedup, ranking, scoring, signals, windows
from ..candidates.model import Candidate, CandidateSignals
from ..candidates.requirements import ShortRequirements
from ..config import Settings
from ..db.repos import (
    AiJobRepository,
    ArtifactRepository,
    CandidateRepository,
    CandidateRunRepository,
    SourceVideoRepository,
)
from ..jobs.queue import JobQueue
from ..jobs.runner import JobCancelledError, PipelineRunner
from ..logging_setup import get_logger
from ..media.ffmpeg import FFmpegService
from ..media.hashing import sha256_file
from ..media.scenes import ScenesDocument
from ..media.transcript import TranscriptDocument
from ..models import Job
from ..storage.layout import StorageLayout

log = get_logger("pipeline.candidates")

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

STAGE_ORDER = ("generate", "deduplicate", "evaluate", "score", "rank")
#: Public alias (disambiguates from analysis STAGE_ORDER at import sites).
CANDIDATE_STAGE_ORDER = STAGE_ORDER

#: All job types the CandidateRunner handles. Phase 5 adds the OPTIONAL
#: ``visualize`` stage (chained evaluate→visualize→score only when
#: ``vision_enabled``); STAGE_ORDER stays the fixed 5-phase contract, so a
#: vision-disabled run is byte-identical to Phase 3/4.
CANDIDATE_JOB_TYPES = (*STAGE_ORDER, "visualize")

STAGE_WEIGHT = {
    "generate": 0.20,
    "deduplicate": 0.10,
    "evaluate": 0.50,
    "visualize": 0.10,
    "score": 0.10,
    "rank": 0.10,
}

PIPELINE_MAX_ATTEMPTS = 2

CANDIDATE_RUN_STATUS = {
    "generate": "generating",
    "deduplicate": "deduplicating",
    "evaluate": "evaluating",
    "visualize": "visualizing",
    "score": "scoring",
    "rank": "ranking",
}


def _next_stage(stage: str) -> str | None:
    idx = STAGE_ORDER.index(stage) if stage in STAGE_ORDER else -1
    return STAGE_ORDER[idx + 1] if idx < len(STAGE_ORDER) - 1 else None


# ---------------------------------------------------------------------------
# Stage deps
# ---------------------------------------------------------------------------


@dataclass
class CandidateDeps:
    sources: SourceVideoRepository
    artifacts: ArtifactRepository
    runs: CandidateRunRepository
    candidates: CandidateRepository
    ai_jobs: AiJobRepository
    settings: Settings
    #: Optional: only the Phase 5 ``visualize`` stage needs media + storage.
    media: FFmpegService | None = None
    storage: StorageLayout | None = None


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _cancelled(queue: JobQueue, job_id: str) -> None:
    if queue.is_cancelled(job_id):
        raise JobCancelledError(f"job {job_id} cancelled")


def _report(queue: JobQueue, job_id: str, stage: str, value: float) -> None:
    queue.update_progress(job_id, min(STAGE_WEIGHT.get(stage, 0.0) * value, 1.0))


def _chain(
    queue: JobQueue,
    run_id: str,
    stage: str,
    project_id: str,
    source_id: str,
    pipeline: bool,
    next_stage: str | None = None,
) -> None:
    if not pipeline:
        return
    next_type = next_stage if next_stage is not None else _next_stage(stage)
    if next_type is None:
        log.info("candidate pipeline done", extra={"context": {"run_id": run_id}})
        return
    key = f"candidate:{run_id}:{next_type}"
    try:
        queue.enqueue(
            job_type=next_type,
            input_data={"run_id": run_id, "project_id": project_id,
                       "source_id": source_id, "pipeline": True},
            project_id=project_id,
            source_id=source_id,
            idempotency_key=key,
            max_attempts=PIPELINE_MAX_ATTEMPTS,
        )
        log.info("pipeline chained", extra={
            "context": {"run_id": run_id, "stage": next_type}})
    except ValueError:
        log.debug("pipeline stage already queued: %s", key)


def _chain_after_evaluate(
    queue: JobQueue,
    run_id: str,
    run: dict[str, Any],
    pipeline: bool,
    deps: CandidateDeps,
) -> None:
    """Evaluate-stage routing (Part 24): vision enabled → optional
    ``visualize`` stage; disabled → straight to ``score`` like Phase 3."""
    _chain(queue, run_id, "evaluate", run["project_id"], run["source_id"],
           pipeline,
           next_stage="visualize" if deps.settings.vision_enabled else None)


def _load_transcript(
    deps: CandidateDeps, source_id: str
) -> TranscriptDocument | None:
    art = deps.artifacts.latest_for_source(source_id, "transcript")
    if art is None or not art.storage_path:
        return None
    try:
        data = json.loads(Path(art.storage_path).read_text())
        return TranscriptDocument.model_validate(data)
    except Exception:  # noqa: BLE001
        return None


def _load_scenes(
    deps: CandidateDeps, source_id: str
) -> ScenesDocument | None:
    art = deps.artifacts.latest_for_source(source_id, "scene-list")
    if art is None or not art.storage_path:
        return None
    try:
        data = json.loads(Path(art.storage_path).read_text())
        return ScenesDocument.model_validate(data)
    except Exception:  # noqa: BLE001
        return None


def _window_config(
    s: Settings, req: ShortRequirements | None = None
) -> windows.WindowConfig:
    cfg = windows.WindowConfig(
        target_duration_s=s.candidate_target_duration_s,
        min_duration_s=s.candidate_min_duration_s,
        max_duration_s=s.candidate_max_duration_s,
        overlap_s=s.candidate_overlap_s,
        context_padding_s=s.candidate_context_padding_s,
        scene_snap_s=s.candidate_scene_snap_s,
    )
    if req is None:
        return cfg
    # A run's requirements may only NARROW the configured duration bounds —
    # they never widen past global settings. Clamping keeps WindowConfig's
    # min < max, min <= target <= max, overlap < min invariants satisfied.
    wmax = min(req.max_duration_s, cfg.max_duration_s)
    wmin = req.min_duration_s if req.min_duration_s < wmax else wmax / 2.0
    target = min(max(cfg.target_duration_s, wmin), wmax)
    overlap = min(cfg.overlap_s, max(wmin - 0.5, 0.0))
    return windows.WindowConfig(
        target_duration_s=target,
        min_duration_s=wmin,
        max_duration_s=wmax,
        overlap_s=overlap,
        intro_skip_s=req.intro_skip_s,
        outro_skip_s=req.outro_skip_s,
        timeline_cuts=getattr(req, "timeline_cuts", []),
        context_padding_s=cfg.context_padding_s,
        scene_snap_s=cfg.scene_snap_s,
    )


def _chunk_config(s: Settings) -> chunking.ChunkConfig:
    return chunking.ChunkConfig(
        max_segments=s.candidate_chunk_max_segments,
        overlap_segments=s.candidate_chunk_overlap_segments,
    )


def _dedup_config(s: Settings) -> dedup.DedupConfig:
    return dedup.DedupConfig(
        iou_threshold=s.candidate_dedup_iou_threshold,
        containment_threshold=s.candidate_dedup_containment_threshold,
    )


def _scoring_weights(
    s: Settings, req: ShortRequirements | None = None
) -> scoring.ScoringWeights:
    """Weights from the run's requirements (Stabilize phase).

    Runs stored before ``scoring_weights`` existed validate to the default
    weights — byte-identical to the old hardcoded behavior. The ``Settings``
    argument is retained for call-site symmetry; there is no global weight
    override, so requirements are authoritative.
    """
    del s
    if req is not None:
        return req.scoring_weights
    return scoring.ScoringWeights()


def _build_candidate(
    win: windows.WindowCandidate,
    index: int,
    run_id: str,
    project_id: str,
    source_id: str,
    source_sha256: str,
    analysis_versions: dict[str, Any],
    cfg: windows.WindowConfig,
) -> Candidate:
    return Candidate(
        candidate_id=f"cand_{run_id[:12]}_{index:04d}",
        run_id=run_id,
        project_id=project_id,
        source_id=source_id,
        source_sha256=source_sha256,
        start_s=win.start_s,
        end_s=win.end_s,
        duration_s=win.duration_s,
        transcript_segment_ids=[s.id for s in win.segments],
        scene_ids=win.scene_ids,
        text=" ".join(s.text.strip() for s in win.segments)[:4000],
        generation_method=("visual_window" if win.generation_config.get("proposal")
                           == "visual_scene_window" else "transcript_window"),
        generation_config=win.generation_config,
        source_analysis_version=analysis_versions,
        created_at=datetime.now(UTC),
        status="proposed",
    )


# ---------------------------------------------------------------------------
# Handlers
# ---------------------------------------------------------------------------


def handle_generate(
    job: Job, queue: JobQueue, deps: CandidateDeps
) -> None:
    """Window generation from transcript + optional scenes."""
    run_id = job.input.get("run_id", "")
    if not run_id:
        queue.fail(job.id, "generate: run_id missing")
        return
    run = deps.runs.get(run_id)
    if run is None:
        queue.fail(job.id, f"generate: unknown run {run_id}")
        return
    deps.runs.set_status(run_id, "generating")
    pipeline = job.input.get("pipeline", False)

    transcript = _load_transcript(deps, run["source_id"])
    scenes = _load_scenes(deps, run["source_id"])
    req = ShortRequirements.model_validate(run["requirements"])
    transcript_art = deps.artifacts.latest_for_source(run["source_id"], "transcript")
    if (transcript is None and req.narration_preference == "original_audio"
            and transcript_art is not None
            and transcript_art.meta.get("skip_reason") == "no audio"):
        source = deps.sources.get(run["source_id"])
        if source and source.sha256 and source.duration_s is not None:
            transcript = TranscriptDocument(
                source_sha256=source.sha256, source_duration_s=source.duration_s,
                created_at=datetime.now(UTC), skipped=True, skip_reason="no audio", segments=[],
            )
    if transcript is None:
        queue.fail(job.id, f"generate: no transcript for source {run['source_id']}")
        return

    existing = deps.candidates.list_for_run(run_id)
    if existing:
        # Job retry after partial/complete persistence — do not recompute.
        log.info("generate reused persisted candidates", extra={
            "context": {"run_id": run_id, "count": len(existing)}})
        deps.runs.set_counts(run_id, {
            "generated": len(existing),
            "prefilter_rejected": sum(
                1 for c in existing if c.status == "rejected"),
            "reused": True,
        })
        _report(queue, job.id, "generate", 1.0)
        _chain(queue, run_id, "generate", run["project_id"],
               run["source_id"], pipeline)
        queue.complete(job.id, {"run_id": run_id,
                                "generated": len(existing), "reused": True})
        return

    wcfg = _window_config(deps.settings, req)
    discovered: dict[int, Any] = {}
    fallback = False
    wins: list[windows.WindowCandidate] = []
    if req.discovery_mode == "gemini_audio":
        from ..ai.discovery import discover_moments
        from ..ai.providers import GeminiProvider, ProviderError, make_provider

        try:
            source = deps.sources.get(run["source_id"])
            audio_art = deps.artifacts.latest_for_source(run["source_id"], "audio-extract")
            provider = make_provider(
                deps.settings.ai_provider, model=deps.settings.ai_model,
                base_url=deps.settings.ai_base_url,
                api_key=(deps.settings.ai_api_key.get_secret_value()
                         if deps.settings.ai_api_key else None),
            )
            if (not isinstance(provider, GeminiProvider) or deps.media is None or not source
                    or not source.duration_s or not audio_art or not audio_art.storage_path
                    or not Path(audio_art.storage_path).is_file()):
                raise ValueError("Gemini, source duration, and extracted audio are required")
            proposals = discover_moments(
                provider, deps.media, Path(audio_art.storage_path), source.duration_s,
                transcript, req, lambda: _cancelled(queue, job.id),
            )
            wins = [window for window, _ in proposals]
            discovered = {i: moment for i, (_, moment) in enumerate(proposals)}
            if not wins:
                raise ValueError("Gemini returned no valid moments")
        except (ProviderError, OSError, ValueError, RuntimeError) as exc:
            if isinstance(exc, JobCancelledError):
                raise
            fallback = True
            log.warning("Gemini discovery unavailable; using standard discovery: %s",
                        type(exc).__name__)
    if req.discovery_mode == "standard" or fallback:
        wins = [
            win for win in windows.generate_windows(transcript, scenes, wcfg)
            if req.min_duration_s <= win.duration_s <= req.max_duration_s
        ]
        if fallback:
            for win in wins:
                win.generation_config["discovery_fallback"] = True
    if (not discovered and req.narration_preference == "original_audio"
            and scenes is not None):
        from ..candidates.visual_windows import measure_visual_change, propose_visual_windows

        source = deps.sources.get(run["source_id"])
        if source and source.sha256 == run["source_sha256"] and source.storage_path:
            for visual_window in propose_visual_windows(scenes, transcript, wcfg):
                _cancelled(queue, job.id)
                try:
                    change = measure_visual_change(
                        Path(source.storage_path), visual_window.start_s, visual_window.end_s,
                    )
                except (OSError, ValueError):
                    change = None
                if change is not None:
                    visual_window.generation_config["visual_change"] = change
                    wins.append(visual_window)

    # Build provenance for source analysis version tracking
    t_art = deps.artifacts.latest_for_source(run["source_id"], "transcript")
    s_art = deps.artifacts.latest_for_source(run["source_id"], "scene-list")
    analysis_versions: dict[str, Any] = {}
    if t_art:
        analysis_versions["transcript"] = {
            "artifact_id": t_art.id,
            "checksum": t_art.checksum_sha256,
            "meta": t_art.meta,
        }
    if s_art:
        analysis_versions["scenes"] = {
            "artifact_id": s_art.id,
            "checksum": s_art.checksum_sha256,
            "meta": s_art.meta,
        }

    candidates: list[Candidate] = []
    for idx, w in enumerate(wins):
        # Compute signals for each window
        audio_art = deps.artifacts.latest_for_source(run["source_id"], "audio-extract")
        audio_available = audio_art is not None and bool(audio_art.storage_path)
        sig = signals.compute_signals(w, transcript, scenes, req, audio_available)
        visual_change = w.generation_config.get("visual_change")
        if visual_change is not None:
            sig.motion_score = visual_change
            sig.visual_interest = visual_change
        if idx in discovered and req.narration_preference == "original_audio":
            pre_reason = (
                "duration_fit_zero: window cannot satisfy requested duration"
                if sig.duration_fit is not None and sig.duration_fit <= 0.0
                else None
            )
        else:
            pre_reason = None if visual_change is not None else signals.prefilter(sig, req)
        cand = _build_candidate(w, idx, run_id, run["project_id"],
                                run["source_id"], run["source_sha256"],
                                analysis_versions, wcfg)
        cand.signals = sig
        if fallback:
            cand.generation_config["discovery_fallback"] = True
        if idx in discovered:
            from ..ai.evaluation import ground_type_evidence

            moment = discovered[idx]
            cand.ai_evaluation = ground_type_evidence({
                "reasoning": moment.reason, "evidence_notes": moment.evidence_notes,
                "hook_strength": moment.hook_strength,
                "context_completeness": moment.context_completeness,
                "novelty": moment.novelty, "confidence": moment.confidence,
                "content_type_scores": moment.content_type_scores,
                "type_evidence": moment.type_evidence,
                "evaluation_input": "audio_and_transcript", "discovery": "gemini_audio",
                "discovery_rank": idx + 1,
                "audio_scope": cand.generation_config.get("audio_scope"),
            }, cand.text)
            cand.status = "evaluated"
        if pre_reason:
            cand.status = "rejected"
            cand.rejection_reason = pre_reason
        candidates.append(cand)

    deps.candidates.insert_many(candidates)
    deps.runs.set_counts(run_id, {
        "generated": len(candidates),
        "visual_candidates": sum(c.generation_method == "visual_window" for c in candidates),
        "prefilter_rejected": sum(
            1 for c in candidates if c.status == "rejected"),
    })
    _report(queue, job.id, "generate", 1.0)
    _chain(queue, run_id, "generate", run["project_id"],
           run["source_id"], pipeline)
    queue.complete(job.id, {
        "run_id": run_id,
        "generated": len(candidates),
        "discovery_fallback": fallback,
        "prefilter_rejected": sum(
            1 for c in candidates if c.status == "rejected"),
    })


def handle_deduplicate(
    job: Job, queue: JobQueue, deps: CandidateDeps
) -> None:
    """Pre-AI temporal dedup — deterministic, no cost."""
    run_id = job.input.get("run_id", "")
    if not run_id:
        queue.fail(job.id, "deduplicate: run_id missing")
        return
    run = deps.runs.get(run_id)
    if run is None:
        queue.fail(job.id, f"deduplicate: unknown run {run_id}")
        return
    deps.runs.set_status(run_id, "deduplicating")

    cands = deps.candidates.list_for_run(run_id)
    if not cands:
        log.info("deduplicate: no candidates to dedup", extra={
            "context": {"run_id": run_id}})
        deps.runs.set_counts(run_id, {"pre_dedup": 0, "duplicates": 0})
        _report(queue, job.id, "deduplicate", 1.0)
        _chain(queue, run_id, "deduplicate", run["project_id"],
               run["source_id"], job.input.get("pipeline", False))
        queue.complete(job.id, {"run_id": run_id, "duplicates": 0})
        return

    cfg = _dedup_config(deps.settings)
    dup_count = dedup.suppress_overlapping(cands, cfg, score_key="deterministic")

    # Discovery is only blocked by materialized shorts/uploads. Another
    # project's ranked/selected suggestions have not been produced yet.
    src = deps.sources.get(run["source_id"]) if deps.sources else None
    source_sha256 = (src.sha256 if src else None) or (cands[0].source_sha256 if cands else None)
    existing_scenes = dedup.get_existing_scene_ranges(
        deps.candidates._db,
        source_id=run["source_id"],
        source_sha256=source_sha256,
        current_project_id=run.get("project_id"),
        include_ranked_candidates=False,
    )
    if existing_scenes:
        live_cands = [c for c in cands if c.status != "duplicate"]
        prev_dup_count = dedup.suppress_previously_created_candidates(
            live_cands, existing_scenes, threshold=0.40
        )
        dup_count += prev_dup_count

    for c in cands:
        deps.candidates.update(c)
    dedup.compute_overlap_ratios(cands)

    deps.runs.set_counts(run_id, {
        "pre_dedup": len(cands),
        "duplicates": dup_count,
    })
    _report(queue, job.id, "deduplicate", 1.0)
    _chain(queue, run_id, "deduplicate", run["project_id"],
           run["source_id"], job.input.get("pipeline", False))
    queue.complete(job.id, {
        "run_id": run_id, "duplicates": dup_count,
    })


def handle_evaluate(
    job: Job, queue: JobQueue, deps: CandidateDeps
) -> None:
    """Batch AI evaluation of deduplicated candidates.

    Phase 13: Uses AIRouter for deterministic fallback chains when
    ai_fallback_enabled=true. Falls back to original behavior when
    only one provider is configured or routing is disabled.
    """
    from ..ai.evaluation import evaluate_batch, ground_type_evidence
    from ..ai.providers import GeminiProvider, make_provider

    run_id = job.input.get("run_id", "")
    if not run_id:
        queue.fail(job.id, "evaluate: run_id missing")
        return
    run = deps.runs.get(run_id)
    if run is None:
        queue.fail(job.id, f"evaluate: unknown run {run_id}")
        return
    deps.runs.set_status(run_id, "evaluating")

    req = ShortRequirements.model_validate(run["requirements"])
    cands = deps.candidates.list_for_run(
        run_id, statuses=("proposed",))

    # Skip fully-duplicate/rejected candidates — they should have status set already
    cands = [c for c in cands if c.status == "proposed" and c.generation_method != "visual_window"]
    if not cands:
        log.info("evaluate: no candidates to evaluate", extra={
            "context": {"run_id": run_id}})
        deps.runs.set_counts(run_id, {"evaluated": 0, "eval_failures": 0})
        _report(queue, job.id, "evaluate", 1.0)
        _chain_after_evaluate(queue, run_id, run,
                              job.input.get("pipeline", False), deps)
        queue.complete(job.id, {"run_id": run_id, "evaluated": 0})
        return

    # Phase 13: Try router first, fall back to direct provider
    router = None
    if deps.settings.ai_fallback_enabled:
        with contextlib.suppress(Exception):  # noqa: BLE001
            router = deps.settings.build_router()

    provider = make_provider(
        deps.settings.ai_provider,
        model=deps.settings.ai_model,
        base_url=deps.settings.ai_base_url,
        api_key=deps.settings.ai_api_key.get_secret_value()
                if deps.settings.ai_api_key else None,
    )
    if provider is None:
        # No AI provider configured — candidates stay honestly UNEVALUATED
        # (status stays "proposed"); scoring ranks on deterministic
        # signals only and the run reports the gap. No fake evaluations.
        deps.runs.set_counts(run_id, {
            "evaluated": 0,
            "unevaluated": len(cands),
            "eval_note": "ai_provider=none — deterministic-only ranking",
        })
        _report(queue, job.id, "evaluate", 1.0)
        # Vision evidence is independent of the AI provider — the
        # deterministic-only path still visualizes when enabled.
        _chain_after_evaluate(queue, run_id, run,
                              job.input.get("pipeline", False), deps)
        queue.complete(job.id, {
            "run_id": run_id, "evaluated": 0,
            "unevaluated": len(cands), "provider": "none",
        })
        return

    # Batch candidates (one evaluation call covers multiple candidates)
    visual_context: dict[str, str] = {}
    if deps.settings.vlm_enabled:
        artifact = deps.artifacts.latest_for_source(run["source_id"], "vlm-scene-index")
        try:
            from ..vlm.scene_indexer import VLMSceneIndexDocument, index_source_scenes_with_vlm

            doc = None
            if artifact and artifact.storage_path:
                doc = VLMSceneIndexDocument.model_validate_json(
                    Path(artifact.storage_path).read_text(encoding="utf-8"))
                if doc.model == "fallback" or doc.source_sha256 != run["source_sha256"]:
                    doc = None
            if doc is None and deps.storage is not None:
                source = deps.sources.get(run["source_id"])
                scenes = _load_scenes(deps, run["source_id"])
                if source and source.sha256 and scenes and Path(source.storage_path).is_file():
                    art_dir = deps.storage.project_paths(run["project_id"]).analysis / "vlm-moments"
                    doc = index_source_scenes_with_vlm(
                        Path(source.storage_path), scenes, source_id=run["source_id"],
                        project_id=run["project_id"], source_sha256=source.sha256,
                        artifact_dir=art_dir, settings=deps.settings,
                    )
                    if doc and doc.model != "fallback":
                        art_dir.mkdir(parents=True, exist_ok=True)
                        index_path = art_dir / "vlm_scene_index.json"
                        index_path.write_text(doc.model_dump_json(), encoding="utf-8")
                        deps.artifacts.record(
                            source_id=run["source_id"], project_id=run["project_id"],
                            kind="vlm-scene-index", storage_path=str(index_path),
                            meta={"model": doc.model, "source_sha256": doc.source_sha256},
                            checksum_sha256=sha256_file(index_path),
                            size_bytes=index_path.stat().st_size, job_id=job.id,
                        )
            if doc and doc.model != "fallback" and doc.source_sha256 == run["source_sha256"]:
                for candidate in cands:
                    matched_scenes = doc.find_scenes_covering(candidate.start_s, candidate.end_s)
                    visual_context[candidate.candidate_id] = " ".join(
                        s.visual_summary for s in matched_scenes if s.visual_summary)[:4000]
        except Exception as exc:  # noqa: BLE001 — transcript-only fallback is intentional
            log.warning("moment visual context unavailable: %s", type(exc).__name__)
    audio_art = deps.artifacts.latest_for_source(run["source_id"], "audio-extract")
    audio_path = Path(audio_art.storage_path) if audio_art and audio_art.storage_path else None
    use_audio = (deps.settings.ai_eval_audio_enabled and isinstance(provider, GeminiProvider)
                 and deps.media is not None and audio_path is not None and audio_path.is_file())
    transcript = _load_transcript(deps, run["source_id"]) if use_audio else None
    batch_size = 1 if use_audio else deps.settings.ai_eval_batch_size
    batches = [cands[i:i + batch_size] for i in range(0, len(cands), batch_size)]

    def _eval_one_batch(batch: list[Any]) -> tuple[list[Any], Any, bool]:
        audio_used = False
        outcome = None
        if use_audio and audio_path is not None and deps.media is not None:
            candidate = batch[0]
            try:
                with tempfile.TemporaryDirectory(prefix="shorts-eval-") as tmp:
                    segment = Path(tmp) / "candidate.wav"
                    deps.media.run(deps.media.ffmpeg_path, [
                        "-v", "error", "-y", "-ss", str(candidate.start_s),
                        "-i", str(audio_path), "-t", str(candidate.duration_s),
                        "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le",
                        str(segment),
                    ], deps.media.ffmpeg_timeout_s)
                    audio = segment.read_bytes()
                if not audio or len(audio) > 10_000_000:
                    raise ValueError("candidate audio is empty or exceeds inline limit")
                timed = f"Candidate source range: {candidate.start_s:.2f}-{candidate.end_s:.2f}s\n"
                timed += "\n".join(
                    f"[{s.start:.2f}-{s.end:.2f}] {s.text}"
                    for s in (transcript.segments if transcript else [])
                    if s.end > candidate.start_s and s.start < candidate.end_s
                )[:24000]
                outcome = evaluate_batch(
                    batch, req, provider, provider_model=deps.settings.ai_model,
                    max_retries=deps.settings.ai_max_retries, context_text=visual_context,
                    audio=audio, timed_transcript=timed,
                )
                audio_used = not outcome.failures
                if not audio_used:
                    outcome = None
            except (OSError, ValueError, RuntimeError) as exc:
                log.warning("candidate audio evaluation unavailable: %s", type(exc).__name__)

        if outcome is not None:
            pass
        elif router is not None:
            from ..ai.routed_evaluation import evaluate_batch_routed

            try:
                outcome = evaluate_batch_routed(
                    batch, req, router,
                    max_retries=deps.settings.ai_max_retries,
                    context_text=visual_context,
                )
            except Exception:  # noqa: BLE001
                outcome = evaluate_batch(
                    batch, req, provider,
                    provider_model=deps.settings.ai_model,
                    max_retries=deps.settings.ai_max_retries,
                    context_text=visual_context,
                )
        else:
            outcome = evaluate_batch(
                batch, req, provider,
                provider_model=deps.settings.ai_model,
                max_retries=deps.settings.ai_max_retries,
                context_text=visual_context,
            )
        return batch, outcome, audio_used

    def _persist_batch_outcome(batch: list[Any], outcome: Any, audio_used: bool) -> None:
        nonlocal evaluated, failures, total_prompt_chars
        ai_status = (
            "succeeded" if not outcome.failures
            else ("partial" if outcome.evaluations else "failed"))
        deps.ai_jobs.record(
            run_id=run_id,
            provider=outcome.metadata["provider"],
            model=outcome.metadata["model"],
            prompt_id=outcome.metadata["prompt_id"],
            prompt_version=outcome.metadata["prompt_version"],
            candidate_ids=[c.candidate_id for c in batch],
            status=ai_status,
            attempts=outcome.attempts,
            prompt_chars=outcome.prompt_chars_sent,
            error=next(iter(outcome.failures.values()), None)
                    if outcome.failures else None,
        )
        total_prompt_chars += outcome.prompt_chars_sent
        for cid, ev in outcome.evaluations.items():
            c = next((x for x in cands if x.candidate_id == cid), None)
            if c is None:
                continue
            c.ai_evaluation = ground_type_evidence(
                ev.model_dump(), c.text, visual_context.get(cid, ""))
            c.ai_evaluation["evaluation_input"] = (
                "audio_and_transcript" if audio_used else "transcript"
            )
            c.status = "evaluated"
            deps.candidates.update(c)
            evaluated += 1
        for cid, reason in outcome.failures.items():
            c = next((x for x in cands if x.candidate_id == cid), None)
            if c is None:
                continue
            c.status = "proposed"
            c.rejection_reason = f"eval_failed: {reason}"
            deps.candidates.update(c)
            failures += 1

    evaluated = 0
    failures = 0
    total_prompt_chars = 0
    done_cands = 0
    model_rpm = deps.settings.rpm_for_model(deps.settings.ai_provider, deps.settings.ai_model)
    max_workers = max(1, min(len(batches), deps.settings.ai_max_parallel_calls, model_rpm))

    if max_workers > 1 and len(batches) > 1:
        from concurrent.futures import ThreadPoolExecutor, as_completed

        with ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="ai-eval") as pool:
            futures = [pool.submit(_eval_one_batch, b) for b in batches]
            for fut in as_completed(futures):
                _cancelled(queue, job.id)
                batch, outcome, audio_used = fut.result()
                _persist_batch_outcome(batch, outcome, audio_used)
                done_cands += len(batch)
                _report(queue, job.id, "evaluate", done_cands / len(cands))
    else:
        for batch in batches:
            _cancelled(queue, job.id)
            _, outcome, audio_used = _eval_one_batch(batch)
            _persist_batch_outcome(batch, outcome, audio_used)
            done_cands += len(batch)
            _report(queue, job.id, "evaluate", done_cands / len(cands))

    deps.runs.set_counts(run_id, {
        "evaluated": evaluated,
        "eval_failures": failures,
        "prompt_chars_sent": total_prompt_chars,
    })
    _report(queue, job.id, "evaluate", 1.0)
    _chain_after_evaluate(
        queue, run_id, run, job.input.get("pipeline", False), deps)
    queue.complete(job.id, {
        "run_id": run_id, "evaluated": evaluated,
        "failures": failures, "prompt_chars": total_prompt_chars,
    })


def handle_visualize(
    job: Job, queue: JobQueue, deps: CandidateDeps
) -> None:
    """Phase 5 optional stage: deterministic visual signals per candidate.

    Runs ONLY when ``vision_enabled``. Failures are per-candidate and
    non-fatal: a candidate whose analysis raises keeps honest ``None``
    visual signals and the run continues (vision is evidence, never a
    requirement). Completes by chaining to ``score``.
    """
    from ..vision.model import VisionError
    from ..vision.service import run_vision_analysis

    run_id = job.input.get("run_id", "")
    if not run_id:
        queue.fail(job.id, "visualize: run_id missing")
        return
    run = deps.runs.get(run_id)
    if run is None:
        queue.fail(job.id, f"visualize: unknown run {run_id}")
        return
    if deps.media is None or deps.storage is None:
        queue.fail(job.id,
                   "visualize: media/storage deps not wired into worker")
        return
    deps.runs.set_status(run_id, "visualizing")

    source = deps.sources.get(run["source_id"])
    if source is None or not source.sha256:
        queue.fail(job.id, f"visualize: source unavailable {run['source_id']}")
        return

    cands = deps.candidates.list_for_run(
        run_id, statuses=("proposed", "evaluated"))
    cands = [candidate for candidate in cands if candidate.generation_method != "visual_window"]
    scenes = _load_scenes(deps, run["source_id"])
    paths = deps.storage.project_paths(run["project_id"])

    analyzed = 0
    failures = 0
    for i, c in enumerate(cands):
        _cancelled(queue, job.id)
        art_dir = paths.analysis / "vision" / c.candidate_id
        try:
            analysis = run_vision_analysis(
                deps.media,
                video_path=Path(source.storage_path),
                source_id=run["source_id"],
                source_sha256=source.sha256,
                candidate_id=c.candidate_id,
                start_s=c.start_s,
                end_s=c.end_s,
                settings=deps.settings,
                scenes=scenes,
                project_id=run["project_id"],
                job_id=job.id,
                artifact_repo=deps.artifacts,
                analysis_meta={"created_at": c.created_at.isoformat()},
                art_dir=art_dir,
            )
        except (VisionError, ValueError, OSError) as exc:
            # Honest gap: signals stay None, scoring renormalises around
            # them. Logged, counted, never fabricated.
            failures += 1
            log.warning("vision analysis failed for candidate", extra={
                "context": {"candidate": c.candidate_id,
                            "error": str(exc)[:300]}})
            continue
        sig = c.signals or CandidateSignals()
        sig.visual_interest = analysis.signals.visual_interest
        sig.subject_presence = analysis.signals.subject_presence
        sig.face_presence = analysis.signals.face_presence
        sig.motion_score = analysis.signals.motion_score
        sig.subject_count_max = analysis.signals.subject_count_max
        c.signals = sig
        deps.candidates.update(c)
        analyzed += 1
        _report(queue, job.id, "visualize", (i + 1) / max(1, len(cands)))

    deps.runs.set_counts(run_id, {
        "visualized": analyzed,
        "vision_failures": failures,
    })
    _report(queue, job.id, "visualize", 1.0)
    # _next_stage("evaluate") == "score" — visualize always continues to score.
    _chain(queue, run_id, "evaluate", run["project_id"], run["source_id"],
           job.input.get("pipeline", False))
    queue.complete(job.id, {
        "run_id": run_id, "analyzed": analyzed, "failures": failures})


def handle_score(
    job: Job, queue: JobQueue, deps: CandidateDeps
) -> None:
    """Deterministic final score from signals + AI evaluation."""
    run_id = job.input.get("run_id", "")
    if not run_id:
        queue.fail(job.id, "score: run_id missing")
        return
    run = deps.runs.get(run_id)
    if run is None:
        queue.fail(job.id, f"score: unknown run {run_id}")
        return
    deps.runs.set_status(run_id, "scoring")

    cands = deps.candidates.list_for_run(
        run_id, statuses=("proposed", "evaluated"))
    req = ShortRequirements.model_validate(run["requirements"])
    weights = _scoring_weights(deps.settings, req)
    scored = 0
    for c in cands:
        if c.status in ("proposed", "evaluated") and c.final_score is None:
            scoring.score_candidate(c, weights)
            c.status = "scored"
            deps.candidates.update(c)
            scored += 1

    deps.runs.set_counts(run_id, {"scored": scored})
    _report(queue, job.id, "score", 1.0)
    _chain(queue, run_id, "score", run["project_id"],
           run["source_id"], job.input.get("pipeline", False))
    queue.complete(job.id, {"run_id": run_id, "scored": scored})


def handle_rank(
    job: Job, queue: JobQueue, deps: CandidateDeps
) -> None:
    """Rank scored candidates; select top-N requested."""
    run_id = job.input.get("run_id", "")
    if not run_id:
        queue.fail(job.id, "rank: run_id missing")
        return
    run = deps.runs.get(run_id)
    if run is None:
        queue.fail(job.id, f"rank: unknown run {run_id}")
        return
    deps.runs.set_status(run_id, "ranking")

    req = ShortRequirements.model_validate(run["requirements"])
    cands = deps.candidates.list_for_run(run_id)

    # Recheck created/uploaded scenes before ranking; proposals in other
    # projects are not used content and must not empty a fresh discovery run.
    src = deps.sources.get(run["source_id"]) if deps.sources else None
    source_sha256 = (src.sha256 if src else None) or (cands[0].source_sha256 if cands else None)
    existing_scenes = dedup.get_existing_scene_ranges(
        deps.candidates._db,
        source_id=run["source_id"],
        source_sha256=source_sha256,
        current_project_id=run.get("project_id"),
        include_ranked_candidates=False,
    )
    if existing_scenes:
        live_cands = [c for c in cands if c.status not in ("duplicate", "rejected")]
        dedup.suppress_previously_created_candidates(
            live_cands, existing_scenes, threshold=0.40
        )
        for c in live_cands:
            if c.status == "duplicate":
                deps.candidates.update(c)

    result = ranking.rank_candidates(cands, req.count, moment_types=req.moment_types)
    for c in result.ranked:
        deps.candidates.update(c)

    generate_job = queue.latest_jobs_for_source(run["source_id"], ["generate"]).get("generate")
    discovery_fallback = bool(
        generate_job and generate_job.input.get("run_id") == run_id
        and (generate_job.output or {}).get("discovery_fallback")
    ) or any(c.generation_config.get("discovery_fallback") for c in cands)
    deps.runs.set_counts(run_id, {
        "ranked": len(result.ranked),
        "selected": len(result.selected_ids),
        "shortage": result.shortage,
        "reported_shortage": result.reported_shortage,
        "discovery_fallback": discovery_fallback,
    })
    deps.runs.set_status(run_id, "completed")
    _report(queue, job.id, "rank", 1.0)
    queue.complete(job.id, {
        "run_id": run_id,
        "ranked": len(result.ranked),
        "selected": len(result.selected_ids),
        "shortage": result.shortage,
        "reported_shortage": result.reported_shortage,
        "shortage_details": result.details,
    })


# ---------------------------------------------------------------------------
# CandidateRunner
# ---------------------------------------------------------------------------

_HANDLERS: dict[str, Any] = {
    "generate": handle_generate,
    "deduplicate": handle_deduplicate,
    "evaluate": handle_evaluate,
    "visualize": handle_visualize,
    "score": handle_score,
    "rank": handle_rank,
}


class CandidateRunner(PipelineRunner):
    """Injects candidate deps into handlers."""

    def __init__(self, deps: CandidateDeps) -> None:
        self._deps = deps

    @staticmethod
    def handles(job_type: str) -> bool:
        return job_type in _HANDLERS

    async def run(self, job: Job, queue: JobQueue) -> None:
        handler = _HANDLERS.get(job.type)
        if handler is None:
            queue.fail(job.id, f"no handler for job type: {job.type}")
            return
        try:
            _cancelled(queue, job.id)
            await asyncio.to_thread(handler, job, queue, self._deps)
        except JobCancelledError:
            queue.finalize_cancelled(job.id)
        except Exception as exc:  # noqa: BLE001
            log.exception("candidate handler failed", extra={
                "context": {"job_id": job.id, "type": job.type}})
            queue.fail(job.id, f"{type(exc).__name__}: {exc}")


# ---------------------------------------------------------------------------
# Public: kick off a candidate run
# ---------------------------------------------------------------------------


def enqueue_candidate_run(
    queue: JobQueue,
    run_id: str,
    project_id: str,
    source_id: str,
    requirements: ShortRequirements,
) -> Job:
    """Enqueue generate. Later stages chain automatically."""
    key = f"candidate:{run_id}:generate"
    try:
        return queue.enqueue(
            job_type="generate",
            input_data={
                "run_id": run_id,
                "project_id": project_id,
                "source_id": source_id,
                "pipeline": True,
            },
            project_id=project_id,
            source_id=source_id,
            idempotency_key=key,
            max_attempts=PIPELINE_MAX_ATTEMPTS,
        )
    except ValueError as exc:
        log.debug("candidate run already queued: %s", exc)
        existing = queue.latest_jobs_for_source(source_id, list(STAGE_ORDER))
        gen = existing.get("generate")
        if gen is None:
            raise
        return gen
