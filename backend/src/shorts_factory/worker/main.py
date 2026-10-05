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
from ..jobs.queue import JobQueue
from ..jobs.runner import TestRunner
from ..logging_setup import configure_logging, get_logger
from ..storage.layout import StorageLayout

log = get_logger("worker.main")


async def amain(settings: Settings) -> None:
    configure_logging(settings.log_level)
    db = Database(settings.resolved_db_path())
    db.migrate()
    storage = StorageLayout(
        settings.resolved_media_root(), settings.resolved_temp_dir()
    )
    storage.ensure_root()

    queue = JobQueue(db, settings, make_runner=TestRunner)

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
