"""API token tests: issuance (plaintext shown once), auth via X-API-Token,
revoke/delete lifecycle, CSRF exemption and audit attribution."""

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

    # the plaintext must never be stored or echoed by the list endpoint
    listed = client.get("/api/v1/tokens").json()["data"]["items"]
    assert len(listed) == 1
    assert "token" not in listed[0]
    assert listed[0]["name"] == "对账脚本"

    row = db_conn.execute("SELECT token_hash FROM api_tokens WHERE id = ?", (created["id"],)).fetchone()
    assert row["token_hash"] != created["token"]
    assert len(row["token_hash"]) == 64  # sha256 hex

    # audit record carries name/prefix only, never the plaintext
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


def test_token_authenticates_requests(client, authed):
    created = _create_token(client, authed, name="调用脚本")

    me = client.get("/api/v1/auth/me", headers={"X-API-Token": created["token"]})
    assert me.status_code == 200
    body = me.json()["data"]
    assert body["username"] == "token:调用脚本"
    assert body["is_admin"] is True

    platforms = client.get("/api/v1/platforms", headers={"X-API-Token": created["token"]})
    assert platforms.status_code == 200

    # token-borne writes skip CSRF (not cookie-based) and are audited
    platform = make_platform(client, authed, name="令牌建的平台")
    assert platform["name"] == "令牌建的平台"

    write_via_token = client.post(
        "/api/v1/platforms", json={"name": "令牌写入平台"},
        headers={"X-API-Token": created["token"]},  # no CSRF header at all
    )
    assert write_via_token.status_code == 200

    # last_used_at is stamped on every authenticated call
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

    # revoking twice is a clear 400, not a silent no-op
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
    # soft-deleted: the row stays, but it leaves the list
    assert client.get("/api/v1/tokens").json()["data"]["total"] == 0
    assert client.delete(f"/api/v1/tokens/{created['id']}",
                         headers={"X-CSRF-Token": authed}).status_code == 400  # confirm required


def test_unknown_and_bogus_tokens_are_401(client, authed):
    # the client holds a valid session cookie; the bogus token header must
    # still be the one used for auth -> 401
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
