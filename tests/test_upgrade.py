"""在线升级流程测试：全流程离线模拟（不访问真实网络、不修改仓库程序文件）。"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import time
import zipfile
from pathlib import Path

import pytest

from driveops import db
from driveops.api import system as system_api
from driveops.config import Config, load_values
from driveops.services import upgrade, updates
from driveops.version import __version__

TARGET_VERSION = "99.0.0"


def test_upgrade_backup_retention_is_configurable(monkeypatch, tmp_path):
    config_file = tmp_path / "config.toml"
    config_file.write_text("", encoding="utf-8")
    monkeypatch.setenv("DRIVEOPS_UPGRADE_BACKUP_RETENTION", "5")
    values, _ = load_values(config_file)
    assert values["backup"]["upgrade_retention"] == 5
    assert Config(data_dir=tmp_path / "data", upgrade_backup_retention=5).finalize()
    with pytest.raises(ValueError):
        Config(data_dir=tmp_path / "bad-data", upgrade_backup_retention=0).finalize()


def _source_package() -> Path:
    return Path(upgrade.__file__).resolve().parents[1]


def _copy_program(tmp_path: Path) -> Path:
    root = tmp_path / "program"
    shutil.copytree(
        _source_package(),
        root / "driveops",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"),
    )
    return root


def _make_release_zip(tmp_path: Path, version: str = TARGET_VERSION) -> tuple[Path, str]:
    archive = tmp_path / "release.zip"
    source = _source_package()
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(source.rglob("*")):
            if not path.is_file():
                continue
            rel = path.relative_to(source)
            if "__pycache__" in rel.parts or rel.suffix in (".pyc", ".pyo"):
                continue
            data = path.read_bytes()
            if rel.as_posix() == "version.py":
                text = data.decode("utf-8")
                text = re.sub(r'__version__\s*=\s*"[^"]+"', f'__version__ = "{version}"', text)
                data = text.encode("utf-8")
            zf.writestr("driveops/" + rel.as_posix(), data)
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    return archive, digest


def _fake_release(archive: Path, digest: str, version: str = TARGET_VERSION) -> dict:
    return {
        "tag_name": f"v{version}",
        "html_url": f"https://example.invalid/releases/v{version}",
        "published_at": "2026-12-18T00:00:00Z",
        "assets": [{
            "name": f"driveops-{version}.zip",
            "url": "https://example.invalid/download/driveops.zip",
            "digest": f"sha256:{digest}",
            "size": archive.stat().st_size,
        }],
    }


def _wait_task(cfg, task_id: str, timeout: float = 20.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        state = upgrade.get_task(cfg, task_id)
        if state and state["status"] in ("succeeded", "failed", "restarting"):
            return state
        time.sleep(0.05)
    raise AssertionError("upgrade worker did not finish in time")


def _patch_runtime(monkeypatch, tmp_path: Path, program: Path):
    monkeypatch.setattr(upgrade, "program_root", lambda: program)
    monkeypatch.setattr(upgrade, "_work_base", lambda: tmp_path / "upgrade-work")
    calls = {"spawn": 0}

    def _spawn(cfg, root, task_id, work_dir, backup_db, backup_package, target_version):
        calls["spawn"] += 1
        calls["backup_db"] = backup_db
        assert root == program
        assert task_id
        assert target_version == TARGET_VERSION

    monkeypatch.setattr(upgrade, "_spawn_restarter", _spawn)
    monkeypatch.setattr(upgrade, "_terminate_process", lambda: None)
    return calls


def _download_via_file(monkeypatch, archive: Path):
    def _download(url, dest_path, **kwargs):
        shutil.copy2(archive, dest_path)
        cb = kwargs.get("progress_cb")
        if cb:
            cb(archive.stat().st_size, archive.stat().st_size)
        return archive.stat().st_size

    monkeypatch.setattr(updates, "download_file", _download)


def test_upgrade_success_applies_package_and_reconcile_marks_done(monkeypatch, tmp_path, cfg, client, authed):
    program = _copy_program(tmp_path)
    archive, digest = _make_release_zip(tmp_path)
    release = _fake_release(archive, digest)
    monkeypatch.setattr(updates, "fetch_latest_release", lambda url, **kw: release)
    _download_via_file(monkeypatch, archive)
    calls = _patch_runtime(monkeypatch, tmp_path, program)

    state = upgrade.start_upgrade(cfg, actor={"id": 1, "username": "admin_prog"}, ip="127.0.0.1")
    assert state["status"] == "running"
    final = _wait_task(cfg, state["id"])
    assert final["status"] == "restarting"
    assert final["target_version"] == TARGET_VERSION
    assert final["progress"] == 95
    assert final["backup_file"].startswith("pre-upgrade-")
    assert calls["spawn"] == 1
    assert '99.0.0' in (program / "driveops" / "version.py").read_text(encoding="utf-8")
    assert calls["backup_db"].is_file()
    assert calls["backup_db"].parent == cfg.data_dir / "upgrade_backups"
    backup_conn = sqlite3.connect(calls["backup_db"])
    try:
        assert backup_conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    finally:
        backup_conn.close()
    # 结算由新版本启动流程（lifespan）完成，不再依赖健康探针被外部调用；
    # 这里模拟新版本进程启动：版本号匹配后 reconcile 结算任务并补写审计。
    monkeypatch.setattr(upgrade, "__version__", TARGET_VERSION)
    monkeypatch.setattr(system_api, "__version__", TARGET_VERSION)
    reconcile_conn = db.connect(cfg)
    try:
        upgrade.reconcile_after_startup(reconcile_conn, cfg)
    finally:
        reconcile_conn.close()
    # /health 保持只读：连续调用不改变任务状态与审计。
    health = client.get("/api/v1/system/health")
    assert health.status_code == 200
    assert health.json()["data"]["status"] == "ok"
    assert health.json()["data"]["version"] == TARGET_VERSION
    health_again = client.get("/api/v1/system/health")
    assert health_again.status_code == 200
    conn = db.connect(cfg)
    try:
        row = conn.execute(
            "SELECT action, entity_id, before_json, after_json FROM audit_log WHERE action='system.upgrade'"
        ).fetchone()
        count = conn.execute(
            "SELECT COUNT(*) FROM audit_log WHERE action='system.upgrade'"
        ).fetchone()[0]
    finally:
        conn.close()
    done = upgrade.get_task(cfg, state["id"])
    assert done["status"] == "succeeded"
    assert not upgrade.is_upgrade_running(cfg)
    assert done["progress"] == 100
    assert done["stage"] == "done"
    # 阶段历史完整：各阶段都有开始/结束时间，最后一段在结算时关闭。
    stage_names = [item["stage"] for item in done["stages"]]
    assert stage_names[:4] == ["preparing", "checking", "downloading", "verifying"]
    assert all(item["started_at"] and item["ended_at"] for item in done["stages"])
    assert row is not None
    assert count == 1
    assert row["entity_id"] == TARGET_VERSION
    assert __version__ in row["before_json"]
    assert TARGET_VERSION in row["after_json"]
    # 成功后任务工作区已清理：发布包/暂存/旧包备份不再残留（状态 JSON 保留）。
    work_dir = upgrade.state_dir(cfg) / f"task-{state['id']}"
    assert not work_dir.exists() or not any(work_dir.iterdir())


def test_upgrade_checksum_mismatch_fails_without_touching_program(monkeypatch, tmp_path, cfg, client, authed):
    program = _copy_program(tmp_path)
    original = (program / "driveops" / "version.py").read_text(encoding="utf-8")
    archive, _digest = _make_release_zip(tmp_path)
    release = _fake_release(archive, "0" * 64)
    monkeypatch.setattr(updates, "fetch_latest_release", lambda url, **kw: release)
    _download_via_file(monkeypatch, archive)
    _patch_runtime(monkeypatch, tmp_path, program)

    state = upgrade.start_upgrade(cfg, actor={"id": 1, "username": "admin_prog"})
    final = _wait_task(cfg, state["id"])
    assert final["status"] == "failed"
    assert "SHA256" in final["error"]
    assert (program / "driveops" / "version.py").read_text(encoding="utf-8") == original


@pytest.mark.parametrize("failure_point", ["export", "integrity_check"])
def test_upgrade_backup_failure_blocks_program_replacement(
    monkeypatch, tmp_path, cfg, client, authed, failure_point
):
    program = _copy_program(tmp_path)
    original = (program / "driveops" / "version.py").read_text(encoding="utf-8")
    archive, digest = _make_release_zip(tmp_path)
    release = _fake_release(archive, digest)
    monkeypatch.setattr(updates, "fetch_latest_release", lambda url, **kw: release)
    _download_via_file(monkeypatch, archive)
    calls = _patch_runtime(monkeypatch, tmp_path, program)

    def _fail(*_args, **_kwargs):
        raise OSError(f"{failure_point} failed")

    if failure_point == "export":
        monkeypatch.setattr(upgrade.backup, "export_snapshot", _fail)
    else:
        monkeypatch.setattr(upgrade, "_verify_snapshot", _fail)
    state = upgrade.start_upgrade(cfg, actor={"id": 1, "username": "admin_prog"})
    final = _wait_task(cfg, state["id"])

    assert final["status"] == "failed"
    assert "备份数据库失败" in final["error"]
    assert calls["spawn"] == 0
    assert (program / "driveops" / "version.py").read_text(encoding="utf-8") == original
    assert not list((cfg.data_dir / "upgrade_backups").glob("pre-upgrade-*.db"))


def test_upgrade_apply_failure_rolls_back_program_files(monkeypatch, tmp_path, cfg, client, authed):
    program = _copy_program(tmp_path)
    original = (program / "driveops" / "version.py").read_text(encoding="utf-8")
    archive, digest = _make_release_zip(tmp_path)
    release = _fake_release(archive, digest)
    monkeypatch.setattr(updates, "fetch_latest_release", lambda url, **kw: release)
    _download_via_file(monkeypatch, archive)
    _patch_runtime(monkeypatch, tmp_path, program)

    def _broken_apply(src, dst, progress_cb=None):
        (dst / "version.py").write_text('__version__ = "BROKEN"\n', encoding="utf-8")
        raise OSError("disk full")

    monkeypatch.setattr(upgrade, "_apply_tree", _broken_apply)
    state = upgrade.start_upgrade(cfg, actor={"id": 1, "username": "admin_prog"})
    final = _wait_task(cfg, state["id"])
    assert final["status"] == "failed"
    assert "已自动回滚" in final["error"]
    assert (program / "driveops" / "version.py").read_text(encoding="utf-8") == original


def test_restart_state_keeps_write_lock_across_process_restart(monkeypatch, cfg):
    monkeypatch.setattr(upgrade, "_ACTIVE_TASK_ID", None)
    state = upgrade._new_state(cfg, actor={"id": 1, "username": "admin"}, ip="")
    state.update(status="restarting", stage="restarting", target_version=TARGET_VERSION)
    upgrade._write_state(cfg, state)
    assert upgrade.is_upgrade_running(cfg)

    state.update(status="succeeded", stage="done")
    upgrade._write_state(cfg, state)
    assert not upgrade.is_upgrade_running(cfg)


def test_upgrade_state_records_stage_history_and_download_bytes(cfg):
    """阶段切换写入开始/结束时间；下载字节进度进入任务状态并在换段后清空。"""
    state = upgrade._new_state(cfg, actor={"id": 1, "username": "admin"}, ip="")
    upgrade._write_state(cfg, state)
    upgrade._update_state(cfg, state["id"], stage="checking", progress=8)
    upgrade._update_state(cfg, state["id"], stage="downloading", progress=15)
    upgrade._update_state(cfg, state["id"], progress=30, downloaded_bytes=1024, total_bytes=4096)
    current = upgrade.get_task(cfg, state["id"])
    assert current["downloaded_bytes"] == 1024
    assert current["total_bytes"] == 4096
    names = [item["stage"] for item in current["stages"]]
    assert names == ["preparing", "checking", "downloading"]
    assert current["stages"][0]["ended_at"] and current["stages"][1]["ended_at"]
    assert current["stages"][-1]["ended_at"] is None

    # 换段后字节进度清空，避免其他阶段残留旧值
    upgrade._update_state(cfg, state["id"], stage="verifying", progress=48,
                          downloaded_bytes=None, total_bytes=None)
    cleared = upgrade.get_task(cfg, state["id"])
    assert cleared["downloaded_bytes"] is None and cleared["total_bytes"] is None
    assert [item["stage"] for item in cleared["stages"]] == [
        "preparing", "checking", "downloading", "verifying",
    ]


def test_startup_reconcile_finalizes_task_without_health_probe(client, cfg, db_conn, monkeypatch, tmp_path):
    """新版本进程启动即结算升级任务：不依赖外部调用 /health（跨版本升级不空等）。"""
    monkeypatch.setattr(upgrade, "_work_base", lambda: tmp_path / "upgrade-work")
    state = upgrade._new_state(cfg, actor={"id": 1, "username": "lunga"}, ip="127.0.0.1")
    state.update(status="restarting", stage="restarting", target_version=__version__)
    upgrade._write_state(cfg, state)
    assert upgrade.is_upgrade_running(cfg)

    from fastapi.testclient import TestClient
    from driveops.app import create_app

    with TestClient(create_app(cfg)):
        pass  # 启动 lifespan 内完成结算

    done = upgrade.get_task(cfg, state["id"])
    assert done["status"] == "succeeded"
    assert done["stage"] == "done"
    assert not upgrade.is_upgrade_running(cfg)
    row = db_conn.execute(
        "SELECT entity_id FROM audit_log WHERE action='system.upgrade'"
    ).fetchone()
    assert row is not None and row["entity_id"] == __version__

    # /health 保持只读：再次调用不重复写审计、不改任务状态
    with TestClient(create_app(cfg)) as client:
        assert client.get("/api/v1/system/health").status_code == 200
    count = db_conn.execute(
        "SELECT COUNT(*) FROM audit_log WHERE action='system.upgrade'"
    ).fetchone()[0]
    assert count == 1


def test_upgrade_backup_retention_keeps_configured_latest_snapshot(cfg):
    cfg.upgrade_backup_retention = 1
    cfg.data_dir.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(cfg.db_path)
    conn.execute("CREATE TABLE sample(value TEXT)")
    conn.execute("INSERT INTO sample(value) VALUES('snapshot')")
    conn.commit()
    try:
        first = upgrade._create_upgrade_backup(cfg, conn, "a" * 24)
        upgrade._prune_upgrade_backups(cfg, first)
        second = upgrade._create_upgrade_backup(cfg, conn, "b" * 24)
        upgrade._prune_upgrade_backups(cfg, second)
    finally:
        conn.close()
    snapshots = list((cfg.data_dir / "upgrade_backups").glob("pre-upgrade-*.db"))
    assert snapshots == [second]
    saved = sqlite3.connect(second)
    try:
        assert saved.execute("SELECT value FROM sample").fetchone()[0] == "snapshot"
        assert saved.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    finally:
        saved.close()


@pytest.mark.parametrize(
    ("new_health_status", "expected_exit", "expected_version", "expected_value", "expected_task_status"),
    [
        ("degraded", 1, "1.0.0", "before", "failed"),
        ("ok", 0, "99.0.0", "after-migration", "restarting"),
    ],
)
def test_restart_helper_health_check_controls_rollback(
    tmp_path, new_health_status, expected_exit, expected_version, expected_value, expected_task_status
):
    root = tmp_path / "program"
    package = root / "driveops"
    package.mkdir(parents=True)
    backup_package = tmp_path / "package_backup" / "driveops"
    backup_package.mkdir(parents=True)
    server_code = (
        "import json, os\n"
        "from http.server import BaseHTTPRequestHandler, HTTPServer\n"
        "from .version import __version__\n"
        "class Handler(BaseHTTPRequestHandler):\n"
        "    def do_GET(self):\n"
        "        status = ("
        + repr(new_health_status)
        + " if __version__ == '99.0.0' else 'ok')\n"
        "        body = json.dumps({'ok': True, 'data': {'status': status, 'version': __version__}})\n"
        "        self.send_response(200)\n"
        "        self.send_header('Content-Type', 'application/json')\n"
        "        self.end_headers()\n"
        "        self.wfile.write(body.encode())\n"
        "    def log_message(self, *_args):\n"
        "        pass\n"
        "server = HTTPServer(('127.0.0.1', int(os.environ['DRIVEOPS_TEST_PORT'])), Handler)\n"
        "server.handle_request()\n"
    )
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "__main__.py").write_text(server_code, encoding="utf-8")
    (package / "version.py").write_text('__version__ = "99.0.0"\n', encoding="utf-8")
    for name in ("__init__.py", "__main__.py", "version.py"):
        shutil.copy2(package / name, backup_package / name)
    (backup_package / "version.py").write_text('__version__ = "1.0.0"\n', encoding="utf-8")

    data_dir = tmp_path / "data"
    data_dir.mkdir()
    database_path = data_dir / "driveops.db"
    backup_db = data_dir / "upgrade_backups" / "pre-upgrade-test.db"
    backup_db.parent.mkdir()
    conn = sqlite3.connect(database_path)
    conn.execute("CREATE TABLE sample(value TEXT)")
    conn.execute("INSERT INTO sample(value) VALUES('before')")
    conn.commit()
    backup_conn = sqlite3.connect(backup_db)
    try:
        conn.backup(backup_conn)
    finally:
        backup_conn.close()
    conn.execute("UPDATE sample SET value = 'after-migration'")
    conn.commit()
    conn.close()

    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    task_id = "b" * 24
    state_path = tmp_path / f"{task_id}.json"
    state_path.write_text(json.dumps({
        "id": task_id, "status": "restarting", "stage": "restarting",
        "current_version": "1.0.0", "target_version": "99.0.0",
    }), encoding="utf-8")
    helper = tmp_path / "restart_helper.py"
    helper.write_text(upgrade.RESTARTER_SCRIPT, encoding="utf-8")
    log_path = tmp_path / "restart.log"
    env = os.environ.copy()
    env["PYTHONPATH"] = str(root) + os.pathsep + env.get("PYTHONPATH", "")
    env["DRIVEOPS_TEST_PORT"] = str(port)
    result = subprocess.run(
        [
            sys.executable, str(helper), str(2**30 + os.getpid()), str(tmp_path),
            str(package), str(backup_package), str(backup_db), str(database_path),
            str(state_path), task_id, "99.0.0", "1.0.0", "127.0.0.1",
            str(port), "5", "已回滚", "回滚失败：{detail}", "旧版启动失败", str(log_path),
        ],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
    )

    assert result.returncode == expected_exit
    # 助手日志逐行带 UTC 时间戳，便于核对各步骤耗时（实测反馈 #2）
    if log_path.exists():
        for line in log_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                assert re.match(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z ", line), line
    assert (package / "version.py").read_text(encoding="utf-8").strip() == (
        f'__version__ = "{expected_version}"'
    )
    restored = sqlite3.connect(database_path)
    try:
        assert restored.execute("SELECT value FROM sample").fetchone()[0] == expected_value
        assert restored.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    finally:
        restored.close()
    failed = json.loads(state_path.read_text(encoding="utf-8"))
    assert failed["status"] == expected_task_status
    if expected_task_status == "failed":
        assert failed["error"] == "已回滚"


def test_upgrade_rejects_bad_archive_paths_and_version_mismatch(tmp_path):
    bad = tmp_path / "bad.zip"
    with zipfile.ZipFile(bad, "w") as zf:
        zf.writestr("../outside.txt", "boom")
        zf.writestr("driveops/version.py", '__version__ = "99.0.0"\n')
    with pytest.raises(upgrade.UpgradeError) as exc:
        upgrade._extract_archive(bad, tmp_path / "extract-bad", "99.0.0")
    assert "升级包" in str(exc.value)

    wrong_version = tmp_path / "wrong.zip"
    with zipfile.ZipFile(wrong_version, "w") as zf:
        zf.writestr("driveops/app.py", "")
        zf.writestr("driveops/version.py", '__version__ = "1.0.0"\n')
        zf.writestr("driveops/migrations/0001_core.sql", "")
    with pytest.raises(upgrade.UpgradeError) as exc2:
        upgrade._extract_archive(wrong_version, tmp_path / "extract-wrong", "99.0.0")
    assert "版本" in str(exc2.value)


def test_upgrade_api_confirm_start_status_and_write_lock(monkeypatch, client, authed):
    calls = {}

    def _start(cfg, *, actor, ip=""):
        calls["actor"] = actor["username"]
        return {
            "id": "a" * 24, "status": "running", "stage": "preparing", "progress": 0,
            "current_version": __version__, "target_version": None, "error": None,
            "created_at": "", "updated_at": "",
        }

    monkeypatch.setattr(upgrade, "start_upgrade", _start)
    response = client.post("/api/v1/system/upgrade?confirm=true", headers={"X-CSRF-Token": authed})
    assert response.status_code == 200
    assert response.json()["data"]["id"] == "a" * 24
    assert calls["actor"] == "admin"

    monkeypatch.setattr(upgrade, "get_task", lambda cfg, task_id: {
        "id": task_id, "status": "succeeded", "stage": "done", "progress": 100,
        "current_version": __version__, "target_version": "99.0.0", "error": None,
        "created_at": "", "updated_at": "",
    })
    status = client.get(f"/api/v1/system/upgrade/{'a' * 24}", headers={"X-CSRF-Token": authed})
    assert status.status_code == 200
    assert status.json()["data"]["status"] == "succeeded"

    # 升级执行期间拒绝并发业务写请求
    monkeypatch.setattr(upgrade, "is_upgrade_running", lambda *_args: True)
    blocked = client.post("/api/v1/platforms", json={"name": "升级锁测试"}, headers={"X-CSRF-Token": authed})
    assert blocked.status_code == 409
    assert "升级" in blocked.json()["error"]


def test_upgrade_page_and_settings_ui_render(client, authed):
    page = client.get("/upgrade?task=" + "a" * 24)
    assert page.status_code == 200
    assert 'id="upgrade-screen"' in page.text
    assert 'id="upgrade-progress-view"' in page.text
    assert 'id="upgrade-enter-btn"' in page.text
    assert 'id="upgrade-back-btn"' in page.text
    assert "upgrade-screen" in page.text

    settings = client.get("/settings")
    assert settings.status_code == 200
    assert 'id="upgrade-confirm-backdrop"' in settings.text
    assert 'id="upgrade-confirm-btn"' in settings.text
    # 源码 git 部署提示行默认隐藏，由检查结果控制显隐
    assert 'id="upgrade-git-warn" hidden' in settings.text

    css = client.get("/static/app.css").text
    assert ".upgrade-screen" in css and ".upgrade-card" in css
    assert "@keyframes upgrade-card-in" in css and "@keyframes upgrade-card-out" in css
    assert ".upgrade-screen.leaving" in css

    js = client.get("/static/app.js").text
    assert "function initUpgradePage" in js
    assert '"/upgrade?task="' in js
    assert "upgrade-confirm-backdrop" in js
    assert "upgrade.backup_retained" in js


