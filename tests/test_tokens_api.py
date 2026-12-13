"""API token 测试：签发（明文只展示一次）、X-API-Token 认证、
吊销/删除生命周期、CSRF 豁免以及审计归属。"""

from __future__ import annotations

import sqlite3

from tests.conftest import make_platform


def _create_token(client, csrf_token: str, name: str = "备份脚本") -> dict:
    response = client.post("/api/v1/tokens", json={"name": name},
                           headers={"X-CSRF-Token": csrf_token})
    assert response.status_code == 200, response.text
    return response.json()["data"]


def test_token_create_returns_plaintext_once(client, authed, db_conn: sqlite3.Connection):
    created = _create_token(client, authed, name="对账脚本")
    assert created["token"].startswith("do_")
    assert created["prefix"] == created["token"][:8]
    assert created["status"] == "active"

    # 明文绝不能被存储，列表端点也不回显
    listed = client.get("/api/v1/tokens").json()["data"]["items"]
    assert len(listed) == 1
    assert "token" not in listed[0]
    assert listed[0]["name"] == "对账脚本"

    row = db_conn.execute("SELECT token_hash FROM api_tokens WHERE id = ?", (created["id"],)).fetchone()
    assert row["token_hash"] != created["token"]
    assert len(row["token_hash"]) == 64  # sha256 hex

    # 审计记录只包含名称/前缀，绝不含明文
    audit_row = db_conn.execute(
        "SELECT after_json FROM audit_log WHERE action = 'token.create'"
    ).fetchone()
    assert created["token"] not in audit_row["after_json"]


def test_token_validation(client, authed):
    assert client.post("/api/v1/tokens", json={"name": ""},
                       headers={"X-CSRF-Token": authed}).status_code == 400
    assert client.post("/api/v1/tokens", json={"name": "x" * 65},
                       headers={"X-CSRF-Token": authed}).status_code == 400
    extra = client.post("/api/v1/tokens", json={"name": "t", "bogus": 1},
                        headers={"X-CSRF-Token": authed})
    assert extra.status_code == 400
    # scope 只接受 read / write
    assert client.post("/api/v1/tokens", json={"name": "t", "scope": "admin"},
                       headers={"X-CSRF-Token": authed}).status_code == 400


def test_token_scope_enforced(client, authed):
    """只读令牌 GET 200 / 写 403；可写令牌两者皆通；审计可见范围。"""
    read_token = _create_token(client, authed, name="只读脚本")  # 默认 read
    assert read_token["scope"] == "read"
    write_token = client.post("/api/v1/tokens", json={"name": "写入脚本", "scope": "write"},
                              headers={"X-CSRF-Token": authed}).json()["data"]
    assert write_token["scope"] == "write"

    read_headers = {"X-API-Token": read_token["token"]}
    write_headers = {"X-API-Token": write_token["token"]}

    assert client.get("/api/v1/orders", headers=read_headers).status_code == 200
    assert client.get("/api/v1/reports/monthly", headers=read_headers).status_code == 200
    forbidden = client.post("/api/v1/orders",
                            json={"shift_date": "2026-01-20", "platform_id": 1,
                                  "accepted_time": "21:00", "amount": "10.00"},
                            headers=read_headers)
    assert forbidden.status_code == 403
    assert client.post("/api/v1/platforms", json={"name": "越权平台"},
                       headers=read_headers).status_code == 403
    assert client.delete("/api/v1/platforms/1?confirm=true", headers=read_headers).status_code == 403

    ok_platform = client.post("/api/v1/platforms", json={"name": "令牌可写平台"},
                              headers=write_headers)
    assert ok_platform.status_code == 200
    assert client.get("/api/v1/orders", headers=write_headers).status_code == 200

    # 审计能看出令牌的范围
    row = client.get("/api/v1/tokens").json()["data"]["items"]
    scopes = {t["name"]: t["scope"] for t in row}
    assert scopes["只读脚本"] == "read"
    assert scopes["写入脚本"] == "write"


