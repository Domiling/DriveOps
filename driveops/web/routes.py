"""Server-rendered pages: setup, login, workbench, platforms, shifts, orders.

Pages reuse the same service layer as the API, so page data and API data can
never diverge. Anonymous visitors are redirected to /login; /login forwards to
/setup while no administrator exists.
"""

from __future__ import annotations

import sqlite3
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import RedirectResponse

from .. import db
from ..config import Config
from ..services import dashboard, orders, platforms, shifts, users
from .templates import render
from ..api.deps import get_current_user, get_db

router = APIRouter(tags=["pages"])

PAGE_SIZE = 20


def _require_login(user: dict | None) -> RedirectResponse | None:
    if user is None:
        return RedirectResponse("/login", status_code=302)
    return None


def _make_url_builder(request: Request):
    """Build query URLs preserving current filters with optional overrides."""

    def url_for(offset: int | None = None, **overrides: object) -> str:
        params = {k: v for k, v in request.query_params.items() if v != ""}
        if offset is not None:
            params["offset"] = str(offset)
        for key, value in overrides.items():
            if value is None or value == "":
                params.pop(key, None)
            else:
                params[key] = str(value)
        query = urlencode(params)
        return f"{request.url.path}?{query}" if query else request.url.path

    return url_for


@router.get("/")
def dashboard_page(
    request: Request,
    conn: sqlite3.Connection = Depends(get_db),
    user: dict | None = Depends(get_current_user),
):
    redirect = _require_login(user)
    if redirect:
        return redirect
    cfg: Config = request.app.state.config
    if users.admin_count(conn) == 0:
        return RedirectResponse("/setup", status_code=302)
    data = dashboard.workbench(conn, cfg)
    today = cfg.today_local()
    return render(
        request, "dashboard.html",
        page_id="dashboard", title="dash.title", user=user,
        data=data,
        today_text=today.strftime("%Y-%m-%d %a"),
    )


@router.get("/login")
def login_page(request: Request, conn: sqlite3.Connection = Depends(get_db),
               user: dict | None = Depends(get_current_user)):
    if user is not None:
        return RedirectResponse("/", status_code=302)
    if users.admin_count(conn) == 0:
        return RedirectResponse("/setup", status_code=302)
    return render(request, "login.html", page_id="login", title="login.title")


@router.get("/setup")
def setup_page(request: Request, conn: sqlite3.Connection = Depends(get_db),
               user: dict | None = Depends(get_current_user)):
    if user is not None:
        return RedirectResponse("/", status_code=302)
    if users.admin_count(conn) > 0:
        return RedirectResponse("/login", status_code=302)
    return render(request, "setup.html", page_id="setup", title="setup.title")


@router.get("/platforms")
def platforms_page(
    request: Request,
    conn: sqlite3.Connection = Depends(get_db),
    user: dict | None = Depends(get_current_user),
    kw: str | None = Query(default=None, max_length=64),
    limit: int = Query(default=PAGE_SIZE, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    redirect = _require_login(user)
    if redirect:
        return redirect
    data = platforms.list_platforms(conn, kw=kw, include_disabled=True, limit=limit, offset=offset)
    return render(
        request, "platforms.html",
        page_id="platforms", title="platforms.title", user=user,
        data=data, kw=kw or "",
        prev_offset=max(0, offset - limit),
        next_offset=offset + limit,
        has_prev=offset > 0,
        has_next=offset + limit < data["total"],
        url_for=_make_url_builder(request),
    )


@router.get("/shifts")
def shifts_page(
    request: Request,
    conn: sqlite3.Connection = Depends(get_db),
    user: dict | None = Depends(get_current_user),
    date_from: str | None = Query(default=None),
    date_to: str | None = Query(default=None),
    direction: str = Query(default="desc", pattern="^(asc|desc)$"),
    limit: int = Query(default=PAGE_SIZE, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    redirect = _require_login(user)
    if redirect:
        return redirect
    data = shifts.list_shifts(conn, date_from=date_from, date_to=date_to,
                              direction=direction, limit=limit, offset=offset)
    return render(
        request, "shifts.html",
        page_id="shifts", title="shifts.title", user=user,
        data=data,
        date_from=date_from or "", date_to=date_to or "", direction=direction,
        prev_offset=max(0, offset - limit),
        next_offset=offset + limit,
        has_prev=offset > 0,
        has_next=offset + limit < data["total"],
        url_for=_make_url_builder(request),
    )


@router.get("/orders")
def orders_page(
    request: Request,
    conn: sqlite3.Connection = Depends(get_db),
    user: dict | None = Depends(get_current_user),
    date_from: str | None = Query(default=None),
    date_to: str | None = Query(default=None),
    shift_date: str | None = Query(default=None),
    platform: int | None = Query(default=None),
    kw: str | None = Query(default=None, max_length=64),
    status: str | None = Query(default=None),
    sort: str = Query(default="shift_date", pattern="^(shift_date|accepted|amount)$"),
    direction: str = Query(default="desc", pattern="^(asc|desc)$"),
    limit: int = Query(default=PAGE_SIZE, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    redirect = _require_login(user)
    if redirect:
        return redirect
    cfg: Config = request.app.state.config
    data = orders.list_orders(
        conn, date_from=date_from, date_to=date_to, shift_date=shift_date,
        platform_id=platform, kw=kw, status=status,
        sort=sort, direction=direction, limit=limit, offset=offset,
    )
    return render(
        request, "orders.html",
        page_id="orders", title="orders.title", user=user,
        data=data,
        date_from=date_from or "", date_to=date_to or "", shift_date=shift_date or "",
        platform=platform, kw=kw or "", status=status or "",
        sort=sort, direction=direction,
        platform_options=platforms.list_platforms(conn, include_disabled=True, limit=200)["items"],
        shift_options=shifts.list_shifts(conn, limit=100, offset=0)["items"],
        card_options=orders.list_card_options(conn),
        prev_offset=max(0, offset - limit),
        next_offset=offset + limit,
        has_prev=offset > 0,
        has_next=offset + limit < data["total"],
        url_for=_make_url_builder(request),
    )
