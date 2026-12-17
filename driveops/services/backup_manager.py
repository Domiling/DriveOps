"""持久化备份管理与应用内定时备份。"""

from __future__ import annotations

import logging
import os
import re
import sqlite3
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .. import audit, db, i18n, migrations
from ..config import Config
from ..errors import ApiError
from . import backup as backup_service

logger = logging.getLogger("driveops")

BACKUP_DIR_NAME = "backups"
SNAPSHOT_RE = re.compile(r"^driveops-(manual|scheduled)-\d{8}T\d{12}Z-[0-9a-f]{12}\.db$")
UPGRADE_SNAPSHOT_RE = re.compile(r"^pre-upgrade-[A-Za-z0-9._-]+\.db$")

SCHEDULE_ENABLED_KEY = "backup_schedule_enabled"
SCHEDULE_INTERVAL_KEY = "backup_interval_hours"
SCHEDULE_MODE_KEY = "backup_schedule_mode"
SCHEDULE_DAILY_TIME_KEY = "backup_daily_time"
SCHEDULE_LAST_ATTEMPT_KEY = "backup_schedule_last_attempt"
SCHEDULE_LAST_SUCCESS_KEY = "backup_schedule_last_success"
SCHEDULE_LAST_ERROR_KEY = "backup_schedule_last_error"
CLEANUP_ENABLED_KEY = "backup_cleanup_enabled"
CLEANUP_INTERVAL_KEY = "backup_cleanup_interval_days"
CLEANUP_RETENTION_KEY = "backup_retention_days"
CLEANUP_LAST_ATTEMPT_KEY = "backup_cleanup_last_attempt"
CLEANUP_LAST_SUCCESS_KEY = "backup_cleanup_last_success"
CLEANUP_LAST_ERROR_KEY = "backup_cleanup_last_error"

DEFAULT_BACKUP_INTERVAL_HOURS = 24
DEFAULT_CLEANUP_INTERVAL_DAYS = 1
DEFAULT_RETENTION_DAYS = 30
DEFAULT_DAILY_TIME = "03:00"
SCHEDULER_POLL_SECONDS = 60

