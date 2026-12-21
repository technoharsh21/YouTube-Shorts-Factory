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
import re
import tempfile
import wave
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..ai.metadata import (
    MetadataGenerationError,
    draft_to_meta,
    generate_metadata,
)
from ..ai.providers import GeminiProvider, LLMProvider, make_provider
from ..audio.mix import MixConfig, MixError, compose_audio
from ..candidates.model import Candidate
from ..candidates.requirements import (
    ShortRequirements,
    kept_intervals_for_cuts,
    normalize_timeline_cuts,
)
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
    disabled_narration,
    generate_narration,
    gujarati_word_rates,
    hindi_word_rates,
    recap_word_rates,
    viral_hook_word_rates,
)
from ..narration.model import NarrationScript, count_words
from ..narration.timing import TimingError, apply_timing
from ..render.vertical import (
    RenderError,
    render_vertical,
    validate_render,
)
from ..review.model import initial_review
from ..storage.layout import StorageLayout
from ..subtitles.model import CaptionError
from ..subtitles.service import captions_meta, ensure_captions
from ..thumbnails.extract import ThumbnailError
from ..thumbnails.service import ensure_thumbnail, thumbnail_meta
from ..tts.engine import TTSConfig, make_tts, script_tts_fingerprint
from ..vision.model import ReframingPlan

log = get_logger("pipeline.shorts")

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

SHORT_STAGE_ORDER = (
    "direct",
    "narrate",
    "time",
    "tts",
    "compose",
    "render",
    "validate",
)

#: Everything the ShortRunner dispatches: the six fixed stages PLUS the
#: optional sidecars (``caption``, ``thumbnail``, ``metadata``). Sidecars
#: are NOT part of the status machine or ``SHORT_STAGE_ORDER`` — they attach
#: artifacts to a short without inventing a Shorts status (the shorts.status
#: CHECK constraint is untouched), exactly like ``visualize`` in Phase 5.
SHORT_JOB_TYPES = (*SHORT_STAGE_ORDER, "caption", "thumbnail", "metadata")

