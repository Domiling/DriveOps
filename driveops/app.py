"""FastAPI application factory.

Startup order (lifespan):
  ensure data dir -> connect SQLite (WAL) -> run migrations (fail-fast)
A MigrationError aborts startup with a clear message; a half-migrated database
never serves traffic.
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

from . import db, i18n, migrations
from .api import audit as api_audit
from .api import auth as api_auth
from .api import backup as api_backup
from .api import cards as api_cards
from .api import expenses as api_expenses
from .api import orders as api_orders
from .api import platforms as api_platforms
from .api import reports as api_reports
from .api import shifts as api_shifts
from .api import system as api_system
from .api import tokens as api_tokens
from .api import trash as api_trash
from .api.deps import CSRF_COOKIE, CSRF_HEADER, SESSION_COOKIE, UNSAFE_METHODS, csrf_error_response
from .api.response import error_response, server_error_response
from .config import Config, load_config
from .security import constant_time_equals, new_csrf_token
from .version import APP_NAME, __version__
from .web.routes import router as web_router
from .web.templates import STATIC_DIR, templates

logger = logging.getLogger("driveops")


class SecurityMiddleware(BaseHTTPMiddleware):
    """CSRF protection for cookie-based writes + CSRF cookie bootstrap for pages."""

    async def dispatch(self, request: Request, call_next):
        cfg: Config = request.app.state.config
        path = request.url.path

        if request.method in UNSAFE_METHODS:
            # CSRF applies to cookie-borne writes (session or csrf cookie present).
            # Requests without cookies have no CSRF surface and fall through to
            # auth checks (=> 401). X-API-Token clients are not cookie-based.
            cookie_context = request.cookies.get(SESSION_COOKIE) or request.cookies.get(CSRF_COOKIE)
            if cookie_context and not request.headers.get("x-api-token"):
                cookie = request.cookies.get(CSRF_COOKIE)
                header = request.headers.get(CSRF_HEADER)
                if not cookie or not header or not constant_time_equals(cookie, header):
                    return csrf_error_response()

        response = await call_next(request)

        # Make sure any rendered page leaves the browser with a CSRF cookie.
        if (request.method == "GET"
                and not path.startswith("/api")
                and not path.startswith("/static")
                and CSRF_COOKIE not in request.cookies):
            response.set_cookie(
                CSRF_COOKIE, new_csrf_token(), max_age=cfg.session_lifetime_hours * 3600,
                path="/", httponly=False, samesite="lax",
                secure=cfg.cookie_secure_for(request.url.scheme),
            )
        return response


def create_app(config: Config | None = None) -> FastAPI:
    from .errors import ApiError  # local import keeps module import cycle-free

    if config is None:
        config = load_config()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        cfg: Config = app.state.config
        cfg.data_dir.mkdir(parents=True, exist_ok=True)
        cfg.ensure_secret()
        conn = db.connect(cfg)
        try:
            ran = migrations.run_migrations(conn, migrations.DEFAULT_MIGRATIONS_DIR)
            if ran:
                logger.info("applied migrations: %s", ", ".join(ran))
        except migrations.MigrationError as exc:
            logger.critical("startup aborted: %s", exc)
            raise
        finally:
            conn.close()
        yield

    docs_kwargs = {}
    if not config.docs_enabled:
        docs_kwargs = {"docs_url": None, "redoc_url": None, "openapi_url": None}

    app = FastAPI(
        title=APP_NAME,
        version=__version__,
        lifespan=lifespan,
        **docs_kwargs,
    )
    app.state.config = config

    # ---- exception handlers (uniform envelope) ---------------------------
    @app.exception_handler(ApiError)
    async def handle_api_error(_request: Request, exc: ApiError):
        return error_response(exc.status_code, exc.message)

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(_request: Request, exc: RequestValidationError):
        parts = []
        for err in exc.errors():
            loc = ".".join(str(x) for x in err.get("loc", [])[1:])
            parts.append(f"{loc}: {err.get('msg', 'invalid')}")
        detail = "; ".join(parts) or "invalid request"
        return error_response(400, i18n.t("err.validation", detail=detail))

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_exception(_request: Request, exc: StarletteHTTPException):
        message = i18n.t("err.not_found") if exc.status_code == 404 else (exc.detail or "error")
        return error_response(exc.status_code, message)

    @app.exception_handler(Exception)
    async def handle_unexpected(_request: Request, exc: Exception):
        logger.exception("unhandled error: %s", exc)
        return server_error_response()

    # ---- middleware -------------------------------------------------------
    app.add_middleware(SecurityMiddleware)

    # ---- routes -----------------------------------------------------------
    app.include_router(api_system.router)
    app.include_router(api_auth.router)
    app.include_router(api_platforms.router)
    app.include_router(api_shifts.router)
    app.include_router(api_orders.router)
    app.include_router(api_expenses.router)
    app.include_router(api_expenses.categories_router)
    app.include_router(api_cards.router)
    app.include_router(api_cards.types_router)
    app.include_router(api_cards.tiers_router)
    app.include_router(api_reports.router)
    app.include_router(api_trash.router)
    app.include_router(api_audit.router)
    app.include_router(api_tokens.router)
    app.include_router(api_backup.router)
    app.include_router(web_router)

    static_dir = STATIC_DIR
    app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

    return app