SCHEDULE_MODES = {"interval", "daily"}
DAILY_TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def backup_directory(cfg: Config) -> Path:
    """取得用户可管理的持久化备份目录。"""
    return Path(cfg.data_dir) / BACKUP_DIR_NAME


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _parse_timestamp(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(timezone.utc)


def _stored_bool(conn: sqlite3.Connection, key: str, default: bool = False) -> bool:
    value = db.get_setting(conn, key)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _stored_int(conn: sqlite3.Connection, key: str, default: int, low: int, high: int) -> int:
    value = db.get_setting(conn, key)
    try:
        parsed = int(value) if value is not None else default
    except (TypeError, ValueError):
        return default
    return parsed if low <= parsed <= high else default


def _stored_mode(conn: sqlite3.Connection) -> str:
    """备份模式：interval=固定间隔；daily=每天定时。非法值回落 interval。"""
    value = db.get_setting(conn, SCHEDULE_MODE_KEY)
    return value if value in SCHEDULE_MODES else "interval"


def _stored_daily_time(conn: sqlite3.Connection) -> str:
    """每日定时的执行时刻（HH:MM，应用时区）；非法值回落默认时刻。"""
    value = db.get_setting(conn, SCHEDULE_DAILY_TIME_KEY) or DEFAULT_DAILY_TIME
    return value if DAILY_TIME_RE.fullmatch(value) else DEFAULT_DAILY_TIME


def schedule_settings(conn: sqlite3.Connection) -> dict:
    """读取并安全规范化持久化的备份计划设置。"""
    return {
        "backup_schedule_enabled": _stored_bool(conn, SCHEDULE_ENABLED_KEY),
        "backup_interval_hours": _stored_int(conn, SCHEDULE_INTERVAL_KEY, DEFAULT_BACKUP_INTERVAL_HOURS, 1, 720),
        "backup_schedule_mode": _stored_mode(conn),
        "backup_daily_time": _stored_daily_time(conn),
        "backup_cleanup_enabled": _stored_bool(conn, CLEANUP_ENABLED_KEY),
        "backup_cleanup_interval_days": _stored_int(
            conn, CLEANUP_INTERVAL_KEY, DEFAULT_CLEANUP_INTERVAL_DAYS, 1, 3650
        ),
        "backup_retention_days": _stored_int(
            conn, CLEANUP_RETENTION_KEY, DEFAULT_RETENTION_DAYS, 1, 3650
        ),
        "backup_last_scheduled_at": db.get_setting(conn, SCHEDULE_LAST_SUCCESS_KEY),
        "backup_last_cleanup_at": db.get_setting(conn, CLEANUP_LAST_SUCCESS_KEY),
        "backup_schedule_last_error": db.get_setting(conn, SCHEDULE_LAST_ERROR_KEY),
        "backup_cleanup_last_error": db.get_setting(conn, CLEANUP_LAST_ERROR_KEY),
    }


def _snapshot_info(path: Path, kind: str) -> dict:
    stat_result = path.stat()
    created = datetime.fromtimestamp(stat_result.st_mtime, timezone.utc)
    return {
        "id": path.name,
        "kind": kind,
        "created_at": _iso(created),
        "size_bytes": stat_result.st_size,
    }


def list_backups(cfg: Config) -> list[dict]:
    """列出可管理的手动、定时和升级回滚快照，不暴露本地绝对路径。"""
    found: list[dict] = []
    directories = (
        (backup_directory(cfg), SNAPSHOT_RE),
        (Path(cfg.data_dir) / "upgrade_backups", UPGRADE_SNAPSHOT_RE),
    )
    for directory, pattern in directories:
        try:
            paths = list(directory.iterdir())
        except FileNotFoundError:
            continue
        except OSError as exc:
            logger.warning("could not list backup directory: %s", exc)
            continue
        for path in paths:
            if path.is_symlink() or not path.is_file() or not pattern.fullmatch(path.name):
                continue
            kind = "upgrade" if pattern is UPGRADE_SNAPSHOT_RE else path.name.split("-", 2)[1]
            try:
                found.append(_snapshot_info(path, kind))
            except OSError:
                continue
    return sorted(found, key=lambda item: (item["created_at"], item["id"]), reverse=True)


def _resolve_backup_path(cfg: Config, backup_id: str) -> tuple[Path, str]:
    if not isinstance(backup_id, str) or Path(backup_id).name != backup_id:
        raise ApiError(404, i18n.t("err.backup_missing"))
    if SNAPSHOT_RE.fullmatch(backup_id):
        return backup_directory(cfg) / backup_id, backup_id.split("-", 2)[1]
    if UPGRADE_SNAPSHOT_RE.fullmatch(backup_id):
        return Path(cfg.data_dir) / "upgrade_backups" / backup_id, "upgrade"
    raise ApiError(404, i18n.t("err.backup_missing"))


def get_backup_path(cfg: Config, backup_id: str) -> Path:
    """根据白名单文件名解析现存备份路径。"""
    path, _kind = _resolve_backup_path(cfg, backup_id)
    if path.is_symlink() or not path.is_file():
        raise ApiError(404, i18n.t("err.backup_missing"))
    return path


def _verify_snapshot(path: Path) -> None:
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    try:
        result = conn.execute("PRAGMA integrity_check").fetchone()[0]
        if result != "ok":
            raise sqlite3.DatabaseError(result)
        names = {row["name"] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        missing = sorted(backup_service.REQUIRED_TABLES - names)
        if missing:
            raise sqlite3.DatabaseError(f"missing tables: {', '.join(missing)}")
        applied = migrations.applied_versions(conn)
        declared = {path.stem for path in migrations.migration_files(migrations.DEFAULT_MIGRATIONS_DIR)}
        if applied != declared:
            raise sqlite3.DatabaseError("migration versions do not match")
    finally:
        conn.close()


def create_backup(
    conn: sqlite3.Connection,
    cfg: Config,
    *,
    kind: str,
    progress_callback=None,
) -> dict:
    """使用 SQLite online backup API 生成持久快照并校验后原子发布。"""
    if kind not in {"manual", "scheduled"}:
        raise ValueError("invalid backup kind")
    directory = backup_directory(cfg)
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    stamp = _utc_now().strftime("%Y%m%dT%H%M%S%fZ")
    target = directory / f"driveops-{kind}-{stamp}-{uuid.uuid4().hex[:12]}.db"
    temporary = target.with_suffix(".db.tmp")
    try:
        fd = os.open(str(temporary), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        os.close(fd)
        destination = sqlite3.connect(str(temporary))
        try:
            if progress_callback is None:
                conn.backup(destination)
            else:
                conn.backup(destination, pages=128, progress=progress_callback, sleep=0.1)
        finally:
            destination.close()
        _verify_snapshot(temporary)
        os.replace(temporary, target)
        try:
            target.chmod(0o600)
        except OSError:
            pass
        return _snapshot_info(target, kind)
    finally:
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass


def delete_backup(cfg: Config, backup_id: str) -> dict:
    """删除经过文件名白名单校验的备份文件。"""
    path, kind = _resolve_backup_path(cfg, backup_id)
    try:
        if path.is_symlink() or not path.is_file():
            raise ApiError(404, i18n.t("err.backup_missing"))
        info = _snapshot_info(path, kind)
        path.unlink()
        return info
    except FileNotFoundError:
        raise ApiError(404, i18n.t("err.backup_missing")) from None
    except OSError as exc:
        raise ApiError(500, i18n.t("err.backup_delete_failed", detail=str(exc))) from None


def cleanup_old_backups(
    cfg: Config, *, now: datetime | None = None, retention_days: int
) -> tuple[list[dict], list[str]]:
    """按保留期限清理快照，但始终保留最新的一份普通备份。"""
    current_time = now or _utc_now()
    cutoff = current_time - timedelta(days=retention_days)
    removed: list[dict] = []
    errors: list[str] = []
    directory = backup_directory(cfg)
    try:
        paths = list(directory.iterdir())
    except FileNotFoundError:
        return removed, errors
    candidates = []
    for path in paths:
        if path.is_symlink() or not path.is_file() or not SNAPSHOT_RE.fullmatch(path.name):
            continue
        try:
            modified = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)
            candidates.append((modified, path))
        except OSError as exc:
            logger.warning("could not inspect backup %s: %s", path.name, exc)
            errors.append(f"{path.name}: {exc}")
    candidates.sort(key=lambda item: (item[0], item[1].name), reverse=True)
    for _modified, path in candidates[1:]:
        try:
            if datetime.fromtimestamp(path.stat().st_mtime, timezone.utc) >= cutoff:
                continue
            info = _snapshot_info(path, path.name.split("-", 2)[1])
            path.unlink()
            removed.append(info)
        except OSError as exc:
            logger.warning("could not remove expired backup %s: %s", path.name, exc)
            errors.append(f"{path.name}: {exc}")
    return removed, errors


def _is_due(last_attempt: str | None, now: datetime, interval: timedelta) -> bool:
    previous = _parse_timestamp(last_attempt)
    return previous is None or now >= previous + interval


def _daily_due(last_attempt: str | None, now_utc: datetime, daily_time: str, cfg: Config) -> bool:
    """每日定时模式：本地时区里最近一个「设定时刻」若尚未执行则视为到期。

    例：设定 03:00，今天 03:00 已过而上次执行早于该时刻 → 到期；
    今天 03:00 未到时，最近一次应执行点是昨天 03:00。
    """
    hour_text, minute_text = daily_time.split(":", 1)
    now_local = cfg.to_local(now_utc)
    candidate = now_local.replace(hour=int(hour_text), minute=int(minute_text),
                                  second=0, microsecond=0)
    if candidate > now_local:
        candidate -= timedelta(days=1)
    previous = _parse_timestamp(last_attempt)
    return previous is None or cfg.to_local(previous) < candidate


def run_scheduled_once(cfg: Config, *, now: datetime | None = None) -> dict:
    """检查并执行一次到期的定时备份与清理；数据库事务避免多 worker 重复触发。"""
    current_time = (now or _utc_now()).astimezone(timezone.utc)
    conn = db.connect(cfg)
    try:
        with db.tx(conn):
            plan = schedule_settings(conn)
            do_backup = plan["backup_schedule_enabled"] and (
                _daily_due(
                    db.get_setting(conn, SCHEDULE_LAST_ATTEMPT_KEY),
                    current_time, plan["backup_daily_time"], cfg,
                )
                if plan["backup_schedule_mode"] == "daily"
                else _is_due(
                    db.get_setting(conn, SCHEDULE_LAST_ATTEMPT_KEY),
                    current_time,
                    timedelta(hours=plan["backup_interval_hours"]),
                )
            )
            do_cleanup = plan["backup_cleanup_enabled"] and _is_due(
                db.get_setting(conn, CLEANUP_LAST_ATTEMPT_KEY),
                current_time,
                timedelta(days=plan["backup_cleanup_interval_days"]),
            )
            if not do_backup and not do_cleanup:
                return {"backup": None, "deleted": [], "errors": []}
            attempt = _iso(current_time)
            if do_backup:
                db.set_setting(conn, SCHEDULE_LAST_ATTEMPT_KEY, attempt)
            if do_cleanup:
                db.set_setting(conn, CLEANUP_LAST_ATTEMPT_KEY, attempt)

        result = {"backup": None, "deleted": [], "errors": []}
        if do_backup:
            try:
                item = create_backup(conn, cfg, kind="scheduled")
                audit.record(
                    conn, actor=None, action="backup.scheduled",
                    entity_type="database", entity_id=item["id"],
                    after={"size_bytes": item["size_bytes"]},
                )
                db.set_setting(conn, SCHEDULE_LAST_SUCCESS_KEY, _iso(current_time))
                db.delete_setting(conn, SCHEDULE_LAST_ERROR_KEY)
                result["backup"] = item
            except Exception as exc:  # noqa: BLE001
                detail = str(exc) or exc.__class__.__name__
                message = i18n.t("err.backup_create_failed", detail=detail)
                db.set_setting(conn, SCHEDULE_LAST_ERROR_KEY, detail)
                result["errors"].append(message)
                logger.exception("scheduled database backup failed")
        if do_cleanup:
            try:
                removed, cleanup_errors = cleanup_old_backups(
                    cfg, now=current_time, retention_days=plan["backup_retention_days"]
                )
                result["deleted"] = removed
                for item in removed:
                    audit.record(
                        conn, actor=None, action="backup.cleanup",
                        entity_type="database", entity_id=item["id"],
                        before={"kind": item["kind"], "size_bytes": item["size_bytes"]},
                    )
                if cleanup_errors:
                    detail = "; ".join(cleanup_errors)
                    message = i18n.t("err.backup_cleanup_failed", detail=detail)
                    db.set_setting(conn, CLEANUP_LAST_ERROR_KEY, detail)
                    result["errors"].append(message)
                else:
                    db.set_setting(conn, CLEANUP_LAST_SUCCESS_KEY, _iso(current_time))
                    db.delete_setting(conn, CLEANUP_LAST_ERROR_KEY)
            except Exception as exc:  # noqa: BLE001
                detail = str(exc) or exc.__class__.__name__
                message = i18n.t("err.backup_cleanup_failed", detail=detail)
                db.set_setting(conn, CLEANUP_LAST_ERROR_KEY, detail)
                result["errors"].append(message)
                logger.exception("scheduled backup cleanup failed")
        return result
    finally:
        conn.close()


class BackupScheduler:
    """应用生命周期内的轻量轮询调度器，无第三方调度依赖。"""

    def __init__(self, cfg: Config):
        self.cfg = cfg
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run,
            name="driveops-backup-scheduler",
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                run_scheduled_once(self.cfg)
            except Exception:  # noqa: BLE001
                logger.exception("backup scheduler iteration failed")
            self._stop.wait(SCHEDULER_POLL_SECONDS)