SHORT_STAGE_STATUS = {
    "direct": "directing",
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
    "directing": 1,
    "narrating": 2,
    "timing": 3,
    "tts": 4,
    "composing": 5,
    "rendering": 6,
    "validating": 7,
    "completed": 8,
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
    # Optional handle for the batch-progress sync (ShortRunner._sync_batch).
    # Tests that never touch batches may omit it.
    db: Any = None
    templates: Any = None

    def get_templates(self) -> Any | None:
        if self.templates is not None:
            return self.templates
        if self.db is not None:
            from ..db.repos import BackgroundTemplateRepository

            return BackgroundTemplateRepository(self.db)
        return None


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


def _short_candidate(short: dict[str, Any], deps: ShortDeps) -> Candidate:
    candidate = _candidate(short["candidate_id"], deps)
    return _apply_boundary_refinement(candidate, short)


def _apply_boundary_refinement(candidate: Candidate, short: dict[str, Any]) -> Candidate:
    refinement = (short.get("meta") or {}).get("boundary_refinement") or {}
    if (refinement.get("status") != "refined"
            or refinement.get("candidate_id") != candidate.candidate_id):
        return candidate
    try:
        values = candidate.model_dump()
        values.update({
            "start_s": refinement["start_s"], "end_s": refinement["end_s"],
            "duration_s": refinement["end_s"] - refinement["start_s"],
            "transcript_segment_ids": refinement["segment_ids"], "text": refinement["text"],
        })
        return Candidate.model_validate(values)
    except (KeyError, TypeError, ValueError):
        return candidate


def _requirements(short: dict[str, Any], deps: ShortDeps) -> ShortRequirements:
    return ShortRequirements.model_validate(short["requirements"])


def _effective_deps(short: dict[str, Any], deps: ShortDeps) -> ShortDeps:
    """Deps with the short's stored generation config applied to settings.

    The Generate Short configuration form persists a ``GenerationConfig``
    inside the short's requirements. Every stage re-derives its deps from
    the short through this helper, so director/narration/TTS/mix/caption/
    render choices flow through the exact settings paths they already
    honor — no parallel config mechanism. Shorts without a stored config
    keep the process-wide settings untouched (byte-identical behavior).
    """
    from ..generation import generation_from_requirements

    cfg = generation_from_requirements(short.get("requirements"))
    if cfg is None:
        return deps
    return dataclasses.replace(deps, settings=cfg.apply_to(deps.settings))


def _generation_config(short: dict[str, Any]) -> dict[str, Any]:
    """Extract GenerationConfig dict from a short row.

    The API persists generation choices inside ``short["requirements"]["generation"]``.
    Falls back to ``short["meta"]["generation_config"]`` or empty dict.
    """
    reqs = short.get("requirements") or {}
    gen = reqs.get("generation")
    if isinstance(gen, dict) and gen:
        return gen
    short_meta = short.get("meta") or {}
    gen_meta = short_meta.get("generation_config")
    if isinstance(gen_meta, dict) and gen_meta:
        return gen_meta
    return {}


def _source(source_id: str, deps: ShortDeps) -> dict[str, Any]:
    s = deps.sources.get(source_id)
    if s is None:
        raise ValueError(f"source {source_id} not found")
    return {
        "id": s.id,
        "filename": s.filename,
        "storage_path": s.storage_path,
        "sha256": s.sha256,
        "media_info": s.media_info,
    }


def _playback_speed(short: dict[str, Any]) -> float:
    """The source-video clock shared by render, validation and captions."""
    config = _generation_config(short)
    requirements = short.get("requirements") or {}
    script = short.get("narration") or {}
    original = (
        requirements.get("narration_preference") == "original_audio"
        or config.get("narration_preference") == "original_audio"
        or script.get("narration_disabled", False)
    )
    if original and config.get("anti_copyright_shield", True):
        return float(config.get("video_speed") or config.get("speed") or 1.03)
    return 1.0


def _has_audio(source: dict[str, Any]) -> bool:
    return bool(source.get("media_info", {}).get("has_audio", False))


def _artifact_for(
    source_id: str, kind: str, deps: ShortDeps, fingerprint: str | None = None
) -> Path | None:
    """Return artifact path only if file exists and fingerprint matches.

    With a fingerprint, ANY matching artifact qualifies (newest first) —
    per-short generation configs legitimately produce SEVERAL mixes/renders
    for one source, and the newest artifact may belong to a different
    config. Without one, the newest artifact is the answer (legacy reuse).
    """
    arts = (
        [deps.artifacts.latest_for_source(source_id, kind)]
        if fingerprint is None
        else list(reversed(deps.artifacts.list_for_source(source_id, kind)))
    )
    for art in arts:
        if art is None or not art.storage_path:
            continue
        p = Path(art.storage_path)
        if not p.is_file():
            continue
        if fingerprint is not None and art.meta.get("fingerprint") != fingerprint:
            continue
        return p
    return None


def _is_recap_short(short: dict[str, Any], candidate: Candidate) -> bool:
    short_meta = short.get("meta") or {}
    gen_cfg = _generation_config(short)
    return bool(
        candidate.generation_method == "episode_recap"
        or gen_cfg.get("preset") in ("episode_recap", "anime_recap")
        or gen_cfg.get("production_style") in ("anime_recap", "story_explainer")
        or short_meta.get("preset") in ("episode_recap", "anime_recap")
        or short_meta.get("production_style") in ("anime_recap", "story_explainer")
        or short_meta.get("generation_method") == "episode_recap"
    )


def _max_available_duration_s(
    short: dict[str, Any], candidate: Candidate, deps: ShortDeps
) -> float:
    """Maximum video duration available from source media (capped at candidate + 5s)."""
    max_avail_s = candidate.duration_s + 5.0
    source_repo = getattr(deps, "sources", None)
    if source_repo and hasattr(source_repo, "get"):
        src_rec = source_repo.get(short.get("source_id", ""))
        src_dur = getattr(src_rec, "duration_s", None)
        if src_dur is None and isinstance(src_rec, dict):
            src_dur = src_rec.get("duration_s")
        if src_dur:
            rem_source = float(src_dur) - candidate.start_s
            if rem_source > 0:
                max_avail_s = min(rem_source, candidate.duration_s + 5.0)
    return max_avail_s


def _get_effective_recap_duration(
    short: dict[str, Any], candidate: Candidate, deps: ShortDeps
) -> float:
    """Adapt the Short duration to the real narration audio + 0.4s buffer when narration exists.

    - When voiceover narration exists (TTS audio): adapts video length to the real narration
      duration + 0.4s buffer, eliminating dead background video running after narration completes,
      while allowing speech to finish within source media bounds.
    - When un-narrated (original audio only or no TTS): preserves full candidate scene duration.
    """
    tts_dur_s: float | None = None
    if short.get("tts_fingerprint"):
        tts_art = _artifact_for(
            short["source_id"], ARTIFACT_KIND["tts"], deps, fingerprint=short["tts_fingerprint"]
        )
        if tts_art is not None and tts_art.is_file():
            try:
                with wave.open(str(tts_art), "rb") as _w:
                    tts_dur_s = _w.getnframes() / float(_w.getframerate())
            except Exception:
                tts_dur_s = None

    max_avail_s = _max_available_duration_s(short, candidate, deps)

    if tts_dur_s is not None and tts_dur_s > 0:
        needed_narration_s = round(tts_dur_s + 0.4, 3)
        return min(max_avail_s, needed_narration_s)

    return candidate.duration_s


def _candidate_visual_scenes(candidate: Candidate, deps: ShortDeps) -> list[dict[str, Any]]:
    """Load source-verified VLM scene summaries overlapping this candidate."""
    artifact = deps.artifacts.latest_for_source(candidate.source_id, "vlm-scene-index")
    if not artifact or not artifact.storage_path or not Path(artifact.storage_path).is_file():
        return []
    try:
        from ..vlm.scene_indexer import VLMSceneIndexDocument

        doc = VLMSceneIndexDocument.model_validate_json(
            Path(artifact.storage_path).read_text(encoding="utf-8")
        )
        if doc.source_sha256 != candidate.source_sha256 or doc.model == "fallback":
            return []
        return [
            {
                "start_s": scene.start_s,
                "end_s": scene.end_s,
                "visual_summary": scene.visual_summary,
                "characters": scene.characters,
                "visual_mood": scene.visual_mood,
            }
            for scene in doc.find_scenes_covering(candidate.start_s, candidate.end_s)
            if scene.visual_summary
        ]
    except Exception as exc:  # noqa: BLE001 — transcript-only fallback is intentional
        log.warning("candidate narration visual context unavailable: %s", type(exc).__name__)
        return []


def _after_tts(deps: ShortDeps) -> str | None:
    """Sidecar that sits INSIDE the chain after ``tts`` when enabled:
    captions need the synthesized narration audio (and transcript) to produce
    precise word-aligned sidecars before ``compose`` and ``render``."""
    # Profile-aware: a named preset (captioned_shorts) chains the caption
    # sidecar even when the legacy captions_enabled flag is off.
    from ..render.profile import profile_from_settings

    return "caption" if profile_from_settings(deps.settings).caption_profile.enabled else None


def _chain(
    queue: JobQueue,
    short: dict[str, Any],
    stage: str,
    next_stage: str | None = None,
) -> None:
    """Enqueue the next job in the chain.

    ``next_stage`` overrides the fixed order — used by the Phase 6 sidecars
    (``time`` → ``caption`` → ``tts`` when captions are enabled) so an
    optional job can sit inside the chain without becoming a status.
    """
    next_type = next_stage if next_stage is not None else _next_stage(stage)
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


def _h_direct(job: Job, queue: JobQueue, deps: ShortDeps) -> None:
    """AI Director: produce editorial DirectorPlan before narration.

    Phase AI Director: Uses AIRouter for provider selection. Falls back to a
    default single-shot plan when ai_director_enabled=false.
    """
    short = _short(job.input["short_id"], deps)
    deps = _effective_deps(short, deps)

    # Reuse guard
    if _STATUS_RANK.get(short["status"], -99) >= _STATUS_RANK["directing"]:
        log.info("direct stage already done", extra={"context": {"short": short["id"]}})
        queue.complete(job.id, {"short_id": short["id"], "reused": True})
        _chain(queue, short, "direct")
        return

    if short["status"] in ("failed", "cancelled"):
        raise ValueError(f"short {short['id']} in terminal state {short['status']}")

    # Content reuse: a retry re-enters at ``pending``, and re-planning an edit
    # that already exists would silently change an approved cut (and burn an AI
    # call). Reuse the stored plan when it was built for this exact candidate
    # at the current schema version; a new version row carries no plan, so a
    # regenerate always plans fresh.
    stored = (short.get("meta") or {}).get("director_plan")
    from ..director.model import DIRECTOR_SCHEMA_VERSION

    if (
        isinstance(stored, dict)
        and stored.get("candidate_id") == short["candidate_id"]
        and stored.get("schema_version") == DIRECTOR_SCHEMA_VERSION
    ):
        log.info(
            "reusing existing director plan",
            extra={"context": {"short": short["id"], "plan_id": stored.get("plan_id", "")}},
        )
        deps.shorts.set_status(short["id"], "directing")
        queue.complete(
            job.id, {"short_id": short["id"], "reused": True, "plan_id": stored.get("plan_id", "")}
        )
        _chain(queue, short, "direct")
        return

    candidate = _short_candidate(short, deps)
    reqs = _requirements(short, deps)

    if (candidate.generation_method != "visual_window"
            and reqs.narration_preference == "original_audio"
            and "boundary_refinement" not in (short.get("meta") or {})):
        from ..candidates.refinement import suggest_refinement
        from ..media.transcript import TranscriptDocument

        refinement: dict[str, Any] = {
            "status": "fallback", "reason": "transcript or provider unavailable",
        }
        transcript_path = _artifact_for(short["source_id"], "transcript", deps)
        if transcript_path and deps.settings.ai_provider not in ("", "none"):
            try:
                transcript = TranscriptDocument.model_validate_json(transcript_path.read_text())
                provider = make_provider(
                    deps.settings.ai_provider, model=deps.settings.ai_model,
                    base_url=deps.settings.ai_base_url,
                    api_key=(deps.settings.ai_api_key.get_secret_value()
                             if deps.settings.ai_api_key else None),
                )
                if provider is not None:
                    refinement = suggest_refinement(transcript, candidate, reqs, provider)
                    if refinement.get("status") == "refined":
                        from ..candidates.dedup import (
                            candidate_overlaps_scene,
                            get_existing_scene_ranges,
                        )

                        existing = get_existing_scene_ranges(
                            deps.candidates._db, source_id=short["source_id"],
                            source_sha256=candidate.source_sha256, exclude_short_id=short["id"],
                        )
                        for scene in existing:
                            before, _ = candidate_overlaps_scene(
                                candidate.start_s, candidate.end_s, scene.start_s, scene.end_s,
                            )
                            after, _ = candidate_overlaps_scene(
                                refinement["start_s"], refinement["end_s"],
                                scene.start_s, scene.end_s,
                            )
                            if after and not before:
                                refinement = {
                                    "status": "fallback", "reason": "new duplicate overlap",
                                }
                                break
            except Exception:  # noqa: BLE001 - preserve original candidate on failure
                refinement = {"status": "fallback", "reason": "refinement unavailable"}
        deps.shorts.set_stage_output(short["id"], meta={"boundary_refinement": refinement})
        short = _short(short["id"], deps)
        candidate = _short_candidate(short, deps)

    # Load scenes document for the director
    scenes = None
    s_art = deps.artifacts.latest_for_source(short["source_id"], "scene-list")
    if s_art is not None and s_art.storage_path and Path(s_art.storage_path).is_file():
        import json as _json

        from ..media.scenes import ScenesDocument

        try:
            scenes = ScenesDocument.model_validate(
                _json.loads(Path(s_art.storage_path).read_text())
            )
        except Exception:  # noqa: BLE001 — scenes optional for director
            scenes = None

    plan = None
    plan_fingerprint = ""
    origin = "default"
    director_note = ""

    if (candidate.generation_method != "visual_window" and deps.settings.ai_director_enabled
            and deps.settings.ai_provider not in ("none", "")):
        # Same router as every other AI stage — routing, fallback chain,
        # health and provenance are not re-implemented here.
        router = None
        with contextlib.suppress(Exception):
            router = deps.settings.build_router()

        if router is not None:
            from ..director.generate import generate_director_plan

            try:
                outcome = generate_director_plan(
                    candidate,
                    reqs,
                    router,
                    scenes=scenes,
                    max_retries=deps.settings.ai_max_retries,
                )
                if outcome.plan is not None:
                    plan = outcome.plan
                    plan_fingerprint = outcome.metadata.get("fingerprint", "")
                    origin = "ai"
                else:
                    director_note = outcome.error or "director returned no plan"
            except Exception as exc:  # noqa: BLE001 — → default plan
                from ..ai.router import sanitize_error

                director_note = sanitize_error(str(exc))
                log.warning(
                    "AI Director failed, falling back to default plan",
                    extra={"context": {"short": short["id"], "error": director_note}},
                )
                plan = None

    elif not deps.settings.ai_director_enabled:
        director_note = "ai_director_enabled=false"

    if plan is None:
        from ..director.generate import make_default_plan

        plan = make_default_plan(candidate)
        plan_fingerprint = plan.fingerprint()

    # Every key is ``director_``-prefixed on purpose: meta is merged by
    # ``set_stage_output`` and the downstream stages already own ``origin``,
    # ``provider``, ``model``, ``prompt_id``/``prompt_version`` for the
    # NARRATION provenance. Un-prefixed keys were silently overwritten there.
    deps.shorts.set_stage_output(
        short["id"],
        meta={
            "director_plan": plan.model_dump(mode="json"),
            "director_fingerprint": plan_fingerprint,
            "director_origin": origin,
            "director_provider": plan.provider,
            "director_model": plan.model,
            "director_execution_id": plan.execution_id,
            "director_prompt_id": plan.prompt_id,
            "director_prompt_version": plan.prompt_version,
            "director_shot_count": len(plan.shots),
            "director_note": director_note,
        },
    )
    deps.shorts.set_status(short["id"], "directing")
    queue.complete(
        job.id,
        {
            "short_id": short["id"],
            "plan_id": plan.plan_id,
            "fingerprint": plan_fingerprint,
            "origin": origin,
            "shots": len(plan.shots),
        },
    )
    _chain(queue, short, "direct")


def _wav_duration_s(path: Path) -> float:
    """Return WAV duration in seconds, or 0.0 if unreadable."""
    try:
        with wave.open(str(path), "rb") as wf:
            rate = wf.getframerate()
            return (wf.getnframes() / float(rate)) if rate > 0 else 0.0
    except Exception:  # noqa: BLE001
        return 0.0


def _prepare_narration_audio(
    audio_path: Path,
    short: dict[str, Any],
    reqs: ShortRequirements,
    deps: ShortDeps,
) -> tuple[Path | None, tempfile.TemporaryDirectory[str] | None]:
    """Slice *audio_path* to the intervals kept after ``timeline_cuts``."""
    if not reqs.timeline_cuts and reqs.intro_skip_s <= 0 and reqs.outro_skip_s <= 0:
        return audio_path, None

    total_duration_s = _wav_duration_s(audio_path)
    if total_duration_s <= 0 and deps.sources and hasattr(deps.sources, "get"):
        src_rec = deps.sources.get(short.get("source_id", ""))
        src_dur = getattr(src_rec, "duration_s", None)
        if src_dur is None and isinstance(src_rec, dict):
            src_dur = src_rec.get("duration_s")
        if isinstance(src_dur, (int, float)) and src_dur > 0:
            total_duration_s = float(src_dur)
    if total_duration_s <= 0:
        return audio_path, None

    cuts = normalize_timeline_cuts(
        reqs.timeline_cuts,
        intro_skip_s=reqs.intro_skip_s,
        outro_skip_s=reqs.outro_skip_s,
        source_duration_s=total_duration_s,
    )
    if not cuts:
        return audio_path, None

    kept = kept_intervals_for_cuts(cuts, total_duration_s)
    if not kept:
        return None, None
    if len(kept) == 1 and kept[0][0] <= 0.05 and kept[0][1] >= total_duration_s - 0.05:
        return audio_path, None

    tmp_dir = tempfile.TemporaryDirectory(prefix="narrate-audio-")
    try:
        dst = Path(tmp_dir.name) / "kept.wav"
        deps.media.slice_kept_audio(audio_path, dst, kept)
        log.info(
            "narrate: trimmed audio to kept intervals",
            extra={
                "context": {
                    "short": short["id"],
                    "kept_intervals": kept,
                    "source_duration_s": round(total_duration_s, 3),
                }
            },
        )
        return dst, tmp_dir
    except Exception:
        tmp_dir.cleanup()
        raise


def _h_narrate(job: Job, queue: JobQueue, deps: ShortDeps) -> None:
    """Generate narration for a short.

    Phase 13: Uses AIRouter for deterministic fallback chains when
    ai_fallback_enabled=true.
    """
    short = _short(job.input["short_id"], deps)
    deps = _effective_deps(short, deps)

    # Reuse guard: outputs already exist.
    if _STATUS_RANK.get(short["status"], -99) >= _STATUS_RANK["narrating"]:
        log.info("narrate stage already done", extra={"context": {"short": short["id"]}})
        queue.complete(
            job.id,
            {
                "short_id": short["id"],
                "reused": True,
                "fingerprint": short.get("narration_fingerprint"),
            },
        )
        _chain(queue, short, "narrate")
        return

    if short["status"] in ("failed", "cancelled"):
        raise ValueError(f"short {short['id']} in terminal state {short['status']}")

    candidate = _short_candidate(short, deps)
    reqs = _requirements(short, deps)
    visual_scenes = (
        _candidate_visual_scenes(candidate, deps)
        if reqs.narration_preference != "original_audio"
        else []
    )

    outcome_attempts = 0
    if (candidate.generation_method == "visual_window"
            and reqs.narration_preference != "original_audio"):
        raise ValueError("visual-only candidates require original audio; no narration evidence")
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
                    if deps.settings.ai_api_key
                    else None
                ),
            )
        if provider is None:
            deps.shorts.set_status(
                short["id"], "failed", f"AI provider {deps.settings.ai_provider!r} unavailable"
            )
            queue.complete(job.id, {"status": "failed"})
            return

        # Phase 13: Try routed narration when fallback enabled
        router = None
        if deps.settings.ai_fallback_enabled:
            with contextlib.suppress(Exception):
                router = deps.settings.build_router()

        retry_error = (short.get("meta") or {}).get("last_retry_error")
        initial_errors = [str(retry_error)] if retry_error else None

        audio_path = _artifact_for(short["source_id"], "audio-extract", deps)
        if isinstance(provider, GeminiProvider) and audio_path and audio_path.is_file():
            gemini = provider
            upload_path, tmp_audio_dir = _prepare_narration_audio(
                audio_path, short, reqs, deps,
            )
            try:
                if upload_path is not None:
                    with gemini.uploaded_audio(upload_path) as audio_uri:
                        class AudioProvider:
                            name = gemini.name

                            def complete(self, system: str, user: str) -> str:
                                return gemini.complete_audio_file(system, user, audio_uri)

                        outcome = generate_narration(
                            candidate, reqs, AudioProvider(),
                            provider_model=deps.settings.ai_model or provider.name,
                            max_retries=deps.settings.ai_max_retries,
                            words_per_minute=deps.settings.narration_words_per_minute,
                            max_words_per_minute=deps.settings.narration_max_words_per_minute,
                            segment_gap_s=deps.settings.narration_segment_gap_s,
                            visual_scenes=visual_scenes,
                            initial_errors=initial_errors,
                        )
                else:
                    outcome = generate_narration(
                        candidate, reqs, provider,
                        provider_model=deps.settings.ai_model or provider.name,
                        max_retries=deps.settings.ai_max_retries,
                        words_per_minute=deps.settings.narration_words_per_minute,
                        max_words_per_minute=deps.settings.narration_max_words_per_minute,
                        segment_gap_s=deps.settings.narration_segment_gap_s,
                        visual_scenes=visual_scenes,
                        initial_errors=initial_errors,
                    )
            finally:
                if tmp_audio_dir is not None:
                    tmp_audio_dir.cleanup()
        elif router is not None:
            from ..ai.routed_narration import generate_narration_routed

            try:
                outcome = generate_narration_routed(
                    candidate,
                    reqs,
                    router,
                    max_retries=deps.settings.ai_max_retries,
                    words_per_minute=deps.settings.narration_words_per_minute,
                    max_words_per_minute=deps.settings.narration_max_words_per_minute,
                    segment_gap_s=deps.settings.narration_segment_gap_s,
                    visual_scenes=visual_scenes,
                    initial_errors=initial_errors,
                )
            except Exception:  # noqa: BLE001
                # Router failed, fall back to direct generation
                outcome = generate_narration(
                    candidate,
                    reqs,
                    provider,
                    provider_model=deps.settings.ai_model or provider.name,
                    max_retries=deps.settings.ai_max_retries,
                    words_per_minute=deps.settings.narration_words_per_minute,
                    max_words_per_minute=deps.settings.narration_max_words_per_minute,
                    segment_gap_s=deps.settings.narration_segment_gap_s,
                    visual_scenes=visual_scenes,
                    initial_errors=initial_errors,
                )
        else:
            outcome = generate_narration(
                candidate,
                reqs,
                provider,
                provider_model=deps.settings.ai_model or provider.name,
                max_retries=deps.settings.ai_max_retries,
                words_per_minute=deps.settings.narration_words_per_minute,
                max_words_per_minute=deps.settings.narration_max_words_per_minute,
                segment_gap_s=deps.settings.narration_segment_gap_s,
                visual_scenes=visual_scenes,
                initial_errors=initial_errors,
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
        meta={
            "attempts": outcome_attempts,
            "origin": script.origin,
            "provider": script.provider,
            "model": script.model,
            "prompt_id": getattr(script, "prompt_id", ""),
            "prompt_version": getattr(script, "prompt_version", None),
            "last_retry_error": None,
        },
    )
    deps.shorts.set_status(short["id"], "narrating")
    queue.complete(
        job.id,
        {
            "short_id": short["id"],
            "script_id": script.script_id,
            "origin": script.origin,
            "fingerprint": fp,
        },
    )
    _chain(queue, short, "narrate")


