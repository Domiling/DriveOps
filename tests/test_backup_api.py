"""Backup export/import tests: snapshot download, validation gates, round-trip."""

from __future__ import annotations

import os
import sqlite3
import tempfile
from pathlib import Path

from tests.conftest import (make_expense, make_expense_category, make_order,
                            make_platform, make_shift)


def _import(client, csrf_token: str, content: bytes, confirm: bool = True):
    url = "/api/v1/backup/import?confirm=true" if confirm else "/api/v1/backup/import"
    return client.post(url, content=content,
                       headers={"X-CSRF-Token": csrf_token,
                                "Content-Type": "application/octet-stream"})


def _export(client) -> tuple[bytes, str]:
    response = client.get("/api/v1/backup/export")
    assert response.status_code == 200, response.text
    disposition = response.headers["content-disposition"]
    assert "attachment" in disposition
    filename = disposition.split("filename=")[1].strip('"')
    return response.content, filename


def test_export_requires_login(client):
    assert client.get("/api/v1/backup/export").status_code == 401


def test_export_produces_valid_snapshot(client, authed):
    make_platform(client, authed, name="导出平台")
    content, filename = _export(client)
    assert filename.startswith("driveops-backup-") and filename.endswith(".db")
    assert content.startswith(b"SQLite format 3\x00")

    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    Path(path).write_bytes(content)
    try:
        conn = sqlite3.connect(path)
        try:
            names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            assert {"users", "platforms", "orders", "audit_log"} <= names
            assert conn.execute("SELECT COUNT(*) FROM platforms WHERE name = '导出平台'").fetchone()[0] == 1
            versions = {r[0] for r in conn.execute("SELECT version FROM schema_migrations")}
            assert len(versions) >= 2
        finally:
            conn.close()
    finally:
        Path(path).unlink(missing_ok=True)


def test_import_requires_confirm(client, authed):
    assert _import(client, authed, b"", confirm=False).status_code == 400


def test_import_rejects_empty_and_garbage(client, authed):
    assert _import(client, authed, b"").status_code == 400  # empty body

    garbage = _import(client, authed, b"not a database at all")
    assert garbage.status_code == 400
    assert "SQLite" in garbage.json()["error"]


def test_import_rejects_foreign_database(client, authed):
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    Path(path).write_bytes(b"")
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE foo (id INTEGER PRIMARY KEY)")
    conn.commit()
    conn.close()
    try:
        payload = Path(path).read_bytes()
        response = _import(client, authed, payload)
        assert response.status_code == 400
        assert "数据表" in response.json()["error"]
    finally:
        Path(path).unlink(missing_ok=True)


def test_import_rejects_version_mismatch(client, authed):
    content, _ = _export(client)
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    Path(path).write_bytes(content)
    conn = sqlite3.connect(path)
    conn.execute("DELETE FROM schema_migrations WHERE version = '0002_expenses'")
    conn.commit()
    conn.close()
    try:
        response = _import(client, authed, Path(path).read_bytes())
        assert response.status_code == 400
        assert "不兼容" in response.json()["error"]
    finally:
        Path(path).unlink(missing_ok=True)


def test_import_round_trip_restores_data(client, authed, db_conn: sqlite3.Connection):
    platform = make_platform(client, authed, name="往返平台")
    make_shift(client, authed, "2026-03-20")
    category = make_expense_category(client, authed, name="往返分类")
    make_order(client, authed, "2026-03-20", platform["id"], amount="88.00")
    make_expense(client, authed, category["id"], "2026-03-21", amount="9.50")

    content, _ = _export(client)

    # mutate live data after the snapshot: an extra platform + a note change;
    # logging in again also creates a session that the snapshot does not have
    make_platform(client, authed, name="快照后新增")
    client.patch(f"/api/v1/platforms/{platform['id']}", json={"alias": "改过了"},
                 headers={"X-CSRF-Token": authed})
    client.post("/api/v1/auth/login", json={"username": "admin", "password": "secret12345"},
                headers={"X-CSRF-Token": authed})

    imported = _import(client, authed, content)
    assert imported.status_code == 200, imported.text
    counts = imported.json()["data"]["counts"]
    assert counts["orders"] == 1
    assert counts["expenses"] == 1

    # snapshot state is back: new platform gone, alias reverted
    assert db_conn.execute(
        "SELECT COUNT(*) AS n FROM platforms WHERE name = '快照后新增'"
    ).fetchone()["n"] == 0
    row = db_conn.execute("SELECT alias FROM platforms WHERE id = ?", (platform["id"],)).fetchone()
    assert row["alias"] == ""

    # sessions are replaced by the snapshot's sessions: the one created after
    # the export is gone, the operator logs in again
    assert client.get("/api/v1/auth/me").status_code == 401
    relogin = client.post("/api/v1/auth/login", json={"username": "admin", "password": "secret12345"},
                          headers={"X-CSRF-Token": authed})
    assert relogin.status_code == 200
    assert client.get("/api/v1/auth/me").status_code == 200

    # the import itself is audited in the imported dataset
    assert db_conn.execute(
        "SELECT COUNT(*) AS n FROM audit_log WHERE action = 'backup.import'"
    ).fetchone()["n"] == 1


def test_backup_page_renders(client, authed):
    page = client.get("/backup")
    assert page.status_code == 200
    assert "备份与导入" in page.text
    assert "下载备份文件" in page.text
    assert "开始导入" in page.text
    assert "覆盖当前全部数据" in page.text
