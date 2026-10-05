"""API application factory and entrypoint.

The API process enqueues, inspects and cancels jobs. It does NOT execute
them — execution belongs to the worker process (``ssf-worker``).
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

from fastapi import FastAPI

from ..config import Settings, get_settings
from ..db.database import Database
from ..jobs.queue import JobQueue
from ..logging_setup import configure_logging, get_logger
from ..storage.layout import StorageLayout
from .routes import router, set_state

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

log = get_logger("api.main")


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the FastAPI app. Pass ``settings`` in tests; defaults to env."""
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        configure_logging(settings.log_level)
        db = Database(settings.resolved_db_path())
        db.migrate()
        storage = StorageLayout(
            settings.resolved_media_root(), settings.resolved_temp_dir()
        )
        storage.ensure_root()
        # Queue is used for enqueue/cancel/status only; no worker loop here.
        queue = JobQueue(db, settings)
        set_state(db, queue, storage)
        log.info("api started", extra={"context": {
            "db_path": str(db.path), "media_root": str(storage.media_root)}})
        yield
        log.info("api stopped")

    app = FastAPI(
        title="YouTube Shorts Factory",
        version="0.1.0",
        lifespan=lifespan,
    )
    app.include_router(router)
    return app


def run() -> None:
    """Console-script entrypoint (``ssf-api``)."""
    import uvicorn

    settings = get_settings()
    uvicorn.run(
        "shorts_factory.api.main:app",
        host=settings.api_host,
        port=settings.api_port,
        reload=False,
    )


app = create_app()
