"""系统端点测试：健康检查、版本号、升级占位端点（仅设计，未实现）。"""

from __future__ import annotations

import re

from driveops.version import __version__

SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+$")


def test_health_ok(client):
    response = client.get("/api/v1/system/health")
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    data = body["data"]
    assert data["status"] == "ok"
    assert data["database"] == "ok"
    assert data["migrations"] == "up-to-date"
    assert data["version"] == __version__


def test_version_is_semantic(client):
    response = client.get("/api/v1/system/version")
    assert response.status_code == 200
    data = response.json()["data"]
    assert SEMVER_RE.fullmatch(data["version"])
    assert data["version"] == __version__
    assert data["api"] == "v1"


def test_upgrade_endpoints_designed_not_implemented(client, authed):
    assert client.post("/api/v1/system/upgrade", headers={"X-CSRF-Token": authed}).status_code == 501
    assert client.get("/api/v1/system/upgrade/task-1", headers={"X-CSRF-Token": authed}).status_code == 501


def test_update_check_requires_auth(client):
    # 更新检查会发起外网请求，必须登录后才可触发
    assert client.get("/api/v1/system/update-check").status_code == 401


def test_upgrade_requires_auth(client):
    assert client.post("/api/v1/system/upgrade").status_code == 401
