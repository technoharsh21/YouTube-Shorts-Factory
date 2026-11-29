"""Worker process entrypoint (``ssf-worker``).

Claims jobs from the persistent queue and executes them via the
TestRunner. Recovers stale jobs on startup (jobs left RUNNING by an
unclean shutdown are requeued or failed).
"""

from __future__ import annotations

import asyncio
import contextlib
import signal
from typing import Any

from ..config import Settings, get_settings
from ..core.batch import sync_active_core_batches
from ..core.worker import CoreRunner
from ..db.database import Database
from ..db.repos import (
    AiJobRepository,
    ArtifactRepository,
    CandidateRepository,
    CandidateRunRepository,
    ShortRepository,
    SourceVideoRepository,
)
from ..jobs.queue import JobQueue
from ..jobs.runner import PipelineRunner, TestRunner
from ..logging_setup import configure_logging, get_logger
from ..media.ffmpeg import FFmpegService
from ..models import Job
from ..pipeline import (
    CANDIDATE_JOB_TYPES,
    SHORT_JOB_TYPES,
    STAGE_ORDER,
    CandidateDeps,
    CandidateRunner,
    ShortDeps,
    ShortRunner,
    StageDeps,
    StageRunner,
)
from ..storage.layout import StorageLayout

log = get_logger("worker.main")


class CompositeRunner(PipelineRunner):
    """Dispatches by job type: ``test.*`` to the Phase 1 TestRunner,
    analysis stages to the Phase 2 StageRunner, candidate stages
    (``generate/deduplicate/evaluate/score/rank``) to the Phase 3
    CandidateRunner, short stages
    (``narrate/time/tts/compose/render/validate``) to the Phase 4
    ShortRunner, batch stages (``batch.select``) to the Phase 11
    BatchRunner."""

    def __init__(
        self,
        test_runner: TestRunner,
        stage_runner: StageRunner,
        candidate_runner: CandidateRunner | None = None,
        short_runner: ShortRunner | None = None,
        core_runner: CoreRunner | None = None,
        db: Database | None = None,
        settings: Settings | None = None,
        on_before_run: Any = None,
    ) -> None:
        self._test = test_runner
        self._stages = stage_runner
        self._candidates = candidate_runner
        self._shorts = short_runner
        self._core = core_runner
        self._db = db
        self._settings = settings
        self._on_before_run = on_before_run

    async def run(self, job: Job, queue: JobQueue) -> None:
        if self._on_before_run is not None:
            self._on_before_run()
        if job.type in STAGE_ORDER:
            await self._stages.run(job, queue)
            if self._db is not None:
                await asyncio.to_thread(sync_active_core_batches, self._db, queue, self._settings)
        elif job.type in CANDIDATE_JOB_TYPES and self._candidates is not None:
            await self._candidates.run(job, queue)
            if self._db is not None:
                await asyncio.to_thread(sync_active_core_batches, self._db, queue, self._settings)
        elif job.type in SHORT_JOB_TYPES and self._shorts is not None:
            await self._shorts.run(job, queue)
        elif job.type in ("core.bgm", "core.render") and self._core is not None:
            await self._core.run(job, queue)
        elif job.type.startswith("test."):
            await self._test.run(job, queue)
        else:
            queue.fail(job.id, f"no runner registered for job type: {job.type}")


async def amain(settings: Settings) -> None:
    configure_logging(settings.log_level)
    db = Database(settings.resolved_db_path())
    db.migrate()
    from ..settings_store import apply_db_overrides
    apply_db_overrides(settings, db)
    storage = StorageLayout(settings.resolved_media_root(), settings.resolved_temp_dir())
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
    candidate_deps = CandidateDeps(
        sources=SourceVideoRepository(db),
        artifacts=ArtifactRepository(db),
        runs=CandidateRunRepository(db),
        candidates=CandidateRepository(db),
        ai_jobs=AiJobRepository(db),
        settings=settings,
        storage=storage,
        media=media,
    )
    short_deps = ShortDeps(
        sources=SourceVideoRepository(db),
        artifacts=ArtifactRepository(db),
        runs=CandidateRunRepository(db),
        candidates=CandidateRepository(db),
        shorts=ShortRepository(db),
        ai_jobs=AiJobRepository(db),
        storage=storage,
        settings=settings,
        media=media,
        db=db,
    )

    def make_runner() -> PipelineRunner:
        # ``upload_runner`` is bound below, before the queue starts
        # consuming — the closure resolves it lazily by design.
        return CompositeRunner(
            TestRunner(),
            StageRunner(deps),
            CandidateRunner(candidate_deps),
            ShortRunner(short_deps),
            CoreRunner(db, storage, media, settings),
            db=db,
            settings=settings,
            on_before_run=lambda: apply_db_overrides(settings, db),
        )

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
