"""Auth API tests: setup, login, logout, me, password change, CSRF, cookies."""

from __future__ import annotations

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

    # password must never be stored in plaintext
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

    # after setup, the web /setup page redirects away (session is active -> workbench)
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
    # log out the setup session
    client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": csrf})
    assert client.get("/api/v1/auth/me").status_code == 401

    # wrong password rejected with a generic message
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
    """A session cookie without the CSRF header must be rejected."""
    client.post("/api/v1/auth/setup",
                json={"username": ADMIN_USERNAME, "password": ADMIN_PASSWORD},
                headers={"X-CSRF-Token": csrf})
    # no header at all
    assert client.post("/api/v1/platforms", json={"name": "X"}).status_code == 403
    # header does not match cookie
    assert client.post("/api/v1/platforms", json={"name": "X"},
                       headers={"X-CSRF-Token": "wrong-value"}).status_code == 403
    # valid header passes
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

    # wrong current password
    bad = client1.post("/api/v1/auth/password",
                       json={"current_password": "wrong", "new_password": "newpass12345"},
                       headers={"X-CSRF-Token": token1})
    assert bad.status_code == 400

    good = client1.post("/api/v1/auth/password",
                        json={"current_password": ADMIN_PASSWORD, "new_password": "newpass12345"},
                        headers={"X-CSRF-Token": token1})
    assert good.status_code == 200

    # current session survives, other sessions are revoked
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
