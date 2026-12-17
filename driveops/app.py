"""FastAPI 应用工厂。

启动顺序（lifespan）：
  确保数据目录 -> 连接 SQLite（WAL）-> 执行迁移（快速失败）
MigrationError 会以清晰的错误信息中止启动；半迁移状态的数据库绝不对外服务。
"""

from __future__ import annotations

import ipaddress
import logging
from contextlib import asynccontextmanager
from pathlib import Path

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
from .api import settings as api_settings
from .api import shifts as api_shifts
from .api import system as api_system
from .api import tokens as api_tokens
from .api import trash as api_trash
from .api.deps import CSRF_COOKIE, CSRF_HEADER, SESSION_COOKIE, UNSAFE_METHODS, csrf_error_response
from .api.response import error_response, server_error_response
from .config import Config, load_config
from .security import constant_time_equals, new_csrf_token
from .services import backup_manager, settings, upgrade
from .version import APP_NAME, __version__
from .web.routes import router as web_router
from .web.templates import STATIC_DIR, templates

logger = logging.getLogger("driveops")
if not logger.handlers and logger.level == logging.NOTSET:
    # 启动自检信息（库路径、integrity_check、监听告警）默认要可见，
    # 否则 INFO 级日志在无 handler 时会被 Python 默认级别吞掉。
    _handler = logging.StreamHandler()
    _handler.setFormatter(logging.Formatter("%(levelname)s:     %(message)s"))
    logger.addHandler(_handler)
    logger.setLevel(logging.INFO)


def _warn_non_loopback_bind(cfg: Config) -> None:
    """监听地址不是回环地址时告警（含 0.0.0.0 / :: / 空值等全部接口绑定）。"""
    host = (cfg.host or "").strip("[]").lower()
    if host == "localhost":
        return
    try:
        if ipaddress.ip_address(host).is_loopback:
            return
    except ValueError:
        pass  # 主机名或非法地址，按非回环处理
    logger.warning(
        "server binds to non-loopback address %s:%s - the service is reachable from the network",
        cfg.host, cfg.port,
    )


class SecurityMiddleware(BaseHTTPMiddleware):
    """针对基于 Cookie 写操作的 CSRF 校验，并为页面下发 CSRF Cookie。"""

    async def dispatch(self, request: Request, call_next):
        cfg: Config = request.app.state.config
        path = request.url.path

        if request.method in UNSAFE_METHODS:
            # CSRF 仅作用于携带 Cookie 的写请求（存在 session 或 csrf cookie）。
            # 不带 Cookie 的请求没有 CSRF 攻击面，直接交给后续鉴权（=> 401）。
            # 携带 X-API-Token 的客户端不走 Cookie。
            cookie_context = request.cookies.get(SESSION_COOKIE) or request.cookies.get(CSRF_COOKIE)
            if cookie_context and not request.headers.get("x-api-token"):
                cookie = request.cookies.get(CSRF_COOKIE)
                header = request.headers.get(CSRF_HEADER)
                if not cookie or not header or not constant_time_equals(cookie, header):
                    return csrf_error_response()
            # 升级执行期间拒绝并发业务写入（升级端点自身除外，用于返回进度/冲突提示）。
            if (path.startswith("/api/v1/")
                    and path != "/api/v1/system/upgrade"
                    and upgrade.is_upgrade_running(cfg)):
                return error_response(409, i18n.t("err.upgrade_in_progress"))

        response = await call_next(request)

        # 确保每个渲染出的页面在离开服务器时都带上 CSRF cookie。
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
    from .errors import ApiError  # 局部导入，避免模块级循环导入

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

        # 启动自检：打印库绝对路径与完整性结果；库损坏属于不可接受的状态，
        # 必须启动即失败，而不是运行中祈祷。
        logger.info("database: %s", Path(cfg.db_path).resolve())
        check_conn = db.connect(cfg)
        try:
            # 持久化的运行时设置（时区覆盖）在业务请求前生效。
            settings.apply_persisted(check_conn, cfg)
            check = check_conn.execute("PRAGMA integrity_check").fetchone()[0]
        finally:
            check_conn.close()
        if check != "ok":
            logger.critical("startup aborted: integrity_check failed: %s", check)
            raise RuntimeError(f"database integrity_check failed: {check}")
        logger.info("integrity_check: %s", check)

        # 升级任务结算：新版本自身通过迁移与完整性检查即结算，不再依赖健康探针
        # 被外部调用（跨版本升级时旧版重启助手不探活、部署又没有外部探活的
        # 话，任务会长期停在「重启中」）；/health 因此保持只读。
        reconcile_conn = db.connect(cfg)
        try:
            upgrade.reconcile_after_startup(reconcile_conn, cfg)
        finally:
            reconcile_conn.close()

        _warn_non_loopback_bind(cfg)
        scheduler = backup_manager.BackupScheduler(cfg)
        scheduler.start()
        app.state.backup_scheduler = scheduler
        try:
            yield
        finally:
            scheduler.stop()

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

    # ---- 异常处理器（统一响应包）------------------------------------------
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

    # ---- 中间件 ------------------------------------------------------------
    app.add_middleware(SecurityMiddleware)

    # ---- 路由 --------------------------------------------------------------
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
    app.include_router(api_settings.router)
    app.include_router(api_trash.router)
    app.include_router(api_audit.router)
    app.include_router(api_tokens.router)
    app.include_router(api_backup.router)
    app.include_router(web_router)

    static_dir = STATIC_DIR
    app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

    return app
