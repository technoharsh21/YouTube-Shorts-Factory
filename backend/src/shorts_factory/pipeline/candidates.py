"""Phase 3 candidate engine pipeline stages (spec §20).

Five job types chained via idempotency key ``candidate:{run_id}:{stage}``:

    generate  →  deduplicate  →  evaluate  →  score  →  rank

Each stage is independently retryable, cancellable, and idempotent.
A stage that completes with ``pipeline: true`` enqueues the next stage.
Restarting the worker resumes from the first incomplete stage per run.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..candidates import chunking, dedup, ranking, scoring, signals, windows
from ..candidates.model import Candidate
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
from ..media.scenes import ScenesDocument
from ..media.transcript import TranscriptDocument
from ..models import Job

log = get_logger("pipeline.candidates")

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

STAGE_ORDER = ("generate", "deduplicate", "evaluate", "score", "rank")
#: Public alias (disambiguates from analysis STAGE_ORDER at import sites).
CANDIDATE_STAGE_ORDER = STAGE_ORDER

STAGE_WEIGHT = {
    "generate": 0.20,
    "deduplicate": 0.10,
    "evaluate": 0.50,
    "score": 0.10,
    "rank": 0.10,
}

PIPELINE_MAX_ATTEMPTS = 2

CANDIDATE_RUN_STATUS = {
    "generate": "generating",
    "deduplicate": "deduplicating",
    "evaluate": "evaluating",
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
) -> None:
    if not pipeline:
        return
    next_type = _next_stage(stage)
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


def _window_config(s: Settings) -> windows.WindowConfig:
    return windows.WindowConfig(
        target_duration_s=s.candidate_target_duration_s,
        min_duration_s=s.candidate_min_duration_s,
        max_duration_s=s.candidate_max_duration_s,
        overlap_s=s.candidate_overlap_s,
        context_padding_s=s.candidate_context_padding_s,
        scene_snap_s=s.candidate_scene_snap_s,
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


def _scoring_weights(s: Settings) -> scoring.ScoringWeights:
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
        generation_method="transcript_window",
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

    req = ShortRequirements.model_validate(run["requirements"])
    wcfg = _window_config(deps.settings)
    wins = windows.generate_windows(transcript, scenes, wcfg)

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
        pre_reason = signals.prefilter(sig, req)
        cand = _build_candidate(w, idx, run_id, run["project_id"],
                                run["source_id"], run["source_sha256"],
                                analysis_versions, wcfg)
        cand.signals = sig
        if pre_reason:
            cand.status = "rejected"
            cand.rejection_reason = pre_reason
        candidates.append(cand)

    deps.candidates.insert_many(candidates)
    deps.runs.set_counts(run_id, {
        "generated": len(candidates),
        "prefilter_rejected": sum(
            1 for c in candidates if c.status == "rejected"),
    })
    _report(queue, job.id, "generate", 1.0)
    _chain(queue, run_id, "generate", run["project_id"],
           run["source_id"], pipeline)
    queue.complete(job.id, {
        "run_id": run_id,
        "generated": len(candidates),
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
    """Batch AI evaluation of deduplicated candidates."""
    from ..ai.evaluation import evaluate_batch
    from ..ai.providers import make_provider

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
    cands = [c for c in cands if c.status == "proposed"]
    if not cands:
        log.info("evaluate: no candidates to evaluate", extra={
            "context": {"run_id": run_id}})
        deps.runs.set_counts(run_id, {"evaluated": 0, "eval_failures": 0})
        _report(queue, job.id, "evaluate", 1.0)
        _chain(queue, run_id, "evaluate", run["project_id"],
               run["source_id"], job.input.get("pipeline", False))
        queue.complete(job.id, {"run_id": run_id, "evaluated": 0})
        return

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
        _chain(queue, run_id, "evaluate", run["project_id"],
               run["source_id"], job.input.get("pipeline", False))
        queue.complete(job.id, {
            "run_id": run_id, "evaluated": 0,
            "unevaluated": len(cands), "provider": "none",
        })
        return

    # Batch candidates (one evaluation call covers multiple candidates)
    batch_size = deps.settings.ai_eval_batch_size
    evaluated = 0
    failures = 0
    total_prompt_chars = 0
    for i in range(0, len(cands), batch_size):
        batch = cands[i:i + batch_size]
        outcome = evaluate_batch(
            batch, req, provider,
            provider_model=deps.settings.ai_model,
            max_retries=deps.settings.ai_max_retries,
        )
        # Record AI job provenance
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
            c.ai_evaluation = ev.model_dump()
            c.status = "evaluated"
            deps.candidates.update(c)
            evaluated += 1
        for cid, reason in outcome.failures.items():
            c = next((x for x in cands if x.candidate_id == cid), None)
            if c is None:
                continue
            c.status = "rejected"
            c.rejection_reason = f"eval_failed: {reason}"
            deps.candidates.update(c)
            failures += 1
        _report(queue, job.id, "evaluate",
                 (i + len(batch)) / len(cands))

    deps.runs.set_counts(run_id, {
        "evaluated": evaluated,
        "eval_failures": failures,
        "prompt_chars_sent": total_prompt_chars,
    })
    _report(queue, job.id, "evaluate", 1.0)
    _chain(queue, run_id, "evaluate", run["project_id"],
           run["source_id"], job.input.get("pipeline", False))
    queue.complete(job.id, {
        "run_id": run_id, "evaluated": evaluated,
        "failures": failures, "prompt_chars": total_prompt_chars,
    })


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
    weights = _scoring_weights(deps.settings)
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
    result = ranking.rank_candidates(cands, req.count)
    for c in result.ranked:
        deps.candidates.update(c)

    deps.runs.set_counts(run_id, {
        "ranked": len(result.ranked),
        "selected": len(result.selected_ids),
        "shortage": result.shortage,
        "reported_shortage": result.reported_shortage,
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
