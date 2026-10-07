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
from ..db.repos import (
    AiJobRepository,
    ArtifactRepository,
    CandidateRepository,
    CandidateRunRepository,
    ShortRepository,
    SourceVideoRepository,
    YouTubeConnectionRepository,
    YouTubeUploadRepository,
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
from ..youtube import (
    YOUTUBE_JOB_TYPES,
    UploadDeps,
    UploadRunner,
    YouTubeUploadService,
)
from ..youtube.fake import make_youtube_client
from ..youtube.keystore import TokenKeyStore

log = get_logger("worker.main")


class CompositeRunner(PipelineRunner):
    """Dispatches by job type: ``test.*`` to the Phase 1 TestRunner,
    analysis stages to the Phase 2 StageRunner, candidate stages
    (``generate/deduplicate/evaluate/score/rank``) to the Phase 3
    CandidateRunner, short stages
    (``narrate/time/tts/compose/render/validate``) to the Phase 4
    ShortRunner."""

    def __init__(
        self,
        test_runner: TestRunner,
        stage_runner: StageRunner,
        candidate_runner: CandidateRunner | None = None,
        short_runner: ShortRunner | None = None,
        upload_runner: UploadRunner | None = None,
    ) -> None:
        self._test = test_runner
        self._stages = stage_runner
        self._candidates = candidate_runner
        self._shorts = short_runner
        self._uploads = upload_runner

    async def run(self, job: Job, queue: JobQueue) -> None:
        if job.type in STAGE_ORDER:
            await self._stages.run(job, queue)
        elif job.type in CANDIDATE_JOB_TYPES and self._candidates is not None:
            await self._candidates.run(job, queue)
        elif job.type in SHORT_JOB_TYPES and self._shorts is not None:
            await self._shorts.run(job, queue)
        elif job.type in YOUTUBE_JOB_TYPES and self._uploads is not None:
            await self._uploads.run(job, queue)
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
    )

    conns = YouTubeConnectionRepository(db)
    conns.ensure_singleton()

    def make_runner() -> PipelineRunner:
        # ``upload_runner`` is bound below, before the queue starts
        # consuming — the closure resolves it lazily by design.
        return CompositeRunner(
            TestRunner(), StageRunner(deps),
            CandidateRunner(candidate_deps), ShortRunner(short_deps),
            upload_runner)

    queue = JobQueue(db, settings, make_runner=make_runner)
    upload_service = YouTubeUploadService(
        db=db,
        queue=queue,
        settings=settings,
        client=make_youtube_client(settings),
        upload_repo=YouTubeUploadRepository(db),
        conn_repo=conns,
        keystore=TokenKeyStore(
            settings, settings.resolved_db_path().parent / "secrets"),
    )
    upload_runner = UploadRunner(
        UploadDeps(settings=settings, service=upload_service))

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
