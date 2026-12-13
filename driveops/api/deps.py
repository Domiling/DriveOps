"""API 依赖项与 Cookie 辅助函数。"""

from __future__ import annotations

import sqlite3
from typing import Iterator

from fastapi import Depends, Request, Response

from .. import db, i18n, security
from ..errors import ApiError
from ..services import tokens as tokens_service
from ..services import users

SESSION_COOKIE = "driveops_session"
CSRF_COOKIE = "driveops_csrf"
CSRF_HEADER = "x-csrf-token"
API_TOKEN_HEADER = "x-api-token"

UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def get_db(request: Request) -> Iterator[sqlite3.Connection]:
    conn = db.connect(request.app.state.config)
    try:
        yield conn
    finally:
        conn.close()


def get_current_user(request: Request, conn: sqlite3.Connection = Depends(get_db)) -> dict | None:
    """解析调用方身份：优先 X-API-Token 头（脚本客户端），其次会话
    Cookie（浏览器）。"""
    api_token = request.headers.get(API_TOKEN_HEADER)
    if api_token:
        return tokens_service.authenticate(conn, api_token)
    sid = request.cookies.get(SESSION_COOKIE)
    if not sid:
        return None
    return users.get_user_by_session(conn, sid)


def require_user(user: dict | None = Depends(get_current_user)) -> dict:
    if user is None:
        raise ApiError(401, i18n.t("err.auth_required"))
    return user


def require_write(user: dict = Depends(require_user)) -> dict:
    """写端点依赖：会话用户始终可写；令牌调用方受其 scope 约束。

    'read' 范围的令牌在所有 POST/PATCH/DELETE 端点返回 403。
    """
    if user.get("scope") == "read":
        raise ApiError(403, i18n.t("err.forbidden"))
    return user


def set_auth_cookies(response: Response, request: Request, sid: str) -> None:
    cfg = request.app.state.config
    max_age = cfg.session_lifetime_hours * 3600
    secure = cfg.cookie_secure_for(request.url.scheme)
    response.set_cookie(SESSION_COOKIE, sid, max_age=max_age, path="/", httponly=True,
                        samesite="lax", secure=secure)
    # 登录时保持已有 CSRF token 不变，使在途的 JS 请求继续有效。
    csrf_value = request.cookies.get(CSRF_COOKIE) or security.new_csrf_token()
    response.set_cookie(CSRF_COOKIE, csrf_value, max_age=max_age, path="/",
                        httponly=False, samesite="lax", secure=secure)


def clear_auth_cookies(response: Response, request: Request) -> None:
    cfg = request.app.state.config
    secure = cfg.cookie_secure_for(request.url.scheme)
    response.delete_cookie(SESSION_COOKIE, path="/", secure=secure, samesite="lax")
    response.delete_cookie(CSRF_COOKIE, path="/", secure=secure, samesite="lax")


def csrf_error_response() -> Response:
    from fastapi.responses import JSONResponse
    return JSONResponse({"ok": False, "error": i18n.t("err.csrf"), "code": 403}, status_code=403)
