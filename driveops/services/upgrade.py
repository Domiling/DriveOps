"""在线升级服务：下载校验、数据库备份、迁移预检、程序文件替换与重启。

约束与安全设计：
- 只替换程序目录下的 `driveops/` 包，不触碰数据目录中的业务数据库（仅用
  SQLite online backup API 读取快照到临时工作区做迁移预检）；
- 升级包必须来自配置的更新源，且通过 SHA256 校验、归档路径白名单、
  目标版本一致性检查与迁移预检后才会写入程序文件；
- 任意一步失败都会恢复替换前的程序文件副本，并把错误写回任务状态；
- 任务状态写入系统临时目录下的独立工作区，进程重启后新版本启动时
  reconcile 为成功状态并补写审计日志，供升级页面轮询。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import uuid
import zipfile
from pathlib import Path, PurePosixPath

from .. import audit, db, i18n
from ..errors import ApiError
from ..timeutil import utc_now_iso
from ..version import __version__
from . import backup, updates

ARCHIVE_MAX_BYTES = 100 * 1024 * 1024
EXTRACTED_MAX_BYTES = 200 * 1024 * 1024
TASK_ID_RE = re.compile(r"^[0-9a-f]{24}$")
HEX64_RE = re.compile(r"^[0-9a-fA-F]{64}$")
VERSION_RE = re.compile(r"""^__version__\s*=\s*["']([^"']+)["']""", re.MULTILINE)

_STATE_LOCK = threading.RLock()
_ACTIVE_TASK_ID: str | None = None

RESTARTER_SCRIPT = """\
import ctypes
import os
import subprocess
import sys
import time

parent = int(sys.argv[1])
cwd = sys.argv[2]
if os.name == "nt":
    SYNCHRONIZE = 0x00100000
    handle = ctypes.windll.kernel32.OpenProcess(SYNCHRONIZE, False, parent)
    if handle:
        ctypes.windll.kernel32.WaitForSingleObject(handle, 0xFFFFFFFF)
        ctypes.windll.kernel32.CloseHandle(handle)
else:
    while True:
        try:
            os.kill(parent, 0)
        except OSError:
            break
        time.sleep(0.2)
