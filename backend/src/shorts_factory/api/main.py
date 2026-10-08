"""API application factory and entrypoint.

The API process enqueues, inspects and cancels jobs. It does NOT execute
them — execution belongs to the worker process (``ssf-worker``).
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from ..config import Settings, get_settings
from ..db.database import Database
from ..jobs.queue import JobQueue
from ..logging_setup import configure_logging, get_logger
from ..media.ffmpeg import FFmpegService
from ..storage.layout import StorageLayout
from .batch_routes import init_batch_service
from .offline_routes import init_offline_service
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
        ffmpeg_ok = FFmpegService.from_settings(settings).is_available()
        if not ffmpeg_ok:
            log.warning("ffmpeg/ffprobe not available — media stages "
                        "will fail until installed")
        set_state(db, queue, storage, settings=settings,
                  ffmpeg_available=ffmpeg_ok)
        from .openshorts_routes import init_openshorts_service
        from .youtube_routes import init_youtube_service
        init_youtube_service(db, queue, settings)
        init_openshorts_service(db, queue, settings, storage)
        init_offline_service(db, queue, storage, settings)
        init_batch_service(db, queue, settings)
        from .ai_routes import init_ai_routes
        from .product_routes import init_product_routes
        from .vlm_routes import init_vlm_routes
        init_vlm_routes(db, settings)
        init_ai_routes(settings)
        init_product_routes(db, queue, storage, settings)
        log.info("api started", extra={"context": {
            "db_path": str(db.path), "media_root": str(storage.media_root),
            "ffmpeg_available": ffmpeg_ok}})
        yield
        log.info("api stopped")

    app = FastAPI(
        title="YouTube Shorts Factory",
        version="0.1.0",
        lifespan=lifespan,
    )
    # The web app runs on its own port, so every browser call is
    # cross-origin. Only the configured origins get through; the API
    # itself is unauthenticated and stays bound to 127.0.0.1 by default.
    origins = settings.cors_origins()
    if origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=origins,
            allow_methods=["*"],
            allow_headers=["*"],
            # Chrome sends Access-Control-Request-Private-Network on
            # localhost→127.0.0.1 preflights; rejecting it surfaces in the
            # browser as a CORS error. The API is loopback-only by default.
            allow_private_network=True,
            # fetch() reads the filename from this header on downloads
            expose_headers=["Content-Disposition", "Content-Length"],
        )
    app.include_router(router)
    from .ai_routes import _ai
    from .product_routes import router as product_router
    app.include_router(_ai)
    app.include_router(product_router)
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
