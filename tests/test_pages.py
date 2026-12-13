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


def test_unknown_page_returns_404(client, authed):
    assert client.get("/no-such-page").status_code == 404


def test_login_page_after_setup(client, authed):
    page = client.get("/login")
    assert page.status_code == 200
    assert "登录" in page.text
