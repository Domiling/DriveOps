"""SQLite 访问层（WAL 模式、外键开启、显式事务）。"""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from typing import Iterator

from .config import Config
from .timeutil import utc_now_iso


def connect(cfg: Config) -> sqlite3.Connection:
    """打开连接并应用项目统一的 pragma 设置。

    线程说明：FastAPI 把同步依赖与端点跑在线程池中，因此同一个请求的连接
    可能被多个工作线程触碰（严格串行）。check_same_thread=False 允许这种
    用法；隔离性来自"每请求一个连接"加上 SQLite 自身的 serialized 线程
    模式，WAL + busy_timeout 覆盖跨请求的争用。
    """
    cfg.data_dir.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(cfg.db_path, timeout=30, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=10000")
    try:
        conn.execute("PRAGMA journal_mode=WAL")
    except sqlite3.OperationalError:
        pass  # 例如某些特殊文件系统；非致命
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn


@contextmanager
def tx(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """显式 IMMEDIATE 事务；任何异常都回滚。"""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
        conn.execute("COMMIT")
    except BaseException:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.OperationalError:
            pass
        raise


def rows(cursor: sqlite3.Cursor) -> list[dict]:
    return [dict(r) for r in cursor.fetchall()]


def one(cursor: sqlite3.Cursor) -> dict | None:
    row = cursor.fetchone()
    return dict(row) if row is not None else None


# --- 极简键值存储（用于内部开关；设置界面在 M2 提供）---
def get_setting(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("SELECT value FROM app_settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else None


def set_setting(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO app_settings(key, value, updated_at) VALUES(?, ?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
        (key, value, utc_now_iso()),
    )


def delete_setting(conn: sqlite3.Connection, key: str) -> bool:
    """删除内部设置键（设置项不是业务数据，可物理删除）。返回是否确有删除。"""
    cursor = conn.execute("DELETE FROM app_settings WHERE key = ?", (key,))
    return cursor.rowcount > 0
