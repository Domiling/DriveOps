"""带版本的 SQL 迁移。

规则（见 AGENTS.md）：
- 文件命名为 NNNN_name.sql，放在 driveops/migrations 下，按顺序执行。
- 已应用的版本记录在 schema_migrations 中；重复执行是无操作
  （幂等）。语句另外使用 IF NOT EXISTS 作为兜底。
- 每个迁移在事务内执行；任何失败都以清晰的 MigrationError 中止启动，
  绝不让损坏的升级以半迁移状态启动。
- 已随版本发布的迁移文件冻结，一律不改；需要变更时新增文件。
"""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path

from .timeutil import utc_now_iso

DEFAULT_MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"

FILE_NAME_RE = re.compile(r"\d{4}_[a-z0-9_]+")


class MigrationError(RuntimeError):
    """迁移无法应用时抛出；进程不得启动。"""


def migration_files(directory: Path) -> list[Path]:
    files = sorted(directory.glob("*.sql"))
    if not files:
        raise MigrationError(f"no migration files found in {directory}")
    for f in files:
        if not FILE_NAME_RE.fullmatch(f.stem):
            raise MigrationError(
                f"invalid migration file name: {f.name} (expected pattern NNNN_name.sql with lowercase name)"
            )
    return files


def applied_versions(conn: sqlite3.Connection) -> set[str]:
    table = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
    ).fetchone()
    if not table:
        return set()
    return {r["version"] for r in conn.execute("SELECT version FROM schema_migrations")}


def run_migrations(conn: sqlite3.Connection, directory: Path | None = None) -> list[str]:
    """应用未执行的迁移。返回本次调用应用的版本列表。"""
    directory = Path(directory) if directory is not None else DEFAULT_MIGRATIONS_DIR

    try:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations ("
            "version TEXT PRIMARY KEY, applied_at TEXT NOT NULL)"
        )
        conn.execute("CREATE TABLE IF NOT EXISTS app_settings ("
                     "key TEXT PRIMARY KEY, value TEXT NOT NULL DEFAULT '', "
                     "updated_at TEXT NOT NULL DEFAULT '')")
    except sqlite3.Error as exc:
        raise MigrationError(f"cannot initialize migration bookkeeping: {exc}") from exc

    already = applied_versions(conn)
    ran: list[str] = []

    for path in migration_files(directory):
        version = path.stem
        if version in already:
            continue
        sql = path.read_text(encoding="utf-8")
        # 版本字符串已由 FILE_NAME_RE 校验，因此拼接是安全的。
        script = (
            "BEGIN IMMEDIATE;\n"
            + sql
            + f"\nINSERT INTO schema_migrations(version, applied_at) VALUES('{version}', '{utc_now_iso()}');\n"
            + "COMMIT;"
        )
        try:
            conn.executescript(script)
        except sqlite3.Error as exc:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.OperationalError:
                pass  # 无需回滚（例如 BEGIN 之前的解析错误）
            raise MigrationError(f"migration {version} failed: {exc}") from exc
        ran.append(version)

    return ran


def pending_count(conn: sqlite3.Connection, directory: Path | None = None) -> int:
    directory = Path(directory) if directory is not None else DEFAULT_MIGRATIONS_DIR
    return len(migration_files(directory)) - len(applied_versions(conn))
