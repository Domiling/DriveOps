"""服务端渲染页面：初始化、登录、工作台、平台字典、班次、订单。

页面与 API 复用同一个服务层，因此页面数据与 API 数据永远一致。
匿名访问重定向到 /login；在尚无管理员时 /login 会转发到 /setup。
"""

from __future__ import annotations

import sqlite3
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import RedirectResponse

from .. import db, i18n
from ..config import Config
from ..errors import ApiError
from ..services import auditlog, card_types as card_types_svc, discount_tiers as discount_tiers_svc
from ..services import backup_manager, cards, dashboard, expenses, expense_categories, orders, platforms, reports, settings, shifts, tokens, trash, users
from . import charts
from .templates import render
from ..api.deps import get_current_user, get_db

router = APIRouter(tags=["pages"])

PAGE_SIZE = 20


def _query_int(value: str | None) -> int | None:
    """页面筛选查询参数里的可选整数：空串或非法值视为未筛选。

    筛选表单提交时，未选择的下拉框会以 ``platform=`` 这类空串出现；
    若路由直接声明为 ``int | None``，FastAPI 会返回 422 错误页。
    """
    if value is None:
        return None
    text = value.strip()
    if not text:
        return None
    try:
        return int(text)
    except ValueError:
        return None


def _query_hour(value: str | None) -> int | None:
    """页面接单时段筛选参数：空串或不在 0–23 范围内的输入视为未筛选。"""
    text = (value or "").strip()
    if not text:
        return None
    try:
        hour = int(text)
    except ValueError:
        return None
    return hour if 0 <= hour <= 23 else None


def _require_login(user: dict | None) -> RedirectResponse | None:
    if user is None:
        return RedirectResponse("/login", status_code=302)
    return None


