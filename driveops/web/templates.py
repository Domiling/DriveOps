"""Jinja2 模板环境与渲染辅助（服务端渲染）。"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from fastapi import Request
from fastapi.templating import Jinja2Templates
from jinja2 import pass_context

from .. import i18n
from ..money import format_minor
from ..timeutil import format_local_timestamp
from ..version import APP_NAME, __version__

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"
STATIC_DIR = Path(__file__).resolve().parent / "static"


def _asset_version() -> str:
    """静态资源内容摘要：资源变化时让浏览器绕过旧缓存。"""
    digest = hashlib.sha1()
    for name in ("app.css", "app.js", "driveops-logo.png"):
        path = STATIC_DIR / name
        try:
            digest.update(path.read_bytes())
        except OSError:
            digest.update(__version__.encode("utf-8"))
        digest.update(b"|")
    return f"{__version__}-{digest.hexdigest()[:10]}"


ASSET_VERSION = _asset_version()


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


@pass_context
def _localtime(ctx, value) -> str:
    """模板过滤器：把 UTC 时间戳按当前生效时区显示为常见本地格式。"""
    # 注意：API 与数据库仍保留 UTC ISO-8601 原值。
    tz = None
    request = ctx.get("request")
    if request is not None:
        cfg = getattr(getattr(request, "app", None), "state", None)
        cfg = getattr(cfg, "config", None)
        tz = getattr(cfg, "_tz", None)
    return format_local_timestamp(value, tz)


templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
templates.env.globals.update(
    t=i18n.t,
    app_name=APP_NAME,
    version=__version__,
    asset_version=ASSET_VERSION,
)
templates.env.filters.update(
    money=_money,
    dur=_dur,
    hours=_hours,
    minutes=_minutes,
    pretty=_pretty_json,
    localtime=_localtime,
)


def render(request: Request, name: str, *, page_id: str, title: str, **ctx):
    """用共享上下文（i18n 目录、用户、导航状态）渲染页面。"""
    user = ctx.pop("user", None)
    if user is not None and "today_text" not in ctx:
        cfg = request.app.state.config
        today = cfg.today_local()
        ctx["today_text"] = i18n.t(
            "topbar.today_format",
            date=today.strftime("%Y年%m月%d日"),
            weekday=i18n.t(f"topbar.weekday.{today.weekday()}"),
        )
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