def _h_time(job: Job, queue: JobQueue, deps: ShortDeps) -> None:
    short = _short(job.input["short_id"], deps)
    deps = _effective_deps(short, deps)

    # Reuse guard.
    if _STATUS_RANK.get(short["status"], -99) >= _STATUS_RANK["timing"]:
        log.info("timing stage already done", extra={"context": {"short": short["id"]}})
        queue.complete(job.id, {"short_id": short["id"], "reused": True})
        _chain(queue, short, "time")
        return

    if short["status"] in ("failed", "cancelled"):
        raise ValueError(f"short {short['id']} in terminal state {short['status']}")

    candidate = _short_candidate(short, deps)
    reqs = _requirements(short, deps)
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

    gen_cfg = _generation_config(short)
    is_recap = (
        candidate.generation_method == "episode_recap"
        or gen_cfg.get("preset") in ("episode_recap", "anime_recap")
        or gen_cfg.get("production_style") in ("anime_recap", "story_explainer")
    )
    is_viral_hook = (
        reqs.tone == "viral_hook"
        or gen_cfg.get("preset") == "viral_hook"
        or gen_cfg.get("production_style") in ("viral_hook", "viral")
    )
    words_per_minute = deps.settings.narration_words_per_minute
    max_words_per_minute = deps.settings.narration_max_words_per_minute
    # Apply language-specific WPM adjustments before recap rate override.
    # Hindi Devanagari reads at a slower pace; calibrate budget so narration
    # fits the window without rushing the subtitle display.
    output_lang = str(
        gen_cfg.get("output_language")
        or (short.get("requirements") or {}).get("language")
        or "en"
    )
    _wpm_is_default = words_per_minute == deps.settings.narration_words_per_minute == 150.0
    if output_lang.lower().startswith("hi"):
        words_per_minute, max_words_per_minute = hindi_word_rates(
            words_per_minute, max_words_per_minute
        )
    elif output_lang.lower().startswith("gu"):
        words_per_minute, max_words_per_minute = gujarati_word_rates(
            words_per_minute, max_words_per_minute
        )
    if is_recap:
        # Pass is_default and language so Hindi recap gets 135/160 wpm,
        # Gujarati recap gets 110/130 wpm, and English recap gets 175/205 wpm.
        words_per_minute, max_words_per_minute = recap_word_rates(
            words_per_minute,
            max_words_per_minute,
            is_default=_wpm_is_default,
            language=output_lang,
        )
    elif is_viral_hook and not output_lang.lower().startswith(("hi", "gu")):
        words_per_minute, max_words_per_minute = viral_hook_word_rates(
            words_per_minute, max_words_per_minute
        )

    try:
        timed = apply_timing(
            script,
            words_per_minute=words_per_minute,
            segment_gap_s=deps.settings.narration_segment_gap_s,
            max_words_per_minute=max_words_per_minute,
        )
    except TimingError as exc:
        deps.shorts.set_status(short["id"], "failed", f"time: {exc}")
        queue.complete(job.id, {"status": "failed", "error": str(exc)})
        return

    if timed.estimated_duration_s > candidate.duration_s + 0.05:
        deps.shorts.set_status(
            short["id"],
            "failed",
            f"time: narration needs {timed.estimated_duration_s:.1f}s "
            f"but window is {candidate.duration_s:.1f}s",
        )
        queue.complete(job.id, {"status": "failed"})
        return

    timing_meta: dict[str, Any] = {"timing_wpm": timed.words_per_minute}
    short.get("meta") or {}
    if is_recap or is_viral_hook:
        from ..director.semantic_matcher import build_semantic_recap_director_plan
        from ..media.scenes import ScenesDocument
        from ..media.transcript import TranscriptDocument
        from ..vlm.scene_indexer import VLMSceneIndexDocument, index_source_scenes_with_vlm

        source = None
        with contextlib.suppress(Exception):
            source = _source(short["source_id"], deps)

        t_doc = None
        t_art = deps.artifacts.latest_for_source(short["source_id"], "transcript")
        if t_art and t_art.storage_path and Path(t_art.storage_path).is_file():
            with contextlib.suppress(Exception):
                t_doc = TranscriptDocument.model_validate_json(
                    Path(t_art.storage_path).read_text(encoding="utf-8")
                )

        sc_doc = None
        sc_art = deps.artifacts.latest_for_source(short["source_id"], "scene-list")
        if sc_art and sc_art.storage_path and Path(sc_art.storage_path).is_file():
            with contextlib.suppress(Exception):
                sc_doc = ScenesDocument.model_validate_json(
                    Path(sc_art.storage_path).read_text(encoding="utf-8")
                )

        vlm_doc = None
        vlm_art = deps.artifacts.latest_for_source(short["source_id"], "vlm-scene-index")
        if vlm_art and vlm_art.storage_path and Path(vlm_art.storage_path).is_file():
            with contextlib.suppress(Exception):
                vlm_doc = VLMSceneIndexDocument.model_validate_json(
                    Path(vlm_art.storage_path).read_text(encoding="utf-8")
                )
                if (
                    source is None
                    or vlm_doc.source_sha256 != source.get("sha256")
                    or deps.settings.vlm_enabled
                    and vlm_doc.model == "fallback"
                ):
                    vlm_doc = None
        if (
            vlm_doc is None
            and sc_doc
            and source
            and source.get("storage_path")
            and Path(source["storage_path"]).is_file()
        ):
            try:
                art_dir = (
                    Path(deps.settings.media_root)
                    / "projects"
                    / short["project_id"]
                    / "sources"
                    / short["source_id"]
                    / "artifacts"
                )
                vlm_doc = index_source_scenes_with_vlm(
                    Path(source["storage_path"]),
                    sc_doc,
                    source_id=short["source_id"],
                    project_id=short["project_id"],
                    source_sha256=source.get("sha256") or ("a" * 64),
                    artifact_dir=art_dir,
                    settings=deps.settings,
                )
                # Record artifact in repo
                if vlm_doc:
                    art_dir.mkdir(parents=True, exist_ok=True)
                    index_path = art_dir / "vlm_scene_index.json"
                    index_path.write_text(vlm_doc.model_dump_json(), encoding="utf-8")
                    deps.artifacts.record(
                        source_id=short["source_id"],
                        project_id=short["project_id"],
                        kind="vlm-scene-index",
                        storage_path=str(index_path),
                        meta={"model": vlm_doc.model, "source_sha256": vlm_doc.source_sha256},
                        checksum_sha256=sha256_file(index_path),
                        size_bytes=index_path.stat().st_size,
                        job_id=job.id,
                    )
            except Exception as exc:
                log.warning("narration scene index unavailable (%s)", type(exc).__name__)

        try:
            plan = build_semantic_recap_director_plan(
                candidate,
                timed,
                t_doc,
                sc_doc,
                project_id=short["project_id"],
                source_id=short["source_id"],
                vlm_scene_index=vlm_doc,
            )
            timing_meta["director_plan"] = plan.model_dump(mode="json")
        except Exception as exc:
            log.warning("narration-aligned director plan failed: %s", exc)
            if is_recap and candidate.generation_config.get("timeline_cuts"):
                error = "recap cannot honor the excluded source intervals"
                deps.shorts.set_status(short["id"], "failed", error)
                queue.complete(job.id, {"status": "failed", "error": error})
                return

    deps.shorts.set_stage_output(
        short["id"],
        narration=timed.model_dump(mode="json"),
        meta=timing_meta,
    )
    deps.shorts.set_status(short["id"], "timing")
    queue.complete(
        job.id,
        {
            "short_id": short["id"],
            "timed": True,
            "wpm": timed.words_per_minute,
            "est_s": timed.estimated_duration_s,
        },
    )
    _chain(queue, short, "time")


def _h_tts(job: Job, queue: JobQueue, deps: ShortDeps) -> None:
    short = _short(job.input["short_id"], deps)
    deps = _effective_deps(short, deps)

    # Reuse guard.
    if _STATUS_RANK.get(short["status"], -99) >= _STATUS_RANK["tts"]:
        log.info("tts stage already done", extra={"context": {"short": short["id"]}})
        queue.complete(
            job.id,
            {"short_id": short["id"], "reused": True, "fingerprint": short.get("tts_fingerprint")},
        )
        _chain(queue, short, "tts", _after_tts(deps))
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
        deps.shorts.set_stage_output(short["id"], meta={"tts_skipped": True})
        deps.shorts.set_status(short["id"], "tts")
        queue.complete(job.id, {"short_id": short["id"], "skipped": True})
        _chain(queue, short, "tts", _after_tts(deps))
        return

    tts_adapter = make_tts(deps.settings.tts_provider)
    candidate = _short_candidate(short, deps)
    short_meta = short.get("meta") or {}
    gen_cfg = _generation_config(short)
    is_recap = (
        gen_cfg.get("preset") in ("episode_recap", "anime_recap")
        or gen_cfg.get("production_style") in ("anime_recap", "story_explainer")
        or short_meta.get("generation_method") == "episode_recap"
        or candidate.generation_method == "episode_recap"
    )
    is_viral_hook = (
        gen_cfg.get("preset") in ("viral_hook", "viral")
        or gen_cfg.get("production_style") in ("viral_hook", "viral")
        or (short.get("requirements") or {}).get("tone", "").lower()
        in ("viral_hook", "viral", "hook")
    )
    tts_lang = str(
        gen_cfg.get("output_language")
        or (short.get("requirements") or {}).get("language")
        or (short.get("requirements") or {}).get("output_language")
        or "en"
    )
    is_indic_tts = tts_lang.lower().startswith(("hi", "gu"))
    is_gujarati_tts = tts_lang.lower().startswith("gu")
    explicit_rate = gen_cfg.get("speech_rate")
    # EdgeTTS (used for Gujarati) should default to 1.0x (calm podcast pace)
    # rather than inheriting Piper's 0.92 length_scale (+9% speedup).
    default_length_scale = (
        1.0
        if (deps.settings.tts_provider == "edge_tts" or is_gujarati_tts)
        else deps.settings.piper_length_scale
    )
    if explicit_rate:
        eff_length_scale = round(1.0 / float(explicit_rate), 4)
    elif is_recap or is_viral_hook:
        # Do not speed up Hindi/Gujarati TTS (0.95x makes Indic scripts rush ahead of subtitles).
        eff_length_scale = default_length_scale if is_indic_tts else 0.95
    else:
        eff_length_scale = default_length_scale

    if is_gujarati_tts:
        eff_sentence_silence = 0.20
    elif is_recap:
        eff_sentence_silence = 0.12
    elif is_viral_hook:
        eff_sentence_silence = 0.10
    else:
        eff_sentence_silence = deps.settings.piper_sentence_silence

    eff_pitch = (
        "-3Hz"
        if (deps.settings.tts_provider == "edge_tts" and is_gujarati_tts)
        else "+0Hz"
    )

    cfg = TTSConfig(
        provider=deps.settings.tts_provider,
        executable=deps.settings.piper_executable,
        model=(deps.settings.chatterbox_reference_audio
               if deps.settings.tts_provider == "chatterbox"
               else deps.settings.piper_model),
        config=(None if deps.settings.tts_provider == "chatterbox"
                else deps.settings.piper_config),
        voice=getattr(deps.settings, "edge_tts_voice", None),
        length_scale=eff_length_scale,
        sentence_silence=eff_sentence_silence,
        language=tts_lang,
        pitch=eff_pitch,
    )
    from ..generation import generation_from_requirements
    from ..tts.pronunciation import speech_script

    generation = generation_from_requirements(short.get("requirements"))
    try:
        rules = (generation.pronunciation_rules or {}) if generation else {}
        spoken_script = speech_script(script, rules)
    except ValueError as exc:
        deps.shorts.set_status(short["id"], "failed", f"TTS pronunciation: {exc}")
        queue.complete(job.id, {"status": "failed", "error": "invalid pronunciation output"})
        return
    fp = script_tts_fingerprint(cfg, spoken_script)

    # Reuse: check artifact meta fingerprint matches.
    existing_art = _artifact_for(short["source_id"], ARTIFACT_KIND["tts"], deps, fingerprint=fp)
    if existing_art is not None:
        log.info("TTS reused", extra={"context": {"short": short["id"], "path": str(existing_art)}})
        deps.shorts.set_stage_output(
            short["id"],
            tts_fingerprint=fp,
            meta={"reused_path": str(existing_art), "adapter": tts_adapter.name},
        )
        deps.shorts.set_status(short["id"], "tts")
        queue.complete(
            job.id, {"short_id": short["id"], "fingerprint": fp, "reused": str(existing_art)}
        )
        _chain(queue, short, "tts", _after_tts(deps))
        return

    paths = deps.storage.project_paths(short["project_id"])
    wav_path = paths.narration / f"tts_{short['id']}.wav"
    from ..tts.engine import synthesize_script

    try:
        synthesize_script(tts_adapter, spoken_script, wav_path, cfg)
    except Exception as exc:
        deps.shorts.set_status(short["id"], "failed", f"TTS: {exc}")
        queue.complete(job.id, {"status": "failed", "error": str(exc)})
        return

    # If real TTS audio exceeds the maximum available video window (candidate + 5s or
    # remaining source), speed it up gently (up to 1.50x) so the tail is never cut off.
    max_tts_s = max(1.0, _max_available_duration_s(short, candidate, deps) - 0.4)
    try:
        with wave.open(str(wav_path), "rb") as _w:
            tts_dur_s = _w.getnframes() / float(_w.getframerate())
        if tts_dur_s > max_tts_s + 0.05:
            tempo = min(tts_dur_s / max_tts_s, 1.50)
            tmp_wav = wav_path.with_suffix(".atempo.wav")
            try:
                deps.media.run(
                    deps.media.ffmpeg_path,
                    [
                        "-hide_banner",
                        "-loglevel",
                        "error",
                        "-y",
                        "-i",
                        str(wav_path),
                        "-filter:a",
                        f"atempo={tempo:.4f}",
                        str(tmp_wav),
                    ],
                    deps.media.ffmpeg_timeout_s,
                )
                tmp_wav.replace(wav_path)
                log.info(
                    "TTS sped up to fit source window",
                    extra={
                        "context": {
                            "short": short["id"],
                            "tts_dur_s": round(tts_dur_s, 2),
                            "max_tts_s": round(max_tts_s, 2),
                            "atempo": round(tempo, 4),
                        }
                    },
                )
            finally:
                tmp_wav.unlink(missing_ok=True)
    except Exception as exc:  # noqa: BLE001 — non-fatal fallback; keep original wav
        log.warning(
            "TTS atempo fit skipped",
            extra={"context": {"short": short["id"], "error": str(exc)[:200]}},
        )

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
        short["id"],
        tts_fingerprint=fp,
        meta={"adapter": tts_adapter.name, "checksum": checksum[:12]},
    )
    deps.shorts.set_status(short["id"], "tts")
    queue.complete(job.id, {"short_id": short["id"], "fingerprint": fp, "path": str(wav_path)})
    _chain(queue, short, "tts", _after_tts(deps))


