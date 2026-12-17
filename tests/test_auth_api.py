"""认证 API 测试：初始化、登录、登出、me、修改密码、CSRF、Cookie。"""

from __future__ import annotations

import json
import re

from starlette.testclient import TestClient

from tests.conftest import ADMIN_PASSWORD, ADMIN_USERNAME


def test_setup_creates_admin_and_session(client, db_conn):
    token = client.get("/api/v1/auth/csrf").json()["data"]["token"]
    response = client.post(
        "/api/v1/auth/setup",
        json={"username": ADMIN_USERNAME, "password": ADMIN_PASSWORD},
        headers={"X-CSRF-Token": token},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["ok"] is True
    assert data["data"]["username"] == ADMIN_USERNAME
    assert data["data"]["is_admin"] is True

    me = client.get("/api/v1/auth/me")
    assert me.status_code == 200
    assert me.json()["data"]["username"] == ADMIN_USERNAME

    # 密码绝不能以明文存储
    row = db_conn.execute("SELECT password_hash FROM users").fetchone()
    assert ADMIN_PASSWORD not in row["password_hash"]
    assert row["password_hash"].startswith("scrypt$")


def test_setup_only_once(client, csrf):
    first = client.post(
        "/api/v1/auth/setup",
        json={"username": ADMIN_USERNAME, "password": ADMIN_PASSWORD},
        headers={"X-CSRF-Token": csrf},
    )
    assert first.status_code == 200

    token = client.get("/api/v1/auth/csrf").json()["data"]["token"]
    body = {"username": "another", "password": "password123"}
    second = client.post("/api/v1/auth/setup", json=body, headers={"X-CSRF-Token": token})
    assert second.status_code == 409

    # 初始化之后，/setup 页面会重定向走（已有会话 -> 工作台）
    page = client.get("/setup", follow_redirects=False)
    assert page.status_code == 302
    assert page.headers["location"] == "/"


def test_setup_rejects_weak_password(client, csrf):
    response = client.post(
        "/api/v1/auth/setup",
        json={"username": ADMIN_USERNAME, "password": "short"},
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 400


def test_me_requires_auth(client):
    assert client.get("/api/v1/auth/me").status_code == 401


def test_login_flow_and_cookie_flags(client, csrf):
    setup = client.post(
        "/api/v1/auth/setup",
        json={"username": ADMIN_USERNAME, "password": ADMIN_PASSWORD},
        headers={"X-CSRF-Token": csrf},
    )
    assert setup.status_code == 200
    # 登出初始化时的会话
    client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": csrf})
    assert client.get("/api/v1/auth/me").status_code == 401

    # 错误密码返回通用错误信息
    wrong = client.post("/api/v1/auth/login",
                        json={"username": ADMIN_USERNAME, "password": "nope-nope"},
                        headers={"X-CSRF-Token": csrf})
    assert wrong.status_code == 401

    token2 = client.get("/api/v1/auth/csrf").json()["data"]["token"]
    ok = client.post("/api/v1/auth/login",
                     json={"username": ADMIN_USERNAME, "password": ADMIN_PASSWORD},
                     headers={"X-CSRF-Token": token2})
    assert ok.status_code == 200

    cookies = ok.headers.get_list("set-cookie")
    session_cookie = [c for c in cookies if c.startswith("driveops_session=")]
    assert session_cookie, cookies
    assert "HttpOnly" in session_cookie[0]
    assert "SameSite=lax" in session_cookie[0]
    assert "Path=/" in session_cookie[0]

    me = client.get("/api/v1/auth/me")
    assert me.status_code == 200


def test_csrf_required_for_cookie_writes(client, csrf):
    """持有会话 Cookie 但不带 CSRF 请求头必须被拒绝。"""
    client.post("/api/v1/auth/setup",
                json={"username": ADMIN_USERNAME, "password": ADMIN_PASSWORD},
                headers={"X-CSRF-Token": csrf})
    # 完全没有请求头
    assert client.post("/api/v1/platforms", json={"name": "X"}).status_code == 403
    # 请求头与 Cookie 不匹配
    assert client.post("/api/v1/platforms", json={"name": "X"},
                       headers={"X-CSRF-Token": "wrong-value"}).status_code == 403
    # 正确的请求头通过
    ok = client.post("/api/v1/platforms", json={"name": "X"}, headers={"X-CSRF-Token": csrf})
    assert ok.status_code == 200


def test_logout_invalidates_session(client, csrf):
    client.post("/api/v1/auth/setup",
                json={"username": ADMIN_USERNAME, "password": ADMIN_PASSWORD},
                headers={"X-CSRF-Token": csrf})
    out = client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": csrf})
    assert out.status_code == 200
    assert client.get("/api/v1/auth/me").status_code == 401


def test_password_change_revokes_other_sessions(app, csrf):
    client1 = TestClient(app)
    token1 = client1.get("/api/v1/auth/csrf").json()["data"]["token"]
    assert client1.post("/api/v1/auth/setup",
                        json={"username": ADMIN_USERNAME, "password": ADMIN_PASSWORD},
                        headers={"X-CSRF-Token": token1}).status_code == 200

    client2 = TestClient(app)
    token2 = client2.get("/api/v1/auth/csrf").json()["data"]["token"]
    assert client2.post("/api/v1/auth/login",
                        json={"username": ADMIN_USERNAME, "password": ADMIN_PASSWORD},
                        headers={"X-CSRF-Token": token2}).status_code == 200
    assert client2.get("/api/v1/auth/me").status_code == 200

    # 当前密码错误
    bad = client1.post("/api/v1/auth/password",
                       json={"current_password": "wrong", "new_password": "newpass12345"},
                       headers={"X-CSRF-Token": token1})
    assert bad.status_code == 400

    good = client1.post("/api/v1/auth/password",
                        json={"current_password": ADMIN_PASSWORD, "new_password": "newpass12345"},
                        headers={"X-CSRF-Token": token1})
    assert good.status_code == 200

    # 当前会话保留，其他会话被吊销
    assert client1.get("/api/v1/auth/me").status_code == 200
    assert client2.get("/api/v1/auth/me").status_code == 401


def test_audit_never_stores_secrets(client, db_conn, csrf):
    client.post("/api/v1/auth/setup",
                json={"username": ADMIN_USERNAME, "password": ADMIN_PASSWORD},
                headers={"X-CSRF-Token": csrf})
    client.post("/api/v1/auth/password",
                json={"current_password": ADMIN_PASSWORD, "new_password": "newpass12345"},
                headers={"X-CSRF-Token": csrf})
    rows = db_conn.execute("SELECT before_json, after_json FROM audit_log").fetchall()
    blob = " ".join((r["before_json"] or "") + (r["after_json"] or "") for r in rows)
    assert ADMIN_PASSWORD not in blob
    assert "newpass12345" not in blob


def test_change_username_updates_login_and_audit(client, authed, db_conn):
    denied = client.post("/api/v1/auth/username", json={"username": "newadmin"})
    assert denied.status_code == 403

    invalid = client.post("/api/v1/auth/username", json={"username": "x"},
                          headers={"X-CSRF-Token": authed})
    assert invalid.status_code == 400

    changed = client.post("/api/v1/auth/username", json={"username": "newadmin"},
                          headers={"X-CSRF-Token": authed})
    assert changed.status_code == 200, changed.text
    assert changed.json()["data"]["username"] == "newadmin"

    # 当前会话保持有效，/me 立即反映新用户名
    me = client.get("/api/v1/auth/me")
    assert me.status_code == 200
    assert me.json()["data"]["username"] == "newadmin"

    row = db_conn.execute(
        "SELECT username, before_json, after_json FROM audit_log"
        " WHERE action = 'auth.username_change'"
    ).fetchone()
    assert row is not None
    assert row["username"] == "newadmin"
    assert json.loads(row["before_json"])["username"] == ADMIN_USERNAME
    assert json.loads(row["after_json"])["username"] == "newadmin"

    # 旧用户名不能再登录，新用户名可以登录
    out = client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": authed})
    assert out.status_code == 200
    token = client.get("/api/v1/auth/csrf").json()["data"]["token"]
    old_login = client.post("/api/v1/auth/login",
                            json={"username": ADMIN_USERNAME, "password": ADMIN_PASSWORD},
                            headers={"X-CSRF-Token": token})
    assert old_login.status_code == 401
    new_login = client.post("/api/v1/auth/login",
                            json={"username": "newadmin", "password": ADMIN_PASSWORD},
                            headers={"X-CSRF-Token": token})
    assert new_login.status_code == 200


def test_change_username_rejects_taken_username(client, authed, db_conn):
    db_conn.execute(
        "INSERT INTO users(username, display_name, password_hash, is_admin, created_at, updated_at)"
        " VALUES('taken', '', 'scrypt$dummy', 1, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')"
    )
    db_conn.commit()
    response = client.post("/api/v1/auth/username", json={"username": "taken"},
                           headers={"X-CSRF-Token": authed})
    assert response.status_code == 409
    assert client.get("/api/v1/auth/me").json()["data"]["username"] == ADMIN_USERNAME


def test_change_display_name_updates_profile_and_audit(client, authed, db_conn):
    denied = client.post("/api/v1/auth/display-name", json={"display_name": "新名称"})
    assert denied.status_code == 403

    changed = client.post(
        "/api/v1/auth/display-name",
        json={"display_name": "  常用名称  "},
        headers={"X-CSRF-Token": authed},
    )
    assert changed.status_code == 200
    assert changed.json()["data"]["display_name"] == "常用名称"
    assert client.get("/api/v1/auth/me").json()["data"]["display_name"] == "常用名称"

    row = db_conn.execute(
        "SELECT before_json, after_json FROM audit_log"
        " WHERE action = 'auth.display_name_change'"
    ).fetchone()
    assert row is not None
    assert json.loads(row["before_json"])["display_name"] == "管理员"
    assert json.loads(row["after_json"])["display_name"] == "常用名称"

    cleared = client.post(
        "/api/v1/auth/display-name",
        json={"display_name": ""},
        headers={"X-CSRF-Token": authed},
    )
    assert cleared.status_code == 200
    assert cleared.json()["data"]["display_name"] == ""


def test_change_display_name_rejects_long_value(client, authed):
    response = client.post(
        "/api/v1/auth/display-name",
        json={"display_name": "名" * 65},
        headers={"X-CSRF-Token": authed},
    )
    assert response.status_code == 400
    assert "显示名称过长" in response.json()["error"]


def test_accounts_page_limits_visible_sessions(client, csrf, authed):
    # 多次登录累积多个活跃会话，页面只展示当前会话 + 最近 4 个其他会话
    token = csrf
    for _ in range(7):
        res = client.post("/api/v1/auth/login",
                          json={"username": ADMIN_USERNAME, "password": ADMIN_PASSWORD},
                          headers={"X-CSRF-Token": token})
        assert res.status_code == 200
        token = client.get("/api/v1/auth/csrf").json()["data"]["token"]
    page = client.get("/accounts")
    assert page.status_code == 200
    assert "共 8 个活跃会话" in page.text
    assert "仅展示当前会话与最近 4 个其他会话" in page.text
    badges = re.findall(r'<span class="badge (?:ok|muted)">(?:当前会话|其他)</span>', page.text)
    assert len(badges) == 5
    assert "当前会话" in page.text
