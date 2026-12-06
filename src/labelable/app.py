"""FastAPI application factory for Labelable."""

import asyncio
import logging
import sys
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI
from starlette.responses import Response
from starlette.routing import Route

from labelable import __version__
from labelable.api import auth
from labelable.api import routes as api_routes
from labelable.api import ui as ui_routes
from labelable.config import AppConfig, load_config_async, load_templates, settings
from labelable.printers import BasePrinter, create_printer
from labelable.queue import PrintQueue
from labelable.templates.image_engine import ImageTemplateEngine
from labelable.templates.jinja_engine import JinjaTemplateEngine


class IngressPathMiddleware:
    """Middleware to handle Home Assistant Ingress path prefix.

    Sets the ASGI root_path from X-Ingress-Path header so FastAPI
    and FastUI properly handle the ingress proxy prefix. The header is only
    trusted from a configured ingress proxy on the ingress port.

    When require_ingress=True (dual HTTP+HTTPS mode), HTTP requests
    that did not come through the ingress proxy are rejected with 403. This prevents direct
    access to the HTTP port — only HA Ingress should use it.
    """

    def __init__(self, app, require_ingress: bool = False):
        self.app = app
        self.require_ingress = require_ingress

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            # Only honoured from the HA ingress proxy on the ingress port;
            # a spoofed header is ignored (see api/auth.py)
            ingress_path = auth.ingress_path(scope)
            if ingress_path:
                scope = scope.copy()
                scope["root_path"] = ingress_path.rstrip("/")
            elif self.require_ingress and scope.get("scheme") != "https":
                # Block non-ingress requests on the HTTP port only
                response = Response(
                    content="Forbidden: use HTTPS port for direct access",
                    status_code=403,
                    media_type="text/plain",
                )
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)


logger = logging.getLogger(__name__)

# Application state
_printers: dict[str, BasePrinter] = {}
_templates: dict = {}
_queue: PrintQueue | None = None
_jinja_engine: JinjaTemplateEngine | None = None
_image_engine: ImageTemplateEngine | None = None
_config: AppConfig | None = None