def _h_compose(job: Job, queue: JobQueue, deps: ShortDeps) -> None:
    short = _short(job.input["short_id"], deps)
    deps = _effective_deps(short, deps)

    # Reuse guard.
    if _STATUS_RANK.get(short["status"], -99) >= _STATUS_RANK["composing"]:
        log.info("compose stage already done", extra={"context": {"short": short["id"]}})
        queue.complete(
            job.id,
            {
                "short_id": short["id"],
                "reused": True,
                "fingerprint": short.get("audio_fingerprint"),
            },
        )
        _chain(queue, short, "compose")
        return

    if short["status"] in ("failed", "cancelled"):
        raise ValueError(f"short {short['id']} in terminal state {short['status']}")

    source = _source(short["source_id"], deps)
    candidate = _short_candidate(short, deps)

    script_dict = short.get("narration")
    script = NarrationScript.model_validate(script_dict) if script_dict else None

    # Locate TTS WAV if narration is enabled.
    tts_wav: Path | None = None
    if script is not None and not script.narration_disabled and short.get("tts_fingerprint"):
        tts_wav = _artifact_for(
            short["source_id"], ARTIFACT_KIND["tts"], deps, fingerprint=short["tts_fingerprint"]
        )

    from ..render.profile import profile_from_settings

    profile = profile_from_settings(deps.settings)
    short_meta = short.get("meta") or {}
    gen_cfg = _generation_config(short)
    is_recap = (
        candidate.generation_method == "episode_recap"
        or gen_cfg.get("preset") in ("episode_recap", "anime_recap")
        or gen_cfg.get("production_style") in ("anime_recap", "story_explainer")
    )
    req_dict = short.get("requirements") or {}
    is_original_voice = (
        req_dict.get("narration_preference") == "original_audio"
        or gen_cfg.get("narration_preference") == "original_audio"
    )
    is_original_audio = is_original_voice or (script is not None and script.narration_disabled)
    if is_original_audio:
        source_vol = float(gen_cfg.get("source_audio_volume", 1.0))
        narration_vol = 0.0
    else:
        source_vol = (
            0.0
            if candidate.generation_method == "episode_recap"
            else float(gen_cfg.get("source_audio_volume", profile.audio_mix.source_volume))
        )
        narration_vol = float(
            gen_cfg.get("narration_audio_volume", profile.audio_mix.narration_volume)
        )

    paths = deps.storage.project_paths(short["project_id"])

    bgm_wav: Path | None = None
    bgm_spec = (
        gen_cfg.get("bgm_track")
        or gen_cfg.get("bgm_path")
        or gen_cfg.get("bgm_file")
        or short_meta.get("bgm_path")
    )

    # Auto-resolve or library track resolution
    from ..audio.bgm_selector import resolve_bgm_track

    candidate_dict = candidate.model_dump(mode="json") if hasattr(candidate, "model_dump") else {}
    auto_bgm = "auto" if (is_original_voice and _has_audio(source)) else None
    if bgm_spec and not Path(bgm_spec).is_absolute() and (paths.root / bgm_spec).is_file():
        bgm_spec = str(paths.root / bgm_spec)
    resolved_path, bgm_track_info = resolve_bgm_track(
        bgm_spec if bgm_spec else auto_bgm,
        tone=gen_cfg.get("tone") or req_dict.get("tone"),
        candidate_data=candidate_dict,
    )
    if resolved_path and resolved_path.is_file():
        bgm_wav = resolved_path
        if bgm_track_info is not None:
            deps.shorts.set_stage_output(short["id"], meta={"music_credit": {
                "track_id": bgm_track_info.id, "title": bgm_track_info.title,
                "license": bgm_track_info.license, "attribution": bgm_track_info.attribution,
            }})
    elif bgm_spec == "auto" or (not bgm_spec and auto_bgm):
        deps.shorts.set_stage_output(short["id"], meta={
            "music_status": "No suitable music was available; continuing without music.",
        })
    elif bgm_spec:
        candidate_bgm = Path(bgm_spec)
        if not candidate_bgm.is_absolute():
            candidate_bgm = paths.root / candidate_bgm
        if candidate_bgm.is_file():
            bgm_wav = candidate_bgm
    elif not auto_bgm and (paths.root / "bgm.wav").is_file():
        bgm_wav = paths.root / "bgm.wav"
    elif not auto_bgm and (paths.root / "music" / "bgm.wav").is_file():
        bgm_wav = paths.root / "music" / "bgm.wav"

    bgm_vol = float(
        gen_cfg.get(
            "bgm_volume",
            0.08 if is_original_audio else getattr(profile.audio_mix, "bgm_volume", 0.12),
        )
    )
    anti_copyright_shield = bool(
        gen_cfg.get("anti_copyright_shield", bool(is_original_audio))
    )

    eff_atempo = _playback_speed(short) if is_original_audio else 1.008

    is_dramatic = (
        profile.name in ("viral_hook", "story_drama")
        or gen_cfg.get("tone") in ("karma_downfall", "suspense_mystery", "viral_hook")
        or is_original_audio
    )

    mix_cfg = MixConfig(
        source_volume=source_vol,
        narration_volume=narration_vol,
        bgm_volume=bgm_vol,
        ducking=(profile.audio_mix.ducking or (bgm_wav is not None and bgm_vol > 0.0))
        if (source_vol > 0.0 or (bgm_wav is not None and bgm_vol > 0.0))
        else False,
        ducking_threshold=0.06 if is_dramatic else 0.08,
        ducking_ratio=6.0 if is_dramatic else 4.0,
        ducking_attack_ms=12.0 if is_dramatic else 20.0,
        ducking_release_ms=200.0 if is_dramatic else 250.0,
        loudness_norm=is_recap or profile.audio_mix.ducking,
        target_lufs=-11.0,
        target_lra=1.0,
        target_tp=-1.5,
        anti_copyright_shield=anti_copyright_shield,
        atempo_shift=eff_atempo,
    )
    eff_duration_s = _get_effective_recap_duration(short, candidate, deps)
    compose_end_s = candidate.start_s + eff_duration_s

    fp_dict: dict[str, Any] = {
        "source_sha256": source["sha256"],
        "range": [candidate.start_s, compose_end_s],
        "tts_fingerprint": short.get("tts_fingerprint"),
        "mix_cfg": dataclasses.asdict(mix_cfg),
    }
    if bgm_wav is not None:
        fp_dict["bgm"] = str(bgm_wav.resolve())
    fp = stable_fingerprint(fp_dict)

    # Silent branch: no source audio AND no narration WAV AND no BGM. audio_fingerprint
    # stays NULL — render gets no audio input, validate expects no audio.
    if tts_wav is None and not _has_audio(source) and bgm_wav is None:
        deps.shorts.set_stage_output(short["id"], meta={"silent": True, "silent_fingerprint": fp})
        deps.shorts.set_status(short["id"], "composing")
        queue.complete(job.id, {"short_id": short["id"], "fingerprint": fp, "silent": True})
        _chain(queue, short, "compose")
        return

    # Reuse: check artifact meta fingerprint matches.
    existing_art = _artifact_for(short["source_id"], ARTIFACT_KIND["compose"], deps, fingerprint=fp)
    if existing_art is not None:
        log.info("audio mix reused", extra={"context": {"short": short["id"]}})
        deps.shorts.set_stage_output(
            short["id"], audio_fingerprint=fp, meta={"reused_path": str(existing_art)}
        )
        deps.shorts.set_status(short["id"], "composing")
        queue.complete(
            job.id, {"short_id": short["id"], "fingerprint": fp, "reused": str(existing_art)}
        )
        _chain(queue, short, "compose")
        return

    out_path = paths.narration / f"mix_{short['id']}.wav"
    try:
        compose_audio(
            deps.media,
            source_path=Path(source["storage_path"]),
            start_s=candidate.start_s,
            end_s=compose_end_s,
            source_has_audio=_has_audio(source),
            narration_wav=tts_wav,
            out_path=out_path,
            cfg=mix_cfg,
            bgm_wav=bgm_wav,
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
        short["id"], audio_fingerprint=fp, meta={"checksum": checksum[:12]}
    )
    deps.shorts.set_status(short["id"], "composing")
    queue.complete(job.id, {"short_id": short["id"], "fingerprint": fp, "path": str(out_path)})
    _chain(queue, short, "compose")


def _candidate_analysis(short: dict[str, Any], candidate_id: str, deps: ShortDeps) -> Any | None:
    """This candidate's persisted vision analysis, or None (never raise)."""
    from ..vision.model import VisionAnalysis

    for art in deps.artifacts.list_for_source(short["source_id"]):
        if art.kind != "vision-analysis":
            continue
        if art.meta.get("candidate_id") != candidate_id:
            continue
        if not art.storage_path or not Path(art.storage_path).is_file():
            continue
        try:
            return VisionAnalysis.model_validate(json.loads(Path(art.storage_path).read_text()))
        except Exception:  # noqa: BLE001 — corrupt artifact → treat as absent
            continue
    return None


