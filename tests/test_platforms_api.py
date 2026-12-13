"""平台字典 CRUD 测试（列表/筛选/分页/软删除）。"""

from __future__ import annotations

import sqlite3

from tests.conftest import make_platform


def test_platform_crud_cycle(client, authed):
    created = make_platform(client, authed, name="平台A", alias="a", commission_rate="10.5",
                            sort_order=2, remark="备注")
    assert created["name"] == "平台A"
    assert created["commission_rate"] == "10.5"
    assert created["commission_display"] == "10.5%"
    assert created["enabled"] is True

    got = client.get(f"/api/v1/platforms/{created['id']}")
    assert got.status_code == 200
    assert got.json()["data"]["alias"] == "a"

    patched = client.patch(f"/api/v1/platforms/{created['id']}",
                           json={"commission_rate": "8", "alias": "a2"},
                           headers={"X-CSRF-Token": authed})
    assert patched.status_code == 200
    assert patched.json()["data"]["commission_rate"] == "8"
    assert patched.json()["data"]["alias"] == "a2"

    deleted = client.delete(f"/api/v1/platforms/{created['id']}?confirm=true",
                            headers={"X-CSRF-Token": authed})
    assert deleted.status_code == 200
    assert deleted.json()["data"]["deleted"] is True

    assert client.get(f"/api/v1/platforms/{created['id']}").status_code == 404


def test_platform_soft_delete_keeps_row(client, authed, db_conn: sqlite3.Connection):
    created = make_platform(client, authed, name="待删平台")
    client.delete(f"/api/v1/platforms/{created['id']}?confirm=true", headers={"X-CSRF-Token": authed})
    row = db_conn.execute("SELECT deleted_at FROM platforms WHERE id = ?", (created["id"],)).fetchone()
    assert row["deleted_at"] is not None  # 软删除：行保留供回收站使用


def test_delete_requires_confirm(client, authed):
    created = make_platform(client, authed, name="确认平台")
    assert client.delete(f"/api/v1/platforms/{created['id']}",
                         headers={"X-CSRF-Token": authed}).status_code == 400


def test_duplicate_name_rejected_then_allowed_after_delete(client, authed):
    make_platform(client, authed, name="重复名")
    dup = client.post("/api/v1/platforms", json={"name": "重复名"}, headers={"X-CSRF-Token": authed})
    assert dup.status_code == 409

    first = client.get("/api/v1/platforms?kw=重复名").json()["data"]["items"][0]
    client.delete(f"/api/v1/platforms/{first['id']}?confirm=true", headers={"X-CSRF-Token": authed})
    recreated = client.post("/api/v1/platforms", json={"name": "重复名"}, headers={"X-CSRF-Token": authed})
    assert recreated.status_code == 200  # 部分唯一索引忽略已软删除的行


def test_alias_uniqueness(client, authed):
    """别名在存活行之间唯一；空别名可重复；软删除后别名可复用。"""
    make_platform(client, authed, name="平台甲", alias="jia")
    dup = client.post("/api/v1/platforms", json={"name": "平台乙", "alias": "jia"},
                      headers={"X-CSRF-Token": authed})
    assert dup.status_code == 409
    assert dup.json()["error"] == "平台别名已存在"

    # 更新为他人别名同样被拒
    other = make_platform(client, authed, name="平台丙", alias="bing")
    clash = client.patch(f"/api/v1/platforms/{other['id']}", json={"alias": "jia"},
                         headers={"X-CSRF-Token": authed})
    assert clash.status_code == 409

    # 空别名不参与唯一性
    make_platform(client, authed, name="平台丁")
    make_platform(client, authed, name="平台戊")

    # 软删除后别名可以复用
    first = client.get("/api/v1/platforms?kw=平台甲").json()["data"]["items"][0]
    client.delete(f"/api/v1/platforms/{first['id']}?confirm=true", headers={"X-CSRF-Token": authed})
    reused = client.post("/api/v1/platforms", json={"name": "平台己", "alias": "jia"},
                         headers={"X-CSRF-Token": authed})
    assert reused.status_code == 200


def test_validation_errors(client, authed):
    assert client.post("/api/v1/platforms", json={"name": ""}, headers={"X-CSRF-Token": authed}).status_code == 400
    assert client.post("/api/v1/platforms", json={"name": "x" * 65},
                       headers={"X-CSRF-Token": authed}).status_code == 400
    bad_rate = client.post("/api/v1/platforms", json={"name": "Y", "commission_rate": "200"},
                           headers={"X-CSRF-Token": authed})
    assert bad_rate.status_code == 400
    # 拒绝未知字段，以保持 API/页面/数据库三方定义一致
    assert client.post("/api/v1/platforms", json={"name": "Z", "bogus": 1},
                       headers={"X-CSRF-Token": authed}).status_code == 400


def test_list_filters_and_pagination(client, authed):
    for i in range(25):
        make_platform(client, authed, name=f"平台{i:02d}", enabled=(i % 2 == 0))

    page1 = client.get("/api/v1/platforms?limit=10&include_disabled=true").json()["data"]
    assert page1["total"] == 25
    assert len(page1["items"]) == 10

    page2 = client.get("/api/v1/platforms?limit=10&offset=10&include_disabled=true").json()["data"]
    assert len(page2["items"]) == 10
    assert page2["items"][0]["id"] != page1["items"][0]["id"]

    enabled_only = client.get("/api/v1/platforms?limit=200").json()["data"]
    assert enabled_only["total"] == 13

    kw = client.get("/api/v1/platforms?kw=平台06&include_disabled=true").json()["data"]
    assert kw["total"] == 1
