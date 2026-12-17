"""页面渲染测试：登录守卫、初始化流程、页面内容、静态资源。"""

from __future__ import annotations

from datetime import timedelta

from tests.conftest import (ADMIN_PASSWORD, ADMIN_USERNAME, make_card, make_expense,
                            make_expense_category, make_order, make_platform, make_shift)
from driveops.version import __version__


def test_anonymous_redirects(client):
    for path in ("/", "/orders", "/shifts", "/platforms", "/expenses", "/cards",
                 "/reports", "/trash", "/audit", "/backup", "/accounts", "/settings"):
        assert client.get(path, follow_redirects=False).headers["location"] == "/login"


def test_fresh_system_redirects_login_to_setup(client):
    page = client.get("/login", follow_redirects=False)
    assert page.status_code == 302
    assert page.headers["location"] == "/setup"


def test_setup_page_renders(client):
    page = client.get("/setup")
    assert page.status_code == 200
    assert "初始化" in page.text
    assert "DriveOps" in page.text


def test_workbench_after_setup(client, authed):
    page = client.get("/")
    assert page.status_code == 200
    assert "工作台" in page.text
    assert "本月" in page.text
    # 尚无管理员时 -> client fixture 会创建一个，所以工作台正常渲染


def test_admin_pages_render(client, authed):
    platforms = client.get("/platforms")
    assert platforms.status_code == 200
    assert "平台字典" in platforms.text
    assert "新建平台" in platforms.text

    shifts = client.get("/shifts")
    assert shifts.status_code == 200
    assert "班次管理" in shifts.text

    orders = client.get("/orders")
    assert orders.status_code == 200
    assert "订单管理" in orders.text
    assert "补录订单" in orders.text

    expenses = client.get("/expenses")
    assert expenses.status_code == 200
    assert "支出记录" in expenses.text
    assert "新建支出" in expenses.text
    assert "支出分类字典" in expenses.text

    cards = client.get("/cards")
    assert cards.status_code == 200
    assert "免佣卡" in cards.text
    assert "新建卡片" in cards.text
    assert "卡类型字典" in cards.text
    assert "折扣档字典" in cards.text

    shifts = client.get("/shifts")
    assert shifts.status_code == 200
    assert "整班录入" in shifts.text

    reports = client.get("/reports")
    assert reports.status_code == 200
    assert "月度结算" in reports.text
    assert "年度汇总" in reports.text
    assert "效率分析" in reports.text

    for path in ("/trash", "/audit", "/backup", "/accounts"):
        page = client.get(path)
        assert page.status_code == 200, path


def test_settings_page_renders(client, authed):
    """系统设置页：时区与更新面板渲染，含当前生效时区与版本号。"""
    page = client.get("/settings")
    assert page.status_code == 200
    assert "系统设置" in page.text
    assert "当前生效时区" in page.text
    assert "临期免佣卡提醒窗口" in page.text
    assert "检查更新" in page.text
    assert f"v{__version__}" in page.text


def test_reports_tabs_render(client, cfg, authed):
    """三个报表页签全部在服务端渲染出真实聚合数据。"""
    platform = make_platform(client, authed, name="页面报表平台")
    make_shift(client, authed, "2026-03-05", start="20:00", end="02:00")
    make_order(client, authed, "2026-03-05", platform["id"],
               accepted_time="21:00", amount="60.00", received_amount="60.00")
    category = make_expense_category(client, authed, name="页面报表油费")
    make_expense(client, authed, category["id"], "2026-03-06", amount="12.00")

    monthly = client.get("/reports?tab=monthly&month=2026-03")
    assert monthly.status_code == 200
    assert "月度汇总" in monthly.text
    assert "60.00" in monthly.text
    assert "页面报表平台" in monthly.text
    assert "页面报表油费" in monthly.text
    # 0.6.0 月报增强：逐日出车月历、按时段分布、扣费列与班次时薪分布
    assert "逐日出车" in monthly.text
    assert "按时段分布" in monthly.text
    assert "扣费" in monthly.text
    assert "班次时薪分布" in monthly.text

    yearly = client.get("/reports?tab=yearly&year=2026")
    assert yearly.status_code == 200
    assert "2026-03" in yearly.text
    assert "合计" in yearly.text

    efficiency = client.get("/reports?tab=efficiency&year=2026")
    assert efficiency.status_code == 200
    assert "班均单量" in efficiency.text


