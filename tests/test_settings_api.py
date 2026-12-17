"""运行时设置测试：时区覆盖（含重启后应用）、临期卡提醒窗口、审计留痕。

覆盖：
- GET 默认值（跟随服务器时区 = 自动识别）；
- PUT 时区覆盖（合法 IANA 名 / 非法值拒绝 / null 清除）；
- PUT 提醒窗口（合法 / 越界拒绝 / null 清除）；
- 部分更新不误清另一键；
- 修改写审计（before/after）；
- 持久化覆盖在重启（apply_persisted）后仍生效，非法值安全忽略。
"""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from driveops.config import Config
from driveops.services import settings as settings_svc


def _put(client, authed, payload):
    return client.put("/api/v1/settings", json=payload, headers={"X-CSRF-Token": authed})


def test_get_settings_defaults(client, authed):
    response = client.get("/api/v1/settings", headers={"X-CSRF-Token": authed})
    assert response.status_code == 200
    data = response.json()["data"]
    # 默认配置为 local：跟随服务器系统时区（自动识别）
    assert data["configured"] == "local"
    assert data["override"] is None
    assert data["effective"] == "local"
    assert isinstance(data["zone"], str) and data["zone"]
    assert data["card_expiry_warn_days"] == 30
    datetime.strptime(data["now"], "%Y-%m-%d %H:%M:%S")


def test_put_timezone_override_applies_immediately(client, authed):
    response = _put(client, authed, {"timezone": "Asia/Shanghai"})
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["override"] == "Asia/Shanghai"
    assert data["effective"] == "Asia/Shanghai"
    assert data["zone"] == "Asia/Shanghai"

    # now 与上海时间一致（允许少量钟表误差）
    shown = datetime.strptime(data["now"], "%Y-%m-%d %H:%M:%S")
    expected = datetime.now(ZoneInfo("Asia/Shanghai")).replace(tzinfo=None)
    assert abs((shown - expected).total_seconds()) < 120

    # 后续的业务「今天」也切到该时区
    today = client.get("/api/v1/settings", headers={"X-CSRF-Token": authed}).json()["data"]
    assert today["zone"] == "Asia/Shanghai"


def test_put_timezone_local_means_follow_server(client, authed):
    response = _put(client, authed, {"timezone": "UTC"})
    assert response.status_code == 200
    response = _put(client, authed, {"timezone": "local"})
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["override"] == "local"
    assert data["effective"] == "local"
    assert data["zone"]  # 解析为服务器本地时区名


def test_put_timezone_invalid_rejected(client, authed):
    response = _put(client, authed, {"timezone": "Mars/Olympus"})
    assert response.status_code == 400
    assert "Mars/Olympus" in response.json()["error"]


def test_put_timezone_null_clears_override(client, authed):
    assert _put(client, authed, {"timezone": "Asia/Shanghai"}).status_code == 200
    response = _put(client, authed, {"timezone": None})
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["override"] is None
    assert data["effective"] == "local"


def test_put_warn_days_valid_and_out_of_range(client, authed):
    response = _put(client, authed, {"card_expiry_warn_days": 45})
    assert response.status_code == 200
    assert response.json()["data"]["card_expiry_warn_days"] == 45

    for bad in (-1, 3651):
        response = _put(client, authed, {"card_expiry_warn_days": bad})
        assert response.status_code == 400, bad

    response = _put(client, authed, {"card_expiry_warn_days": None})
    assert response.status_code == 200
    assert response.json()["data"]["card_expiry_warn_days"] == 30


def test_backup_schedule_settings_validate_and_persist(client, authed):
    response = _put(client, authed, {
        "backup_schedule_enabled": True,
        "backup_interval_hours": 12,
        "backup_cleanup_enabled": True,
        "backup_cleanup_interval_days": 3,
        "backup_retention_days": 45,
    })
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["backup_schedule_enabled"] is True
    assert data["backup_interval_hours"] == 12
    assert data["backup_cleanup_enabled"] is True
    assert data["backup_cleanup_interval_days"] == 3
    assert data["backup_retention_days"] == 45

    invalid = _put(client, authed, {
        "backup_schedule_enabled": False,
        "backup_interval_hours": 721,
    })
    assert invalid.status_code == 400
    unchanged = client.get("/api/v1/settings", headers={"X-CSRF-Token": authed}).json()["data"]
    assert unchanged["backup_schedule_enabled"] is True
    assert unchanged["backup_interval_hours"] == 12