def _h_caption(job: Job, queue: JobQueue, deps: ShortDeps) -> None:
    """Phase 6 sidecar: derive + validate + persist caption sidecars.

    Runs between ``time`` and ``tts`` when captions are enabled (both
    inputs — the timed narration script and the source transcript — are
    ready there, and generating captions never touches TTS). It changes NO
    short status: captions are artifacts + metadata, not a pipeline state.
    A FAILURE fails the short honestly — enabling captions and then
    rendering without them would silently ship something the operator did
    not ask for.
    """
    short = _short(job.input["short_id"], deps)
    deps = _effective_deps(short, deps)
    s = deps.settings
    from ..render.profile import profile_from_settings

    if not profile_from_settings(deps.settings).caption_profile.enabled:
        queue.complete(job.id, {"short_id": short["id"], "skipped": "captions disabled"})
        _chain(queue, short, "caption", next_stage="compose")
        return

    def fail(reason: str) -> None:
        deps.shorts.set_status(short["id"], "failed", f"caption: {reason}")
        queue.complete(job.id, {"status": "failed", "error": reason})

    candidate = _short_candidate(short, deps)
    script_dict = short.get("narration")
    script = NarrationScript.model_validate(script_dict) if script_dict else None

    timing_fp: str
    transcript = None
    tts_wav: Path | None = None

    gen_cfg = _generation_config(short)
    req_dict = short.get("requirements") or {}
    effective_caption_source = s.caption_source
    if effective_caption_source == "narration" and (
        script is None
        or script.narration_disabled
        or not script.segments
        or req_dict.get("narration_preference") == "original_audio"
        or gen_cfg.get("narration_preference") == "original_audio"
    ):
        effective_caption_source = "source"

    if effective_caption_source == "narration":
        if script is None or script.narration_disabled or not script.segments:
            fail(
                "caption source is 'narration' but this short has no "
                "narration (preference original_audio?) — set "
                "SSF_CAPTION_SOURCE=source for source-dialogue captions"
            )
            return
        if not short.get("narration_fingerprint"):
            fail("no narration fingerprint; run the narrate stage first")
            return
        timing_fp = str(short["narration_fingerprint"])
        if short.get("tts_fingerprint"):
            tts_wav = _artifact_for(
                short["source_id"], ARTIFACT_KIND["tts"], deps, fingerprint=short["tts_fingerprint"]
            )
    else:
        from ..media.transcript import TranscriptDocument

        art = deps.artifacts.latest_for_source(short["source_id"], "transcript")
        if (candidate.generation_method == "visual_window" and art is not None
                and art.meta.get("skip_reason") == "no audio"):
            transcript = TranscriptDocument(
                source_sha256=candidate.source_sha256, source_duration_s=candidate.end_s,
                created_at=datetime.now(UTC), skipped=True, skip_reason="no audio", segments=[],
            )
            timing_fp = stable_fingerprint({"source": candidate.source_sha256, "silent": True})
        elif art is None or not art.storage_path or not Path(art.storage_path).is_file():
            fail(
                "caption source is 'source' but the source has no "
                "transcript artifact — run source analysis first"
            )
            return
        else:
            try:
                transcript = TranscriptDocument.model_validate_json(
                    Path(art.storage_path).read_text(encoding="utf-8")
                )
            except Exception as exc:  # noqa: BLE001 — corrupt transcript artifact
                fail(f"transcript artifact unreadable: {exc}")
                return
            timing_fp = str(art.meta.get("fingerprint") or sha256_file(Path(art.storage_path)))

    paths = deps.storage.project_paths(short["project_id"])
    eff_duration_s = _get_effective_recap_duration(short, candidate, deps)
    req_lang = str(
        (short.get("requirements") or {}).get("language")
        or (short.get("requirements") or {}).get("output_language")
        or s.caption_language_tag
    )
    gen_cfg = _generation_config(short)
    cap_style = s.caption_style()
    # Universal modern karaoke subtitle style across all shorts
    cap_style = cap_style.model_copy(
        update={
            "position": "bottom-bar",
            "karaoke": True,
            "highlight_color": "#FFE600",
            "primary_color": "#FFFFFF",
            "outline_color": "#000000",
            "outline_width": 5,
            "bold": True,
        }
    )
    if req_lang.startswith("hi"):
        cap_style = cap_style.model_copy(update={"font": "Noto Sans Devanagari"})

    req_dict = short.get("requirements") or {}
    text_hook = (
        req_dict.get("hook_headline")
        or req_dict.get("text_hook")
        or gen_cfg.get("hook_headline")
        or gen_cfg.get("text_hook")
        or ""
    )
    # A headline is an explicit editorial choice. Arbitrarily taking six words
    # from narration produced incomplete banners and also defeated deletion.

    # Hook banner duration: default to full video duration if not specified
    raw_hook_dur = req_dict.get("hook_headline_duration_s") or gen_cfg.get(
        "hook_headline_duration_s"
    )
    hook_duration_s: float = eff_duration_s
    if raw_hook_dur is not None:
        try:
            val = float(raw_hook_dur)
            if val > 0:
                hook_duration_s = min(val, eff_duration_s)
        except (ValueError, TypeError):
            pass

    raw_hook_x = req_dict.get("hook_x", gen_cfg.get("hook_x"))
    raw_hook_y = req_dict.get("hook_y", gen_cfg.get("hook_y"))
    raw_badge_x = req_dict.get("series_badge_x", gen_cfg.get("series_badge_x"))
    raw_badge_y = req_dict.get("series_badge_y", gen_cfg.get("series_badge_y"))
    raw_caption_y = req_dict.get("caption_y", gen_cfg.get("caption_y"))
    hook_x = int(raw_hook_x) if raw_hook_x is not None else None
    hook_y = int(raw_hook_y) if raw_hook_y is not None else None
    series_badge_x = int(raw_badge_x) if raw_badge_x is not None else None
    series_badge_y = int(raw_badge_y) if raw_badge_y is not None else None
    caption_y = int(raw_caption_y) if raw_caption_y is not None else None

    series_badge = req_dict.get("series_badge") or gen_cfg.get("series_badge")
    if not series_badge and "series_badge" not in req_dict and "series_badge" not in gen_cfg:
        try:
            source = _source(short["source_id"], deps)
            fname = source.get("filename", "")
            ep_match = re.search(r"\b(?:ep(?:isode)?|[eE])\s*(\d{1,3})\b", fname, re.IGNORECASE)
            part_match = re.search(r"\bpart\s*(\d{1,3})\b", fname, re.IGNORECASE)
            if ep_match:
                series_badge = f"EP {int(ep_match.group(1))}"
            elif part_match:
                series_badge = f"PART {int(part_match.group(1))}"
        except Exception:
            pass

    try:
        arts = ensure_captions(
            artifact_repo=deps.artifacts,
            renders_dir=paths.renders,
            source_id=short["source_id"],
            project_id=short["project_id"],
            short_id=short["id"],
            candidate_id=candidate.candidate_id,
            caption_source=effective_caption_source,
            language=req_lang,
            duration_s=eff_duration_s,
            timing_fingerprint=timing_fp,
            grouping=s.caption_grouping(),
            style=cap_style,
            canvas_width=s.render_width,
            canvas_height=s.render_height,
            script=script,
            transcript=transcript,
            candidate_start_s=candidate.start_s,
            job_id=job.id,
            tts_audio_path=tts_wav,
            text_hook=text_hook if text_hook else None,
            hook_duration_s=hook_duration_s,
            series_badge=series_badge if series_badge else None,
            hook_x=hook_x,
            hook_y=hook_y,
            series_badge_x=series_badge_x,
            series_badge_y=series_badge_y,
            caption_y=caption_y,
            playback_speed=_playback_speed(short),
        )
    except CaptionError as exc:
        fail(str(exc))
        return

    meta = captions_meta(arts)
    deps.shorts.set_stage_output(short["id"], meta={"captions": meta})
    log.info(
        "caption sidecars ready",
        extra={
            "context": {
                "short": short["id"],
                "source": s.caption_source,
                "captions": meta["caption_count"],
                "reused": meta["reused"],
            }
        },
    )
    queue.complete(
        job.id,
        {
            "short_id": short["id"],
            "fingerprint": arts.fingerprint,
            "captions": len(arts.document.captions),
        },
    )
    _chain(queue, short, "caption", next_stage="compose")


def _h_thumbnail(job: Job, queue: JobQueue, deps: ShortDeps) -> None:
    """Phase 6 sidecar: pick + extract + validate the thumbnail frame.

    Runs after ``validate`` because it needs the finished MP4. A failure
    fails the JOB only — the short stays ``completed`` (the video itself is
    fine; ``completed`` is also a terminal status this code may not undo).
    """
    short = _short(job.input["short_id"], deps)
    deps = _effective_deps(short, deps)
    s = deps.settings
    if not s.thumbnails_enabled and not (short.get("meta") or {}).get("core_compilation_id"):
        queue.complete(job.id, {"short_id": short["id"], "skipped": "thumbnails disabled"})
        return
    if short["status"] != "completed":
        queue.fail(job.id, f"thumbnail requires a completed short, got {short['status']!r}")
        return
    if not short.get("output_path") or not Path(short["output_path"]).is_file():
        queue.fail(job.id, "thumbnail: rendered output missing")
        return

    candidate = _short_candidate(short, deps)
    meta = short.get("meta") or {}
    validation = meta.get("validation") or {}
    duration_s = float(validation.get("duration_s") or candidate.duration_s)
    script_dict = short.get("narration")
    script = NarrationScript.model_validate(script_dict) if script_dict else None
    requirements = short.get("requirements") or {}
    generation_config = _generation_config(short)
    title_override = str(
        requirements.get("hook_headline")
        or requirements.get("text_hook")
        or generation_config.get("hook_headline")
        or generation_config.get("text_hook")
        or meta.get("thumbnail_hook")
        or (meta.get("metadata") or {}).get("thumbnail_hook")
        or ""
    )
    if not title_override and script and script.full_text.strip() and s.ai_provider not in ("none", ""):
        from ..ai.metadata import generate_thumbnail_hook

        _ai_prov = make_provider(
            s.ai_provider,
            model=s.ai_model,
            base_url=s.ai_base_url,
            api_key=(s.ai_api_key.get_secret_value() if s.ai_api_key else None),
        )
        if _ai_prov is not None:
            _hook = generate_thumbnail_hook(
                _ai_prov,
                language=str(requirements.get("language") or script.language or "en"),
                narration_text=script.full_text,
            )
            if _hook:
                title_override = _hook
    title_font = s.thumbnail_title_font
    if script and script.language.startswith("hi") and title_font == "Noto Sans:style=Bold":
        title_font = "Noto Sans Devanagari:style=Bold"
    analysis = _candidate_analysis(short, candidate.candidate_id, deps)
    paths = deps.storage.project_paths(short["project_id"])

    # Prefer uncropped 16:9 original source video when available so faces/action
    # aren't cropped by 9:16 vertical framing.
    source_video_path: Path | None = None
    try:
        src_rec = _source(short["source_id"], deps)
        raw_src_path = src_rec.get("storage_path")
        if raw_src_path and Path(raw_src_path).is_file():
            source_video_path = Path(raw_src_path)
    except Exception:
        source_video_path = None

    t_width = s.thumbnail_width
    t_height = s.thumbnail_height
    probe = deps.media.probe(Path(short["output_path"]))
    if probe.video and probe.video.height > probe.video.width:
        t_width, t_height = min(t_width, t_height), max(t_width, t_height)

    try:
        arts = ensure_thumbnail(
            ffmpeg=deps.media,
            artifact_repo=deps.artifacts,
            renders_dir=paths.renders,
            source_id=short["source_id"],
            project_id=short["project_id"],
            short_id=short["id"],
            candidate_id=candidate.candidate_id,
            render_path=Path(short["output_path"]),
            duration_s=duration_s,
            target_width=t_width,
            target_height=t_height,
            jpeg_quality=s.thumbnail_jpeg_quality,
            max_bytes=s.thumbnail_max_bytes,
            hook_window_s=s.thumbnail_hook_window_s,
            analysis=analysis,
            script=script,
            style=s.thumbnail_style,
            title_max_words=s.thumbnail_title_max_words,
            title_max_chars=s.thumbnail_title_max_chars,
            title_override=title_override,
            title_font=title_font,
            emoji_font=s.thumbnail_emoji_font,
            job_id=job.id,
            source_video_path=source_video_path,
            source_offset_s=candidate.start_s,
            force=bool(job.input.get("force")),
        )
    except ThumbnailError as exc:
        queue.fail(job.id, f"thumbnail: {exc}")
        return

    deps.shorts.set_stage_output(short["id"], meta={"thumbnail": thumbnail_meta(arts)})
    log.info(
        "thumbnail ready",
        extra={
            "context": {
                "short": short["id"],
                "strategy": arts.selection.strategy,
                "reused": arts.reused,
            }
        },
    )
    queue.complete(
        job.id,
        {
            "short_id": short["id"],
            "fingerprint": arts.fingerprint,
            "strategy": arts.selection.strategy,
            "path": str(arts.path),
        },
    )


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
    analysis: VisionAnalysis | None = _candidate_analysis(short, candidate.candidate_id, deps)
    if analysis is None and deps.media is not None:
        try:
            from ..vision.service import run_vision_analysis

            s_art = deps.artifacts.latest_for_source(short["source_id"], "scene-list")
            scenes_doc = None
            if s_art is not None and s_art.storage_path and Path(s_art.storage_path).is_file():
                with contextlib.suppress(Exception):
                    scenes_doc = ScenesDocument.model_validate(
                        json.loads(Path(s_art.storage_path).read_text())
                    )
            paths = deps.storage.project_paths(short["project_id"])
            art_dir = paths.analysis / "vision" / candidate.candidate_id
            analysis_settings = deps.settings
            if analysis_settings.vision_detector == "none":
                analysis_settings = dataclasses.replace(
                    analysis_settings, vision_detector="haar", vision_enabled=True
                )
            video_p = Path(source.get("storage_path") or "")
            if video_p.is_file() and source.get("sha256"):
                analysis = run_vision_analysis(
                    deps.media,
                    video_path=video_p,
                    source_id=short["source_id"],
                    source_sha256=source["sha256"],
                    candidate_id=candidate.candidate_id,
                    start_s=candidate.start_s,
                    end_s=candidate.end_s,
                    settings=analysis_settings,
                    scenes=scenes_doc,
                    project_id=short["project_id"],
                    job_id=job.id,
                    artifact_repo=deps.artifacts,
                    analysis_meta={"source": "on-demand-render"},
                    art_dir=art_dir,
                )
        except Exception as exc:  # noqa: BLE001
            log.warning(
                "on-demand vision analysis failed",
                extra={"context": {"short": short["id"], "error": str(exc)}},
            )
            analysis = None

    if analysis is None:
        return None, {
            "framing": "centered-fallback",
            "framing_reason": "no vision analysis for candidate",
        }

    video = (source.get("media_info") or {}).get("video") or {}
    sw, sh = video.get("width"), video.get("height")
    if not sw or not sh:
        return None, {"framing": "centered-fallback", "framing_reason": "source dimensions unknown"}

    scenes: ScenesDocument | None = None
    s_art = deps.artifacts.latest_for_source(short["source_id"], "scene-list")
    if s_art is not None and s_art.storage_path and Path(s_art.storage_path).is_file():
        try:
            scenes = ScenesDocument.model_validate(json.loads(Path(s_art.storage_path).read_text()))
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
    except (ReframingUnavailable, ReframingPlanError, ValueError, OSError) as exc:
        return None, {"framing": "centered-fallback", "framing_reason": f"plan build failed: {exc}"}
    if plan is None:
        return None, {
            "framing": "centered-fallback",
            "framing_reason": "no track eligible for reframing",
        }
    return plan, {"framing": "smart", "plan_fingerprint": plan.fingerprint}