def test_reports_bad_query_falls_back(client, authed):
    """手输的非法月份渲染默认页面，而不是返回 JSON 错误。"""
    page = client.get("/reports?tab=monthly&month=2026-99")
    assert page.status_code == 200
    assert "月度结算" in page.text


def test_expense_and_card_pages_render_with_data(client, cfg, authed):
    """页面必须用真实日期渲染行（状态推导、金额列）。"""
    platform = make_platform(client, authed)
    today = cfg.today_local()
    make_card(client, authed, platform["id"], (today - timedelta(days=5)).isoformat(),
              (today + timedelta(days=25)).isoformat())
    category = make_expense_category(client, authed)
    make_expense(client, authed, category["id"], today.isoformat(), amount="18.50")

    cards_page = client.get("/cards")
    assert cards_page.status_code == 200
    assert "有效" in cards_page.text  # 到期状态基于当天日期推导

    expenses_page = client.get("/expenses")
    assert expenses_page.status_code == 200
    assert "18.50" in expenses_page.text
    assert category["name"] in expenses_page.text

    dashboard = client.get("/")
    assert dashboard.status_code == 200
    assert "本月支出" in dashboard.text
    assert "净入" in dashboard.text


def test_static_assets_served(client):
    css = client.get("/static/app.css")
    assert css.status_code == 200
    assert "text/css" in css.headers["content-type"]
    js = client.get("/static/app.js")
    assert js.status_code == 200


def test_layout_shell_and_controls_are_unified(client, authed):
    css = client.get("/static/app.css").text
    assert "--content-max: 1320px" in css
    assert "--control-h: 36px" in css
    assert "scrollbar-gutter: stable" in css
    assert ".topbar-inner" in css
    assert ".toolbar-actions" in css
    assert ".split-grid" in css
    assert ".stat-grid-dashboard" in css
    assert ".stat-grid-report" in css
    assert ".chart-tooltip" in css
    assert ".token-create-row" in css
    assert ".picker-panel" in css and ".picker-days" in css and ".picker-time-list" in css
    assert 'input[type="checkbox"]' in css and "appearance: none" in css
    assert 'input[type="date"]::-webkit-calendar-picker-indicator' in css
    assert 'input[type="time"]::-webkit-calendar-picker-indicator' in css
    assert 'input:not([type="checkbox"]):not([type="radio"]):not([type="file"]):not([type="hidden"])' in css

    js = client.get("/static/app.js").text
    assert "function initPickers" in js
    assert "picker-panel" in js and "renderDate" in js and "renderTime" in js and "renderMonth" in js
    home = client.get("/")
    assert home.status_code == 200
    assert 'class="topbar-inner"' in home.text
    for key in ("picker.today", "picker.clear", "picker.now", "picker.confirm", "picker.weekdays"):
        assert f'"{key}"' in home.text

    for path in ("/shifts", "/orders", "/expenses", "/cards", "/platforms"):
        page = client.get(path)
        assert page.status_code == 200
        assert 'class="toolbar-actions"' in page.text, path

    for path in ("/settings", "/accounts"):
        page = client.get(path)
        assert page.status_code == 200
        assert 'class="split-grid"' in page.text, path
    # 备份页使用自己的三面板网格（导出/导入叠放左列，定时备份右列）
    assert 'class="backup-grid"' in client.get("/backup").text

    assert 'class="stat-grid stat-grid-dashboard"' in home.text
    assert 'class="todo-dot"' in home.text
    assert 'class="token-create-row"' in client.get("/accounts").text
    monthly = client.get("/reports?tab=monthly")
    assert 'class="stat-grid stat-grid-report"' in monthly.text
    assert "data-auto-submit" in monthly.text
    yearly = client.get("/reports?tab=yearly")
    assert "data-auto-submit" in yearly.text