def test_backup_schedule_mode_and_daily_time(client, authed):
    """备份模式与每天定时时刻：合法值持久化，非法值 400 且不改现状。"""
    response = _put(client, authed, {"backup_schedule_mode": "daily", "backup_daily_time": "03:30"})
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["backup_schedule_mode"] == "daily"
    assert data["backup_daily_time"] == "03:30"

    for bad_mode in ("hourly", "every-day", ""):
        assert _put(client, authed, {"backup_schedule_mode": bad_mode}).status_code == 400, bad_mode
    for bad_time in ("24:00", "3:30", "03:60", "3点半", ""):
        assert _put(client, authed, {"backup_daily_time": bad_time}).status_code == 400, bad_time

    unchanged = client.get("/api/v1/settings", headers={"X-CSRF-Token": authed}).json()["data"]
    assert unchanged["backup_schedule_mode"] == "daily"
    assert unchanged["backup_daily_time"] == "03:30"

    # 显式 null 恢复默认：间隔模式 + 默认时刻
    response = _put(client, authed, {"backup_schedule_mode": None, "backup_daily_time": None})
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["backup_schedule_mode"] == "interval"
    assert data["backup_daily_time"] == "03:00"


def test_put_partial_update_keeps_other_key(client, authed):
    assert _put(client, authed, {"timezone": "Asia/Shanghai"}).status_code == 200
    # 只更新提醒窗口，时区覆盖不应被清除
    response = _put(client, authed, {"card_expiry_warn_days": 60})
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["override"] == "Asia/Shanghai"
    assert data["card_expiry_warn_days"] == 60


def test_put_rejects_unknown_fields(client, authed):
    response = _put(client, authed, {"timezone": "UTC", "currency": "USD"})
    assert response.status_code == 400  # extra="forbid"，经统一校验处理器返回 400
    assert "currency" in response.json()["error"]


def test_settings_update_requires_auth(client):
    assert client.get("/api/v1/settings").status_code == 401
    assert client.put("/api/v1/settings", json={"timezone": "UTC"}).status_code == 401


def test_settings_change_audited(client, authed, db_conn):
    before = client.get("/api/v1/settings", headers={"X-CSRF-Token": authed}).json()["data"]
    assert _put(client, authed, {"timezone": "Asia/Shanghai"}).status_code == 200
    row = db_conn.execute(
        "SELECT * FROM audit_log WHERE action = 'settings.update' ORDER BY id DESC LIMIT 1"
    ).fetchone()
    assert row is not None
    assert row["after_json"] is not None
    assert "Asia/Shanghai" in row["after_json"]
    assert before["effective"] in (row["before_json"] or "")


def test_persisted_override_applied_on_restart(client, authed, cfg, db_conn):
    """模拟重启：新配置对象 + 已持久化的覆盖值 → 时区立即生效。"""
    assert _put(client, authed, {"timezone": "Asia/Shanghai"}).status_code == 200

    fresh_cfg = Config(data_dir=cfg.data_dir).finalize()
    assert fresh_cfg.zone_name != "Asia/Shanghai"  # 默认跟随服务器，未覆盖
    settings_svc.apply_persisted(db_conn, fresh_cfg)
    assert fresh_cfg.zone_name == "Asia/Shanghai"


def test_persisted_invalid_timezone_safely_ignored(client, authed, cfg, db_conn):
    # 先写入合法值，再直接改库为非法值（模拟坏数据）；应用须安全忽略
    assert _put(client, authed, {"timezone": "Asia/Shanghai"}).status_code == 200
    db_conn.execute("UPDATE app_settings SET value = 'Mars/Olympus' WHERE key = 'app_timezone'")
    db_conn.commit()

    fresh_cfg = Config(data_dir=cfg.data_dir).finalize()
    settings_svc.apply_persisted(db_conn, fresh_cfg)  # 不抛异常
    assert fresh_cfg.runtime_timezone is None
    assert fresh_cfg.zone_name != "Mars/Olympus"
