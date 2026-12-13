"""Page rendering tests: auth guards, setup flow, page content, static assets."""

from __future__ import annotations

from tests.conftest import ADMIN_PASSWORD, ADMIN_USERNAME


def test_anonymous_redirects(client):
    assert client.get("/", follow_redirects=False).headers["location"] == "/login"
    assert client.get("/orders", follow_redirects=False).headers["location"] == "/login"
    assert client.get("/shifts", follow_redirects=False).headers["location"] == "/login"
    assert client.get("/platforms", follow_redirects=False).headers["location"] == "/login"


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
    # no admin yet -> client fixture created one, so workbench is served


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