def _h_render(job: Job, queue: JobQueue, deps: ShortDeps) -> None:
    short = _short(job.input["short_id"], deps)
    deps = _effective_deps(short, deps)

    selection = _generation_config(short).get("transition_selection")
    if selection:
        from ..db.repos import TransitionAssetRepository
        from ..transitions.planner import BUILTIN_TRANSITIONS

        assets = TransitionAssetRepository(deps.db) if deps.db is not None else None
        for transition_id in selection:
            if transition_id not in BUILTIN_TRANSITIONS:
                asset = assets.get(transition_id) if assets is not None else None
                if asset is None or not Path(asset.storage_path).is_file():
                    raise ValueError(f"Selected transition is unavailable: {transition_id}")

    # Reuse guard.
    if _STATUS_RANK.get(short["status"], -99) >= _STATUS_RANK["rendering"]:
        log.info("render stage already done", extra={"context": {"short": short["id"]}})
        queue.complete(
            job.id,
            {
                "short_id": short["id"],
                "reused": True,
                "fingerprint": short.get("render_fingerprint"),
                "path": short.get("output_path"),
            },
        )
        _chain(queue, short, "render")
        return

    if short["status"] in ("failed", "cancelled"):
        raise ValueError(f"short {short['id']} in terminal state {short['status']}")

    source = _source(short["source_id"], deps)
    candidate = _short_candidate(short, deps)

    # Locate composed mix WAV.
    mix_wav: Path | None = None
    if short.get("audio_fingerprint"):
        mix_wav = _artifact_for(
            short["source_id"],
            ARTIFACT_KIND["compose"],
            deps,
            fingerprint=short["audio_fingerprint"],
        )

    # Phase 14: the RenderProfile is the single source of composition truth.
    # With no named preset it reproduces the legacy per-knob config exactly
    # (byte-identical fingerprints — no artifact churn).
    from ..render.profile import (
        LayoutName,
        RenderProfileError,
        profile_from_settings,
        resolve_encoder,
    )

    profile = profile_from_settings(deps.settings)
    try:
        encoder, gpu_fallback = resolve_encoder(profile.encoder_policy, deps.media)
    except RenderProfileError as exc:
        deps.shorts.set_status(short["id"], "failed", f"render: {exc}")
        queue.complete(job.id, {"status": "failed", "error": str(exc)})
        return
    render_cfg = profile.to_render_config(encoder)
    encoder_meta: dict[str, Any] = {"encoder": render_cfg.encoder}
    if gpu_fallback:
        encoder_meta["gpu_fallback"] = gpu_fallback
    # Phase AI Director: multi-shot editorial plan (parsed FIRST, because a
    # shot may ask for smart framing which then requires a reframing plan).
    director_shots: list[Any] | None = None
    director_meta: dict[str, Any] = {}
    wants_smart = profile.layout is LayoutName.SMART
    director_plan_raw = (short.get("meta") or {}).get("director_plan")
    if director_plan_raw:
        from ..director.model import DirectorPlan
        from ..render.vertical import ShotRenderSpec

        try:
            director_plan = DirectorPlan.model_validate(director_plan_raw)
            layout_map = {
                "smart": LayoutName.SMART,
                "full_bleed": LayoutName.FULL_BLEED,
                "centered": LayoutName.CENTERED,
                "top_bottom": LayoutName.TOP_BOTTOM,
                "presentation": LayoutName.PRESENTATION,
                "card": LayoutName.CARD,
                "custom_template": LayoutName.CUSTOM_TEMPLATE,
                "window_60": LayoutName.WINDOW_60,
            }

            def _resolve_shot_layout(crop_val: str, prof_l: LayoutName) -> LayoutName:
                if prof_l in (
                    LayoutName.CENTERED,
                    LayoutName.BLURRED_BACKGROUND,
                    LayoutName.CUSTOM_TEMPLATE,
                    LayoutName.FULL_BLEED,
                    LayoutName.PRESENTATION,
                    LayoutName.CARD,
                    LayoutName.TOP_BOTTOM,
                    LayoutName.WINDOW_60,
                ):
                    return prof_l
                if prof_l is LayoutName.SMART or crop_val == "smart":
                    return LayoutName.SMART
                return layout_map.get(crop_val, prof_l)

            shot_specs = [
                ShotRenderSpec(
                    start_s=sp.source_start_s,
                    end_s=sp.source_end_s,
                    layout=_resolve_shot_layout(sp.crop_strategy.value, profile.layout),
                    transition=sp.transition_out,
                    purpose=sp.purpose.value,
                    punch_in_scale=sp.punch_in_scale,
                )
                for sp in director_plan.shots
            ]
            eff_duration_s = _get_effective_recap_duration(short, candidate, deps)
            if shot_specs:
                total_orig_s = sum(s.end_s - s.start_s for s in shot_specs)
                if total_orig_s > 0 and abs(eff_duration_s - total_orig_s) > 0.35:
                    scale = eff_duration_s / total_orig_s
                    shot_specs = [
                        ShotRenderSpec(
                            start_s=sp.start_s,
                            end_s=round(sp.start_s + max(0.5, (sp.end_s - sp.start_s) * scale), 3),
                            layout=sp.layout,
                            transition=sp.transition,
                            purpose=sp.purpose,
                            transition_asset_id=sp.transition_asset_id,
                            transition_asset_path=sp.transition_asset_path,
                            punch_in_scale=sp.punch_in_scale,
                        )
                        for sp in shot_specs
                    ]
            transition_decisions: list[dict[str, Any]] = []
            if len(shot_specs) > 1 and deps.settings.transitions_enabled:
                from ..db.repos import TransitionAssetRepository
                from ..transitions.planner import assign_transitions, choose_transition_styles

                local_analysis = _candidate_analysis(short, candidate.candidate_id, deps)
                motion_score = (
                    local_analysis.signals.motion_score if local_analysis is not None else None
                )
                action_scores: list[float | None] = [None] * (len(shot_specs) - 1)
                vlm_artifact = deps.artifacts.latest_for_source(
                    short["source_id"], "vlm-scene-index")
                if (
                    vlm_artifact
                    and vlm_artifact.storage_path
                    and Path(vlm_artifact.storage_path).is_file()
                ):
                    try:
                        from ..vlm.scene_indexer import VLMSceneIndexDocument

                        vlm_doc = VLMSceneIndexDocument.model_validate_json(
                            Path(vlm_artifact.storage_path).read_text(encoding="utf-8"))
                        if vlm_doc.model != "fallback":
                            for index, next_shot in enumerate(shot_specs[1:]):
                                matching = vlm_doc.find_scenes_covering(
                                    next_shot.start_s, next_shot.end_s)
                                if matching:
                                    action_scores[index] = max(
                                        scene.action_intensity for scene in matching)
                    except (OSError, ValueError):
                        action_scores = [None] * (len(shot_specs) - 1)
                transition_assets = (
                    TransitionAssetRepository(deps.db).list() if deps.db is not None else []
                )
                transition_assets = [
                    asset for asset in transition_assets if Path(asset.storage_path).is_file()
                ]
                selected_styles = _generation_config(short).get("transition_selection")
                shot_specs, decisions = assign_transitions(
                    shot_specs,
                    intensity=deps.settings.transition_intensity,
                    motion_score=motion_score,
                    boundary_action_scores=action_scores,
                    assets=transition_assets,
                    selected=selected_styles,
                )
                if selected_styles and decisions:
                    choice_key = stable_fingerprint({
                        "selected": selected_styles,
                        "decisions": [dataclasses.asdict(item) for item in decisions],
                    })
                    saved = (short.get("meta") or {}).get("transition_style_plan") or {}
                    saved_choices = saved.get("choices") if saved.get("key") == choice_key else None
                    provider = None
                    if saved_choices is None and deps.settings.ai_provider not in ("", "none"):
                        with contextlib.suppress(Exception):
                            provider = make_provider(
                                deps.settings.ai_provider, model=deps.settings.ai_model,
                                base_url=deps.settings.ai_base_url,
                                api_key=deps.settings.ai_api_key.get_secret_value()
                                if deps.settings.ai_api_key else None,
                            )
                    decisions, origin = choose_transition_styles(
                        decisions, selected_styles, provider, saved=saved_choices,
                    )
                    if origin == "cached":
                        origin = saved.get("origin", "fallback")
                    else:
                        deps.shorts.set_stage_output(short["id"], meta={"transition_style_plan": {
                            "key": choice_key, "origin": origin,
                            "choices": [{"boundary_index": item.boundary_index,
                                         "transition": item.transition} for item in decisions],
                        }})
                    shot_specs = [
                        dataclasses.replace(shot, transition=next(
                            (item.transition for item in decisions if item.boundary_index == index),
                            shot.transition,
                        )) for index, shot in enumerate(shot_specs)
                    ]
                transition_decisions = [dataclasses.asdict(decision) for decision in decisions]
            # A single-shot plan is exactly the legacy behavior: render it the
            # original single-window way (byte-identical output + fingerprint).
            wants_smart = wants_smart or any(s.layout is LayoutName.SMART for s in shot_specs)
            director_shots = shot_specs if len(shot_specs) > 1 else None
            director_meta = {
                "director_plan_id": director_plan.plan_id,
                "director_shots": len(shot_specs),
                "director_multi_shot": len(shot_specs) > 1,
                "director_fingerprint": (
                    director_plan.fingerprint() if len(shot_specs) > 1 else ""
                ),
                "transition_decisions": transition_decisions,
            }
        except Exception:  # noqa: BLE001 — corrupt plan → render without shots
            director_shots = None

    # Phase 5: smart framing (opt-in, now expressed as a layout). Any
    # problem falls back to centered.
    plan: ReframingPlan | None = None
    framing_meta: dict[str, Any] = {}
    if wants_smart:
        plan, framing_meta = _smart_plan(job, short, candidate, source, deps)

    # Custom background framing template (opt-in)
    layout_to_render = profile.layout
    short.get("meta") or {}
    gen_cfg = _generation_config(short)
    template_id = getattr(deps.settings, "bg_template_id", None) or gen_cfg.get("bg_template_id")
    template_repo = deps.get_templates()

    if (
        (profile.layout is LayoutName.CUSTOM_TEMPLATE or template_id)
        and template_repo
        and template_id
    ):
        tmpl = template_repo.get(template_id)
        if tmpl and tmpl.storage_path and Path(tmpl.storage_path).is_file():
            win_x = getattr(deps.settings, "bg_window_x", None)
            if win_x is None:
                win_x = gen_cfg.get("bg_window_x", tmpl.window_x)
            win_y = getattr(deps.settings, "bg_window_y", None)
            if win_y is None:
                win_y = gen_cfg.get("bg_window_y", tmpl.window_y)
            win_w = getattr(deps.settings, "bg_window_w", None)
            if win_w is None:
                win_w = gen_cfg.get("bg_window_w", tmpl.window_w)
            win_h = getattr(deps.settings, "bg_window_h", None)
            if win_h is None:
                win_h = gen_cfg.get("bg_window_h", tmpl.window_h)

            render_cfg = dataclasses.replace(
                render_cfg,
                bg_template_path=tmpl.storage_path,
                bg_template_media_type=tmpl.media_type,
                bg_template_has_alpha=bool(tmpl.has_alpha),
                bg_window_x=int(win_x),
                bg_window_y=int(win_y),
                bg_window_w=int(win_w),
                bg_window_h=int(win_h),
            )
            layout_to_render = LayoutName.CUSTOM_TEMPLATE
            framing_meta["framing"] = "custom_template"
            framing_meta["bg_template_id"] = template_id
        else:
            log.warning(
                "template %s not found or missing file, falling back to centered", template_id
            )
            layout_to_render = LayoutName.CENTERED

    # Channel branding watermark (opt-in via Settings or GenerationConfig)
    watermark_meta: dict[str, Any] = {}
    default_wm = getattr(deps.settings, "branding_dir", Path("storage/branding")) / "logo.png"
    has_default_logo = default_wm.is_file()

    wm_enabled = gen_cfg.get("watermark_enabled")
    if wm_enabled is None:
        wm_enabled = getattr(deps.settings, "watermark_enabled", False) or has_default_logo

    if wm_enabled:
        wm_path: Path | None = None
        cand_path = gen_cfg.get("watermark_path") or getattr(deps.settings, "watermark_path", None)
        if cand_path and Path(cand_path).is_file():
            wm_path = Path(cand_path)
        elif default_wm.is_file():
            wm_path = default_wm

        if wm_path is not None:
            cfg_file = (
                Path(getattr(deps.settings, "branding_dir", Path("storage/branding")))
                / "branding.json"
            )
            cfg_pos: dict[str, Any] = {}
            if cfg_file.is_file():
                with contextlib.suppress(Exception):
                    cfg_pos = json.loads(cfg_file.read_text(encoding="utf-8"))

            # Precedence:
            # 1. Explicit per-short config from generation form (gen_cfg)
            # 2. Saved channel default coordinates from storage/branding/branding.json
            # 3. Settings / system defaults
            wm_op = gen_cfg.get("watermark_opacity")
            if wm_op is None:
                wm_op = (
                    cfg_pos.get("opacity")
                    if "opacity" in cfg_pos
                    else getattr(deps.settings, "watermark_opacity", 0.6)
                )

            wm_x = gen_cfg.get("watermark_x")
            if wm_x is None:
                wm_x = (
                    cfg_pos.get("x")
                    if "x" in cfg_pos
                    else getattr(deps.settings, "watermark_x", 12)
                )

            wm_y = gen_cfg.get("watermark_y")
            if wm_y is None:
                wm_y = (
                    cfg_pos.get("y")
                    if "y" in cfg_pos
                    else getattr(deps.settings, "watermark_y", 663)
                )

            wm_w = gen_cfg.get("watermark_w")
            if wm_w is None:
                wm_w = (
                    cfg_pos.get("w")
                    if "w" in cfg_pos
                    else getattr(deps.settings, "watermark_width", 140)
                )

            wm_op = float(wm_op if wm_op is not None else deps.settings.watermark_opacity)
            wm_x = int(wm_x if wm_x is not None else deps.settings.watermark_x)
            wm_y = int(wm_y if wm_y is not None else deps.settings.watermark_y)
            wm_w = int(wm_w if wm_w is not None else deps.settings.watermark_width)
            render_cfg = dataclasses.replace(
                render_cfg,
                watermark_path=str(wm_path),
                watermark_opacity=float(wm_op),
                watermark_x=int(wm_x),
                watermark_y=int(wm_y),
                watermark_w=int(wm_w),
            )
            watermark_meta = {
                "watermark_burned": True,
                "watermark_path": str(wm_path),
                "watermark_opacity": float(wm_op),
                "watermark_x": int(wm_x),
                "watermark_y": int(wm_y),
                "watermark_w": int(wm_w),
            }

    # Phase 6: burned captions (opt-in). When enabled the ASS sidecar MUST
    # exist — rendering uncaptioned under captions_enabled=true would
    # silently ship something the operator did not ask for, so it fails.
    caption_ass: Path | None = None
    caption_fp: str | None = None
    caption_meta_info: dict[str, Any] = {}
    if profile.caption_profile.enabled:
        cap_raw = (short.get("meta") or {}).get("captions")
        # Defensive: pre-Phase-14 renders wrote a bare "burned" string over
        # the caption stage's dict; only a mapping carries artifact paths.
        cap_meta: dict[str, Any] = cap_raw if isinstance(cap_raw, dict) else {}
        ass = cap_meta.get("ass_path")
        if not ass or not Path(ass).is_file():
            deps.shorts.set_status(
                short["id"],
                "failed",
                "render: captions are enabled but no validated caption "
                "artifacts exist — re-run the caption stage",
            )
            queue.complete(job.id, {"status": "failed"})
            return
        caption_ass = Path(ass)
        caption_fp = str(cap_meta.get("fingerprint") or "")
        caption_meta_info = {
            # NOT "captions": that key belongs to the caption stage's
            # artifact dict (ass_path/srt_path); overwriting it broke
            # re-renders, /shorts/{id}/captions and the preview endpoint.
            "captions_burned": "burned",
            "captions_fingerprint": caption_fp,
            "caption_count": cap_meta.get("caption_count"),
            "caption_font": cap_meta.get("resolved_font"),
        }

    # Anti-copyright mitigation / speed / zoom / color grade
    req_dict = short.get("requirements") or {}
    script_dict = short.get("narration")
    is_orig_audio = (
        req_dict.get("narration_preference") == "original_audio"
        or gen_cfg.get("narration_preference") == "original_audio"
        or (script_dict and script_dict.get("narration_disabled"))
    )
    anti_shield = bool(gen_cfg.get("anti_copyright_shield", bool(is_orig_audio)))

    effective_speed = _playback_speed(short)

    eff_zoom = 1.0
    if gen_cfg.get("zoom_scale") is not None:
        eff_zoom = float(gen_cfg["zoom_scale"])
    elif gen_cfg.get("zoom_effect") or (anti_shield and gen_cfg.get("zoom_crop")):
        eff_zoom = 1.06

    eff_contrast = 1.0
    eff_saturation = 1.0
    if gen_cfg.get("color_grade_enabled") or gen_cfg.get("color_grade"):
        eff_contrast = float(gen_cfg.get("contrast", 1.05))
        eff_saturation = float(gen_cfg.get("saturation", 1.05))
    elif gen_cfg.get("contrast") is not None or gen_cfg.get("saturation") is not None:
        eff_contrast = float(gen_cfg.get("contrast", 1.0))
        eff_saturation = float(gen_cfg.get("saturation", 1.0))

    if eff_zoom != 1.0 or eff_contrast != 1.0 or eff_saturation != 1.0 or effective_speed != 1.0:
        render_cfg = dataclasses.replace(
            render_cfg,
            zoom_scale=eff_zoom,
            contrast=eff_contrast,
            saturation=eff_saturation,
            video_speed=effective_speed,
        )

    eff_duration_s = _get_effective_recap_duration(short, candidate, deps)
    render_end_s = candidate.start_s + eff_duration_s

    effect_overlays: list[tuple[Path, float]] = []
    effect_meta: dict[str, Any] = {}
    effect_assets: dict[str, Any] = {}
    effect_ids = gen_cfg.get("effect_selection") or []
    if effect_ids:
        from ..db.repos import TransitionAssetRepository
        from ..render.effects import place_effects, validate_placements

        if deps.db is None:
            raise ValueError("Effect library is unavailable")
        repo = TransitionAssetRepository(deps.db)
        for asset_id in effect_ids:
            asset = repo.get(asset_id)
            if asset is None or not Path(asset.storage_path).is_file():
                raise ValueError(f"Selected effect is unavailable: {asset_id}")
            effect_assets[asset_id] = asset
        effect_duration = eff_duration_s / effective_speed
        saved = (short.get("meta") or {}).get("effect_plan") or {}
        placements = None
        if saved.get("asset_ids") == effect_ids and saved.get("duration_s") == effect_duration:
            with contextlib.suppress(ValueError, TypeError, KeyError):
                placements = validate_placements(
                    saved.get("placements"), effect_ids, effect_duration,
                )
        if placements is not None:
            origin = saved.get("origin", "fallback")
        else:
            provider = None
            if deps.settings.ai_provider not in ("none", ""):
                with contextlib.suppress(Exception):
                    provider = make_provider(
                        deps.settings.ai_provider, model=deps.settings.ai_model,
                        base_url=deps.settings.ai_base_url,
                        api_key=deps.settings.ai_api_key.get_secret_value()
                        if deps.settings.ai_api_key else None,
                    )
            placements, origin = place_effects(effect_ids, effect_duration, provider, {
                "effects": [{"id": asset.id, "name": asset.name, "category": asset.category}
                            for asset in effect_assets.values()],
                "shots": [{"duration_s": round((shot.end_s - shot.start_s) / effective_speed, 3),
                           "purpose": shot.purpose} for shot in director_shots or []],
            })
            deps.shorts.set_stage_output(short["id"], meta={"effect_plan": {
                "asset_ids": effect_ids, "duration_s": effect_duration,
                "placements": placements, "origin": origin,
            }})
        effect_overlays = [
            (Path(effect_assets[item["asset_id"]].storage_path), item["start_s"])
            for item in placements
        ]
        effect_meta = {"effect_placements": placements, "effect_placement_origin": origin}

    # Full fingerprint covers render config + audio mix + source + range.
    # The plan fingerprint is added ONLY when a valid plan is used, so
    # centered renders (Phase 4, or smart-without-plan fallback — identical
    # output) keep bit-identical fingerprints and reuse across modes.
    fp_payload: dict[str, Any] = {
        "render": render_cfg.fingerprint(),
        "audio_fingerprint": short.get("audio_fingerprint"),
        "source_sha256": source["sha256"],
        "range": [candidate.start_s, render_end_s],
    }
    if effect_overlays:
        fp_payload["effects"] = {
            "placements": effect_meta["effect_placements"],
            "checksums": {key: asset.checksum_sha256 for key, asset in effect_assets.items()},
        }
    if plan is not None:
        fp_payload["reframing"] = plan.fingerprint
    # Phase AI Director: director plan fingerprint joins the render fingerprint
    if director_shots is not None:
        fp_payload["director"] = director_meta.get("director_fingerprint", "")
        fp_payload["transitions"] = director_meta.get("transition_decisions", [])
    # Captions join the render fingerprint ONLY when enabled AND applied,
    # so a captions-off render keeps its exact Phase 5 fingerprint (and its
    # cached artifact) — the same promise Phase 5 makes for vision-off.
    if caption_fp:
        fp_payload["captions"] = caption_fp
    # Phase 14: an explicitly selected named preset (name + version +
    # layout/margins/audio) joins the fingerprint, so switching presets
    # re-renders and identical (preset + inputs) renders reuse. Unselected
    # (legacy per-knob) projects keep byte-identical fingerprints.
    if deps.settings.render_profile:
        fp_payload["profile"] = profile.identity_payload()
    fp = stable_fingerprint(fp_payload)

    # Reuse: check artifact meta fingerprint matches.
    existing_art = _artifact_for(short["source_id"], ARTIFACT_KIND["render"], deps, fingerprint=fp)
    if existing_art is not None:
        log.info("short MP4 reused", extra={"context": {"short": short["id"]}})
        deps.shorts.set_stage_output(
            short["id"],
            render_fingerprint=fp,
            output_path=str(existing_art),
            meta={
                "reused_path": str(existing_art),
                **framing_meta,
                **caption_meta_info,
                **encoder_meta,
                **director_meta,
                **watermark_meta,
                **effect_meta,
            },
        )
        deps.shorts.set_status(short["id"], "rendering")
        queue.complete(
            job.id, {"short_id": short["id"], "fingerprint": fp, "reused": str(existing_art)}
        )
        _chain(queue, short, "render")
        return

    paths = deps.storage.project_paths(short["project_id"])
    out_path = paths.renders / f"short_{short['id']}.mp4"
    try:
        render_vertical(
            deps.media,
            source_path=Path(source["storage_path"]),
            start_s=candidate.start_s,
            end_s=render_end_s,
            audio_wav=mix_wav,
            out_path=out_path,
            cfg=render_cfg,
            plan=plan,
            subtitle_ass_path=caption_ass,
            subtitle_font_dir=deps.settings.caption_font_dir or None,
            layout=layout_to_render,
            shots=director_shots,
            effect_overlays=effect_overlays,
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
        meta={
            "fingerprint": fp,
            "checksum": checksum[:12],
            **framing_meta,
            **caption_meta_info,
            **encoder_meta,
            **director_meta,
            **watermark_meta,
            **effect_meta,
        },
    )
    deps.shorts.set_stage_output(
        short["id"],
        render_fingerprint=fp,
        output_path=str(out_path),
        meta={
            "checksum": checksum[:12],
            **framing_meta,
            **caption_meta_info,
            **encoder_meta,
            **director_meta,
            **watermark_meta,
            **effect_meta,
        },
    )
    deps.shorts.set_status(short["id"], "rendering")
    queue.complete(job.id, {"short_id": short["id"], "fingerprint": fp, "path": str(out_path)})
    _chain(queue, short, "render")


