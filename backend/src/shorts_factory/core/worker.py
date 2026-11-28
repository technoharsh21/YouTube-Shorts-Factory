"""Background assembly of a reviewed Core compilation into one Short."""

from __future__ import annotations

import asyncio
import contextlib
import tempfile
from pathlib import Path

from ..config import Settings
from ..db.database import Database
from ..db.repos import CandidateRepository, ShortRepository, SourceVideoRepository
from ..jobs.queue import JobQueue
from ..jobs.runner import JobCancelledError, PipelineRunner
from ..logging_setup import get_logger
from ..media.ffmpeg import FFmpegService
from ..models import Job
from ..render.core import CoreMoment, render_core
from ..review.model import initial_review
from ..storage.layout import StorageLayout
from .service import CoreRepository
from .style import CoreStyle
from .voice import convert_core_moment, dub_core_moment

log = get_logger("core.worker")


class CoreRunner(PipelineRunner):
    def __init__(
        self, db: Database, storage: StorageLayout, media: FFmpegService,
        settings: Settings | None = None,
    ) -> None:
        self.db, self.storage, self.media = db, storage, media
        self.settings = settings

    async def run(self, job: Job, queue: JobQueue) -> None:
        await asyncio.to_thread(self._render, job, queue)

    def _render(self, job: Job, queue: JobQueue) -> None:
        repo = CoreRepository(self.db)
        shorts = ShortRepository(self.db)
        short_id = job.input["short_id"]
        compilation_id = job.input["compilation_id"]
        compilation = repo.get(compilation_id)
        if not compilation or compilation["short_id"] != short_id:
            queue.fail(job.id, "compilation missing or changed")
            return
        path = (self.storage.project_paths(compilation["project_id"]).renders
                / f"core-{short_id}.mp4")
        try:
            if queue.is_cancelled(job.id):
                raise JobCancelledError("render cancelled")
            moments = []
            moment_texts: list[str] = []
            for item in compilation["moments"]:
                candidate = CandidateRepository(self.db).get(item["candidate_id"])
                if not candidate or candidate.run_id not in compilation["run_ids"]:
                    raise ValueError("candidate is no longer available")
                source = SourceVideoRepository(self.db).get(candidate.source_id)
                if not source or source.project_id != compilation["project_id"]:
                    raise ValueError("source is no longer available")
                moments.append(CoreMoment(
                    Path(source.storage_path), item["start_s"], item["end_s"]
                ))
                moment_texts.append(candidate.text or "")
            path.parent.mkdir(parents=True, exist_ok=True)
            cue = self.storage.media_root / "transitions" / "core-buzz.wav"
            logo = (Path(self.settings.branding_dir) / "logo.png") if self.settings else None
            style = CoreStyle.model_validate(compilation["style"])
            short = shorts.get(short_id)
            assert short is not None
            source_language = (short.get("requirements") or {}).get("language", "en")
            self.storage.temp_dir.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(prefix="ssf-core-", dir=self.storage.temp_dir) as tmp:
                if style.voice == "caleb":
                    if self.settings is None:
                        raise ValueError("Core voice settings are unavailable")
                    converted_moments = []
                    for index, moment in enumerate(moments):
                        if queue.is_cancelled(job.id):
                            raise JobCancelledError("render cancelled")
                        audio = Path(tmp) / f"moment-{index}.wav"
                        convert_core_moment(
                            self.media, moment, audio,
                            self.storage.media_root / "voices" / "caleb",
                            self.settings.core_rvc_python,
                        )
                        converted_moments.append(CoreMoment(
                            moment.source, moment.start_s, moment.end_s, audio,
                        ))
                    moments = converted_moments
                elif style.voice == "dub":
                    if self.settings is None:
                        raise ValueError("Core voice settings are unavailable")
                    dubbed_moments = []
                    for index, moment in enumerate(moments):
                        if queue.is_cancelled(job.id):
                            raise JobCancelledError("render cancelled")
                        audio = Path(tmp) / f"moment-{index}.wav"
                        dub_core_moment(
                            self.media,
                            moment,
                            audio,
                            transcript_text=moment_texts[index],
                            source_language=source_language,
                            output_language=style.output_language,
                            tts_voice=style.tts_voice,
                            settings=self.settings,
                        )
                        dubbed_moments.append(CoreMoment(
                            moment.source, moment.start_s, moment.end_s, audio,
                        ))
                    moments = dubbed_moments
                render_core(
                    self.media, moments, compilation["label"], path,
                    cue_path=cue if cue.is_file() else None,
                    style=style, logo_path=logo,
                )
            if queue.is_cancelled(job.id):
                raise JobCancelledError("render cancelled")
            info = self.media.probe(path)
            if not info.video or not info.audio or not info.duration_s:
                raise ValueError("rendered output is invalid")
            shorts.set_stage_output(
                short_id, output_path=str(path),
                meta={"core_compilation_id": compilation_id,
                      "validation": {"duration_s": info.duration_s,
                                     "dimensions": f"{info.video.width}x{info.video.height}",
                                     "audio_codec": info.audio.codec},
                      "review": initial_review(short["updated_at"]).to_mapping()},
            )
            shorts.set_status(short_id, "validating")
            shorts.set_status(short_id, "completed")
            repo.set_state(compilation_id, "completed")
            queue.complete(job.id, {"short_id": short_id, "output_path": str(path)})
            try:
                self._enqueue_sidecars(job, queue, compilation)
            except Exception:  # noqa: BLE001 — a sidecar failure cannot delete the completed video
                log.exception("could not enqueue Core finishing jobs for %s", short_id)
        except JobCancelledError:
            path.unlink(missing_ok=True)
            repo.set_state(compilation_id, "cancelled")
            shorts.set_status(short_id, "cancelled")
            queue.finalize_cancelled(job.id)
        except Exception as exc:
            path.unlink(missing_ok=True)
            queue.fail(job.id, f"Core render failed: {type(exc).__name__}: {exc}")
            failed = queue.get_job(job.id)
            if failed and failed.status.value == "FAILED":
                repo.set_state(compilation_id, "failed", error=str(exc)[:500])
                if (short := shorts.get(short_id)) and short["status"] not in (
                    "completed", "failed"
                ):
                    shorts.set_status(short_id, "failed", str(exc)[:500])

    def _enqueue_sidecars(self, job: Job, queue: JobQueue, compilation: dict) -> None:
        if self.settings is None:
            return
        short = ShortRepository(self.db).get(job.input["short_id"])
        if short is None:
            return
        for stage, enabled in (("thumbnail", True),
                               ("metadata", self.settings.ai_provider not in ("none", ""))):
            if not enabled:
                continue
            with contextlib.suppress(ValueError):
                queue.enqueue(
                    stage, {"short_id": job.input["short_id"]},
                    project_id=compilation["project_id"],
                    source_id=short["source_id"],
                    idempotency_key=f"short:{job.input['short_id']}:{stage}", max_attempts=2,
                )
