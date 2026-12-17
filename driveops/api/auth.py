"""认证相关端点：csrf 引导、setup、login、logout、me、password。"""

from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict

from .. import audit, i18n, security
from ..errors import ApiError
from ..services import users
from .deps import CSRF_COOKIE, clear_auth_cookies, get_db, require_user, set_auth_cookies
from .response import ok

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


class SetupIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: str
    password: str
    display_name: str = ""


class LoginIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: str
    password: str


class PasswordIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    current_password: str
    new_password: str


class UsernameIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: str


class DisplayNameIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    display_name: str


@router.get("/csrf")
def csrf_bootstrap(request: Request) -> dict:
    """签发（或返回既有的）CSRF token，供纯 API 客户端登录使用。"""
    existing = request.cookies.get(CSRF_COOKIE)
    token = existing or security.new_csrf_token()
    response = ok({"token": token})
    if not existing:
        cfg = request.app.state.config
        response.set_cookie(CSRF_COOKIE, token, max_age=cfg.session_lifetime_hours * 3600,
                            path="/", httponly=False, samesite="lax",
                            secure=cfg.cookie_secure_for(request.url.scheme))
    return response


@router.post("/setup")
def setup(payload: SetupIn, request: Request, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    user = users.create_admin(
        conn,
        request.app.state.config,
        username=payload.username,
        password=payload.password,
        display_name=payload.display_name,
        ip=request.client.host if request.client else "",
    )
    sid = users.create_session(
        conn, request.app.state.config, user["id"],
        ip=request.client.host if request.client else "",
        user_agent=request.headers.get("user-agent", ""),
    )
    response = ok(users.public_user(user))
    set_auth_cookies(response, request, sid)
    return response


@router.post("/login")
def login(payload: LoginIn, request: Request, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    ip = request.client.host if request.client else ""
    user = users.authenticate(conn, payload.username, payload.password)
    if user is None:
        audit.record(conn, actor=None, action="auth.login_failed", entity_type="user",
                     entity_id=payload.username[:64], ip=ip)
        raise ApiError(401, i18n.t("err.login_failed"))
    sid = users.create_session(conn, request.app.state.config, user["id"], ip=ip,
                               user_agent=request.headers.get("user-agent", ""))
    audit.record(conn, actor=users.public_user(user), action="auth.login", entity_type="user",
                 entity_id=user["id"], ip=ip)
    response = ok(users.public_user(user))
    set_auth_cookies(response, request, sid)
    return response


@router.post("/logout")
def logout(request: Request, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    sid = request.cookies.get("driveops_session")
    if sid:
        users.delete_session(conn, sid)
    response = ok({"logged_out": True})
    clear_auth_cookies(response, request)
    return response


@router.get("/me")
def me(user: dict = Depends(require_user)) -> dict:
    return ok(users.public_user(user))


@router.post("/username")
def change_username(
    payload: UsernameIn,
    request: Request,
    conn: sqlite3.Connection = Depends(get_db),
    user: dict = Depends(require_user),
) -> dict:
    updated = users.change_username(
        conn,
        user=user,
        new_username=payload.username,
        ip=request.client.host if request.client else "",
    )
    return ok(users.public_user(updated))


@router.post("/display-name")
def change_display_name(
    payload: DisplayNameIn,
    request: Request,
    conn: sqlite3.Connection = Depends(get_db),
    user: dict = Depends(require_user),
) -> dict:
    updated = users.change_display_name(
        conn,
        user=user,
        new_display_name=payload.display_name,
        ip=request.client.host if request.client else "",
    )
    return ok(users.public_user(updated))


@router.post("/password")
def change_password(
    payload: PasswordIn,
    request: Request,
    conn: sqlite3.Connection = Depends(get_db),
    user: dict = Depends(require_user),
) -> dict:
    users.change_password(
        conn,
        user=user,
        current_password=payload.current_password,
        new_password=payload.new_password,
        keep_session_sid=request.cookies.get("driveops_session"),
        ip=request.client.host if request.client else "",
    )
    return ok({"updated": True})


@router.post("/logout-others")
def logout_others(
    request: Request,
    conn: sqlite3.Connection = Depends(get_db),
    user: dict = Depends(require_user),
) -> dict:
    closed = users.revoke_other_sessions(
        conn, user=user, keep_sid=request.cookies.get("driveops_session"),
        ip=request.client.host if request.client else "",
    )
    return ok({"closed": closed})
