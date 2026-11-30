"""FastAPI application factory."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Callable, Optional

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.datastructures import MutableHeaders

from . import services
from .config import Settings, ensure_config, load_settings
from .db import init_db
from .errors import AppError
from .mcp_server import MCPTokenMiddleware, build_mcp
from .routers import auth, backup, issues, meta, projects, tokens, users
from .s3_backup import S3BackupRunner

logger = logging.getLogger("devopstodo")

STATIC_DIR = Path(__file__).resolve().parent / "static"


class SecurityHeadersMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers.setdefault("X-Content-Type-Options", "nosniff")
                headers.setdefault("X-Frame-Options", "DENY")
                headers.setdefault("Referrer-Policy", "no-referrer")
                headers.setdefault(
                    "Content-Security-Policy",
                    "default-src 'self'; img-src 'self' data:; "
                    "style-src 'self' 'unsafe-inline'; script-src 'self'; "
                    "connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; "
                    "form-action 'self'",
                )
            await send(message)

        await self.app(scope, receive, send_with_headers)


def create_app(
    settings: Optional[Settings] = None,
    s3_client_factory: Optional[Callable[[], object]] = None,
) -> FastAPI:
    if settings is None:
        settings = load_settings(ensure_config())

    init_db(settings.db_path)
    services.ensure_builtin_users(settings)

    mcp_server = build_mcp(settings) if settings.mcp_enabled else None
    s3_runner = (
        S3BackupRunner(settings, client_factory=s3_client_factory)
        if settings.backup_s3.enabled
        else None
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if s3_runner is not None:
            await s3_runner.restore_on_startup()
            # S3 being enabled means "back up on start" as well as daily.
            await s3_runner.run_once()
            s3_runner.start()
        try:
            if mcp_server is not None:
                async with mcp_server.session_manager.run():
                    yield
            else:
                yield
        finally:
            if s3_runner is not None:
                await s3_runner.stop()

    app = FastAPI(
        title=settings.app_name,
        version="0.1.0",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state.settings = settings
    app.state.login_limiter = auth.LoginRateLimiter()
    app.state.s3_backup = s3_runner
    app.add_middleware(SecurityHeadersMiddleware)

    @app.exception_handler(AppError)
    async def handle_app_error(request: Request, exc: AppError):
        return JSONResponse({"detail": exc.message}, status_code=exc.status_code)

    app.include_router(auth.router)
    app.include_router(meta.router)
    app.include_router(projects.router)
    app.include_router(issues.router)
    app.include_router(users.router)
    app.include_router(tokens.router)
    app.include_router(backup.router)

    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(
            STATIC_DIR / "index.html", headers={"Cache-Control": "no-cache"}
        )

    @app.get("/favicon.ico", include_in_schema=False)
    def favicon():
        return Response(status_code=204)

    if mcp_server is not None:
        mcp_app = mcp_server.streamable_http_app(
            streamable_http_path=settings.mcp_path
        )
        # Mounted last so API/static routes win; at "/" so the MCP endpoint
        # keeps its exact configured path (e.g. /mcp) without a redirect.
        app.mount("/", MCPTokenMiddleware(mcp_app, settings))
        logger.info("MCP server mounted at %s", settings.mcp_path)

    return app
