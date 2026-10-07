"""YouTube job runner for the worker (Phase 8, ADR-020 §5).

Dispatches ``youtube.upload`` / ``youtube.thumbnail`` jobs to the upload
service, using the same shape as ShortRunner: sync handlers moved off the
event loop with ``asyncio.to_thread``; cancellation is cooperative
(``JobCancelledError`` → ``finalize_cancelled``); any other exception fails
the job through the queue's bounded-retry policy.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import TYPE_CHECKING

from ..jobs.runner import JobCancelledError, PipelineRunner
from ..logging_setup import get_logger

if TYPE_CHECKING:
    from ..config import Settings
    from ..jobs.queue import JobQueue
    from ..models import Job
    from .service import YouTubeUploadService

log = get_logger("youtube.runner")


@dataclass
class UploadDeps:
    """Everything the runner needs; built once in the worker's amain()."""

    settings: Settings
    service: YouTubeUploadService


class UploadRunner(PipelineRunner):
    """Runs youtube.* jobs. ``CompositeRunner`` dispatches job types in
    ``YOUTUBE_JOB_TYPES`` here."""

    def __init__(self, deps: UploadDeps) -> None:
        self._deps = deps

    async def run(self, job: Job, queue: JobQueue) -> None:
        service = self._deps.service
        if job.type == "youtube.upload":
            handler = service.handle_upload
        elif job.type == "youtube.thumbnail":
            handler = service.handle_thumbnail
        elif job.type == "youtube.schedule_upload":
            handler = service.handle_schedule_upload
        elif job.type == "youtube.schedule_verify":
            handler = service.handle_schedule_verify
        else:
            queue.fail(job.id, f"no youtube handler for job type: {job.type}")
            return
        try:
            await asyncio.to_thread(handler, job, queue)
        except JobCancelledError:
            log.info(
                "youtube job cancelled",
                extra={"context": {"job_id": job.id, "type": job.type}})
            queue.finalize_cancelled(job.id)
        except Exception as exc:  # noqa: BLE001 — queue records + retries
            log.exception(
                "youtube job failed",
                extra={"context": {"job_id": job.id, "type": job.type}})
            queue.fail(job.id, f"{type(exc).__name__}: {exc}")
