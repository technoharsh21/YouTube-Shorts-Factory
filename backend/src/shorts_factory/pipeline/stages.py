"""Analysis stage job types, handlers, and the analysis enqueue helper.

Stage job types::

    source.validate   input: {source_id, project_id, pipeline: bool}
    source.metadata    input: {source_id, project_id, pipeline: bool}
    audio.extract     input: {source_id, project_id, pipeline: bool}
    transcribe        input: {source_id, project_id, pipeline: bool}
    scene.detect      input: {source_id, project_id, pipeline: bool}

Each stage is independently retryable, cancellable, and idempotent.
A stage that completes with ``pipeline: true`` in its input automatically
enqueues the next stage. Artifacts are checksum-verified before reuse.
Corrupt artifacts (missing file or SHA mismatch) are invalidated and rebuilt.
"""

from __future__ import annotations

import asyncio
import json
import os
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..config import Settings
from ..db.repos import ArtifactRepository, SourceVideoRepository
from ..jobs.queue import JobQueue
from ..jobs.runner import JobCancelledError, PipelineRunner
from ..logging_setup import get_logger
from ..media.ffmpeg import AUDIO_SAMPLE_RATE, FFmpegError, FFmpegService
from ..media.hashing import sha256_file
from ..media.scenes import (
    PySceneDetectDetector,
    SceneError,
    build_scenes_document,
)
from ..media.transcribe import (
    FasterWhisperTranscriber,
    RawTranscription,
    TranscriptionError,
    build_transcript_document,
    parse_srt_to_raw_transcription,
)
from ..models import Job
from ..storage.layout import StorageLayout

log = get_logger("pipeline.stages")

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

STAGE_ORDER = (
    "source.validate",
    "source.metadata",
    "audio.extract",
    "transcribe",
    "scene.detect",
)

ARTIFACT_KIND = {
    "source.metadata": "media-metadata",
    "audio.extract": "audio-extract",
    "transcribe": "transcript",
    "scene.detect": "scene-list",
}

# Progress weight per stage within an analysis job.
STAGE_WEIGHT = {
    "source.validate": 0.02,
    "source.metadata": 0.04,
    "audio.extract": 0.10,
    "transcribe": 0.64,
    "scene.detect": 0.20,
}

PIPELINE_MAX_ATTEMPTS = 2


def _next_stage(stage: str) -> str | None:
    idx = STAGE_ORDER.index(stage) if stage in STAGE_ORDER else -1
    return STAGE_ORDER[idx + 1] if idx < len(STAGE_ORDER) - 1 else None


# ---------------------------------------------------------------------------
# Stage deps — injected into every handler
# ---------------------------------------------------------------------------

@dataclass
class StageDeps:
    sources: SourceVideoRepository
    artifacts: ArtifactRepository
    storage: StorageLayout
    settings: Settings
    media: FFmpegService


# ---------------------------------------------------------------------------
# Stage runners (dispatched by PipelineRunner.run)
# ---------------------------------------------------------------------------

def _cancelled(queue: JobQueue, job_id: str) -> bool:
    if queue.is_cancelled(job_id):
        raise JobCancelledError(f"job {job_id} cancelled")
    return False


def _report(queue: JobQueue, job_id: str, stage: str, value: float) -> None:
    weight = STAGE_WEIGHT.get(stage, 0.0)
    queue.update_progress(job_id, min(weight * value, 1.0))


def _chain(
    queue: JobQueue,
    source_id: str,
    project_id: str,
    stage: str,
    pipeline: bool,
) -> None:
    if not pipeline:
        return
    next_type = _next_stage(stage)
    if next_type is None:
        log.info("analysis pipeline done",
                 extra={"context": {"source_id": source_id}})
        return
    key = f"pipeline:{source_id}:{next_type}"
    try:
        queue.enqueue(
            job_type=next_type,
            input_data={"source_id": source_id, "project_id": project_id,
                       "pipeline": True},
            project_id=project_id,
            source_id=source_id,
            idempotency_key=key,
            max_attempts=PIPELINE_MAX_ATTEMPTS,
        )
        log.info("pipeline chained", extra={
            "context": {"source_id": source_id, "stage": next_type}})
    except ValueError:
        log.debug("pipeline stage already queued: %s", key)


def _checksum_ok(path: Path, expected: str) -> bool:
    if not path.is_file():
        return False
    return sha256_file(path) == expected


