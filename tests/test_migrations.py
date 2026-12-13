"""迁移框架测试：幂等性、失败行为、结构完整性。"""

from __future__ import annotations

import pytest
from starlette.testclient import TestClient

from driveops import db, migrations
from driveops.app import create_app
from driveops.config import Config

EXPECTED_TABLES = {
    "schema_migrations",
    "app_settings",
    "users",
    "sessions",
    "platforms",
    "card_types",
    "discount_tiers",
    "cards",
    "expense_categories",
    "expenses",
    "shifts",
    "orders",
    "audit_log",
    "api_tokens",
}


def test_migrations_apply_and_are_idempotent(tmp_path):
    cfg = Config(data_dir=tmp_path / "data").finalize()
    conn = db.connect(cfg)
    try:
        ran_first = migrations.run_migrations(conn)
        ran_second = migrations.run_migrations(conn)

        assert ran_first == ["0001_core", "0002_expenses", "0003_platform_alias_unique",
                             "0004_order_rebate_fee", "0005_token_scope"]
        assert ran_second == []  # 重复执行不得重复应用或报错

        tables = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert EXPECTED_TABLES <= tables

        versions = [r["version"] for r in conn.execute("SELECT version FROM schema_migrations")]
        assert versions == ["0001_core", "0002_expenses", "0003_platform_alias_unique",
                            "0004_order_rebate_fee", "0005_token_scope"]

        # 数据库文件启用 WAL 模式
        assert conn.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
    finally:
        conn.close()


def test_second_app_boot_is_safe(tmp_path):
    """重复启动（正常使用）绝不能重复创建结构对象。"""
    cfg = Config(data_dir=tmp_path / "data").finalize()
    with TestClient(create_app(cfg)):
        pass
    with TestClient(create_app(cfg)):
        pass
    conn = db.connect(cfg)
    try:
        versions = [r["version"] for r in conn.execute("SELECT version FROM schema_migrations")]
        assert versions == ["0001_core", "0002_expenses", "0003_platform_alias_unique",
                            "0004_order_rebate_fee", "0005_token_scope"]
    finally:
        conn.close()


def test_broken_migration_aborts_startup(tmp_path, monkeypatch):
    """迁移失败必须以明确的错误中止启动。"""
    bad_dir = tmp_path / "migrations"
    bad_dir.mkdir()
    (bad_dir / "0001_broken.sql").write_text("CREATE TABLE totally_broken(", encoding="utf-8")

    monkeypatch.setattr(migrations, "DEFAULT_MIGRATIONS_DIR", bad_dir)
    cfg = Config(data_dir=tmp_path / "data2").finalize()

    app = create_app(cfg)
    with pytest.raises(migrations.MigrationError, match="0001_broken"):
        with TestClient(app):
            pass


def test_invalid_migration_filename_rejected(tmp_path):
    bad_dir = tmp_path / "migrations"
    bad_dir.mkdir()
    (bad_dir / "not_versioned.sql").write_text("CREATE TABLE t(id INTEGER);", encoding="utf-8")
    conn = db.connect(Config(data_dir=tmp_path / "data").finalize())
    try:
        with pytest.raises(migrations.MigrationError, match="invalid migration file name"):
            migrations.run_migrations(conn, bad_dir)
    finally:
        conn.close()
