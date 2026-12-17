"""在线升级流程测试：全流程离线模拟（不访问真实网络、不修改仓库程序文件）。"""

from __future__ import annotations

import hashlib
import re
import shutil
import time
import zipfile
from pathlib import Path

import pytest

from driveops import db
from driveops.services import upgrade, updates
from driveops.version import __version__

TARGET_VERSION = "99.0.0"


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

    def _spawn(cfg, root, task_id, work_dir):
        calls["spawn"] += 1
        assert root == program
        assert task_id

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
    assert calls["spawn"] == 1
    assert '99.0.0' in (program / "driveops" / "version.py").read_text(encoding="utf-8")
    # 新进程启动时结算任务并补写审计
    monkeypatch.setattr(upgrade, "__version__", TARGET_VERSION)
    conn = db.connect(cfg)
    try:
        upgrade.reconcile_after_startup(conn, cfg)
        row = conn.execute(
            "SELECT action, entity_id, before_json, after_json FROM audit_log WHERE action='system.upgrade'"
        ).fetchone()
    finally:
        conn.close()
    done = upgrade.get_task(cfg, state["id"])
    assert done["status"] == "succeeded"
    assert done["progress"] == 100
    assert done["stage"] == "done"
    assert row is not None
    assert row["entity_id"] == TARGET_VERSION
    assert __version__ in row["before_json"]
    assert TARGET_VERSION in row["after_json"]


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
    monkeypatch.setattr(upgrade, "is_upgrade_running", lambda: True)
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

    css = client.get("/static/app.css").text
    assert ".upgrade-screen" in css and ".upgrade-card" in css
    assert "@keyframes upgrade-card-in" in css and "@keyframes upgrade-card-out" in css
    assert ".upgrade-screen.leaving" in css

    js = client.get("/static/app.js").text
    assert "function initUpgradePage" in js
    assert '"/upgrade?task="' in js
    assert "upgrade-confirm-backdrop" in js