def test_light_dark_theme_tokens_and_toggle(client, authed, app):
    """语义化设计变量、暗色主题覆盖与主题切换按钮均有服务端输出。"""
    css = client.get("/static/app.css").text
    assert ':root[data-theme="dark"]' in css
    assert "--color-scheme: dark" in css
    assert ".chart-stop-pos-a" in css and "stop-color: var(--chart-bar-from)" in css
    assert ".btn.danger.ghost:hover" in css
    assert ".icon-btn.nav-toggle { display: none; }" in css
    assert ".theme-toggle .theme-icon-sun { display: none; }" in css
    assert ':root[data-theme="dark"] .theme-toggle .theme-icon-moon { display: none; }' in css
    assert "--icon-calendar" in css and "--icon-chevron" in css
    assert ".select-panel" in css and ".select-option.selected" in css
    assert "appearance: none" in css
    assert "--selection-bg" in css and "::selection { background: var(--selection-bg); color: var(--selection-fg); }" in css
    assert ":where(a, button, .btn" in css and ":focus-visible" in css

    home = client.get("/")
    assert home.status_code == 200
    assert 'name="color-scheme" content="light dark"' in home.text
    assert 'localStorage.getItem("driveops_theme")' in home.text
    assert 'data-action="toggle-theme"' in home.text
    assert 'aria-pressed="false"' in home.text
    assert "theme-icon-sun" in home.text and "theme-icon-moon" in home.text

    from starlette.testclient import TestClient
    with TestClient(app) as anon:
        login = anon.get("/login")
        assert login.status_code == 200
        assert 'data-action="toggle-theme"' in login.text
        assert "auth-theme-toggle" in login.text

    js = client.get("/static/app.js").text
    assert "function initTheme" in js
    assert "function applyTheme" in js
    assert "driveops_theme" in js
    assert "prefers-color-scheme: dark" in js
    assert "function initSelects" in js
    assert "custom-select-panel" in js and "select-option-label" in js
    assert "aria-activedescendant" in js

    from driveops import i18n
    for key in ("theme.to_dark", "theme.to_light"):
        assert key in i18n.ZH


