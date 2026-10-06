"""Phase 4 short render pipeline stages (spec §20).

Six job types chained via idempotency key ``short:{short_id}:{stage}``:

    narrate  →  time  →  tts  →  compose  →  render  →  validate

Each stage is independently retryable, cancellable, and idempotent. A stage
that completes with ``pipeline: true`` enqueues the next stage. The narrate
stage also handles the honest ``narration_preference == "original_audio"``
shortcut (no synthesis, no mix).
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..ai.providers import LLMProvider, make_provider
from ..audio.mix import MixConfig, MixError, compose_audio
from ..candidates.model import Candidate
from ..candidates.requirements import ShortRequirements
from ..config import Settings
from ..db.repos import (
    AiJobRepository,
    ArtifactRepository,
    CandidateRepository,
    CandidateRunRepository,
    ShortRepository,
    SourceVideoRepository,
)
from ..jobs.queue import JobQueue
from ..jobs.runner import JobCancelledError, PipelineRunner
from ..logging_setup import get_logger
from ..media.ffmpeg import FFmpegService
from ..media.hashing import sha256_file, stable_fingerprint
from ..models import Job
from ..narration.generate import (
    NarrationOutcome,
    disabled_narration,
    generate_narration,
)
from ..narration.model import NarrationScript
from ..narration.timing import TimingError, apply_timing
from ..render.vertical import (
    RenderConfig,
    RenderError,
    render_vertical,
    validate_render,
)
from ..storage.layout import StorageLayout
from ..tts.engine import TTSConfig, make_tts
from ..vision.model import ReframingPlan

log = get_logger("pipeline.shorts")

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

SHORT_STAGE_ORDER = (
    "narrate",
    "time",
    "tts",
    "compose",
    "render",
    "validate",
)

SHORT_STAGE_STATUS = {
    "narrate": "narrating",
    "time": "timing",
    "tts": "tts",
    "compose": "composing",
    "render": "rendering",
    "validate": "validating",
}

PIPELINE_MAX_ATTEMPTS = 2

#: Status rank used for reuse guards: no-op if current status >= target rank.
_STATUS_RANK: dict[str, int] = {
    "pending": 0,
    "narrating": 1,
    "timing": 2,
    "tts": 3,
    "composing": 4,
    "rendering": 5,
    "validating": 6,
    "completed": 7,
    "failed": -1,
    "cancelled": -2,
}

#: Artifact kinds registered in the shared artifacts table for reuse-checking.
ARTIFACT_KIND = {
    "tts": "tts-wav",
    "compose": "audio-mix",
    "render": "short-mp4",
}


def _next_stage(stage: str) -> str | None:
    idx = SHORT_STAGE_ORDER.index(stage) if stage in SHORT_STAGE_ORDER else -1
    return SHORT_STAGE_ORDER[idx + 1] if idx < len(SHORT_STAGE_ORDER) - 1 else None


# ---------------------------------------------------------------------------
# Deps
# ---------------------------------------------------------------------------


@dataclass
class ShortDeps:
    sources: SourceVideoRepository
    artifacts: ArtifactRepository
    runs: CandidateRunRepository
    candidates: CandidateRepository
    shorts: ShortRepository
    ai_jobs: AiJobRepository
    storage: StorageLayout
    settings: Settings
    media: FFmpegService


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _cancelled(queue: JobQueue, job_id: str) -> None:
    if queue.is_cancelled(job_id):
        raise JobCancelledError(f"job {job_id} cancelled")


def _short(short_id: str, deps: ShortDeps) -> dict[str, Any]:
    s = deps.shorts.get(short_id)
    if s is None:
        raise ValueError(f"short {short_id} not found")
    return s


def _candidate(candidate_id: str, deps: ShortDeps) -> Candidate:
    c = deps.candidates.get(candidate_id)
    if c is None:
        raise ValueError(f"candidate {candidate_id} not found")
    return c


def _requirements(short: dict[str, Any],
                  deps: ShortDeps) -> ShortRequirements:
    return ShortRequirements.model_validate(short["requirements"])


def _source(source_id: str, deps: ShortDeps) -> dict[str, Any]:
    s = deps.sources.get(source_id)
    if s is None:
        raise ValueError(f"source {source_id} not found")
    return {"id": s.id, "storage_path": s.storage_path,
            "sha256": s.sha256,
            "media_info": s.media_info}


def _has_audio(source: dict[str, Any]) -> bool:
    return bool(source.get("media_info", {}).get("has_audio", False))


def _artifact_for(source_id: str, kind: str, deps: ShortDeps,
                  fingerprint: str | None = None) -> Path | None:
    """Return artifact path only if file exists and fingerprint matches."""
    art = deps.artifacts.latest_for_source(source_id, kind)
    if art is None or not art.storage_path:
        return None
    p = Path(art.storage_path)
    if not p.is_file():
        return None
    if fingerprint is not None and art.meta.get("fingerprint") != fingerprint:
        return None
    return p


def _chain(queue: JobQueue, short: dict[str, Any], stage: str) -> None:
    next_type = _next_stage(stage)
    if next_type is None:
        return
    key = f"short:{short['id']}:{next_type}"
    with contextlib.suppress(ValueError):
        queue.enqueue(
            job_type=next_type,
            input_data={"short_id": short["id"]},
            project_id=short["project_id"],
            idempotency_key=key,
            max_attempts=PIPELINE_MAX_ATTEMPTS,
            source_id=short["source_id"],
        )


# ---------------------------------------------------------------------------
# Stage handlers
# ---------------------------------------------------------------------------


def _h_narrate(job: Job, queue: JobQueue, deps: ShortDeps) -> None:
    short = _short(job.input["short_id"], deps)

    # Reuse guard: outputs already exist.
    if _STATUS_RANK.get(short["status"], -99) >= _STATUS_RANK["narrating"]:
        log.info("narrate stage already done", extra={"context": {"short": short["id"]}})
        queue.complete(job.id, {"short_id": short["id"], "reused": True,
                                 "fingerprint": short.get("narration_fingerprint")})
        _chain(queue, short, "narrate")
        return

    if short["status"] in ("failed", "cancelled"):
        raise ValueError(f"short {short['id']} in terminal state {short['status']}")

    candidate = _candidate(short["candidate_id"], deps)
    reqs = _requirements(short, deps)

    outcome_attempts = 0
    if reqs.narration_preference == "original_audio":
        script = disabled_narration(candidate, reqs)
    else:
        provider: LLMProvider | None = None
        if deps.settings.ai_provider not in ("none", ""):
            provider = make_provider(
                deps.settings.ai_provider,
                model=deps.settings.ai_model,
                base_url=deps.settings.ai_base_url,
                api_key=(
                    deps.settings.ai_api_key.get_secret_value()
                    if deps.settings.ai_api_key else None),
            )
        if provider is None:
            deps.shorts.set_status(short["id"], "failed",
                f"AI provider {deps.settings.ai_provider!r} unavailable")
            queue.complete(job.id, {"status": "failed"})
            return

        outcome: NarrationOutcome = generate_narration(
            candidate, reqs, provider,
            provider_model=deps.settings.ai_model or provider.name,
            max_retries=deps.settings.ai_max_retries,
            words_per_minute=deps.settings.narration_words_per_minute,
            max_words_per_minute=deps.settings.narration_max_words_per_minute,
            segment_gap_s=deps.settings.narration_segment_gap_s,
        )
        outcome_attempts = outcome.attempts
        if outcome.error or outcome.script is None:
            err = outcome.error or "narration produced no script"
            deps.shorts.set_status(short["id"], "failed", err)
            queue.complete(job.id, {"status": "failed", "error": err})
            return
        script = outcome.script

    # Stable narration fingerprint (script_id is internal, exclude it).
    d = script.model_dump(mode="json")
    d.pop("script_id", None)
    fp = stable_fingerprint(d)

    deps.shorts.set_stage_output(
        short["id"],
        narration=script.model_dump(mode="json"),
        narration_fingerprint=fp,
        meta={"attempts": outcome_attempts, "origin": script.origin,
              "provider": script.provider, "model": script.model,
              "prompt_id": getattr(script, "prompt_id", ""),
              "prompt_version": getattr(script, "prompt_version", None)},
    )
    deps.shorts.set_status(short["id"], "narrating")
    queue.complete(job.id, {
        "short_id": short["id"],
        "script_id": script.script_id,
        "origin": script.origin,
        "fingerprint": fp,
    })
    _chain(queue, short, "narrate")


def _h_time(job: Job, queue: JobQueue, deps: ShortDeps) -> None:
    short = _short(job.input["short_id"], deps)

    # Reuse guard.
    if _STATUS_RANK.get(short["status"], -99) >= _STATUS_RANK["timing"]:
        log.info("timing stage already done", extra={"context": {"short": short["id"]}})
        queue.complete(job.id, {"short_id": short["id"], "reused": True})
        _chain(queue, short, "time")
        return

    if short["status"] in ("failed", "cancelled"):
        raise ValueError(f"short {short['id']} in terminal state {short['status']}")

    candidate = _candidate(short["candidate_id"], deps)
    script_dict = short.get("narration")

    if script_dict is None:
        deps.shorts.set_status(short["id"], "failed", "no script from narrate")
        queue.complete(job.id, {"status": "failed"})
        return

    script = NarrationScript.model_validate(script_dict)

    if script.narration_disabled:
        # Nothing to time; jump straight to compose. Status already narrating.
        deps.shorts.set_status(short["id"], "timing")
        queue.complete(job.id, {"short_id": short["id"], "skipped": True})
        _chain(queue, short, "time")
        return

    try:
        timed = apply_timing(
            script,
            words_per_minute=deps.settings.narration_words_per_minute,
            segment_gap_s=deps.settings.narration_segment_gap_s,
            max_words_per_minute=deps.settings.narration_max_words_per_minute,
        )
    except TimingError as exc:
        deps.shorts.set_status(short["id"], "failed", f"time: {exc}")
        queue.complete(job.id, {"status": "failed", "error": str(exc)})
        return

    if timed.estimated_duration_s > candidate.duration_s + 0.05:
        deps.shorts.set_status(
            short["id"], "failed",
            f"time: narration needs {timed.estimated_duration_s:.1f}s "
            f"but window is {candidate.duration_s:.1f}s")
        queue.complete(job.id, {"status": "failed"})
        return

    deps.shorts.set_stage_output(
        short["id"],
        narration=timed.model_dump(mode="json"),
        meta={"timing_wpm": timed.words_per_minute},
    )
    deps.shorts.set_status(short["id"], "timing")
    queue.complete(job.id, {"short_id": short["id"], "timed": True,
                             "wpm": timed.words_per_minute,
                             "est_s": timed.estimated_duration_s})
    _chain(queue, short, "time")


def _h_tts(job: Job, queue: JobQueue, deps: ShortDeps) -> None:
    short = _short(job.input["short_id"], deps)

    # Reuse guard.
    if _STATUS_RANK.get(short["status"], -99) >= _STATUS_RANK["tts"]:
        log.info("tts stage already done", extra={"context": {"short": short["id"]}})
        queue.complete(job.id, {"short_id": short["id"], "reused": True,
                                 "fingerprint": short.get("tts_fingerprint")})
        _chain(queue, short, "tts")
        return

    if short["status"] in ("failed", "cancelled"):
        raise ValueError(f"short {short['id']} in terminal state {short['status']}")

    script_dict = short.get("narration")

    if script_dict is None:
        deps.shorts.set_status(short["id"], "failed", "no script for TTS")
        queue.complete(job.id, {"status": "failed"})
        return

    script = NarrationScript.model_validate(script_dict)

    if script.narration_disabled:
        # Skip TTS entirely; set tts_fingerprint=None to signal no audio.
        deps.shorts.set_stage_output(short["id"],
                                     meta={"tts_skipped": True})
        deps.shorts.set_status(short["id"], "tts")
        queue.complete(job.id, {"short_id": short["id"], "skipped": True})
        _chain(queue, short, "tts")
        return

    tts_adapter = make_tts(deps.settings.tts_provider)
    cfg = TTSConfig(
        provider=deps.settings.tts_provider,
        executable=deps.settings.piper_executable,
        model=deps.settings.piper_model,
        config=deps.settings.piper_config,
        length_scale=deps.settings.piper_length_scale,
        sentence_silence=deps.settings.piper_sentence_silence,
    )
    fp = cfg.fingerprint(script.full_text)

    # Reuse: check artifact meta fingerprint matches.
    existing_art = _artifact_for(
        short["source_id"], ARTIFACT_KIND["tts"], deps, fingerprint=fp)
    if existing_art is not None:
        log.info("TTS reused", extra={"context": {
            "short": short["id"], "path": str(existing_art)}})
        deps.shorts.set_stage_output(
            short["id"], tts_fingerprint=fp,
            meta={"reused_path": str(existing_art),
                  "adapter": tts_adapter.name})
        deps.shorts.set_status(short["id"], "tts")
        queue.complete(job.id, {"short_id": short["id"],
                               "fingerprint": fp, "reused": str(existing_art)})
        _chain(queue, short, "tts")
        return

    paths = deps.storage.project_paths(short["project_id"])
    wav_path = paths.narration / f"tts_{short['id']}.wav"
    try:
        tts_adapter.synthesize(script.full_text, wav_path, cfg)
    except Exception as exc:
        deps.shorts.set_status(short["id"], "failed", f"TTS: {exc}")
        queue.complete(job.id, {"status": "failed", "error": str(exc)})
        return

    checksum = sha256_file(wav_path)
    deps.artifacts.record(
        kind=ARTIFACT_KIND["tts"],
        storage_path=str(wav_path),
        project_id=short["project_id"],
        job_id=job.id,
        checksum_sha256=checksum,
        size_bytes=wav_path.stat().st_size,
        source_id=short["source_id"],
        meta={"fingerprint": fp, "adapter": tts_adapter.name},
    )
    deps.shorts.set_stage_output(
        short["id"], tts_fingerprint=fp,
        meta={"adapter": tts_adapter.name,
              "checksum": checksum[:12]})
    deps.shorts.set_status(short["id"], "tts")
    queue.complete(job.id, {"short_id": short["id"],
                           "fingerprint": fp, "path": str(wav_path)})
    _chain(queue, short, "tts")


def _h_compose(job: Job, queue: JobQueue, deps: ShortDeps) -> None:
    short = _short(job.input["short_id"], deps)

    # Reuse guard.
    if _STATUS_RANK.get(short["status"], -99) >= _STATUS_RANK["composing"]:
        log.info("compose stage already done", extra={"context": {"short": short["id"]}})
        queue.complete(job.id, {"short_id": short["id"], "reused": True,
                                 "fingerprint": short.get("audio_fingerprint")})
        _chain(queue, short, "compose")
        return

    if short["status"] in ("failed", "cancelled"):
        raise ValueError(f"short {short['id']} in terminal state {short['status']}")

    source = _source(short["source_id"], deps)
    candidate = _candidate(short["candidate_id"], deps)
    script_dict = short.get("narration")
    script = (
        NarrationScript.model_validate(script_dict)
        if script_dict else None)

    # Locate TTS WAV if narration is enabled.
    tts_wav: Path | None = None
    if (script is not None
            and not script.narration_disabled
            and short.get("tts_fingerprint")):
        tts_wav = _artifact_for(
            short["source_id"], ARTIFACT_KIND["tts"], deps,
            fingerprint=short["tts_fingerprint"])

    mix_cfg = MixConfig(
        source_volume=deps.settings.source_audio_volume,
        narration_volume=deps.settings.narration_audio_volume,
    )
    fp = stable_fingerprint({
        "source_sha256": source["sha256"],
        "range": [candidate.start_s, candidate.end_s],
        "tts_fingerprint": short.get("tts_fingerprint"),
        "mix_cfg": dataclasses.asdict(mix_cfg),
    })

    # Silent branch: no source audio AND no narration WAV. audio_fingerprint
    # stays NULL — render gets no audio input, validate expects no audio.
    if tts_wav is None and not _has_audio(source):
        deps.shorts.set_stage_output(
            short["id"],
            meta={"silent": True, "silent_fingerprint": fp})
        deps.shorts.set_status(short["id"], "composing")
        queue.complete(job.id, {"short_id": short["id"],
                               "fingerprint": fp, "silent": True})
        _chain(queue, short, "compose")
        return

    # Reuse: check artifact meta fingerprint matches.
    existing_art = _artifact_for(
        short["source_id"], ARTIFACT_KIND["compose"], deps, fingerprint=fp)
    if existing_art is not None:
        log.info("audio mix reused", extra={"context": {"short": short["id"]}})
        deps.shorts.set_stage_output(
            short["id"], audio_fingerprint=fp,
            meta={"reused_path": str(existing_art)})
        deps.shorts.set_status(short["id"], "composing")
        queue.complete(job.id, {"short_id": short["id"],
                               "fingerprint": fp, "reused": str(existing_art)})
        _chain(queue, short, "compose")
        return

    paths = deps.storage.project_paths(short["project_id"])
    out_path = paths.narration / f"mix_{short['id']}.wav"
    try:
        compose_audio(
            deps.media,
            source_path=Path(source["storage_path"]),
            start_s=candidate.start_s,
            end_s=candidate.end_s,
            source_has_audio=_has_audio(source),
            narration_wav=tts_wav,
            out_path=out_path,
            cfg=mix_cfg,
        )
    except MixError as exc:
        deps.shorts.set_status(short["id"], "failed", f"compose: {exc}")
        queue.complete(job.id, {"status": "failed", "error": str(exc)})
        return

    checksum = sha256_file(out_path)
    deps.artifacts.record(
        kind=ARTIFACT_KIND["compose"],
        storage_path=str(out_path),
        project_id=short["project_id"],
        job_id=job.id,
        checksum_sha256=checksum,
        size_bytes=out_path.stat().st_size,
        source_id=short["source_id"],
        meta={"fingerprint": fp},
    )
    deps.shorts.set_stage_output(
        short["id"], audio_fingerprint=fp,
        meta={"checksum": checksum[:12]})
    deps.shorts.set_status(short["id"], "composing")
    queue.complete(job.id, {"short_id": short["id"],
                           "fingerprint": fp, "path": str(out_path)})
    _chain(queue, short, "compose")


def _smart_plan(
    job: Job,
    short: dict[str, Any],
    candidate: Candidate,
    source: dict[str, Any],
    deps: ShortDeps,
) -> tuple[ReframingPlan | None, dict[str, Any]]:
    """Phase 5 smart framing: find this candidate's vision analysis and
    build (or reuse) a subject-aware reframing plan.

    ANY problem — missing analysis, corrupt artifact, unknown source
    dimensions, unbuildable/invalid plan — degrades to the exact Phase 4
    centered render (``plan=None``, render fingerprint unchanged). The
    second tuple element is honest meta recorded on the short.
    """
    from ..media.scenes import ScenesDocument
    from ..vision.model import ReframingPlanError, ReframingUnavailable, VisionAnalysis
    from ..vision.reframing import ReframingConfig
    from ..vision.service import build_reframing_plan

    s = deps.settings
    cfg = ReframingConfig(
        max_center_velocity=s.reframing_max_center_velocity,
        ema_alpha=s.reframing_ema_alpha,
        min_track_frames=s.reframing_min_track_frames,
    )
    analysis: VisionAnalysis | None = None
    for art in deps.artifacts.list_for_source(short["source_id"]):
        if art.kind != "vision-analysis":
            continue
        if art.meta.get("candidate_id") != candidate.candidate_id:
            continue
        if not art.storage_path or not Path(art.storage_path).is_file():
            continue
        try:
            analysis = VisionAnalysis.model_validate(
                json.loads(Path(art.storage_path).read_text()))
            break
        except Exception:  # noqa: BLE001 — corrupt artifact → fallback
            continue
    if analysis is None:
        return None, {"framing": "centered-fallback",
                      "framing_reason": "no vision analysis for candidate"}

    video = (source.get("media_info") or {}).get("video") or {}
    sw, sh = video.get("width"), video.get("height")
    if not sw or not sh:
        return None, {"framing": "centered-fallback",
                      "framing_reason": "source dimensions unknown"}

    scenes: ScenesDocument | None = None
    s_art = deps.artifacts.latest_for_source(short["source_id"], "scene-list")
    if s_art is not None and s_art.storage_path and Path(
            s_art.storage_path).is_file():
        try:
            scenes = ScenesDocument.model_validate(
                json.loads(Path(s_art.storage_path).read_text()))
        except Exception:  # noqa: BLE001 — scenes optional for the plan
            scenes = None

    paths = deps.storage.project_paths(short["project_id"])
    try:
        plan = build_reframing_plan(
            analysis,
            source_width=sw,
            source_height=sh,
            output_width=s.render_width,
            output_height=s.render_height,
            scenes=scenes,
            cfg=cfg,
            project_id=short["project_id"],
            job_id=job.id,
            source_id=short["source_id"],
            source_sha256=source["sha256"],
            artifact_repo=deps.artifacts,
            plan_dir=paths.analysis / "vision" / candidate.candidate_id,
        )
    except (ReframingUnavailable, ReframingPlanError, ValueError,
            OSError) as exc:
        return None, {"framing": "centered-fallback",
                      "framing_reason": f"plan build failed: {exc}"}
    if plan is None:
        return None, {"framing": "centered-fallback",
                      "framing_reason": "no track eligible for reframing"}
    return plan, {"framing": "smart", "plan_fingerprint": plan.fingerprint}


def _h_render(job: Job, queue: JobQueue, deps: ShortDeps) -> None:
    short = _short(job.input["short_id"], deps)

    # Reuse guard.
    if _STATUS_RANK.get(short["status"], -99) >= _STATUS_RANK["rendering"]:
        log.info("render stage already done", extra={"context": {"short": short["id"]}})
        queue.complete(job.id, {"short_id": short["id"], "reused": True,
                                 "fingerprint": short.get("render_fingerprint"),
                                 "path": short.get("output_path")})
        _chain(queue, short, "render")
        return

    if short["status"] in ("failed", "cancelled"):
        raise ValueError(f"short {short['id']} in terminal state {short['status']}")

    source = _source(short["source_id"], deps)
    candidate = _candidate(short["candidate_id"], deps)

    # Locate composed mix WAV.
    mix_wav: Path | None = None
    if short.get("audio_fingerprint"):
        mix_wav = _artifact_for(
            short["source_id"], ARTIFACT_KIND["compose"], deps,
            fingerprint=short["audio_fingerprint"])

    render_cfg = RenderConfig(
        width=deps.settings.render_width,
        height=deps.settings.render_height,
        fps=deps.settings.render_fps,
        encoder=deps.settings.render_encoder,
        crf=deps.settings.render_crf,
        preset=deps.settings.render_preset,
        audio_bitrate=deps.settings.render_audio_bitrate,
        gblur_sigma=deps.settings.render_gblur_sigma,
    )
    # Phase 5: smart framing (opt-in). Any problem falls back to centered.
    plan: ReframingPlan | None = None
    framing_meta: dict[str, Any] = {}
    if deps.settings.render_framing == "smart":
        plan, framing_meta = _smart_plan(job, short, candidate, source, deps)

    # Full fingerprint covers render config + audio mix + source + range.
    # The plan fingerprint is added ONLY when a valid plan is used, so
    # centered renders (Phase 4, or smart-without-plan fallback — identical
    # output) keep bit-identical fingerprints and reuse across modes.
    fp_payload: dict[str, Any] = {
        "render": render_cfg.fingerprint(),
        "audio_fingerprint": short.get("audio_fingerprint"),
        "source_sha256": source["sha256"],
        "range": [candidate.start_s, candidate.end_s],
    }
    if plan is not None:
        fp_payload["reframing"] = plan.fingerprint
    fp = stable_fingerprint(fp_payload)

    # Reuse: check artifact meta fingerprint matches.
    existing_art = _artifact_for(
        short["source_id"], ARTIFACT_KIND["render"], deps, fingerprint=fp)
    if existing_art is not None:
        log.info("short MP4 reused", extra={"context": {"short": short["id"]}})
        deps.shorts.set_stage_output(
            short["id"], render_fingerprint=fp,
            output_path=str(existing_art),
            meta={"reused_path": str(existing_art), **framing_meta})
        deps.shorts.set_status(short["id"], "rendering")
        queue.complete(job.id, {"short_id": short["id"],
                               "fingerprint": fp, "reused": str(existing_art)})
        _chain(queue, short, "render")
        return

    paths = deps.storage.project_paths(short["project_id"])
    out_path = paths.renders / f"short_{short['id']}.mp4"
    try:
        render_vertical(
            deps.media,
            source_path=Path(source["storage_path"]),
            start_s=candidate.start_s,
            end_s=candidate.end_s,
            audio_wav=mix_wav,
            out_path=out_path,
            cfg=render_cfg,
            plan=plan,
        )
    except RenderError as exc:
        deps.shorts.set_status(short["id"], "failed", f"render: {exc}")
        queue.complete(job.id, {"status": "failed", "error": str(exc)})
        return

    checksum = sha256_file(out_path)
    deps.artifacts.record(
        kind=ARTIFACT_KIND["render"],
        storage_path=str(out_path),
        project_id=short["project_id"],
        job_id=job.id,
        checksum_sha256=checksum,
        size_bytes=out_path.stat().st_size,
        source_id=short["source_id"],
        meta={"fingerprint": fp, "checksum": checksum[:12], **framing_meta},
    )
    deps.shorts.set_stage_output(
        short["id"], render_fingerprint=fp, output_path=str(out_path),
        meta={"checksum": checksum[:12], **framing_meta})
    deps.shorts.set_status(short["id"], "rendering")
    queue.complete(job.id, {"short_id": short["id"],
                           "fingerprint": fp, "path": str(out_path)})
    _chain(queue, short, "render")


def _h_validate(job: Job, queue: JobQueue, deps: ShortDeps) -> None:
    short = _short(job.input["short_id"], deps)

    # Reuse guard: completed means validate already succeeded.
    if short["status"] == "completed":
        log.info("validate stage already done", extra={"context": {"short": short["id"]}})
        queue.complete(job.id, {"short_id": short["id"], "reused": True})
        return

    if short["status"] in ("failed", "cancelled"):
        raise ValueError(f"short {short['id']} in terminal state {short['status']}")

    # Advance to validating if we're still at rendering (normal flow).
    if short["status"] == "rendering":
        deps.shorts.set_status(short["id"], "validating")

    candidate = _candidate(short["candidate_id"], deps)

    if not short.get("output_path"):
        deps.shorts.set_status(short["id"], "failed", "no output path from render")
        queue.complete(job.id, {"status": "failed"})
        return

    out_path = Path(short["output_path"])
    if not out_path.is_file():
        deps.shorts.set_status(short["id"], "failed",
                              f"output missing: {out_path}")
        queue.complete(job.id, {"status": "failed"})
        return

    render_cfg = RenderConfig(
        width=deps.settings.render_width,
        height=deps.settings.render_height,
        fps=deps.settings.render_fps,
        encoder=deps.settings.render_encoder,
        crf=deps.settings.render_crf,
        preset=deps.settings.render_preset,
        audio_bitrate=deps.settings.render_audio_bitrate,
        gblur_sigma=deps.settings.render_gblur_sigma,
    )
    # expect_audio when an audio mix artifact exists; NULL audio_fingerprint
    # (silent branch) means no audio track was produced.
    meta = short.get("meta") or {}
    expect_audio = (
        bool(short.get("audio_fingerprint"))
        and not meta.get("silent")
    )
    try:
        info = validate_render(
            deps.media,
            path=out_path,
            cfg=render_cfg,
            expected_duration_s=candidate.duration_s,
            expect_audio=expect_audio,
        )
    except RenderError as exc:
        deps.shorts.set_status(short["id"], "failed", f"validation: {exc}")
        queue.complete(job.id, {"status": "failed", "error": str(exc)})
        return

    v = info.video
    if v is None:  # unreachable: validate_render raises on missing video
        raise RenderError("no video stream in validated output")
    deps.shorts.set_stage_output(
        short["id"],
        meta={
            "validation": {
                "codec": v.codec,
                "dimensions": f"{v.width}x{v.height}",
                "fps": v.frame_rate,
                "duration_s": info.duration_s,
                "audio_codec": info.audio.codec if info.audio else None,
            }
        },
    )
    deps.shorts.set_status(short["id"], "completed")
    queue.complete(job.id, {
        "short_id": short["id"],
        "validated": True,
        "duration_s": info.duration_s,
        "dimensions": f"{v.width}x{v.height}",
    })


# ---------------------------------------------------------------------------
# Dispatch table
# ---------------------------------------------------------------------------

_HANDLERS: dict[str, Callable[[Job, JobQueue, ShortDeps], None]] = {
    "narrate": _h_narrate,
    "time": _h_time,
    "tts": _h_tts,
    "compose": _h_compose,
    "render": _h_render,
    "validate": _h_validate,
}


# ---------------------------------------------------------------------------
# ShortRunner
# ---------------------------------------------------------------------------


class ShortRunner(PipelineRunner):
    def __init__(self, deps: ShortDeps) -> None:
        self._deps = deps

    async def run(self, job: Job, queue: JobQueue) -> None:
        handler = _HANDLERS.get(job.type)
        if handler is None:
            queue.fail(job.id, f"no handler for {job.type!r}")
            return
        try:
            _cancelled(queue, job.id)
            await asyncio.to_thread(handler, job, queue, self._deps)
        except JobCancelledError:
            queue.finalize_cancelled(job.id)
        except Exception as exc:  # noqa: BLE001
            log.exception("short handler failed", extra={
                "context": {"job_id": job.id, "type": job.type}})
            queue.fail(job.id, f"{type(exc).__name__}: {exc}")


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def enqueue_short(
    queue: JobQueue,
    short: dict[str, Any],
) -> Job:
    """Enqueue the narrate stage for an already-persisted short row."""
    key = f"short:{short['id']}:narrate"
    return queue.enqueue(
        job_type="narrate",
        input_data={"short_id": short["id"]},
        project_id=short["project_id"],
        idempotency_key=key,
        max_attempts=PIPELINE_MAX_ATTEMPTS,
        source_id=short["source_id"],
    )