def _write_json(path: Path, data: dict[str, Any], job_id: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.stem}.{job_id[:8]}.part")
    try:
        tmp.write_text(
            json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# Handlers
# ---------------------------------------------------------------------------

def handle_source_validate(
    job: Job, queue: JobQueue, deps: StageDeps
) -> None:
    """Verify stored source file is accessible and matches registered hash."""
    sid: str = job.input.get("source_id", "")
    if not sid:
        queue.fail(job.id, "source_validate: source_id missing")
        return
    src = deps.sources.get(sid)
    if src is None:
        queue.fail(job.id, f"source_validate: unknown source {sid}")
        return
    path = Path(src.storage_path)
    if not path.is_file():
        deps.sources.set_status(sid, "failed")
        queue.fail(job.id, f"stored source not found: {path}")
        return
    actual_sha = sha256_file(path)
    if src.sha256 and actual_sha != src.sha256:
        deps.sources.set_status(sid, "failed")
        queue.fail(job.id,
                  f"checksum mismatch: stored={src.sha256[:12]} current={actual_sha[:12]}")
        return
    deps.sources.set_status(sid, "validated")
    _report(queue, job.id, "source.validate", 1.0)
    _chain(queue, sid, src.project_id, "source.validate",
           job.input.get("pipeline", False))
    queue.complete(job.id, {"source_id": sid, "sha256": actual_sha,
                            "size_bytes": path.stat().st_size})


def handle_source_metadata(
    job: Job, queue: JobQueue, deps: StageDeps
) -> None:
    """ffprobe inspection → media-metadata artifact + source update."""
    sid: str = job.input.get("source_id", "")
    if not sid:
        queue.fail(job.id, "source_metadata: source_id missing")
        return
    src = deps.sources.get(sid)
    if src is None:
        queue.fail(job.id, f"source_metadata: unknown source {sid}")
        return
    path = Path(src.storage_path)
    if not path.is_file():
        queue.fail(job.id, f"stored source not found: {path}")
        return
    try:
        info = deps.media.probe(path)
    except FFmpegError as exc:
        queue.fail(job.id, f"ffprobe failed: {exc}")
        return
    doc = info.to_dict()
    proj_id: str = job.input.get("project_id") or src.project_id
    doc_path = deps.storage.project_paths(proj_id).analysis / "media-info.json"
    _write_json(doc_path, doc, job.id)
    sha = sha256_file(doc_path)
    size = int(doc_path.stat().st_size)
    deps.artifacts.record(
        kind=ARTIFACT_KIND["source.metadata"], storage_path=str(doc_path),
        project_id=proj_id, source_id=sid, checksum_sha256=sha, size_bytes=size,
        meta={"stage": "source.metadata"},
    )
    deps.sources.update_media_info(
        sid, media_info=doc, duration_s=info.duration_s, size_bytes=info.size_bytes)
    _report(queue, job.id, "source.metadata", 1.0)
    _chain(queue, sid, proj_id, "source.metadata",
           job.input.get("pipeline", False))
    queue.complete(job.id, {"source_id": sid, "duration_s": info.duration_s,
                            "size_bytes": size})


def handle_audio_extract(
    job: Job, queue: JobQueue, deps: StageDeps
) -> None:
    """Extract 16 kHz mono PCM WAV. No audio → mark skipped, still chain."""
    sid: str = job.input.get("source_id", "")
    if not sid:
        queue.fail(job.id, "audio_extract: source_id missing")
        return
    src = deps.sources.get(sid)
    if src is None:
        queue.fail(job.id, f"audio_extract: unknown source {sid}")
        return
    path = Path(src.storage_path)
    if not path.is_file():
        queue.fail(job.id, f"stored source not found: {path}")
        return
    proj_id: str = job.input.get("project_id") or src.project_id
    out_dir = deps.storage.project_paths(proj_id).analysis / "audio"
    out_path = out_dir / f"{sid}.wav"

    # Idempotency: reuse valid artifact.
    existing = deps.artifacts.latest_for_source(sid, ARTIFACT_KIND["audio.extract"])
    if existing and existing.checksum_sha256:
        if _checksum_ok(Path(existing.storage_path), existing.checksum_sha256):
            log.info("audio extract reused",
                     extra={"context": {"source": sid, "artifact": existing.id}})
            _report(queue, job.id, "audio.extract", 1.0)
            _chain(queue, sid, proj_id, "audio.extract",
                   job.input.get("pipeline", False))
            queue.complete(job.id, {"source_id": sid, "skipped": False,
                                    "size_bytes": existing.size_bytes})
            return
        log.warning("existing audio artifact corrupted, rebuilding",
                    extra={"context": {"artifact": existing.id}})

    # Probe for audio.
    try:
        info = deps.media.probe(path)
    except FFmpegError as exc:
        queue.fail(job.id, f"ffprobe failed: {exc}")
        return
    if not info.has_audio:
        log.info("audio extract skipped — no audio")
        deps.artifacts.record(
            kind=ARTIFACT_KIND["audio.extract"], storage_path=str(out_path),
            project_id=proj_id, source_id=sid,
            meta={"stage": "audio.extract", "skipped": True,
                  "skip_reason": "no audio track"})
        _report(queue, job.id, "audio.extract", 1.0)
        _chain(queue, sid, proj_id, "audio.extract",
               job.input.get("pipeline", False))
        queue.complete(job.id, {"source_id": sid, "skipped": True,
                               "skip_reason": "no audio track"})
        return

    try:
        extracted = deps.media.extract_audio(path, out_path)
    except FFmpegError as exc:
        queue.fail(job.id, f"audio extraction failed: {exc}")
        return
    size = int(extracted.stat().st_size)
    sha = sha256_file(extracted)
    deps.artifacts.record(
        kind=ARTIFACT_KIND["audio.extract"], storage_path=str(extracted),
        project_id=proj_id, source_id=sid, checksum_sha256=sha, size_bytes=size,
        meta={"stage": "audio.extract", "sample_rate": AUDIO_SAMPLE_RATE,
              "skipped": False})
    _report(queue, job.id, "audio.extract", 1.0)
    _chain(queue, sid, proj_id, "audio.extract",
           job.input.get("pipeline", False))
    queue.complete(job.id, {"source_id": sid, "skipped": False,
                            "size_bytes": size})


def handle_transcribe(
    job: Job, queue: JobQueue, deps: StageDeps
) -> None:
    """faster-whisper on the extracted WAV. Skipped if no audio was extracted."""
    sid: str = job.input.get("source_id", "")
    if not sid:
        queue.fail(job.id, "transcribe: source_id missing")
        return
    src = deps.sources.get(sid)
    if src is None:
        queue.fail(job.id, f"transcribe: unknown source {sid}")
        return
    proj_id: str = job.input.get("project_id") or src.project_id

    # Audio must exist.
    audio_artifact = deps.artifacts.latest_for_source(sid, ARTIFACT_KIND["audio.extract"])
    if audio_artifact is None or audio_artifact.meta.get("skipped", False):
        log.info("transcribe skipped — no audio")
        deps.artifacts.record(
            kind=ARTIFACT_KIND["transcribe"], storage_path="",
            project_id=proj_id, source_id=sid,
            meta={"stage": "transcribe", "skipped": True,
                  "skip_reason": "no audio"})
        _report(queue, job.id, "transcribe", 1.0)
        _chain(queue, sid, proj_id, "transcribe",
               job.input.get("pipeline", False))
        queue.complete(job.id, {"source_id": sid, "skipped": True,
                                "skip_reason": "no audio"})
        return

    audio_path = Path(audio_artifact.storage_path)
    if not audio_path.is_file():
        queue.fail(job.id, f"audio artifact not found: {audio_path}")
        return

    # Idempotency by fingerprint.
    transcriber = FasterWhisperTranscriber(deps.settings)
    fp = transcriber.config_fingerprint()
    existing = deps.artifacts.latest_for_source(sid, ARTIFACT_KIND["transcribe"])
    if (existing and existing.meta.get("fingerprint") == fp
            and _checksum_ok(audio_path, audio_artifact.checksum_sha256 or "")
            and _checksum_ok(Path(existing.storage_path), existing.checksum_sha256 or "")):
        doc = json.loads(Path(existing.storage_path).read_text())
        log.info("transcribe reused",
                  extra={"context": {"source": sid, "artifact": existing.id}})
        _report(queue, job.id, "transcribe", 1.0)
        _chain(queue, sid, proj_id, "transcribe",
               job.input.get("pipeline", False))
        queue.complete(job.id, {"source_id": sid, "skipped": False,
                                "language": doc.get("language", ""),
                                "segments": len(doc.get("segments", []))})
        return

    out_path = deps.storage.project_paths(proj_id).analysis / f"{sid}.transcript.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = out_path.with_name(f"{sid}.transcript.json.part")

    # Fast path: Check for embedded subtitle tracks in the source video container.
    src_file = Path(src.storage_path)
    if src_file.is_file():
        try:
            info = deps.media.probe(src_file)
            if info.subtitles:
                target_lang = (deps.settings.whisper_language or "en").lower()
                default_or_first = next(
                    (s for s in info.subtitles if s.is_default or s.is_forced),
                    info.subtitles[0],
                )
                chosen_sub = next(
                    (s for s in info.subtitles if s.language and target_lang in s.language),
                    default_or_first,
                )
                srt_data = deps.media.extract_subtitles(
                    src_file, stream_index=chosen_sub.stream_index
                )
                if srt_data.strip():
                    raw_sub = parse_srt_to_raw_transcription(
                        srt_data,
                        language=chosen_sub.language or target_lang,
                        duration_s=info.duration_s,
                    )
                    if raw_sub.segments:
                        doc = build_transcript_document(
                            raw_sub,
                            source_sha256=src.sha256 or "",
                            provenance={
                                "model": "embedded_subtitle_stream",
                                "stream_index": chosen_sub.stream_index,
                                "language": chosen_sub.language or target_lang,
                            },
                        )
                        tmp_path.write_text(
                            json.dumps(doc.to_json_dict(), indent=2, ensure_ascii=False),
                            encoding="utf-8",
                        )
                        os.replace(tmp_path, out_path)
                        size = int(out_path.stat().st_size)
                        sha = sha256_file(out_path)
                        sub_fp = f"subtitles:{chosen_sub.stream_index}:{sha[:16]}"
                        deps.artifacts.record(
                            kind=ARTIFACT_KIND["transcribe"],
                            storage_path=str(out_path),
                            project_id=proj_id,
                            source_id=sid,
                            checksum_sha256=sha,
                            size_bytes=size,
                            meta={
                                "stage": "transcribe",
                                "fingerprint": sub_fp,
                                "extraction_method": "embedded_subtitles",
                                "language": doc.language,
                                "segments": len(doc.segments),
                            },
                        )
                        _report(queue, job.id, "transcribe", 1.0)
                        _chain(queue, sid, proj_id, "transcribe", job.input.get("pipeline", False))
                        queue.complete(
                            job.id,
                            {
                                "source_id": sid,
                                "skipped": False,
                                "language": doc.language,
                                "segments": len(doc.segments),
                                "size_bytes": size,
                                "method": "embedded_subtitles",
                            },
                        )
                        return
        except Exception as exc:
            log.warning(
                "embedded subtitle extraction skipped/failed, falling back to whisper",
                extra={"context": {"source": sid, "error": str(exc)}},
            )

    try:
        raw: RawTranscription = transcriber.transcribe(audio_path)
        doc = build_transcript_document(
            raw,
            source_sha256=src.sha256 or "",
            provenance=transcriber.provenance(),
        )
        tmp_path.write_text(
            json.dumps(doc.to_json_dict(), indent=2, ensure_ascii=False),
            encoding="utf-8")
        os.replace(tmp_path, out_path)
    except TranscriptionError as exc:
        queue.fail(job.id, f"transcription failed: {exc}")
        return
    finally:
        tmp_path.unlink(missing_ok=True)
    size = int(out_path.stat().st_size)
    sha = sha256_file(out_path)
    deps.artifacts.record(
        kind=ARTIFACT_KIND["transcribe"], storage_path=str(out_path),
        project_id=proj_id, source_id=sid, checksum_sha256=sha, size_bytes=size,
        meta={"stage": "transcribe", "fingerprint": fp,
              "language": doc.language, "segments": len(doc.segments)})
    _report(queue, job.id, "transcribe", 1.0)
    _chain(queue, sid, proj_id, "transcribe",
           job.input.get("pipeline", False))
    queue.complete(job.id, {"source_id": sid, "skipped": False,
                            "language": doc.language,
                            "segments": len(doc.segments), "size_bytes": size})


def handle_scene_detect(
    job: Job, queue: JobQueue, deps: StageDeps
) -> None:
    """PySceneDetect content detector on source video."""
    sid: str = job.input.get("source_id", "")
    if not sid:
        queue.fail(job.id, "scene_detect: source_id missing")
        return
    src = deps.sources.get(sid)
    if src is None:
        queue.fail(job.id, f"scene_detect: unknown source {sid}")
        return
    path = Path(src.storage_path)
    if not path.is_file():
        queue.fail(job.id, f"stored source not found: {path}")
        return
    proj_id: str = job.input.get("project_id") or src.project_id

    # Idempotency by fingerprint.
    detector = PySceneDetectDetector(
        threshold=deps.settings.scene_threshold,
        min_scene_len=deps.settings.scene_min_scene_len,
    )
    fp = detector.config_fingerprint()
    existing = deps.artifacts.latest_for_source(sid, ARTIFACT_KIND["scene.detect"])
    if (existing and existing.meta.get("fingerprint") == fp
            and _checksum_ok(Path(existing.storage_path),
                            existing.checksum_sha256 or "")):
        doc = json.loads(Path(existing.storage_path).read_text())
        log.info("scene detect reused",
                  extra={"context": {"source": sid, "artifact": existing.id}})
        _report(queue, job.id, "scene.detect", 1.0)
        _chain(queue, sid, proj_id, "scene.detect",
               job.input.get("pipeline", False))
        queue.complete(job.id, {"source_id": sid,
                                "scene_count": len(doc.get("scenes", []))})
        return

    out_path = deps.storage.project_paths(proj_id).analysis / f"{sid}.scenes.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = out_path.with_name(f"{sid}.scenes.json.part")
    try:
        raw = detector.detect(path)
        doc = build_scenes_document(
            raw,
            source_sha256=src.sha256 or "",
            threshold=deps.settings.scene_threshold,
            min_scene_len=deps.settings.scene_min_scene_len,
            source_duration_s=src.duration_s,
        )
        tmp_path.write_text(
            json.dumps(doc.to_json_dict(), indent=2, ensure_ascii=False),
            encoding="utf-8")
        os.replace(tmp_path, out_path)
    except SceneError as exc:
        queue.fail(job.id, f"scene detection failed: {exc}")
        return
    finally:
        tmp_path.unlink(missing_ok=True)
    size = int(out_path.stat().st_size)
    sha = sha256_file(out_path)
    deps.artifacts.record(
        kind=ARTIFACT_KIND["scene.detect"], storage_path=str(out_path),
        project_id=proj_id, source_id=sid, checksum_sha256=sha, size_bytes=size,
        meta={"stage": "scene.detect", "fingerprint": fp,
              "scene_count": len(raw)})
    _report(queue, job.id, "scene.detect", 1.0)
    _chain(queue, sid, proj_id, "scene.detect",
           job.input.get("pipeline", False))
    queue.complete(job.id, {"source_id": sid, "scene_count": len(raw),
                            "size_bytes": size})


# ---------------------------------------------------------------------------
# PipelineRunner
# ---------------------------------------------------------------------------

_HANDLERS: dict[str, Callable[[Job, JobQueue, StageDeps], None]] = {
    "source.validate": handle_source_validate,
    "source.metadata": handle_source_metadata,
    "audio.extract": handle_audio_extract,
    "transcribe": handle_transcribe,
    "scene.detect": handle_scene_detect,
}


class StageRunner(PipelineRunner):
    """Injects stage deps into handlers. Handles cancellation and errors."""

    def __init__(self, deps: StageDeps) -> None:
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
            # Blocking media work (ffprobe/ffmpeg/whisper/opencv) must not
            # block the event loop — run it in a worker thread.
            await asyncio.to_thread(handler, job, queue, self._deps)
        except JobCancelledError:
            queue.finalize_cancelled(job.id)
        except Exception as exc:  # noqa: BLE001
            log.exception("stage handler failed",
                          extra={"context": {"job_id": job.id, "type": job.type}})
            queue.fail(job.id, f"{type(exc).__name__}: {exc}")


# ---------------------------------------------------------------------------
# Public: kick off full analysis pipeline
# ---------------------------------------------------------------------------

def enqueue_analysis(
    queue: JobQueue, source_id: str, project_id: str
) -> Job:
    """Enqueue source.validate. Later stages chain automatically."""
    key = f"pipeline:{source_id}:source.validate"
    try:
        return queue.enqueue(
            job_type="source.validate",
            input_data={"source_id": source_id, "project_id": project_id,
                       "pipeline": True},
            project_id=project_id,
            source_id=source_id,
            idempotency_key=key,
            max_attempts=PIPELINE_MAX_ATTEMPTS,
        )
    except ValueError as exc:
        # An active analysis job already exists — return it (idempotent start).
        log.debug("analysis already running: %s", exc)
        existing = queue.latest_jobs_for_source(source_id, list(STAGE_ORDER))
        job = existing.get("source.validate")
        if job is None:
            raise
        return job