def _h_validate(job: Job, queue: JobQueue, deps: ShortDeps) -> None:
    short = _short(job.input["short_id"], deps)
    deps = _effective_deps(short, deps)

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

    candidate = _short_candidate(short, deps)

    if not short.get("output_path"):
        deps.shorts.set_status(short["id"], "failed", "no output path from render")
        queue.complete(job.id, {"status": "failed"})
        return

    out_path = Path(short["output_path"])
    if not out_path.is_file():
        deps.shorts.set_status(short["id"], "failed", f"output missing: {out_path}")
        queue.complete(job.id, {"status": "failed"})
        return

    # Validation targets the EFFECTIVE profile geometry (dims/fps); the
    # encoder recorded in this cfg is irrelevant to validate_render —
    # provenance already carries the real one.
    from ..render.profile import profile_from_settings

    render_cfg = profile_from_settings(deps.settings).to_render_config("cpu")
    req_dict = short.get("requirements") or {}
    gen_cfg = _generation_config(short)
    script_dict = short.get("narration")
    is_orig_audio = (
        req_dict.get("narration_preference") == "original_audio"
        or gen_cfg.get("narration_preference") == "original_audio"
        or (script_dict and script_dict.get("narration_disabled"))
    )
    bool(gen_cfg.get("anti_copyright_shield", bool(is_orig_audio)))
    effective_speed = _playback_speed(short)

    if effective_speed != 1.0:
        render_cfg = dataclasses.replace(render_cfg, video_speed=effective_speed)

    # expect_audio when an audio mix artifact exists; NULL audio_fingerprint
    # (silent branch) means no audio track was produced.
    meta = short.get("meta") or {}
    expect_audio = bool(short.get("audio_fingerprint")) and not meta.get("silent")
    eff_duration_s = _get_effective_recap_duration(short, candidate, deps)
    try:
        info = validate_render(
            deps.media,
            path=out_path,
            cfg=render_cfg,
            expected_duration_s=eff_duration_s,
            expect_audio=expect_audio,
        )
    except RenderError as exc:
        deps.shorts.set_status(short["id"], "failed", f"validation: {exc}")
        queue.complete(job.id, {"status": "failed", "error": str(exc)})
        # Invalidate broken render artifact and file so retries can freshly re-render
        with contextlib.suppress(Exception):
            out_path.unlink(missing_ok=True)
            with deps.db.connect() as conn:
                conn.execute(
                    "DELETE FROM artifacts WHERE storage_path = ? AND kind = 'short-mp4'",
                    (str(out_path),),
                )
        return

    v = info.video
    if v is None:  # unreachable: validate_render raises on missing video
        raise RenderError("no video stream in validated output")
    new_meta: dict[str, Any] = {
        "validation": {
            "codec": v.codec,
            "dimensions": f"{v.width}x{v.height}",
            "fps": v.frame_rate,
            "duration_s": info.duration_s,
            "audio_codec": info.audio.codec if info.audio else None,
        }
    }
    # A completed short enters review at ``ready_for_review``. Stamped ONLY
    # when absent, so a validate retry never clobbers an in-flight review.
    if "review" not in meta:
        new_meta["review"] = initial_review(datetime.now(UTC).isoformat()).to_mapping()
    deps.shorts.set_stage_output(short["id"], meta=new_meta)
    deps.shorts.set_status(short["id"], "completed")
    if deps.settings.thumbnails_enabled:
        # Sidecar after the render is validated (it needs the finished MP4).
        _chain(queue, short, "validate", next_stage="thumbnail")
    queue.complete(
        job.id,
        {
            "short_id": short["id"],
            "validated": True,
            "duration_s": info.duration_s,
            "dimensions": f"{v.width}x{v.height}",
        },
    )


