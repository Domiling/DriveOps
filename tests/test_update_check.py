"""更新检查测试：版本比较、发现新版本提示、离线失败处理。

全部离线运行：HTTP 层一律 mock（services.updates.fetch_latest_release），
禁止测试访问真实网络。
"""

from __future__ import annotations

import pytest
from starlette.testclient import TestClient

from driveops.app import create_app
from driveops.config import Config
from driveops.services import updates
from driveops.version import __version__


def test_normalize_tag():
    assert updates.normalize_tag("v0.4.0") == "0.4.0"
    assert updates.normalize_tag("V1.2") == "1.2"
    assert updates.normalize_tag("0.3.0") == "0.3.0"
    assert updates.normalize_tag("release-2") == "release-2"  # 非标准前缀不动


def test_compare_versions():
    assert updates.compare_versions("0.3.0", "0.4.0") == -1
    assert updates.compare_versions("0.4.0", "0.3.0") == 1
    assert updates.compare_versions("0.10.0", "0.9.0") == 1  # 按数字段，不是字典序
    assert updates.compare_versions("1.0", "1.0.0") == 0
    assert updates.compare_versions(__version__, __version__) == 0


def test_check_finds_new_version(monkeypatch, tmp_path):
    # 用足够高的版本号，避免当前版本升级后测试失配
    monkeypatch.setattr(updates, "fetch_latest_release", lambda url, **kw: {
        "tag_name": "v99.0.0",
        "html_url": "https://github.com/example/driveops/releases/tag/v99.0.0",
        "published_at": "2026-12-20T00:00:00Z",
    })
    cfg = Config(data_dir=tmp_path / "data").finalize()
    data = updates.check(cfg)
    assert data["checked"] is True
    assert data["disabled"] is False
    assert data["update_available"] is True
    assert data["latest"] == "99.0.0"
    assert data["current"] == __version__
    assert data["release_url"].startswith("https://")
    # 源码 git 部署标记随检查返回，用于升级确认弹窗提示（实测反馈 #6）
    assert isinstance(data["source_deployed"], bool)


def test_check_up_to_date(monkeypatch, tmp_path):
    monkeypatch.setattr(updates, "fetch_latest_release", lambda url, **kw: {
        "tag_name": f"v{__version__}", "html_url": "https://example.com", "published_at": "",
    })
    cfg = Config(data_dir=tmp_path / "data").finalize()
    data = updates.check(cfg)
    assert data["checked"] is True
    assert data["update_available"] is False
    assert data["latest"] == __version__


def test_check_old_version_not_offered(monkeypatch, tmp_path):
    monkeypatch.setattr(updates, "fetch_latest_release", lambda url, **kw: {
        "tag_name": "v0.1.0", "html_url": "", "published_at": "",
    })
    cfg = Config(data_dir=tmp_path / "data").finalize()
    assert updates.check(cfg)["update_available"] is False


def test_check_disabled_when_update_url_empty(tmp_path):
    cfg = Config(data_dir=tmp_path / "data", update_url="").finalize()
    data = updates.check(cfg)
    assert data["checked"] is False
    assert data["disabled"] is True
    assert data["update_available"] is False


def test_update_check_api_found(monkeypatch, client, authed):
    monkeypatch.setattr(updates, "fetch_latest_release", lambda url, **kw: {
        "tag_name": "v9.9.9", "html_url": "https://example.com/release", "published_at": "",
    })
    response = client.get("/api/v1/system/update-check", headers={"X-CSRF-Token": authed})
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["update_available"] is True
    assert data["latest"] == "9.9.9"


def test_update_check_api_offline_returns_502(monkeypatch, client, authed):
    def _boom(url, **kw):
        raise OSError("connection refused")

    monkeypatch.setattr(updates, "fetch_latest_release", _boom)
    response = client.get("/api/v1/system/update-check", headers={"X-CSRF-Token": authed})
    assert response.status_code == 502
    body = response.json()
    assert body["ok"] is False
    assert "更新检查失败" in body["error"]


def test_update_check_api_disabled(tmp_path):
    """更新源置空（DRIVEOPS_UPDATE_URL=）时返回未启用状态而非报错。"""
    app = create_app(Config(data_dir=tmp_path / "data", update_url="").finalize())
    with TestClient(app) as c:
        # 初始化管理员（走 /setup）再登录拿 CSRF
        token = c.get("/api/v1/auth/csrf").json()["data"]["token"]
        c.post("/api/v1/auth/setup", json={"username": "admin", "password": "secret12345", "display_name": "管理员"},
               headers={"X-CSRF-Token": token})
        response = c.get("/api/v1/system/update-check", headers={"X-CSRF-Token": token})
        assert response.status_code == 200
        data = response.json()["data"]
        assert data["checked"] is False
        assert data["disabled"] is True


def test_update_check_api_requires_auth(client):
    assert client.get("/api/v1/system/update-check").status_code == 401


@pytest.mark.parametrize("payload", [{"tag_name": ""}, [], None])
def test_fetch_rejects_unexpected_payload(monkeypatch, tmp_path, payload):
    """更新源返回异常结构时必须报错，而不是静默当作无更新。"""
    import io
    import json as jsonlib
    import urllib.request

    class _FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return jsonlib.dumps(payload).encode("utf-8")

    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout=None: _FakeResponse())
    cfg = Config(data_dir=tmp_path / "data").finalize()
    with pytest.raises(ValueError):
        updates.fetch_latest_release(cfg.update_url)
