"""在线升级服务：下载校验、数据库备份、迁移预检、程序文件替换与重启。

约束与安全设计：
- 只替换程序目录下的 `driveops/` 包，不触碰数据目录中的业务数据库（仅用
  SQLite online backup API 生成升级前快照并在副本上预演迁移）；
- 升级包必须来自配置的更新源，且通过 SHA256 校验、归档路径白名单、
  目标版本一致性检查与迁移预检后才会写入程序文件；
- 任意一步失败都会恢复替换前的程序文件副本，并把错误写回任务状态；
- 任务状态写入系统临时目录下的独立工作区；新版本通过本机健康检查后才
  reconcile 为成功状态并补写审计日志，未通过则恢复旧程序与数据库快照。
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
STARTUP_HEALTH_TIMEOUT = 60
TASK_ID_RE = re.compile(r"^[0-9a-f]{24}$")
HEX64_RE = re.compile(r"^[0-9a-fA-F]{64}$")
VERSION_RE = re.compile(r"""^__version__\s*=\s*["']([^"']+)["']""", re.MULTILINE)

_STATE_LOCK = threading.RLock()
_ACTIVE_TASK_ID: str | None = None

RESTARTER_SCRIPT = """\
import ctypes
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request

parent = int(sys.argv[1])
cwd = sys.argv[2]
target_package = sys.argv[3]
backup_package = sys.argv[4]
backup_db = sys.argv[5]
database_path = sys.argv[6]
state_path = sys.argv[7]
task_id = sys.argv[8]
target_version = sys.argv[9]
current_version = sys.argv[10]
health_host = sys.argv[11]
health_port = sys.argv[12]
health_timeout = float(sys.argv[13])
rollback_message = sys.argv[14]
rollback_failed_message = sys.argv[15]
old_start_failed_message = sys.argv[16]
log_path = sys.argv[17]

def log(message):
    with open(log_path, "a", encoding="utf-8") as stream:
        stream.write(time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()) + " " + message + "\\n")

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
else:
    while True:
        try:
            os.kill(parent, 0)
        except OSError:
            break
        time.sleep(0.2)

def serve():
    os.chdir(cwd)
    # 不重定向标准输出：新进程继承助手的标准输出/错误，而助手继承原服务
    # 进程的日志目标（部署方重定向的固定文件），避免重启后日志被写进升级
    # 临时目录、临时目录清理后日志断档。
    return subprocess.Popen(
        [sys.executable, "-m", "driveops", "serve"],
        cwd=cwd,
        stdin=subprocess.DEVNULL,
        close_fds=True,
    )

def healthy(process, expected_version):
    host = "[" + health_host + "]" if ":" in health_host else health_host
    url = "http://" + host + ":" + health_port + "/api/v1/system/health"
    deadline = time.monotonic() + health_timeout
    while time.monotonic() < deadline:
        if process.poll() is not None:
            return False
        try:
            with urllib.request.urlopen(url, timeout=2) as response:
                body = json.loads(response.read().decode("utf-8"))
            data = body.get("data") or {}
            if (body.get("ok") is True and data.get("status") == "ok"
                    and data.get("version") == expected_version):
                return True
        except (OSError, ValueError, TypeError, AttributeError, urllib.error.URLError):
            pass
        time.sleep(0.5)
    return False

