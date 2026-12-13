"""Jinja2 template environment and render helper (server-side rendering)."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi import Request
from fastapi.templating import Jinja2Templates

from .. import i18n
from ..money import format_minor
from ..version import APP_NAME, __version__

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"
STATIC_DIR = Path(__file__).resolve().parent / "static"


def _minutes(value: str) -> int:
    hour, minute = value.split(":")
    return int(hour) * 60 + int(minute)


def _money(minor: int | None, decimals: int = 2) -> str:
    if minor is None:
        return ""
    return format_minor(minor, decimals)


def _dur(minutes: int | None) -> str:
    if minutes is None:
        return ""
    hours, mins = divmod(int(minutes), 60)
    if hours == 0:
        return f"{mins}分"
    if mins == 0:
        return f"{hours}时"
    return f"{hours}时{mins}分"


def _hours(minutes: int | None) -> str:
    if not minutes:
        return "0.0"
    return f"{int(minutes) / 60:.1f}"


def _pretty_json(value) -> str:
    return json.dumps(value, ensure_ascii=False)


templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
templates.env.globals.update(
    t=i18n.t,
    app_name=APP_NAME,
    version=__version__,
)
templates.env.filters.update(
    money=_money,
    dur=_dur,
    hours=_hours,
    minutes=_minutes,
    pretty=_pretty_json,
)


def render(request: Request, name: str, *, page_id: str, title: str, **ctx):
    """Render a page with the shared context (i18n catalog, user, nav state)."""
    user = ctx.pop("user", None)
    context = {
        "request": request,
        "page_id": page_id,
        "title": title,
        "user": user,
        "user_label": (user.get("display_name") or user.get("username", "")) if user else "",
        "i18n_json": _pretty_json(i18n.client_catalog()),
        **ctx,
    }
    return templates.TemplateResponse(request, name, context)