def _make_url_builder(request: Request):
    """构造保留当前筛选条件、可叠加覆盖项的查询 URL。"""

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
        chart_data={
            "trend": charts.trend_chart(
                data["trend"], cfg.currency_symbol, cfg.currency_decimals
            )
        },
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
    # 整班录入抽屉所需的下拉选项。行都是新订单，
    # 因此平台只取启用中的（停用的不能用于新订单）。
    return render(
        request, "shifts.html",
        page_id="shifts", title="shifts.title", user=user,
        data=data,
        date_from=date_from or "", date_to=date_to or "", direction=direction,
        platform_options=platforms.list_platforms(conn, include_disabled=False, limit=200)["items"],
        card_options=cards.list_options(conn),
        shift_options=shifts.list_shifts(conn, limit=100, offset=0)["items"],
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
    platform: str | None = Query(default=None),
    hour: str | None = Query(default=None),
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
    platform_id = _query_int(platform)
    hour_value = _query_hour(hour)
    data = orders.list_orders(
        conn, date_from=date_from, date_to=date_to, shift_date=shift_date,
        platform_id=platform_id, hour=hour_value, kw=kw, status=status,
        sort=sort, direction=direction, limit=limit, offset=offset,
    )
    return render(
        request, "orders.html",
        page_id="orders", title="orders.title", user=user,
        data=data,
        date_from=date_from or "", date_to=date_to or "", shift_date=shift_date or "",
        platform=platform_id, hour=hour_value, kw=kw or "", status=status or "",
        sort=sort, direction=direction,
        platform_options=platforms.list_platforms(conn, include_disabled=True, limit=200)["items"],
        shift_options=shifts.list_shifts(conn, limit=100, offset=0)["items"],
        card_options=cards.list_options(conn),
        prev_offset=max(0, offset - limit),
        next_offset=offset + limit,
        has_prev=offset > 0,
        has_next=offset + limit < data["total"],
        url_for=_make_url_builder(request),
    )


@router.get("/expenses")
def expenses_page(
    request: Request,
    conn: sqlite3.Connection = Depends(get_db),
    user: dict | None = Depends(get_current_user),
    date_from: str | None = Query(default=None),
    date_to: str | None = Query(default=None),
    shift_date: str | None = Query(default=None),
    category: str | None = Query(default=None),
    kw: str | None = Query(default=None, max_length=64),
    sort: str = Query(default="date", pattern="^(date|amount)$"),
    direction: str = Query(default="desc", pattern="^(asc|desc)$"),
    limit: int = Query(default=PAGE_SIZE, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    redirect = _require_login(user)
    if redirect:
        return redirect
    uncategorized = (category or "").strip() == "none"
    category_id = None if uncategorized else _query_int(category)
    data = expenses.list_expenses(
        conn, date_from=date_from, date_to=date_to, shift_date=shift_date,
        category_id=category_id, uncategorized=uncategorized, kw=kw,
        sort=sort, direction=direction, limit=limit, offset=offset,
    )
    categories = expense_categories.list_categories(conn, include_disabled=True, limit=200)
    return render(
        request, "expenses.html",
        page_id="expenses", title="expenses.title", user=user,
        data=data,
        date_from=date_from or "", date_to=date_to or "", shift_date=shift_date or "",
        category=category_id, uncategorized=uncategorized, kw=kw or "",
        sort=sort, direction=direction,
        category_options=categories["items"],
        prev_offset=max(0, offset - limit),
        next_offset=offset + limit,
        has_prev=offset > 0,
        has_next=offset + limit < data["total"],
        url_for=_make_url_builder(request),
    )


@router.get("/cards")
def cards_page(
    request: Request,
    conn: sqlite3.Connection = Depends(get_db),
    user: dict | None = Depends(get_current_user),
    platform: str | None = Query(default=None),
    card_type: str | None = Query(default=None),
    status: str | None = Query(default=None),
    kw: str | None = Query(default=None, max_length=64),
    limit: int = Query(default=PAGE_SIZE, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    redirect = _require_login(user)
    if redirect:
        return redirect
    cfg: Config = request.app.state.config
    platform_id = _query_int(platform)
    card_type_id = _query_int(card_type)
    data = cards.list_cards(
        conn, today=cfg.today_local(), platform_id=platform_id, card_type_id=card_type_id,
        status=status, kw=kw, limit=limit, offset=offset,
    )
    return render(
        request, "cards.html",
        page_id="cards", title="cards.title", user=user,
        data=data,
        platform=platform_id, card_type=card_type_id, status=status or "", kw=kw or "",
        platform_options=platforms.list_platforms(conn, include_disabled=True, limit=200)["items"],
        card_types=card_types_svc.list_card_types(conn, include_disabled=True, limit=200),
        discount_tiers=discount_tiers_svc.list_tiers(conn, include_disabled=True, limit=200),
        today=cfg.today_local().isoformat(),  # ISO 字符串：可与 expires_date 按字典序比较
        prev_offset=max(0, offset - limit),
        next_offset=offset + limit,
        has_prev=offset > 0,
        has_next=offset + limit < data["total"],
        url_for=_make_url_builder(request),
    )


@router.get("/reports")
def reports_page(
    request: Request,
    conn: sqlite3.Connection = Depends(get_db),
    user: dict | None = Depends(get_current_user),
    tab: str = Query(default="monthly", pattern="^(monthly|yearly|efficiency)$"),
    month: str | None = Query(default=None),
    year: str | None = Query(default=None),
    metric: str | None = Query(default=None, max_length=32),
):
    redirect = _require_login(user)
    if redirect:
        return redirect
    cfg: Config = request.app.state.config
    today = cfg.today_local()
    month_value = month or today.strftime("%Y-%m")
    year_value = _query_int(year) or today.year

    data = None
    try:
        if tab == "monthly":
            data = reports.monthly(conn, cfg, month_value)
        elif tab == "yearly":
            data = reports.yearly(conn, cfg, year_value)
        else:
            data = reports.efficiency(conn, cfg, year_value)
    except ApiError:
        # 手动输入的查询参数非法（如 month=2026-99）：回退到默认值，
        # 而不是渲染 JSON 错误页。API 侧保持严格的 400。
        month_value = today.strftime("%Y-%m")
        year_value = today.year
        if tab == "monthly":
            data = reports.monthly(conn, cfg, month_value)
        elif tab == "yearly":
            data = reports.yearly(conn, cfg, year_value)
        else:
            data = reports.efficiency(conn, cfg, year_value)

    # 年份选择器：数据中出现过的年份加上当前年份，新在前。
    year_options = sorted(set(reports.available_years(conn)) | {str(year_value)}, reverse=True)
    # 各页签图表视图模型；指标参数非法或缺省时回退默认指标。
    metric_key = charts.resolve_metric(tab, metric)
    metric_panels = None
    if tab == "monthly":
        chart_data = charts.monthly_charts(
            data, cfg.currency_symbol, cfg.currency_decimals, month=month_value
        )
    elif tab == "yearly":
        metric_panels = {}
        for key, _ in charts.YEARLY_METRICS:
            panel_chart = charts.yearly_chart(data, key, cfg.currency_symbol, cfg.currency_decimals)
            # 非当前激活面板预渲染在隐藏容器中，渐变 ID 加后缀避免同页重复。
            if panel_chart is not None and key != metric_key:
                panel_chart["gradient_id"] = f"{panel_chart['gradient_id']}-{key}"
            metric_panels[key] = panel_chart
        chart_data = {"yearly": metric_panels[metric_key]}
    else:
        metric_panels = {}
        for key, _ in charts.EFFICIENCY_METRICS:
            panel_chart = charts.efficiency_chart(data, key, cfg.currency_symbol)
            if panel_chart is not None and key != metric_key:
                panel_chart["gradient_id"] = f"{panel_chart['gradient_id']}-{key}"
            metric_panels[key] = panel_chart
        chart_data = {"efficiency": metric_panels[metric_key]}

    return render(
        request, "reports.html",
        page_id="reports", title="reports.title", user=user,
        tab=tab, month_value=month_value, year_value=year_value,
        year_options=year_options,
        data=data,
        chart_data=chart_data,
        metric_panels=metric_panels,
        metric=metric_key,
        metric_options=charts.metric_options(tab),
        currency_symbol=cfg.currency_symbol,
    )


@router.get("/trash")
def trash_page(
    request: Request,
    conn: sqlite3.Connection = Depends(get_db),
    user: dict | None = Depends(get_current_user),
    entity: str | None = Query(default=None),
    kw: str | None = Query(default=None, max_length=64),
    limit: int = Query(default=PAGE_SIZE, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    redirect = _require_login(user)
    if redirect:
        return redirect
    data = trash.list_deleted(conn, entity=entity, kw=kw, limit=limit, offset=offset)
    return render(
        request, "trash.html",
        page_id="trash", title="trash.title", user=user,
        data=data,
        entity=entity or "", kw=kw or "",
        entity_options=[(key, i18n.t("trash.entity." + key)) for key in trash.ENTITY_ORDER],
        prev_offset=max(0, offset - limit),
        next_offset=offset + limit,
        has_prev=offset > 0,
        has_next=offset + limit < data["total"],
        url_for=_make_url_builder(request),
    )


@router.get("/audit")
def audit_page(
    request: Request,
    conn: sqlite3.Connection = Depends(get_db),
    user: dict | None = Depends(get_current_user),
    action: str | None = Query(default=None, max_length=64),
    username: str | None = Query(default=None, max_length=64),
    date_from: str | None = Query(default=None),
    date_to: str | None = Query(default=None),
    limit: int = Query(default=PAGE_SIZE, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    redirect = _require_login(user)
    if redirect:
        return redirect
    data = auditlog.list_events(conn, action=action, username=username,
                                date_from=date_from, date_to=date_to,
                                limit=limit, offset=offset)
    # 页面展示层把动作代码替换为中文标签，原始代码仍保留在 API 与数据库中。
    page_items = []
    for item in data["items"]:
        row = {key: value for key, value in item.items() if key != "action"}
        row["action_label"] = auditlog.action_label(item["action"])
        page_items.append(row)
    page_data = {**data, "items": page_items}
    # 覆盖所有被审计实体类型（含非回收站类型）的标签映射。
    entity_labels = {key: i18n.t("trash.entity." + key) for key in trash.ENTITY_ORDER}
    entity_labels.update({
        "user": i18n.t("audit.entity.user"),
        "token": i18n.t("audit.entity.token"),
        "database": i18n.t("audit.entity.database"),
    })
    return render(
        request, "audit.html",
        page_id="audit", title="audit.title", user=user,
        data=page_data,
        action=action or "", action_group=auditlog.action_group(action),
        action_options=auditlog.action_filter_options(),
        username=username or "",
        date_from=date_from or "", date_to=date_to or "",
        entity_labels=entity_labels,
        prev_offset=max(0, offset - limit),
        next_offset=offset + limit,
        has_prev=offset > 0,
        has_next=offset + limit < data["total"],
        url_for=_make_url_builder(request),
    )


@router.get("/backup")
def backup_page(
    request: Request,
    conn: sqlite3.Connection = Depends(get_db),
    user: dict | None = Depends(get_current_user),
    kind: str = Query(default="all", pattern="^(all|manual|scheduled|upgrade)$"),
    direction: str = Query(default="desc", pattern="^(asc|desc)$"),
    limit: int = Query(default=PAGE_SIZE, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    redirect = _require_login(user)
    if redirect:
        return redirect
    cfg: Config = request.app.state.config
    all_backups = backup_manager.list_backups(cfg)
    filtered = [item for item in all_backups if kind == "all" or item["kind"] == kind]
    if direction == "asc":
        filtered.reverse()
    return render(
        request, "backup.html",
        page_id="backup", title="backup.title", user=user,
        backups=filtered[offset:offset + limit],
        backup_settings=backup_manager.schedule_settings(conn),
        kind=kind, direction=direction,
        prev_offset=max(0, offset - limit), next_offset=offset + limit,
        has_prev=offset > 0, has_next=offset + limit < len(filtered),
        total=len(filtered), url_for=_make_url_builder(request),
    )


@router.get("/accounts")
def accounts_page(
    request: Request,
    conn: sqlite3.Connection = Depends(get_db),
    user: dict | None = Depends(get_current_user),
):
    redirect = _require_login(user)
    if redirect:
        return redirect
    all_sessions = users.list_sessions(
        conn, user["id"], current_sid=request.cookies.get("driveops_session")
    )
    # 会话卡片保持紧凑：优先展示当前会话，再补最近 4 个其他会话。
    current_sessions = [s for s in all_sessions if s["current"]]
    other_sessions = [s for s in all_sessions if not s["current"]]
    sessions = current_sessions + other_sessions[:4]
    token_list = tokens.list_tokens(conn)
    return render(
        request, "accounts.html",
        page_id="accounts", title="accounts.title", user=user,
        sessions=sessions,
        session_total=len(all_sessions),
        tokens=token_list,
    )


@router.get("/upgrade")
def upgrade_page(
    request: Request,
    task: str | None = Query(default=None, max_length=64),
    user: dict | None = Depends(get_current_user),
):
    """独立的在线升级进度页面（全屏，不显示业务导航）。"""
    redirect = _require_login(user)
    if redirect:
        return redirect
    return render(
        request, "upgrade.html",
        page_id="upgrade", title="upgrade.title", user=user,
        task_id=task or "",
    )


@router.get("/settings")
def settings_page(
    request: Request,
    conn: sqlite3.Connection = Depends(get_db),
    user: dict | None = Depends(get_current_user),
):
    redirect = _require_login(user)
    if redirect:
        return redirect
    cfg: Config = request.app.state.config
    data = settings.current(conn, cfg)
    return render(
        request, "settings.html",
        page_id="settings", title="settings.title", user=user,
        data=data,
    )
