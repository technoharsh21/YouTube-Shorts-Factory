"""Worker process entrypoint (``ssf-worker``).

Claims jobs from the persistent queue and executes them via the
TestRunner. Recovers stale jobs on startup (jobs left RUNNING by an
unclean shutdown are requeued or failed).
"""

from __future__ import annotations

import asyncio
import contextlib
import signal

from ..config import Settings, get_settings
from ..db.database import Database
from ..db.repos import ArtifactRepository, SourceVideoRepository
from ..jobs.queue import JobQueue
from ..jobs.runner import PipelineRunner, TestRunner
from ..logging_setup import configure_logging, get_logger
from ..media.ffmpeg import FFmpegService
from ..models import Job
from ..pipeline import STAGE_ORDER, StageDeps, StageRunner
from ..storage.layout import StorageLayout

log = get_logger("worker.main")


class CompositeRunner(PipelineRunner):
    """Dispatches by job type: ``test.*`` to the Phase 1 TestRunner,
    everything else to the Phase 2 pipeline StageRunner."""

    def __init__(self, test_runner: TestRunner, stage_runner: StageRunner) -> None:
        self._test = test_runner
        self._stages = stage_runner

    async def run(self, job: Job, queue: JobQueue) -> None:
        if job.type in STAGE_ORDER:
            await self._stages.run(job, queue)
        elif job.type.startswith("test."):
            await self._test.run(job, queue)
        else:
            queue.fail(job.id, f"no runner registered for job type: {job.type}")


async def amain(settings: Settings) -> None:
    configure_logging(settings.log_level)
    db = Database(settings.resolved_db_path())
    db.migrate()
    storage = StorageLayout(
        settings.resolved_media_root(), settings.resolved_temp_dir()
    )
    storage.ensure_root()

    media = FFmpegService.from_settings(settings)
    if not media.is_available():
        log.warning("ffmpeg/ffprobe not available — media stages will fail")

    deps = StageDeps(
        sources=SourceVideoRepository(db),
        artifacts=ArtifactRepository(db),
        storage=storage,
        settings=settings,
        media=media,
    )

    def make_runner() -> PipelineRunner:
        return CompositeRunner(TestRunner(), StageRunner(deps))

    queue = JobQueue(db, settings, make_runner=make_runner)

    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(NotImplementedError):
            loop.add_signal_handler(sig, stop_event.set)

    await queue.start()
    log.info("worker ready", extra={"context": {"worker_id": settings.worker_id}})
    await stop_event.wait()
    log.info("shutdown requested")
    await queue.stop()


def run() -> None:
    """Console-script entrypoint (``ssf-worker``)."""
    settings = get_settings()
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(amain(settings))