def test_ui_polish_regressions(client, authed):
    """工具栏单行布局、按钮/代码字体、更新结果间距、账号按钮与时间显示回归。"""
    import re

    css = client.get("/static/app.css").text
    assert "button, input, select, textarea { font-family: inherit; }" in css
    assert "code {" in css and "font-family: inherit" in css
    assert 'input[type="number"]::-webkit-inner-spin-button' in css
    assert ".toolbar {" in css and "flex-wrap: nowrap; min-width: 0; overflow-x: auto;" in css
    assert ".filters { display: flex; align-items: center; gap: 8px 10px; flex-wrap: nowrap;" in css
    assert ".toolbar-actions { display: flex; align-items: center; gap: 8px; flex-wrap: nowrap; flex: 0 0 auto; margin-left: auto; }" in css
    assert "#update-check-result" in css and "margin: 12px 0 0; padding: 10px 12px;" in css

    accounts = client.get("/accounts")
    assert accounts.status_code == 200
    assert 'class="btn danger danger-soft" data-action="logout-others"' in accounts.text
    assert 'class="btn ghost" data-action="logout-others"' not in accounts.text
    # 确认弹窗保留：下线其他会话仍走模态确认，仅触发按钮改为危险样式。
    assert 'id="logout-others-backdrop"' in accounts.text
    assert 'data-action="confirm-logout-others"' in accounts.text
    assert not re.search(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", accounts.text)

    platform = make_platform(client, authed)
    make_shift(client, authed, "2026-01-20")
    make_order(client, authed, "2026-01-20", platform["id"])
    home = client.get("/")
    assert home.status_code == 200
    orders = client.get("/orders")
    assert orders.status_code == 200
    assert 'class="table orders-table"' in orders.text
    assert 'class="today"' in orders.text and "年" in orders.text and "周" in orders.text
    assert 'class="today"' in client.get("/accounts").text
    css = client.get("/static/app.css").text
    assert ".orders-table { min-width: 1260px; table-layout: fixed; }" in css
    assert ".report-controls" in css and ".btn.token-delete" in css
    monthly = client.get("/reports?tab=monthly")
    assert 'class="report-controls"' in monthly.text
    assert 'class="report-period"' in monthly.text
    # 平台字典仅保留侧栏入口，不再重复出现在工作台快捷入口
    assert home.text.count('href="/platforms"') == 1


def test_empty_filter_submissions_do_not_error(client, authed):
    """所有筛选表单在未填写任何内容时直接点击「筛选」都必须正常返回列表页。"""
    urls = [
        "/shifts?date_from=&date_to=&direction=desc",
        "/orders?date_from=&date_to=&shift_date=&platform=&kw=&status=&sort=shift_date&direction=desc",
        "/expenses?date_from=&date_to=&shift_date=&category=&kw=&sort=date&direction=desc",
        "/cards?platform=&card_type=&status=&kw=",
        "/platforms?kw=",
        "/trash?entity=&kw=",
        "/audit?action=&username=&date_from=&date_to=",
        "/reports?tab=monthly&month=",
        "/reports?tab=yearly&year=",
        "/reports?tab=efficiency&year=",
    ]
    for url in urls:
        page = client.get(url)
        assert page.status_code == 200, url
        assert "application/json" not in page.headers["content-type"], url


def test_accounts_username_and_sessions_ui(client, authed):
    created = client.post(
        "/api/v1/tokens",
        json={"name": "页面测试令牌"},
        headers={"X-CSRF-Token": authed},
    )
    assert created.status_code == 200
    page = client.get("/accounts")
    assert page.status_code == 200
    assert 'data-action="change-username"' in page.text
    assert 'id="username-backdrop"' in page.text
    assert 'id="username-form"' in page.text
    assert "修改用户名" in page.text
    assert 'data-action="change-display-name"' in page.text
    assert 'id="display-name-form"' in page.text
    assert 'id="logout-others-backdrop"' in page.text
    assert 'data-action="confirm-logout-others"' in page.text
    assert 'class="btn small danger token-delete"' in page.text
    assert 'class="btn small danger danger-soft" data-action="revoke-token"' in page.text
    assert "共 1 个活跃会话" in page.text


def test_backup_page_layout_and_schedule_controls(client, authed):
    """备份页三面板网格布局、备份模式选择与清理文案回归。"""
    created = client.post("/api/v1/backup/managed", headers={"X-CSRF-Token": authed})
    assert created.status_code == 200
    page = client.get("/backup")
    assert page.status_code == 200
    css = client.get("/static/app.css").text
    # 导出/导入叠放左列，定时备份占右列，不再出现空网格位
    assert 'class="backup-grid"' in page.text
    assert ".backup-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr));" in css
    assert ".backup-grid { grid-template-columns: 1fr;" in css
    # 备份模式与每天定时时刻控件
    assert 'id="backup-schedule-mode"' in page.text
    assert 'id="backup-daily-time"' in page.text
    assert "每天定时" in page.text
    # 清理文案可读：不再使用「清理检查周期」
    assert "清理检查间隔" in page.text
    assert "清理检查周期" not in page.text
    # 危险动作按钮统一危险样式
    assert 'class="btn danger danger-soft" id="backup-import-btn"' in page.text
    assert 'class="btn danger small danger-soft" data-action="delete-backup"' in page.text


def test_row_actions_visible_and_confirm_modal_unified(client, authed):
    """行内操作全部为可见按钮；高危动作统一走设计过的确认弹窗（不再用原生 confirm）。"""
    js = client.get("/static/app.js").text

    # 班次页「查看订单」、备份页「下载」必须是实心按钮，不能是 ghost 文字
    make_shift(client, authed, "2026-01-20")
    shifts = client.get("/shifts")
    assert shifts.status_code == 200
    assert 'class="btn small ghost" href="/orders?shift_date=' not in shifts.text
    assert 'class="btn small" href="/orders?shift_date=' in shifts.text
    assert 'class="btn small danger danger-soft batch-remove"' in shifts.text

    created = client.post("/api/v1/backup/managed", headers={"X-CSRF-Token": authed})
    assert created.status_code == 200
    backup_page = client.get("/backup")
    assert backup_page.status_code == 200
    assert 'class="btn ghost small"' not in backup_page.text
    assert 'class="btn small" href="/api/v1/backup/managed/' in backup_page.text

    # 通用确认弹窗在所有主框架页面渲染，JS 统一经 ConfirmDialog 调起
    for path in ("/shifts", "/orders", "/expenses", "/cards", "/platforms", "/trash", "/accounts"):
        page = client.get(path)
        assert page.status_code == 200
        assert 'id="confirm-backdrop"' in page.text, path
        assert 'id="confirm-ok-btn"' in page.text, path
    assert "ConfirmDialog" in js
    assert "confirm-backdrop" in js
    # 吊销令牌也有确认文案
    assert "accounts.token_revoke_warn" in js


def test_unknown_page_returns_404(client, authed):
    assert client.get("/no-such-page").status_code == 404


def test_login_page_after_setup(client, authed):
    page = client.get("/login")
    assert page.status_code == 200
    assert "登录" in page.text
