"""Database backup export / import (single-file SQLite snapshots).

Export writes a consistent snapshot of the live database through SQLite's
online backup API (no downtime, WAL-safe) into a downloadable .db file.

Import validates an uploaded snapshot before anything is touched:
  1. it must be a readable SQLite database,
  2. integrity_check must pass,
  3. every DriveOps table must exist,
  4. its applied migration versions must exactly match the ones this program
     ships (otherwise the schema is incompatible -> refuse with a clear
     message instead of importing a half-compatible dataset).
The replacement itself uses the online backup API INTO the request's open
connection, so no database file is swapped and it works on every platform.
Import also restores the sessions table as it was at export time: sessions
created after the export are gone (their holders must log in again), while
the operator's own session typically survives.
"""

from __future__ import annotations

import os
import sqlite3
import tempfile

from .. import audit, i18n, migrations
from ..errors import ApiError

BACKUP_MAX_BYTES = 200 * 1024 * 1024

# Tables a complete DriveOps database must contain (0001_core + 0002_expenses
# plus the migration bookkeeping tables).
REQUIRED_TABLES = {
    "schema_migrations", "app_settings",
    "users", "sessions",
    "platforms", "card_types", "discount_tiers", "cards",
    "shifts", "orders", "expense_categories", "expenses",
    "audit_log", "api_tokens",
}


def export_snapshot(conn: sqlite3.Connection, target_path: str) -> None:
    """Copy the live database into target_path (online backup API)."""
    dest = sqlite3.connect(target_path)
    try:
        conn.backup(dest)
    finally:
        dest.close()


def _open_source(payload: bytes) -> tuple[sqlite3.Connection, str]:
    """Materialize the upload into a temp file; caller MUST run _close_source."""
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

        # Everything validated - replace the live contents through the open
        # request connection. No file swapping: safe on Windows and POSIX.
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
