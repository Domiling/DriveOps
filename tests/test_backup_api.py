"""备份管理与导入测试：持久快照、定时清理、确认保护和往返一致性。"""

from __future__ import annotations

import os
import sqlite3
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from driveops import db
from driveops.services import backup_manager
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


def test_managed_backup_endpoints_require_login(client):
    assert client.get("/api/v1/backup/managed").status_code == 401
    assert client.post("/api/v1/backup/managed").status_code == 401


def test_backup_verification_failure_does_not_publish_snapshot(monkeypatch, client, cfg):
    conn = db.connect(cfg)

    def reject_snapshot(_path):
        raise sqlite3.DatabaseError("integrity check failed")

    monkeypatch.setattr(backup_manager, "_verify_snapshot", reject_snapshot)
    try:
        with pytest.raises(sqlite3.DatabaseError):
            backup_manager.create_backup(conn, cfg, kind="manual")
    finally:
        conn.close()
    assert not list((cfg.data_dir / "backups").glob("*.db"))
    assert not list((cfg.data_dir / "backups").glob("*.tmp"))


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


def test_managed_backup_create_list_delete_requires_confirmation(client, authed, cfg, db_conn):
    created = client.post(
        "/api/v1/backup/managed",
        headers={"X-CSRF-Token": authed},
    )
    assert created.status_code == 200, created.text
    item = created.json()["data"]
    assert item["kind"] == "manual"
    backup_path = cfg.data_dir / "backups" / item["id"]
    assert backup_path.is_file()
    snapshot = sqlite3.connect(backup_path)
    try:
        assert snapshot.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    finally:
        snapshot.close()

    listed = client.get("/api/v1/backup/managed", headers={"X-CSRF-Token": authed})
    assert listed.status_code == 200
    assert item["id"] in {row["id"] for row in listed.json()["data"]["items"]}
    downloaded = client.get(
        f"/api/v1/backup/managed/{item['id']}/download",
        headers={"X-CSRF-Token": authed},
    )
    assert downloaded.status_code == 200
    assert downloaded.content.startswith(b"SQLite format 3\x00")

    missing_confirmation = client.delete(
        f"/api/v1/backup/managed/{item['id']}",
        headers={"X-CSRF-Token": authed},
    )
    assert missing_confirmation.status_code == 400
    deleted = client.delete(
        f"/api/v1/backup/managed/{item['id']}?confirm=true",
        headers={"X-CSRF-Token": authed},
    )
    assert deleted.status_code == 200
    assert not backup_path.exists()
    assert db_conn.execute(
        "SELECT COUNT(*) FROM audit_log WHERE action = 'backup.delete'"
    ).fetchone()[0] == 1


def test_scheduled_backup_and_periodic_cleanup_are_deduplicated(client, cfg, db_conn):
    now = datetime.now(timezone.utc)
    conn = db.connect(cfg)
    try:
        db.set_setting(conn, backup_manager.SCHEDULE_ENABLED_KEY, "1")
        db.set_setting(conn, backup_manager.SCHEDULE_INTERVAL_KEY, "24")
        db.set_setting(conn, backup_manager.CLEANUP_ENABLED_KEY, "1")
        db.set_setting(conn, backup_manager.CLEANUP_INTERVAL_KEY, "1")
        db.set_setting(conn, backup_manager.CLEANUP_RETENTION_KEY, "2")
        old = backup_manager.create_backup(conn, cfg, kind="manual")
        old_path = cfg.data_dir / "backups" / old["id"]
        old_time = (now - timedelta(days=5)).timestamp()
        os.utime(old_path, (old_time, old_time))
    finally:
        conn.close()

    result = backup_manager.run_scheduled_once(cfg, now=now)
    assert result["backup"]["kind"] == "scheduled"
    assert result["backup"]["id"].endswith(".db")
    assert [item["id"] for item in result["deleted"]] == [old["id"]]
    assert not old_path.exists()

    repeated = backup_manager.run_scheduled_once(cfg, now=now)
    assert repeated == {"backup": None, "deleted": [], "errors": []}
    remaining = backup_manager.list_backups(cfg)
    assert len(remaining) == 1
    assert remaining[0]["kind"] == "scheduled"
    assert db_conn.execute(
        "SELECT COUNT(*) FROM audit_log WHERE action = 'backup.cleanup'"
    ).fetchone()[0] == 1


def test_daily_scheduled_backup_runs_once_per_target_time(client, cfg, db_conn):
    """每天定时模式：设定时刻过后执行一次，时刻未到或已执行则跳过（按配置时区）。"""
    cfg.apply_runtime_timezone("UTC")
    conn = db.connect(cfg)
    try:
        db.set_setting(conn, backup_manager.SCHEDULE_ENABLED_KEY, "1")
        db.set_setting(conn, backup_manager.SCHEDULE_MODE_KEY, "daily")
        db.set_setting(conn, backup_manager.SCHEDULE_DAILY_TIME_KEY, "23:50")
        # 昨天 23:55 已执行过：今天 23:50 到点前不重复，到点后执行一次
        db.set_setting(conn, backup_manager.SCHEDULE_LAST_ATTEMPT_KEY, "2026-05-31T23:55:00Z")
    finally:
        conn.close()

    morning = datetime(2026, 6, 1, 8, 0, tzinfo=timezone.utc)
    assert backup_manager.run_scheduled_once(cfg, now=morning) == {
        "backup": None, "deleted": [], "errors": []
    }

    evening = datetime(2026, 6, 1, 23, 55, tzinfo=timezone.utc)
    result = backup_manager.run_scheduled_once(cfg, now=evening)
    assert result["backup"]["kind"] == "scheduled"
    assert backup_manager.run_scheduled_once(cfg, now=evening) == {
        "backup": None, "deleted": [], "errors": []
    }
    assert db_conn.execute(
        "SELECT COUNT(*) FROM audit_log WHERE action = 'backup.scheduled'"
    ).fetchone()[0] == 1
    assert db_conn.execute(
        "SELECT COUNT(*) FROM audit_log WHERE action = 'backup.scheduled'"
    ).fetchone()[0] == 1


def test_import_requires_confirm(client, authed):
    assert _import(client, authed, b"", confirm=False).status_code == 400


def test_import_rejects_empty_and_garbage(client, authed):
    assert _import(client, authed, b"").status_code == 400  # 空请求体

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

    # 快照之后改动在用数据：新增一个平台 + 修改备注；
    # 再次登录也会创建快照中没有的会话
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

    # 恢复到快照状态：新增平台消失，alias 还原
    assert db_conn.execute(
        "SELECT COUNT(*) AS n FROM platforms WHERE name = '快照后新增'"
    ).fetchone()["n"] == 0
    row = db_conn.execute("SELECT alias FROM platforms WHERE id = ?", (platform["id"],)).fetchone()
    assert row["alias"] == ""

    # 会话被替换为快照中的会话：导出后创建的会话已消失，
    # 操作者需要重新登录
    assert client.get("/api/v1/auth/me").status_code == 401
    relogin = client.post("/api/v1/auth/login", json={"username": "admin", "password": "secret12345"},
                          headers={"X-CSRF-Token": authed})
    assert relogin.status_code == 200
    assert client.get("/api/v1/auth/me").status_code == 200

    # 导入操作本身在被导入的数据集中留有审计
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
    assert "自动备份与清理" in page.text
    assert "backup-delete-backdrop" in page.text
    assert "backup-schedule-form" in page.text
