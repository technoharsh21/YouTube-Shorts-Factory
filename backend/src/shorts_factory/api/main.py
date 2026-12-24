"""API application factory and entrypoint.

The API process enqueues, inspects and cancels jobs. It does NOT execute
them — execution belongs to the worker process (``ssf-worker``).
"""

from __future__ import annotations

import inspect
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Any

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from ..config import Settings, get_settings
from ..db.database import Database
from ..jobs.queue import JobQueue
from ..logging_setup import configure_logging, get_logger
from ..media.ffmpeg import FFmpegService
from ..storage.layout import StorageLayout
from .routes import router, set_state

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

log = get_logger("api.main")


class PrivateNetworkAccessMiddleware:
    """Echo the Private Network Access preflight header (loopback-only API).

    Chrome sends ``Access-Control-Request-Private-Network: true`` on
    localhost→127.0.0.1 preflights and blocks the request unless the response
    echoes ``Access-Control-Allow-Private-Network: true``. This Starlette pin's
    ``CORSMiddleware`` may not support ``allow_private_network`` (older pins), so
    the header is echoed here, outside the CORS middleware that answers the
    preflight. Newer Starlette allows it natively (see ``create_app``); this
    stays as a harmless belt-and-braces echo.
    """

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(
        self, scope: Scope, receive: Receive, send: Send
    ) -> None:
        if scope["type"] != "http" or Headers(scope=scope).get(
                "access-control-request-private-network",
                "").strip().lower() != "true":
            await self._app(scope, receive, send)
            return

        async def send_pna(message: Message) -> None:
            if message["type"] == "http.response.start":
                MutableHeaders(
                    scope=message)[
                    "access-control-allow-private-network"] = "true"
            await send(message)

        await self._app(scope, receive, send_pna)


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the FastAPI app. Pass ``settings`` in tests; defaults to env."""
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        configure_logging(settings.log_level)
        db = Database(settings.resolved_db_path())
        db.migrate()
        from ..settings_store import apply_db_overrides
        apply_db_overrides(settings, db)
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
        from .auth_deps import init_auth_deps
        from .auth_routes import init_auth_routes
        init_auth_deps(db)
        init_auth_routes(db)
        from .core_routes import init_core
        init_core(db, queue, settings)
        from .ai_routes import init_ai_routes
        from .autopilot_routes import init_autopilot_service
        from .branding_routes import init_branding_routes
        from .product_routes import init_product_routes
        from .settings_routes import init_settings_routes
        from .storage_routes import init_storage_routes
        from .template_routes import init_template_routes
        from .transition_routes import init_transition_routes
        from .vlm_routes import init_vlm_routes
        init_vlm_routes(db, settings)
        init_ai_routes(settings, db)
        init_product_routes(db, queue, storage, settings)
        init_autopilot_service(db, queue, settings, storage)
        init_storage_routes(db, storage, settings)
        init_template_routes(db, storage, settings)
        init_transition_routes(db, storage, settings)
        init_branding_routes(db, settings)
        init_settings_routes(db, settings)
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
        cors_kwargs: dict[str, Any] = {
            "allow_origins": origins,
            "allow_methods": ["*"],
            "allow_headers": ["*"],
            # fetch() reads the filename from this header on downloads
            "expose_headers": ["Content-Disposition", "Content-Length"],
        }
        # Newer Starlette (>=1.x) REJECTS private-network preflights unless
        # allow_private_network=True is passed; older pins raise a TypeError on
        # the kwarg and rely on PrivateNetworkAccessMiddleware below instead.
        if "allow_private_network" in inspect.signature(
            CORSMiddleware.__init__
        ).parameters:
            cors_kwargs["allow_private_network"] = True
        app.add_middleware(CORSMiddleware, **cors_kwargs)
        # Added LAST so it wraps CORSMiddleware (which answers preflights)
        # and can echo the PNA header on its response.
        app.add_middleware(PrivateNetworkAccessMiddleware)
    app.include_router(router)
    from .ai_routes import _ai
    from .auth_routes import router as auth_router
    from .autopilot_routes import _router as autopilot_router
    from .branding_routes import router as branding_router
    from .core_routes import router as core_router
    from .product_routes import router as product_router
    from .settings_routes import _settings_router
    from .storage_routes import router as storage_router
    from .template_routes import router as template_router
    app.include_router(auth_router)
    app.include_router(_ai)
    app.include_router(core_router)
    app.include_router(product_router)
    app.include_router(autopilot_router)
    app.include_router(storage_router)
    app.include_router(template_router)
    app.include_router(branding_router)
    app.include_router(_settings_router)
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
