"""External-provider job runner (Phase 9 Part A).

Same shape as :class:`shorts_factory.youtube.runner.UploadRunner`: sync
handler off the event loop, cooperative cancellation, queue-owned retry.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import TYPE_CHECKING

from ..jobs.runner import JobCancelledError, PipelineRunner
from ..logging_setup import get_logger

if TYPE_CHECKING:
    from ..jobs.queue import JobQueue
    from ..models import Job
    from .service import OpenShortsService

log = get_logger("external.runner")


@dataclass
class ExternalDeps:
    service: OpenShortsService


class ExternalRunner(PipelineRunner):
    """Runs ``external.openshorts.process`` jobs."""

    def __init__(self, deps: ExternalDeps) -> None:
        self._deps = deps

    async def run(self, job: Job, queue: JobQueue) -> None:
        service = self._deps.service
        if job.type == "external.openshorts.process":
            if service.client is None:
                queue.fail(
                    job.id, "openshorts provider disabled/unconfigured")
                return
            try:
                await asyncio.to_thread(
                    service.handle_process, job, queue)
            except JobCancelledError:
                log.info("external job cancelled",
                         extra={"context": {"job_id": job.id}})
                queue.finalize_cancelled(job.id)
            except Exception as exc:  # noqa: BLE001 — queue records + retries
                log.exception("external job failed",
                              extra={"context": {"job_id": job.id}})
                queue.fail(job.id, f"{type(exc).__name__}: {exc}")
            return
        queue.fail(job.id, f"no external handler for job type: {job.type}")