def test_token_default_scope_is_write_in_db_for_legacy_rows(client, authed, db_conn: sqlite3.Connection):
    """迁移把存量令牌升级为 'write'（旧行为兼容）；新建默认 read。"""
    legacy = db_conn.execute(
        "INSERT INTO api_tokens(name, token_hash, prefix, created_at) VALUES('旧令牌', 'deadbeef', 'de', '2026-01-01')"
    )
    db_conn.commit()
    row = db_conn.execute("SELECT scope FROM api_tokens WHERE id = ?", (legacy.lastrowid,)).fetchone()
    assert row["scope"] == "write"


def test_token_authenticates_requests(client, authed):
    created = client.post("/api/v1/tokens", json={"name": "调用脚本", "scope": "write"},
                          headers={"X-CSRF-Token": authed}).json()["data"]

    me = client.get("/api/v1/auth/me", headers={"X-API-Token": created["token"]})
    assert me.status_code == 200
    body = me.json()["data"]
    assert body["username"] == "token:调用脚本"
    assert body["is_admin"] is True

    platforms = client.get("/api/v1/platforms", headers={"X-API-Token": created["token"]})
    assert platforms.status_code == 200

    # 凭借 token 的写操作跳过 CSRF（非基于 Cookie）并记录审计
    platform = make_platform(client, authed, name="令牌建的平台")
    assert platform["name"] == "令牌建的平台"

    write_via_token = client.post(
        "/api/v1/platforms", json={"name": "令牌写入平台"},
        headers={"X-API-Token": created["token"]},  # 完全没有 CSRF 头
    )
    assert write_via_token.status_code == 200

    # 每次通过认证的调用都会更新 last_used_at
    listed = client.get("/api/v1/tokens").json()["data"]["items"]
    assert listed[0]["last_used_at"] is not None


def test_revoked_token_rejected(client, authed):
    created = _create_token(client, authed, name="吊销脚本")
    revoked = client.post(f"/api/v1/tokens/{created['id']}/revoke",
                          headers={"X-CSRF-Token": authed})
    assert revoked.status_code == 200
    assert revoked.json()["data"]["status"] == "revoked"

    assert client.get("/api/v1/auth/me",
                      headers={"X-API-Token": created["token"]}).status_code == 401

    # 重复吊销返回明确的 400，而不是静默无操作
    again = client.post(f"/api/v1/tokens/{created['id']}/revoke",
                        headers={"X-CSRF-Token": authed})
    assert again.status_code == 400


def test_deleted_token_rejected(client, authed):
    created = _create_token(client, authed, name="删除脚本")
    response = client.delete(f"/api/v1/tokens/{created['id']}?confirm=true",
                             headers={"X-CSRF-Token": authed})
    assert response.status_code == 200
    assert client.get("/api/v1/auth/me",
                      headers={"X-API-Token": created["token"]}).status_code == 401
    # 软删除：行保留，但已从列表中移除
    assert client.get("/api/v1/tokens").json()["data"]["total"] == 0
    assert client.delete(f"/api/v1/tokens/{created['id']}",
                         headers={"X-CSRF-Token": authed}).status_code == 400  # 需要 confirm 参数


def test_unknown_and_bogus_tokens_are_401(client, authed):
    # 客户端持有有效的会话 Cookie；伪造的 token 头
    # 仍必须作为认证依据 -> 401
    assert client.get("/api/v1/auth/me", headers={"X-API-Token": "do_wrong"}).status_code == 401


def test_token_actions_audited(client, authed, db_conn: sqlite3.Connection):
    created = _create_token(client, authed, name="审计脚本")
    client.post(f"/api/v1/tokens/{created['id']}/revoke", headers={"X-CSRF-Token": authed})
    client.delete(f"/api/v1/tokens/{created['id']}?confirm=true", headers={"X-CSRF-Token": authed})

    actions = {r["action"] for r in db_conn.execute(
        "SELECT action FROM audit_log WHERE entity_type = 'token' AND entity_id = ?",
        (str(created["id"]),),
    ).fetchall()}
    assert {"token.create", "token.revoke", "token.delete"} <= actions


def test_accounts_page_renders(client, authed):
    _create_token(client, authed, name="页面脚本")
    page = client.get("/accounts")
    assert page.status_code == 200
    assert "账号与令牌" in page.text
    assert "API 令牌" in page.text
    assert "页面脚本" in page.text
    assert "当前会话" in page.text
    assert "修改密码" in page.text