async def _watch_cert_files(certfile: Path, keyfile: Path) -> None:
    """Watch TLS cert files and exit when they change, triggering a restart."""
    cert_mtime = certfile.stat().st_mtime
    key_mtime = keyfile.stat().st_mtime
    logger.info("Watching TLS certificate files for changes")

    while True:
        await asyncio.sleep(60)
        try:
            new_cert_mtime = certfile.stat().st_mtime
            new_key_mtime = keyfile.stat().st_mtime
            if new_cert_mtime != cert_mtime or new_key_mtime != key_mtime:
                logger.info("Certificate files changed, shutting down for restart...")
                sys.exit(0)
        except OSError:
            pass


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan handler for startup/shutdown."""
    global _printers, _templates, _queue, _jinja_engine, _image_engine, _config

    # Load configuration (with optional HA auto-discovery)
    logger.info(f"Loading configuration from {settings.config_file}")
    _config = await load_config_async(settings.config_file)

    # Resolve fonts directory
    fonts_path = Path(_config.fonts_dir)
    if not fonts_path.is_absolute():
        fonts_path = settings.config_file.parent / fonts_path
    if _config.download_google_fonts:
        logger.info(f"Google Fonts downloading enabled, fonts dir: {fonts_path}")

    # Load templates
    templates_path = Path(_config.templates_dir)
    if not templates_path.is_absolute():
        templates_path = settings.config_file.parent / templates_path
    logger.info(f"Loading templates from {templates_path}")
    template_result = load_templates(
        templates_path,
        fonts_dir=fonts_path,
        download_google_fonts=_config.download_google_fonts,
    )
    _templates = template_result.templates
    _template_warnings = template_result.warnings
    logger.info(f"Loaded {len(_templates)} templates")
    if _template_warnings:
        for warning in _template_warnings:
            logger.warning(warning)

    # Initialize template engines
    _jinja_engine = JinjaTemplateEngine()
    # Image element sources resolve inside the templates directory only
    _image_engine = ImageTemplateEngine(
        custom_font_paths=[str(fonts_path)] if fonts_path.exists() else None,
        image_paths=[templates_path],
    )

    # Initialize print queue
    _queue = PrintQueue(timeout_seconds=_config.queue_timeout_seconds)

    # Initialize printers
    for printer_config in _config.printers:
        if not printer_config.enabled:
            logger.info(f"Skipping disabled printer: {printer_config.name}")
            continue

        try:
            printer = create_printer(printer_config)
            _printers[printer_config.name] = printer
            logger.info(f"Initialized printer: {printer_config.name} ({printer_config.type})")

            # Start queue worker for this printer
            await _queue.start_worker(printer)
        except Exception as e:
            logger.error(f"Failed to initialize printer {printer_config.name}: {e}")

    # Ingress trust and API key, shared by REST, the UI action routes and MCP
    auth.configure(_config.api_key, _config.ingress_trusted_proxies, settings.port)

    # Set state for routes
    api_routes.set_app_state(
        _printers,
        _templates,
        _queue,
        _jinja_engine,
        _image_engine,
        api_key=_config.api_key,
        templates_path=templates_path,
        fonts_dir=fonts_path,
        download_google_fonts=_config.download_google_fonts,
    )
    ui_routes.set_app_state(
        _printers,
        _templates,
        _queue,
        _jinja_engine,
        _image_engine,
        user_mapping=_config.user_mapping,
        default_user=_config.default_user,
        templates_path=templates_path,
        template_warnings=_template_warnings,
        fonts_dir=fonts_path,
        download_google_fonts=_config.download_google_fonts,
    )

    async with AsyncExitStack() as stack:
        # Start Cloudflare Queue consumer if enabled
        cf_consumer_task = None
        if _config.cloudflare_queue.enabled:
            from labelable.integrations.cloudflare_queue import run_cloudflare_queue_consumer

            cf_consumer_task = asyncio.create_task(
                run_cloudflare_queue_consumer(
                    _config,
                    _templates,
                    _printers,
                    _queue,
                    _jinja_engine,
                    _image_engine,
                ),
                name="cloudflare-queue-consumer",
            )
            logger.info("Cloudflare Queue consumer task started")

        # Mount MCP server if enabled. MCP prints and can write templates, so
        # it is never mounted without an API key to protect it.
        if _config.mcp_enabled and not _config.api_key:
            logger.error(
                "MCP is enabled (mcp_enabled: true) but no api_key is configured: "
                "NOT mounting /mcp. Set api_key to enable it."
            )
        elif _config.mcp_enabled:
            try:
                from mcp.server.streamable_http_manager import (
                    StreamableHTTPASGIApp,
                    StreamableHTTPSessionManager,
                )

                from labelable.api.mcp_server import create_mcp_server
                from labelable.api.mcp_server import set_app_state as mcp_set_state

                mcp_set_state(
                    _printers,
                    _templates,
                    _queue,
                    _jinja_engine,
                    _image_engine,
                    api_key=_config.api_key,
                    templates_path=templates_path,
                    fonts_dir=fonts_path,
                    download_google_fonts=_config.download_google_fonts,
                )
                mcp = create_mcp_server(allow_template_writes=_config.mcp_allow_template_writes)

                # Manage session manager lifecycle directly (bypass streamable_http_app()
                # which bundles its own lifespan and internal /mcp route that don't work
                # when mounted as a sub-app)
                session_manager = StreamableHTTPSessionManager(
                    app=mcp._lowlevel_server,
                    json_response=False,
                    stateless=True,
                )
                await stack.enter_async_context(session_manager.run())

                # Add route before the catch-all SPA route; leave methods unset
                # so Starlette treats the endpoint as ASGI (accepts all methods)
                mcp_asgi_app = auth.McpAuthMiddleware(StreamableHTTPASGIApp(session_manager), str(_config.api_key))
                app.router.routes.insert(0, Route("/mcp", endpoint=mcp_asgi_app))
                logger.info(
                    "MCP server mounted at /mcp (API key required, template writes %s)",
                    "enabled" if _config.mcp_allow_template_writes else "disabled",
                )
            except ImportError:
                logger.warning("MCP enabled but 'mcp' package not installed. Install with: uv sync --group mcp")

        # Start TLS cert file watcher if SSL is configured
        cert_watcher_task = None
        if settings.ssl_certfile and settings.ssl_keyfile:
            cert_watcher_task = asyncio.create_task(_watch_cert_files(settings.ssl_certfile, settings.ssl_keyfile))

        logger.info("Labelable startup complete")

        yield

        # Shutdown
        logger.info("Labelable shutting down")

        # Cancel background tasks
        if cf_consumer_task:
            cf_consumer_task.cancel()
        if cert_watcher_task:
            cert_watcher_task.cancel()

        # Stop queue workers
        if _queue:
            await _queue.stop_all()

        # Disconnect printers
        for printer in _printers.values():
            try:
                await printer.disconnect()
            except Exception as e:
                logger.error(f"Error disconnecting printer {printer.name}: {e}")

        logger.info("Labelable shutdown complete")


def create_app() -> FastAPI:
    """Create and configure the FastAPI application."""
    app = FastAPI(
        title="Labelable",
        description="A general purpose label printing API and UI",
        version=__version__,
        lifespan=lifespan,
    )

    # Add middleware for HA Ingress path handling
    # In dual HTTP+HTTPS mode, require X-Ingress-Path on HTTP to block direct access
    import os

    require_ingress = os.environ.get("LABELABLE_DUAL_HTTP") == "1"
    app.add_middleware(IngressPathMiddleware, require_ingress=require_ingress)

    # Include routers with API key auth for API routes
    app.include_router(
        api_routes.router,
        dependencies=[Depends(api_routes.verify_api_key)],
    )
    app.include_router(ui_routes.router)

    return app


# Default app instance for uvicorn
app = create_app()