def stop(process):
    if process is None or process.poll() is not None:
        return
    try:
        process.terminate()
        process.wait(timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        try:
            process.kill()
            process.wait(timeout=10)
        except OSError:
            pass

def restore_package():
    if not os.path.isdir(backup_package):
        raise RuntimeError("program package backup is missing")
    if os.path.exists(target_package):
        for root, dirs, files in os.walk(target_package, topdown=False):
            for name in files:
                if name.endswith((".pyc", ".pyo")):
                    continue
                os.unlink(os.path.join(root, name))
            for name in dirs:
                if name == "__pycache__":
                    continue
                path = os.path.join(root, name)
                try:
                    os.rmdir(path)
                except OSError:
                    pass
    shutil.copytree(backup_package, target_package, dirs_exist_ok=True)

def restore_database():
    source = sqlite3.connect(backup_db)
    target = sqlite3.connect(database_path)
    try:
        source.backup(target)
        result = target.execute("PRAGMA integrity_check").fetchone()[0]
        if result != "ok":
            raise RuntimeError("restored database integrity check failed")
        target.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        target.close()
        source.close()

def write_failure(message):
    with open(state_path, "r", encoding="utf-8") as stream:
        state = json.load(stream)
    state.update(status="failed", stage="failed", error=message)
    # 关闭未结束的阶段记录（阶段耗时统计用）。
    history = state.get("stages")
    if isinstance(history, list) and history and not history[-1].get("ended_at"):
        history[-1]["ended_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    state["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    temporary = state_path + ".tmp"
    with open(temporary, "w", encoding="utf-8") as stream:
        json.dump(state, stream, ensure_ascii=False, indent=2)
    os.replace(temporary, state_path)

def state_is_succeeded():
    try:
        with open(state_path, "r", encoding="utf-8") as stream:
            state = json.load(stream)
        return (state.get("status") == "succeeded"
                and state.get("target_version") == target_version)
    except (OSError, ValueError, AttributeError):
        return False

try:
    new_process = serve()
except Exception as error:
    new_process = None
    log("Could not start new version: " + str(error))
if new_process is not None and healthy(new_process, target_version):
    log("New version passed the local health check.")
    raise SystemExit(0)

# 新版本启动流程（lifespan）可能已完成结算，但本机健康检查响应在传输中丢失；
# 此时不能回滚已解除写锁的数据库，否则会覆盖健康检查后产生的业务写入。
if state_is_succeeded():
    log("Health check was finalized by the new version; skipping rollback.")
    raise SystemExit(0)

stop(new_process)
try:
    restore_package()
    restore_database()
except Exception as error:
    try:
        write_failure(rollback_failed_message.replace("{detail}", str(error)))
    except Exception:
        pass
    log("Automatic rollback failed: " + str(error))
    raise SystemExit(1)

try:
    write_failure(rollback_message)
except Exception as error:
    log("Could not save rollback task state: " + str(error))

try:
    old_process = serve()
except Exception as error:
    try:
        write_failure(old_start_failed_message)
    except Exception:
        pass
    log("Could not start previous version: " + str(error))
    raise SystemExit(1)
if healthy(old_process, current_version):
    log("Previous version and pre-upgrade database were restored.")
    raise SystemExit(1)
stop(old_process)
try:
    write_failure(old_start_failed_message)
except Exception:
    pass
log("Previous version did not pass the local health check after rollback.")
raise SystemExit(1)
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
        # 阶段历史：每段含 stage/started_at/ended_at，用于事后核对各阶段耗时。
        "stages": [{"stage": "preparing", "started_at": now, "ended_at": None}],
        # 下载字节进度（仅 downloading 阶段有效，其他阶段为 null）。
        "downloaded_bytes": None,
        "total_bytes": None,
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
        # 阶段切换时关闭上一段耗时记录并开启新的一段。
        new_stage = changes.get("stage")
        if new_stage and new_stage != state.get("stage"):
            now = utc_now_iso()
            history = state.setdefault("stages", [])
            if history and history[-1].get("ended_at") is None:
                history[-1]["ended_at"] = now
            history.append({"stage": new_stage, "started_at": now, "ended_at": None})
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
        "stages": [dict(item) for item in (state.get("stages") or [])],
        "downloaded_bytes": state.get("downloaded_bytes"),
        "total_bytes": state.get("total_bytes"),
        "current_version": state.get("current_version"),
        "target_version": state.get("target_version"),
        "error": state.get("error"),
        "backup_file": state.get("backup_file"),
        "created_at": state.get("created_at"),
        "updated_at": state.get("updated_at"),
    }


def is_upgrade_running(cfg=None) -> bool:
    """判断当前进程或跨重启状态中是否仍有升级任务。"""
    with _STATE_LOCK:
        if _ACTIVE_TASK_ID is not None:
            return True
        if cfg is None:
            return False
        try:
            for path in state_dir(cfg).glob("*.json"):
                try:
                    state = json.loads(path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                if isinstance(state, dict) and state.get("status") == "restarting":
                    return True
        except OSError:
            return True
        return False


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


def _upgrade_backup_directory(cfg) -> Path:
    """升级前数据库快照存放于数据目录内，避免系统临时目录清理掉回滚材料。"""
    return Path(cfg.data_dir) / "upgrade_backups"


def _verify_snapshot(path: Path) -> None:
    conn = sqlite3.connect(str(path))
    try:
        result = conn.execute("PRAGMA integrity_check").fetchone()[0]
        if result != "ok":
            raise sqlite3.DatabaseError(result)
    finally:
        conn.close()


def _create_upgrade_backup(cfg, conn: sqlite3.Connection, task_id: str) -> Path:
    """生成并校验持久化升级快照；成功前不清理任何旧快照。"""
    directory = _upgrade_backup_directory(cfg)
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    stamp = utc_now_iso().replace("-", "").replace(":", "").replace("T", "-").replace("Z", "")
    target = directory / f"pre-upgrade-{stamp}-{task_id}.db"
    temporary = target.with_suffix(".db.tmp")
    try:
        fd = os.open(str(temporary), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        os.close(fd)
        backup.export_snapshot(conn, str(temporary))
        _verify_snapshot(temporary)
        os.replace(temporary, target)
        try:
            target.chmod(0o600)
        except OSError:
            pass
        return target
    finally:
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass


def _prune_upgrade_backups(cfg, keep: Path) -> None:
    """按配置保留最近的升级快照，始终保留本次回滚所需快照。"""
    directory = _upgrade_backup_directory(cfg)
    snapshots = sorted(directory.glob("pre-upgrade-*.db"), key=lambda path: path.name, reverse=True)
    ordered = [keep] + [path for path in snapshots if path != keep]
    for path in ordered[cfg.upgrade_backup_retention:]:
        path.unlink()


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


def _health_host(cfg) -> str:
    host = (cfg.host or "").strip().strip("[]")
    if host == "::":
        return "::1"
    if host in ("", "0.0.0.0", "*"):
        return "127.0.0.1"
    return host


def _helper_streams(log_file) -> dict:
    """重启助手的输出目标（新服务进程随之继承）。

    优先原样继承旧服务进程自己的 stdout/stderr——部署方重定向的固定日志
    文件——避免重启后日志被写进升级临时目录、临时目录清理后日志断档；
    无法安全继承时（Windows 控制台、句柄已失效）回落升级工作目录内的
    restart.log。
    """
    inheritable = os.name != "nt" or not (os.isatty(1) or os.isatty(2))
    if inheritable:
        try:
            os.fstat(1)
            os.fstat(2)
            return {"stdout": 1, "stderr": 2}
        except OSError:
            pass
    return {"stdout": log_file, "stderr": log_file}


def _spawn_restarter(
    cfg,
    root: Path,
    task_id: str,
    work_dir: Path,
    backup_db: Path,
    backup_package: Path,
    target_version: str,
) -> None:
    """等待旧进程退出，启动新版本并执行本机健康检查与必要的自动回滚。"""
    helper = work_dir / "restart_helper.py"
    helper.write_text(RESTARTER_SCRIPT, encoding="utf-8")
    log_path = work_dir / "restart.log"
    log_file = open(log_path, "ab")
    kwargs: dict = {
        "cwd": os.getcwd(),
        "env": os.environ.copy(),
        "stdin": subprocess.DEVNULL,
        "close_fds": True,
    }
    kwargs.update(_helper_streams(log_file))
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
            [
                sys.executable, str(helper),
                str(os.getpid()), os.getcwd(),
                str(root / "driveops"), str(backup_package),
                str(backup_db), str(cfg.db_path), str(_state_path(cfg, task_id)),
                task_id, target_version, __version__, _health_host(cfg),
                str(cfg.port), str(STARTUP_HEALTH_TIMEOUT),
                i18n.t("err.upgrade_auto_rollback"),
                i18n.t("err.upgrade_auto_rollback_failed"),
                i18n.t("err.upgrade_previous_start_failed"),
                str(log_path),
            ],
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
                # 连同字节进度一起写入，前端可显示「已下载 x / 总 y」。
                _update_state(cfg, task_id, progress=pct,
                              downloaded_bytes=done, total_bytes=(total or None))

        try:
            updates.download_file(asset["url"], str(archive), progress_cb=download_progress)
        except Exception as exc:  # noqa: BLE001 - 网络/IO 错误统一转换为升级错误
            fail("err.upgrade_download_failed", detail=str(exc) or exc.__class__.__name__)

        # 下载结束，清掉字节进度避免其他阶段残留旧值。
        _update_state(cfg, task_id, stage="verifying", progress=48,
                      downloaded_bytes=None, total_bytes=None)
        if _sha256_file(archive).lower() != expected_sha.lower():
            fail("err.upgrade_checksum_mismatch")
        staged_root = work_dir / "staged"
        if staged_root.exists():
            shutil.rmtree(staged_root)
        _extract_archive(archive, staged_root, latest)
        _update_state(cfg, task_id, progress=58)

        _update_state(cfg, task_id, stage="backing_up", progress=62)
        try:
            conn = db.connect(cfg)
            try:
                backup_db = _create_upgrade_backup(cfg, conn, task_id)
            finally:
                conn.close()
        except Exception as exc:  # noqa: BLE001
            fail("err.upgrade_backup_failed", detail=str(exc) or exc.__class__.__name__)
        _validate_staged(staged_root, backup_db, work_dir)
        _prune_upgrade_backups(cfg, backup_db)
        _update_state(cfg, task_id, backup_file=backup_db.name)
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
            _spawn_restarter(cfg, root, task_id, work_dir, backup_db, backup_package, latest)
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


def _cleanup_task_work_dir(directory: Path, task_id: str, *, keep_failures: int = 5) -> None:
    """结算成功后清理任务工作区，并限制失败现场的数量上限。

    发布包、暂存目录、旧程序包备份等大件只对失败回滚有用，成功后一律删除；
    任务状态 JSON 位于 state_dir 根目录，不受影响。助手进程可能仍持有
    restart.log 句柄（Windows），删除失败按忽略处理。
    """
    shutil.rmtree(directory / f"task-{task_id}", ignore_errors=True)
    try:
        task_dirs = sorted(
            (path for path in directory.glob("task-*") if path.is_dir()),
            key=lambda path: path.stat().st_mtime,
            reverse=True,
        )
    except OSError:
        return
    for path in task_dirs[keep_failures:]:
        shutil.rmtree(path, ignore_errors=True)


def reconcile_after_startup(conn: sqlite3.Connection, cfg) -> None:
    """新版本启动后结算升级任务并补写审计日志（迁移与完整性检查通过即结算）。"""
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
                history = state.setdefault("stages", [])
                if history and not history[-1].get("ended_at"):
                    history[-1]["ended_at"] = utc_now_iso()
                state.update(status="succeeded", stage="done", progress=100, error=None,
                             updated_at=utc_now_iso())
                _write_state(cfg, state)
                # 成功即清理任务工作区（发布包/暂存/旧包备份），失败现场另行限份保留。
                _cleanup_task_work_dir(directory, str(state.get("id") or ""))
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
        except OSError:
            continue
