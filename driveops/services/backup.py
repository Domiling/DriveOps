"""数据库备份导出 / 导入（单文件 SQLite 快照）。

导出通过 SQLite 的 online backup API 生成运行中数据库的一致性快照
（不停机，WAL 安全），写入可下载的 .db 文件。

导入在真正改动任何数据前先校验上传的快照：
  1. 必须是可读的 SQLite 数据库，
  2. integrity_check 必须通过，
  3. DriveOps 的每张表都必须存在，
  4. 已应用的迁移版本必须与程序自带的完全一致（否则 schema 不兼容
     -> 拒绝并给出明确提示，而不是导入一份半兼容的数据）。
替换动作本身通过 online backup API 写入请求的打开连接，因此不发生
数据库文件替换，在任何平台上都可用。
导入还会按导出时的状态还原 sessions 表：导出之后新建的会话将消失
（持有者需重新登录），操作者本人的会话通常得以保留。
"""

from __future__ import annotations

import os
import sqlite3
import tempfile

from .. import audit, i18n, migrations
from ..errors import ApiError

BACKUP_MAX_BYTES = 200 * 1024 * 1024

# 一个完整的 DriveOps 数据库必须包含的表（0001_core + 0002_expenses，
# 外加迁移记账表）。
REQUIRED_TABLES = {
    "schema_migrations", "app_settings",
    "users", "sessions",
    "platforms", "card_types", "discount_tiers", "cards",
    "shifts", "orders", "expense_categories", "expenses",
    "audit_log", "api_tokens",
}


def export_snapshot(conn: sqlite3.Connection, target_path: str) -> None:
    """把运行中的数据库复制到 target_path（online backup API）。"""
    dest = sqlite3.connect(target_path)
    try:
        conn.backup(dest)
    finally:
        dest.close()


def _open_source(payload: bytes) -> tuple[sqlite3.Connection, str]:
    """把上传内容落盘为临时文件；调用方必须执行 _close_source。"""
    fd, path = tempfile.mkstemp(prefix="driveops-import-", suffix=".db")
    os.close(fd)
    try:
        with open(path, "wb") as fh:
            fh.write(payload)
        src = sqlite3.connect(path)
        src.row_factory = sqlite3.Row
        return src, path
    except OSError:
        try:
            os.unlink(path)
        except OSError:
            pass
        raise ApiError(500, i18n.t("err.server")) from None


def _close_source(src: sqlite3.Connection, path: str) -> None:
    try:
        src.close()
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def import_database(conn: sqlite3.Connection, payload: bytes, *, actor: dict | None, ip: str = "") -> dict:
    if not payload:
        raise ApiError(400, i18n.t("err.backup_empty"))
    if len(payload) > BACKUP_MAX_BYTES:
        raise ApiError(400, i18n.t("err.backup_too_large", n=BACKUP_MAX_BYTES // (1024 * 1024)))

    src, src_path = _open_source(payload)
    try:
        try:
            check = src.execute("PRAGMA integrity_check").fetchone()[0]
        except sqlite3.DatabaseError:
            raise ApiError(400, i18n.t("err.backup_invalid")) from None
        if check != "ok":
            raise ApiError(400, i18n.t("err.backup_corrupt", detail=check))

        names = {r["name"] for r in src.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        missing = sorted(REQUIRED_TABLES - names)
        if missing:
            raise ApiError(400, i18n.t("err.backup_schema", detail=", ".join(missing)))

        applied = migrations.applied_versions(src)
        declared = {p.stem for p in migrations.migration_files(migrations.DEFAULT_MIGRATIONS_DIR)}
        if applied != declared:
            raise ApiError(400, i18n.t(
                "err.backup_version",
                applied=", ".join(sorted(applied)) or "—",
                declared=", ".join(sorted(declared)),
            ))

        # 全部校验通过后，通过请求的打开连接替换运行中的数据内容。
        # 不做文件替换：在 Windows 与 POSIX 上都安全。
        src.backup(conn)
    finally:
        _close_source(src, src_path)

    counts = {
        "users": conn.execute("SELECT COUNT(*) AS n FROM users").fetchone()["n"],
        "platforms": conn.execute("SELECT COUNT(*) AS n FROM platforms").fetchone()["n"],
        "shifts": conn.execute("SELECT COUNT(*) AS n FROM shifts").fetchone()["n"],
        "orders": conn.execute("SELECT COUNT(*) AS n FROM orders").fetchone()["n"],
        "expenses": conn.execute("SELECT COUNT(*) AS n FROM expenses").fetchone()["n"],
        "cards": conn.execute("SELECT COUNT(*) AS n FROM cards").fetchone()["n"],
        "api_tokens": conn.execute("SELECT COUNT(*) AS n FROM api_tokens").fetchone()["n"],
        "audit_log": conn.execute("SELECT COUNT(*) AS n FROM audit_log").fetchone()["n"],
    }
    audit.record(conn, actor=actor, action="backup.import", entity_type="database", entity_id="import",
                 after={"counts": counts}, ip=ip)
    return {"imported": True, "counts": counts}
