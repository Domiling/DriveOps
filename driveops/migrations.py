"""Versioned SQL migrations.

Rules (see AGENTS.md):
- Files are named NNNN_name.sql inside driveops/migrations and run in order.
- Applied versions are recorded in schema_migrations; re-running is a no-op
  (idempotent). Statements additionally use IF NOT EXISTS as a safety net.
- Each migration runs inside a transaction; any failure aborts startup with a
  clear MigrationError so a broken upgrade never boots half-migrated.
- Published migration files are frozen and must never be edited; add a new file
  instead.
"""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path

from .timeutil import utc_now_iso

DEFAULT_MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"

FILE_NAME_RE = re.compile(r"\d{4}_[a-z0-9_]+")


class MigrationError(RuntimeError):
    """Raised when migrations cannot be applied; the process must not start."""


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
    """Apply pending migrations. Returns versions applied by this call."""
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
        # Version strings are validated by FILE_NAME_RE, so embedding is safe.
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
                pass  # nothing to roll back (e.g. parse error before BEGIN)
            raise MigrationError(f"migration {version} failed: {exc}") from exc
        ran.append(version)

    return ran


def pending_count(conn: sqlite3.Connection, directory: Path | None = None) -> int:
    directory = Path(directory) if directory is not None else DEFAULT_MIGRATIONS_DIR
    return len(migration_files(directory)) - len(applied_versions(conn))