os.chdir(cwd)
raise SystemExit(subprocess.call([sys.executable, "-m", "driveops", "serve"]))
"""


class UpgradeError(RuntimeError):
    """升级流程中的可展示错误（消息已由 i18n 生成）。"""


def _work_base() -> Path:
    """升级任务状态与临时文件的基础目录（不位于数据目录或程序目录内）。"""
    return Path(tempfile.gettempdir()) / "driveops-upgrade"


def program_root() -> Path:
    """源码部署的程序根目录（包含 driveops/ 包与 requirements.txt）。"""
    return Path(__file__).resolve().parents[2]


def state_dir(cfg) -> Path:
    """按程序目录 + 数据目录隔离升级工作区，避免不同实例互相干扰。"""
    root = program_root().resolve()
    data = Path(cfg.data_dir).resolve()
    key = hashlib.sha1(f"{root}|{data}".encode("utf-8")).hexdigest()[:16]
    path = _work_base() / key
    path.mkdir(parents=True, exist_ok=True)
    return path


def _state_path(cfg, task_id: str) -> Path:
    if not TASK_ID_RE.fullmatch(str(task_id)):
        raise ApiError(400, i18n.t("err.upgrade_task_missing"))
    return state_dir(cfg) / f"{task_id}.json"


def _write_state(cfg, state: dict) -> None:
    path = _state_path(cfg, state["id"])
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _load_state(cfg, task_id: str) -> dict | None:
    if not TASK_ID_RE.fullmatch(str(task_id)):
        return None
    path = state_dir(cfg) / f"{task_id}.json"
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and data.get("id") == task_id else None


def _new_state(cfg, *, actor: dict | None, ip: str) -> dict:
    now = utc_now_iso()
    return {
        "id": uuid.uuid4().hex[:24],
        "status": "running",
        "stage": "preparing",
        "progress": 0,
        "current_version": __version__,
        "target_version": None,
        "error": None,
        "actor_id": actor.get("id") if actor else None,
        "actor_username": (actor.get("username") if actor else "") or "system",
        "ip": ip or "",
        "audit_recorded": False,
        "created_at": now,
        "updated_at": now,
    }


def _update_state(cfg, task_id: str, **changes) -> dict:
    with _STATE_LOCK:
        state = _load_state(cfg, task_id)
        if state is None:
            raise RuntimeError(f"upgrade task missing: {task_id}")
        state.update(changes)
        state["updated_at"] = utc_now_iso()
        _write_state(cfg, state)
        return state


def public_state(state: dict | None) -> dict | None:
    """API 展示字段（不暴露本地路径、进程信息等内部细节）。"""
    if not state:
        return None
    return {
        "id": state.get("id"),
        "status": state.get("status"),
        "stage": state.get("stage"),
        "progress": int(state.get("progress") or 0),
        "current_version": state.get("current_version"),
        "target_version": state.get("target_version"),
        "error": state.get("error"),
        "created_at": state.get("created_at"),
        "updated_at": state.get("updated_at"),
    }


def is_upgrade_running() -> bool:
    with _STATE_LOCK:
        return _ACTIVE_TASK_ID is not None


def get_task(cfg, task_id: str) -> dict | None:
    with _STATE_LOCK:
        return public_state(_load_state(cfg, task_id))


def start_upgrade(cfg, *, actor: dict | None, ip: str = "") -> dict:
    """创建并启动后台升级任务，立即返回任务状态供前端进入升级页面轮询。"""
    global _ACTIVE_TASK_ID
    if not cfg.update_url:
        raise ApiError(400, i18n.t("err.upgrade_disabled"))
    with _STATE_LOCK:
        if _ACTIVE_TASK_ID is not None:
            raise ApiError(409, i18n.t("err.upgrade_in_progress"))
        state = _new_state(cfg, actor=actor, ip=ip)
        _write_state(cfg, state)
        _ACTIVE_TASK_ID = state["id"]
    root = program_root()
    work_dir = state_dir(cfg) / f"task-{state['id']}"
    thread = threading.Thread(
        target=_run_task,
        args=(cfg, state["id"], root, work_dir),
        name=f"driveops-upgrade-{state['id']}",
        daemon=True,
    )
    thread.start()
    return public_state(state)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(UPGRADE_CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


UPGRADE_CHUNK = 64 * 1024


def _resolve_checksum(asset: dict, release: dict) -> str:
    digest = str(asset.get("digest") or "").strip()
    lower = digest.lower()
    if lower.startswith("sha256:"):
        value = lower.split(":", 1)[1].strip()
        if HEX64_RE.fullmatch(value):
            return value
    # 兼容旧版发布：读取资产旁的 .sha256 或 SHA256SUMS 校验文件。
    name = str(asset.get("name") or "")
    companion = None
    for item in release.get("assets") or []:
        other = str(item.get("name") or "").lower()
        if other in (name.lower() + ".sha256", "sha256sums", "sha256sums.txt", "checksums.txt"):
            companion = item
            break
    if companion and companion.get("url"):
        try:
            text = updates.fetch_text(companion["url"])
        except (OSError, ValueError):
            text = ""
        for line in text.splitlines():
            parts = line.replace("*", " ").split()
            hashes = [p for p in parts if HEX64_RE.fullmatch(p)]
            if not hashes:
                continue
            if len(parts) == 1 or any(name and name in p for p in parts):
                return hashes[0].lower()
    raise UpgradeError(i18n.t("err.upgrade_checksum_missing"))


def _can_write_package(root: Path) -> bool:
    package = root / "driveops"
    if not package.is_dir():
        return False
    probe = package / f".upgrade-write-probe-{os.getpid()}"
    try:
        probe.write_bytes(b"")
        return True
    except OSError:
        return False
    finally:
        try:
            probe.unlink()
        except OSError:
            pass


def _extract_archive(archive: Path, staged_root: Path, expected_version: str) -> None:
    """安全解压发布包：只允许 driveops/ 下的普通文件，并校验版本号。"""
    total = 0
    try:
        zf = zipfile.ZipFile(archive)
    except (OSError, zipfile.BadZipFile):
        raise UpgradeError(i18n.t("err.upgrade_bad_archive")) from None
    with zf:
        for info in zf.infolist():
            name = info.filename.replace("\\", "/")
            if not name:
                continue
            pure = PurePosixPath(name)
            parts = [part for part in pure.parts if part not in ("", ".")]
            if pure.is_absolute() or not parts or parts[0] != "driveops" or ".." in parts:
                raise UpgradeError(i18n.t("err.upgrade_bad_archive"))
            mode = info.external_attr >> 16
            if mode and stat.S_ISLNK(mode):
                raise UpgradeError(i18n.t("err.upgrade_bad_archive"))
            if info.is_dir():
                continue
            total += int(info.file_size or 0)
            if total > EXTRACTED_MAX_BYTES:
                raise UpgradeError(i18n.t("err.upgrade_bad_archive"))
            target = staged_root.joinpath(*parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst, length=UPGRADE_CHUNK)
    package = staged_root / "driveops"
    version_file = package / "version.py"
    if not (package / "app.py").is_file() or not version_file.is_file() or not (package / "migrations").is_dir():
        raise UpgradeError(i18n.t("err.upgrade_bad_archive"))
    if not list((package / "migrations").glob("*.sql")):
        raise UpgradeError(i18n.t("err.upgrade_bad_archive"))
    found_match = VERSION_RE.search(version_file.read_text(encoding="utf-8"))
    found = found_match.group(1) if found_match else ""
    if found != expected_version:
        raise UpgradeError(i18n.t("err.upgrade_version_mismatch", found=found or "—", expected=expected_version))


def _validate_staged(staged_root: Path, backup_db: Path, work_dir: Path) -> None:
    """用新版本代码在数据库快照副本上预演导入与迁移，避免带病重启。"""
    check_db = work_dir / "migration_check.db"
    shutil.copy2(backup_db, check_db)
    script = (
        "import sqlite3, sys\n"
        "import driveops.app\n"
        "from driveops import migrations\n"
        "conn = sqlite3.connect(sys.argv[1])\n"
        "conn.row_factory = sqlite3.Row\n"
        "try:\n"
        "    migrations.run_migrations(conn, migrations.DEFAULT_MIGRATIONS_DIR)\n"
        "finally:\n"
        "    conn.close()\n"
    )
    env = os.environ.copy()
    env["PYTHONPATH"] = str(staged_root) + os.pathsep + env.get("PYTHONPATH", "")
    try:
        result = subprocess.run(
            [sys.executable, "-c", script, str(check_db)],
            cwd=str(staged_root),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise UpgradeError(i18n.t("err.upgrade_validate_failed", detail=str(exc) or exc.__class__.__name__)) from exc
    finally:
        try:
            check_db.unlink()
        except OSError:
            pass
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip().splitlines()
        tail = detail[-1] if detail else f"exit {result.returncode}"
        raise UpgradeError(i18n.t("err.upgrade_validate_failed", detail=tail[-300:]))


def _ignored_package_path(rel: Path) -> bool:
    return "__pycache__" in rel.parts or rel.suffix in (".pyc", ".pyo")


def _copy_package_tree(src: Path, dst: Path) -> None:
    if dst.exists():
        shutil.rmtree(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(
        src,
        dst,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo", ".upgrade-write-probe-*"),
    )


def _apply_tree(src: Path, dst: Path, progress_cb=None) -> None:
    """把新版本包同步到程序目录：覆盖新增文件并删除旧版本遗留文件。"""
    src_files: dict[Path, Path] = {}
    for path in src.rglob("*"):
        if path.is_file():
            rel = path.relative_to(src)
            if not _ignored_package_path(rel):
                src_files[rel] = path
    dst.mkdir(parents=True, exist_ok=True)
    for existing in sorted(dst.rglob("*"), reverse=True):
        if existing.is_file():
            rel = existing.relative_to(dst)
            if _ignored_package_path(rel) or existing.name.startswith(".upgrade-write-probe-"):
                continue
            if rel not in src_files:
                existing.unlink()
    total = max(len(src_files), 1)
    for done, (rel, source) in enumerate(sorted(src_files.items()), start=1):
        target = dst / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + ".upgrade-tmp")
        shutil.copy2(source, tmp)
        os.replace(tmp, target)
        if progress_cb is not None:
            progress_cb(done * 100 // total)


def _restore_tree(backup_package: Path, target_package: Path) -> None:
    if not backup_package.is_dir():
        return
    if target_package.exists():
        for existing in sorted(target_package.rglob("*"), reverse=True):
            if existing.is_file():
                rel = existing.relative_to(target_package)
                if not _ignored_package_path(rel):
                    existing.unlink()
    shutil.copytree(backup_package, target_package, dirs_exist_ok=True)


def _spawn_restarter(cfg, root: Path, task_id: str, work_dir: Path) -> None:
    """启动独立重启助手：等待当前进程退出后再运行新版本服务。"""
    helper = work_dir / "restart_helper.py"
    helper.write_text(RESTARTER_SCRIPT, encoding="utf-8")
    log_path = work_dir / "restart.log"
    log_file = open(log_path, "ab")
    kwargs: dict = {
        "cwd": os.getcwd(),
        "env": os.environ.copy(),
        "stdin": subprocess.DEVNULL,
        "stdout": log_file,
        "stderr": log_file,
        "close_fds": True,
    }
    if os.name == "nt":
        kwargs["creationflags"] = (
            getattr(subprocess, "DETACHED_PROCESS", 0)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            | getattr(subprocess, "CREATE_NO_WINDOW", 0)
        )
    else:
        kwargs["start_new_session"] = True
    try:
        subprocess.Popen(
            [sys.executable, str(helper), str(os.getpid()), os.getcwd()],
            **kwargs,
        )
    finally:
        log_file.close()


def _terminate_process() -> None:
    """给响应/升级页面加载留出短暂时间后退出，由重启助手拉起新版本。"""
    time.sleep(1.5)
    os._exit(0)


def _run_task(cfg, task_id: str, root: Path, work_dir: Path) -> None:
    global _ACTIVE_TASK_ID
    applied = False
    backup_package = work_dir / "package_backup" / "driveops"
    log_path = work_dir / "upgrade.log"

    def fail(key: str, **kwargs) -> None:
        raise UpgradeError(i18n.t(key, **kwargs))

    try:
        work_dir.mkdir(parents=True, exist_ok=True)
        if not cfg.update_url:
            fail("err.upgrade_disabled")
        if not _can_write_package(root):
            fail("err.upgrade_not_writable")

        _update_state(cfg, task_id, stage="checking", progress=8)
        try:
            release = updates.fetch_latest_release(cfg.update_url)
        except (OSError, ValueError) as exc:
            fail("err.upgrade_network_failed", detail=str(exc) or exc.__class__.__name__)
        latest = updates.normalize_tag(release["tag_name"])
        if updates.compare_versions(__version__, latest) >= 0:
            fail("err.upgrade_up_to_date")
        _update_state(cfg, task_id, target_version=latest)
        try:
            asset = updates.pick_release_asset(release, latest)
        except ValueError:
            fail("err.upgrade_no_asset", version=latest)
        expected_sha = _resolve_checksum(asset, release)

        _update_state(cfg, task_id, stage="downloading", progress=15)
        archive = work_dir / "release.zip"
        last_progress = [15]

        def download_progress(done: int, total: int) -> None:
            pct = 15 + (int(done * 30 / total) if total else 0)
            pct = max(15, min(45, pct))
            if pct != last_progress[0]:
                last_progress[0] = pct
                _update_state(cfg, task_id, progress=pct)

        try:
            updates.download_file(asset["url"], str(archive), progress_cb=download_progress)
        except Exception as exc:  # noqa: BLE001 - 网络/IO 错误统一转换为升级错误
            fail("err.upgrade_download_failed", detail=str(exc) or exc.__class__.__name__)

        _update_state(cfg, task_id, stage="verifying", progress=48)
        if _sha256_file(archive).lower() != expected_sha.lower():
            fail("err.upgrade_checksum_mismatch")
        staged_root = work_dir / "staged"
        if staged_root.exists():
            shutil.rmtree(staged_root)
        _extract_archive(archive, staged_root, latest)
        _update_state(cfg, task_id, progress=58)

        _update_state(cfg, task_id, stage="backing_up", progress=62)
        backup_db = work_dir / "backup.db"
        try:
            conn = db.connect(cfg)
            try:
                backup.export_snapshot(conn, str(backup_db))
            finally:
                conn.close()
        except Exception as exc:  # noqa: BLE001
            fail("err.upgrade_backup_failed", detail=str(exc) or exc.__class__.__name__)
        _validate_staged(staged_root, backup_db, work_dir)
        _update_state(cfg, task_id, progress=70)

        target_package = root / "driveops"
        try:
            _copy_package_tree(target_package, backup_package)
        except Exception as exc:  # noqa: BLE001
            fail("err.upgrade_apply_failed", detail=str(exc) or exc.__class__.__name__)
        _update_state(cfg, task_id, stage="applying", progress=73)
        applied = True
        last_apply = [73]

        def apply_progress(pct: int) -> None:
            value = min(90, 73 + int(pct * 17 / 100))
            if value != last_apply[0]:
                last_apply[0] = value
                _update_state(cfg, task_id, progress=value)

        try:
            _apply_tree(staged_root / "driveops", target_package, apply_progress)
        except Exception as exc:  # noqa: BLE001
            fail("err.upgrade_apply_failed", detail=str(exc) or exc.__class__.__name__)
        _update_state(cfg, task_id, progress=92)

        _update_state(cfg, task_id, stage="restarting", status="restarting", progress=95)
        try:
            _spawn_restarter(cfg, root, task_id, work_dir)
        except Exception as exc:  # noqa: BLE001
            fail("err.upgrade_apply_failed", detail=str(exc) or exc.__class__.__name__)
        _terminate_process()
    except Exception as exc:  # noqa: BLE001 - 后台任务必须把失败写入任务状态
        if applied:
            try:
                _restore_tree(backup_package, root / "driveops")
            except Exception as rollback_exc:  # noqa: BLE001
                detail = str(rollback_exc) or rollback_exc.__class__.__name__
                message = i18n.t("err.upgrade_rollback_failed", detail=detail)
                try:
                    _update_state(cfg, task_id, status="failed", stage="failed", error=message)
                except Exception:
                    pass
                try:
                    work_dir.mkdir(parents=True, exist_ok=True)
                    log_path.open("a", encoding="utf-8").write(traceback.format_exc())
                except OSError:
                    pass
                return
        if isinstance(exc, UpgradeError):
            message = str(exc)
        else:
            detail = str(exc) or exc.__class__.__name__
            message = i18n.t("err.upgrade_failed", detail=detail)
        try:
            work_dir.mkdir(parents=True, exist_ok=True)
            with log_path.open("a", encoding="utf-8") as fh:
                fh.write(f"[{utc_now_iso()}] {message}\n")
                fh.write(traceback.format_exc())
        except OSError:
            pass
        try:
            _update_state(cfg, task_id, status="failed", stage="failed", error=message)
        except Exception:
            pass
    finally:
        with _STATE_LOCK:
            if _ACTIVE_TASK_ID == task_id:
                _ACTIVE_TASK_ID = None


def reconcile_after_startup(conn: sqlite3.Connection, cfg) -> None:
    """新进程启动时结算上次重启中的升级任务，并补写审计日志。"""
    directory = state_dir(cfg)
    for path in sorted(directory.glob("*.json")):
        try:
            with _STATE_LOCK:
                state = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(state, dict) or state.get("status") not in ("running", "restarting"):
            continue
        target = state.get("target_version")
        if not target:
            continue
        try:
            if target == __version__:
                state.update(status="succeeded", stage="done", progress=100, error=None,
                             updated_at=utc_now_iso())
                _write_state(cfg, state)
                if not state.get("audit_recorded"):
                    actor = {
                        "id": state.get("actor_id"),
                        "username": state.get("actor_username") or "system",
                    }
                    audit.record(
                        conn,
                        actor=actor,
                        action="system.upgrade",
                        entity_type="system",
                        entity_id=target,
                        before={"version": state.get("current_version")},
                        after={"version": __version__},
                        ip=str(state.get("ip") or ""),
                    )
                    state["audit_recorded"] = True
                    state["updated_at"] = utc_now_iso()
                    _write_state(cfg, state)
            else:
                state.update(status="failed", stage="failed",
                             error=i18n.t("err.upgrade_restart_failed"),
                             updated_at=utc_now_iso())
                _write_state(cfg, state)
        except OSError:
            continue