def _h_metadata(job: Job, queue: JobQueue, deps: ShortDeps) -> None:
    """YouTube-metadata sidecar: title/description/tags from the rendered
    short's spoken audio, stored in ``meta`` for review/edit BEFORE any
    publish. Completed shorts only; never touches the short's status machine.
    A generation failure is a failed job with the reason recorded — never a
    fabricated fallback."""
    short = _short(job.input["short_id"], deps)
    _cancelled(queue, job.id)

    if short["status"] != "completed":
        queue.fail(job.id, "metadata generation requires a completed short")
        return

    meta = short.get("meta") or {}
    stage_outputs = short.get("stage_outputs") or {}
    narration = (
        meta.get("narration") or stage_outputs.get("narrate") or short.get("narration") or {}
    )
    candidate = _short_candidate(short, deps)
    req = short.get("requirements") or {}
    from ..media.transcribe import TranscriptionError, make_transcriber

    video_path = Path(short.get("output_path") or "")
    if not video_path.is_file():
        queue.fail(job.id, "metadata generation requires the rendered video")
        return
    try:
        with tempfile.TemporaryDirectory(prefix="shorts-metadata-") as tmp:
            audio_path = Path(tmp) / "rendered.wav"
            deps.media.run(deps.media.ffmpeg_path, [
                "-v", "error", "-y", "-i", str(video_path), "-vn", "-ac", "1",
                "-ar", "16000", "-c:a", "pcm_s16le", str(audio_path),
            ], deps.media.ffmpeg_timeout_s)
            raw = make_transcriber(deps.settings).transcribe(audio_path)
        transcript_text = " ".join(segment.text for segment in raw.segments).strip()
    except (OSError, ValueError, RuntimeError, TranscriptionError) as exc:
        queue.fail(job.id, f"rendered audio transcription failed: {exc}")
        return
    if not transcript_text:
        queue.fail(job.id, "rendered video has no speech to base metadata on")
        return

    s = deps.settings
    provider: LLMProvider | None = None
    if s.ai_provider not in ("none", ""):
        provider = make_provider(
            s.ai_provider,
            model=s.ai_model,
            base_url=s.ai_base_url,
            api_key=(s.ai_api_key.get_secret_value() if s.ai_api_key else None),
        )
    if provider is None:
        queue.fail(job.id, f"AI provider {s.ai_provider!r} unavailable")
        return

    tone = str(
        narration.get("tone")
        or (req.get("generation") or {}).get("tone")
        or req.get("tone")
        or meta.get("tone")
        or "energetic"
    )
    lang = str(req.get("language") or "en")
    try:
        draft = generate_metadata(
            provider,
            provider_model=s.ai_model,
            language=lang,
            tone=tone,
            duration_s=float(
                (meta.get("validation") or {}).get("duration_s") or candidate.duration_s
            ),
            narration_text=transcript_text,
            transcript_text="",
            max_retries=s.ai_max_retries,
            bilingual=lang.lower().startswith("hi") and bool(req.get("bilingual_metadata", True)),
        )
    except MetadataGenerationError as exc:
        reason = str(exc)[:400]
        deps.shorts.set_stage_output(
            short["id"],
            meta={
                "metadata": {"state": "error", "error": reason, "at": datetime.now(UTC).isoformat()}
            },
        )
        queue.fail(job.id, reason)
        return

    deps.shorts.set_stage_output(
        short["id"], meta=draft_to_meta(draft, at=datetime.now(UTC).isoformat())
    )
    queue.complete(
        job.id,
        {
            "short_id": short["id"],
            "title": draft.title,
            "tags": len(draft.tags),
            "provider": draft.provider,
        },
    )


# ---------------------------------------------------------------------------
# Dispatch table
# ---------------------------------------------------------------------------

_HANDLERS: dict[str, Callable[[Job, JobQueue, ShortDeps], None]] = {
    "direct": _h_direct,
    "narrate": _h_narrate,
    "time": _h_time,
    "tts": _h_tts,
    "compose": _h_compose,
    "render": _h_render,
    "validate": _h_validate,
    # Sidecars (optional; never part of the status machine).
    "caption": _h_caption,
    "thumbnail": _h_thumbnail,
    "metadata": _h_metadata,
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
            log.exception(
                "short handler failed", extra={"context": {"job_id": job.id, "type": job.type}}
            )
            queue.fail(job.id, f"{type(exc).__name__}: {exc}")
        finally:
            self._sync_batch_item(job, queue)

    def _sync_batch_item(self, job: Job, queue: JobQueue) -> None:
        """Keep batch progress truthful.

        Every short-chain job finishes here (success, failure, or
        cancellation), so if this short belongs to a batch we enqueue a
        ``batch.short`` sync exactly once per short-stage transition. The
        sync handler re-reads the short row and recomputes the batch
        status, so a batch completes (or fails) when its items do — no
        polling, no fabricated progress. An enqueue race (a sync already
        active for this key) is suppressed: the in-flight sync re-reads
        the newer status anyway.
        """
        short_id = str(job.input.get("short_id", ""))
        if not short_id or self._deps.db is None:
            return
        try:
            with self._deps.db.connect() as conn:
                row = conn.execute(
                    "SELECT batch_id FROM short_batch_item WHERE short_id = ? LIMIT 1",
                    (short_id,),
                ).fetchone()
            if row is None:
                return
            queue.enqueue(
                job_type="batch.short",
                input_data={"batch_id": str(row["batch_id"]), "short_id": short_id},
                project_id=job.project_id,
                idempotency_key=(f"batch:sync:{row['batch_id']}:{short_id}:{job.id}"),
                max_attempts=PIPELINE_MAX_ATTEMPTS,
                source_id=job.source_id,
            )
        except ValueError:
            pass  # a sync for this key is already active — it will re-read
        except Exception:  # noqa: BLE001 — progress sync must never break a stage
            log.warning(
                "batch progress sync failed",
                extra={"context": {"job_id": job.id, "short_id": short_id}},
            )


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def enqueue_short(
    queue: JobQueue,
    short: dict[str, Any],
) -> Job:
    """Enqueue the first pipeline stage for an already-persisted short row.

    Starts at ``SHORT_STAGE_ORDER[0]`` (``direct``) so the AI Director plans the
    edit before narration is written; the stage chains onward from there. When
    ``ai_director_enabled=false`` the ``direct`` stage records the default
    single-shot plan and the render path stays the legacy single-window one.
    """
    return enqueue_short_from(queue, short, SHORT_STAGE_ORDER[0])


def enqueue_short_from(
    queue: JobQueue,
    short: dict[str, Any],
    stage: str,
) -> Job:
    """Enqueue a specific stage for an already-persisted short row.

    ``enqueue_short`` is the common case (start at the first stage); the
    edit-script path uses this to begin at ``time`` after pre-seeding an edited
    narration, so only downstream stages recompute.
    """
    key = f"short:{short['id']}:{stage}"
    return queue.enqueue(
        job_type=stage,
        input_data={"short_id": short["id"]},
        project_id=short["project_id"],
        idempotency_key=key,
        max_attempts=PIPELINE_MAX_ATTEMPTS,
        source_id=short["source_id"],
    )


def _narration_fingerprint(script: NarrationScript) -> str:
    """Same fingerprint the narrate stage computes (``script_id`` excluded),
    so an edited script pre-seeded by edit-script is fingerprint-identical to
    one the narrate stage would have produced."""
    d = script.model_dump(mode="json")
    d.pop("script_id", None)
    return stable_fingerprint(d)


def regenerate_short(
    queue: JobQueue,
    shorts: ShortRepository,
    short: dict[str, Any],
    *,
    requested_changes: str = "",
) -> tuple[dict[str, Any], Job]:
    """Create a new version and re-run narration from scratch.

    Reviewer feedback is injected into the *existing* AI path via
    ``requirements.custom_instruction`` — no new provider/prompt/pipeline. The
    new row starts at ``pending`` and chains narrate→…→validate exactly like a
    first render; TTS/render artifacts are reused by content fingerprint, so an
    unchanged script regenerates nothing extra.
    """
    reqs = ShortRequirements.model_validate(short["requirements"])
    feedback = requested_changes.strip()
    if feedback:
        prefix = reqs.custom_instruction.strip()
        note = f"Reviewer feedback for regeneration: {feedback}"
        merged = f"{prefix}\n{note}".strip() if prefix else note
        reqs = reqs.model_copy(update={"custom_instruction": merged})
    payload = reqs.model_dump(mode="json")
    # ShortRequirements ignores undeclared keys on validation — carry the
    # stored generation config (video style / narration / audio choices) and
    # the chosen transcript source across to the new version explicitly, or a
    # regenerate would silently fall back to server defaults / re-decide.
    stored = short.get("requirements") or {}
    for key in ("generation", "subtitle_selection"):
        if stored.get(key):
            payload[key] = stored[key]
    new_row = shorts.create_version(short, requirements=payload)
    job = enqueue_short(queue, new_row)
    return new_row, job


def build_edited_script(short: dict[str, Any], texts: list[str]) -> NarrationScript:
    """Rebuild a valid :class:`NarrationScript` from edited segment texts.

    Positional text replacement over the parent's segments: the beat structure
    (segment ids, roles, language, tone, provenance) is preserved and only the
    words change — this is "edit the script", where a full rewrite is
    regenerate. Timings and the duration estimate reset to 0 so the ``time``
    stage recomputes them deterministically; word counts are recomputed so the
    model validates cleanly.
    """
    base = short.get("narration")
    if not base:
        raise ValueError("short has no narration to edit")
    segs = base.get("segments") or []
    if len(texts) != len(segs):
        raise ValueError(
            f"edited script must keep the same number of segments ({len(segs)}); got {len(texts)}"
        )
    new_segs: list[dict[str, Any]] = []
    for seg, text in zip(segs, texts, strict=True):
        stripped = text.strip()
        if not stripped:
            raise ValueError("edited segment text must not be blank")
        merged = dict(seg)
        merged["text"] = stripped
        merged["relative_start_s"] = 0.0
        merged["relative_end_s"] = 0.0
        merged["word_count"] = count_words(stripped)
        new_segs.append(merged)
    payload = dict(base)
    payload["segments"] = new_segs
    payload["full_text"] = " ".join(s["text"] for s in new_segs)
    payload["word_count"] = sum(s["word_count"] for s in new_segs)
    payload["estimated_duration_s"] = 0.0
    return NarrationScript.model_validate(payload)


def edit_script(
    queue: JobQueue,
    shorts: ShortRepository,
    short: dict[str, Any],
    *,
    narration: NarrationScript,
) -> tuple[dict[str, Any], Job]:
    """Create a new version with an edited script, skipping the narrate stage.

    The edited narration is pre-seeded and the row begins at ``time``, so only
    timing→(caption)→tts→compose→render→validate(+thumbnail) recompute. The
    source, candidate, and any vision analysis are untouched (they are not in
    this pipeline). The original AI narration stays recoverable on the parent
    row — nothing is mutated.
    """
    fp = _narration_fingerprint(narration)
    new_row = shorts.create_version(
        short,
        narration=narration.model_dump(mode="json"),
        narration_fingerprint=fp,
    )
    job = enqueue_short_from(queue, new_row, "time")
    return new_row, job
