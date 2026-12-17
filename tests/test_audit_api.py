"""审计日志 API 与页面测试（audit_log 的只读接口）。"""

from __future__ import annotations

from tests.conftest import make_platform


def test_audit_lists_write_actions(client, authed):
    created = make_platform(client, authed, name="审计平台")
    client.patch(f"/api/v1/platforms/{created['id']}", json={"alias": "audit"},
                 headers={"X-CSRF-Token": authed})
    client.delete(f"/api/v1/platforms/{created['id']}?confirm=true",
                  headers={"X-CSRF-Token": authed})

    data = client.get("/api/v1/audit").json()["data"]
    actions = [item["action"] for item in data["items"]]
    assert "platform.create" in actions
    assert "platform.update" in actions
    assert "platform.delete" in actions

    newest = data["items"][0]
    assert newest["username"] == "admin"
    assert newest["entity_type"] == "platform"
    # before/after 快照是解析后的 JSON 对象
    delete_row = next(item for item in data["items"] if item["action"] == "platform.delete")
    assert delete_row["before"]["name"] == "审计平台"


def test_audit_filters(client, authed):
    make_platform(client, authed, name="过滤平台A")
    make_platform(client, authed, name="过滤平台B")

    prefix = client.get("/api/v1/audit?action=platform.create").json()["data"]
    assert prefix["total"] == 2
    assert all(item["action"].startswith("platform.create") for item in prefix["items"])

    # 未知动作简单匹配不到任何记录
    empty = client.get("/api/v1/audit?action=nope.").json()["data"]
    assert empty["total"] == 0

    by_user = client.get("/api/v1/audit?username=admin").json()["data"]
    assert by_user["total"] >= 2
    assert all("admin" in item["username"] for item in by_user["items"])

    by_date = client.get("/api/v1/audit?date_from=2020-01-01&date_to=2099-12-31").json()["data"]
    assert by_date["total"] >= 2

    future_only = client.get("/api/v1/audit?date_from=2099-01-01").json()["data"]
    assert future_only["total"] == 0


def test_audit_bad_date_is_400(client, authed):
    assert client.get("/api/v1/audit?date_from=2026-99-01").status_code == 400


def test_audit_requires_login(client):
    assert client.get("/api/v1/audit").status_code == 401


def test_audit_pagination(client, authed):
    for i in range(5):
        make_platform(client, authed, name=f"分页审计平台{i}")
    page = client.get("/api/v1/audit?action=platform.create&limit=2").json()["data"]
    assert page["total"] == 5
    assert len(page["items"]) == 2
    page2 = client.get("/api/v1/audit?action=platform.create&limit=2&offset=2").json()["data"]
    assert len(page2["items"]) == 2


def test_audit_page_renders(client, authed):
    make_platform(client, authed, name="页面审计平台")
    page = client.get("/audit")
    assert page.status_code == 200
    assert "审计日志" in page.text
    # 界面展示与筛选均使用中文标签，不向非开发用户暴露动作代码
    assert "新增平台" in page.text
    assert "全部操作" in page.text
    assert "platform.create" not in page.text
    assert "admin" in page.text

    filtered = client.get("/audit?action=platform.create")
    assert filtered.status_code == 200
    assert "页面审计平台" in filtered.text
    assert "新增平台" in filtered.text

    by_group = client.get("/audit?action=platform.")
    assert by_group.status_code == 200
    assert "页面审计平台" in by_group.text

    empty = client.get("/audit?action=nothing.here")
    assert empty.status_code == 200
    assert "暂无审计记录" in empty.text


def test_audit_action_labels_cover_catalog():
    from driveops import i18n
    from driveops.services import auditlog

    assert auditlog.action_label("platform.create") == "新增平台"
    assert auditlog.action_label("order.settle") == "回填到账"
    assert auditlog.action_label("unknown.action") == "unknown.action"
    assert auditlog.action_group("platform.create") == "platform."
    assert auditlog.action_group("") == ""
    options = dict(auditlog.action_filter_options())
    assert options[""] == "全部操作"
    assert options["order."] == "订单"
    for key in auditlog.ACTION_LABEL_KEYS.values():
        assert key in i18n.ZH
