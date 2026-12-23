"""订单 CRUD 测试：校验、重复确认、结算、软删除。"""

from __future__ import annotations

import re
import sqlite3

import pytest

from driveops.errors import ApiError
from driveops.services import orders as orders_svc
from tests.conftest import make_order, make_platform, make_shift


def _prepare(client, authed) -> tuple[dict, dict]:
    enabled = make_platform(client, authed, name="订单平台A", commission_rate="10")
    disabled = make_platform(client, authed, name="订单平台B", enabled=False)
    shift = make_shift(client, authed, "2026-01-20", start="20:00", end="02:00")
    return enabled, disabled


def test_create_order_defaults_unsettled(client, authed):
    enabled, _ = _prepare(client, authed)
    order = make_order(client, authed, "2026-01-20", enabled["id"], amount="45.50")
    assert order["status"] == "unsettled"
    assert order["received_amount"] is None
    assert order["amount"] == "45.50"
    assert order["platform_name"] == "订单平台A"
    assert order["shift_date"] == "2026-01-20"


def test_disabled_platform_cannot_take_new_orders(client, authed):
    enabled, disabled = _prepare(client, authed)
    response = client.post(
        "/api/v1/orders",
        json={"shift_date": "2026-01-20", "platform_id": disabled["id"],
              "accepted_time": "21:00", "amount": "30.00"},
        headers={"X-CSRF-Token": authed},
    )
    assert response.status_code == 400
    assert "停用" in response.json()["error"]

    # 编辑已有订单的其他字段仍然可用（保留历史）
    order = make_order(client, authed, "2026-01-20", enabled["id"], amount="30.00")
    patched = client.patch(f"/api/v1/orders/{order['id']}", json={"note": "改备注"},
                           headers={"X-CSRF-Token": authed})
    assert patched.status_code == 200
    # 但重新指派到已停用平台会被拒绝
    reassigned = client.patch(f"/api/v1/orders/{order['id']}", json={"platform_id": disabled["id"]},
                              headers={"X-CSRF-Token": authed})
    assert reassigned.status_code == 400


def test_order_requires_live_shift_and_platform(client, authed):
    enabled, _ = _prepare(client, authed)
    missing_shift = client.post(
        "/api/v1/orders",
        json={"shift_date": "2026-03-01", "platform_id": enabled["id"],
              "accepted_time": "21:00", "amount": "10.00"},
        headers={"X-CSRF-Token": authed},
    )
    assert missing_shift.status_code == 400
    assert "班次" in missing_shift.json()["error"]

    missing_platform = client.post(
        "/api/v1/orders",
        json={"shift_date": "2026-01-20", "platform_id": 99999,
              "accepted_time": "21:00", "amount": "10.00"},
        headers={"X-CSRF-Token": authed},
    )
    assert missing_platform.status_code == 400


def test_time_window_validation(client, authed):
    enabled, _ = _prepare(client, authed)  # 班次 20:00 -> 02:00（跨午夜）

    # 窗口之前
    early = client.post("/api/v1/orders",
                        json={"shift_date": "2026-01-20", "platform_id": enabled["id"],
                              "accepted_time": "19:00", "amount": "10.00"},
                        headers={"X-CSRF-Token": authed})
    assert early.status_code == 400
    # 窗口之后
    late = client.post("/api/v1/orders",
                       json={"shift_date": "2026-01-20", "platform_id": enabled["id"],
                             "accepted_time": "02:30", "amount": "10.00"},
                       headers={"X-CSRF-Token": authed})
    assert late.status_code == 400
    # 完成时间早于接单时间（同日侧）-> 顺序非法
    order_mismatch = client.post("/api/v1/orders",
                                 json={"shift_date": "2026-01-20", "platform_id": enabled["id"],
                                       "accepted_time": "23:00", "completed_time": "21:00",
                                       "amount": "10.00"},
                                 headers={"X-CSRF-Token": authed})
    assert order_mismatch.status_code == 400
    # 跨午夜顺序合法：23:50 -> 次日 00:10
    ok = client.post("/api/v1/orders",
                     json={"shift_date": "2026-01-20", "platform_id": enabled["id"],
                           "accepted_time": "23:50", "completed_time": "00:10",
                           "amount": "10.00"},
                     headers={"X-CSRF-Token": authed})
    assert ok.status_code == 200


def test_amount_validation(client, authed):
    enabled, _ = _prepare(client, authed)
    for bad in ["12.345", "-5", "abc", ""]:
        response = client.post(
            "/api/v1/orders",
            json={"shift_date": "2026-01-20", "platform_id": enabled["id"],
                  "accepted_time": "21:00", "amount": bad},
            headers={"X-CSRF-Token": authed},
        )
        assert response.status_code == 400, bad


def test_duplicate_detection_requires_confirmation(client, authed):
    enabled, _ = _prepare(client, authed)
    make_order(client, authed, "2026-01-20", enabled["id"], accepted_time="21:00", amount="45.50")

    first = client.post(
        "/api/v1/orders",
        json={"shift_date": "2026-01-20", "platform_id": enabled["id"],
              "accepted_time": "21:00", "amount": "45.50"},
        headers={"X-CSRF-Token": authed},
    )
    assert first.status_code == 409
    assert "重复" in first.json()["error"]

    confirmed = client.post(
        "/api/v1/orders",
        json={"shift_date": "2026-01-20", "platform_id": enabled["id"],
              "accepted_time": "21:00", "amount": "45.50", "confirm_duplicate": True},
        headers={"X-CSRF-Token": authed},
    )
    assert confirmed.status_code == 200

    # 接单时间不同则不算重复
    other_time = client.post(
        "/api/v1/orders",
        json={"shift_date": "2026-01-20", "platform_id": enabled["id"],
              "accepted_time": "22:15", "amount": "45.50"},
        headers={"X-CSRF-Token": authed},
    )
    assert other_time.status_code == 200

    # 同班次、同平台、同接单时间但金额不同：真实场景存在，不判重复
    diff_amount = client.post(
        "/api/v1/orders",
        json={"shift_date": "2026-01-20", "platform_id": enabled["id"],
              "accepted_time": "21:00", "amount": "88.00"},
        headers={"X-CSRF-Token": authed},
    )
    assert diff_amount.status_code == 200


def test_rebate_and_platform_fee_fields(client, authed):
    """返利 / 单笔抽成可写可读可清空；审计记录前后值。"""
    platform = make_platform(client, authed, name="返利平台")
    make_shift(client, authed, "2026-03-01", start="20:00", end="02:00")
    created = make_order(client, authed, "2026-03-01", platform["id"],
                         accepted_time="21:00", amount="50.00", received_amount="47.00",
                         rebate_amount="7.48", platform_fee_amount="3.20")
    assert created["rebate_amount"] == "7.48"
    assert created["platform_fee_amount"] == "3.20"

    # 缺省（不传）时为 NULL，且不影响旧客户端
    plain = make_order(client, authed, "2026-03-01", platform["id"], accepted_time="22:00",
                       amount="30.00")
    assert plain["rebate_amount"] is None
    assert plain["platform_fee_amount"] is None

    # PATCH 更新与清空
    patched = client.patch(f"/api/v1/orders/{created['id']}",
                           json={"rebate_amount": "8.00"},
                           headers={"X-CSRF-Token": authed})
    assert patched.json()["data"]["rebate_amount"] == "8.00"
    assert patched.json()["data"]["platform_fee_amount"] == "3.20"  # 未传保持不变
    cleared = client.patch(f"/api/v1/orders/{created['id']}",
                           json={"rebate_amount": None},
                           headers={"X-CSRF-Token": authed})
    assert cleared.json()["data"]["rebate_amount"] is None

    # 负数被拒绝
    bad = client.patch(f"/api/v1/orders/{created['id']}",
                       json={"platform_fee_amount": "-1"},
                       headers={"X-CSRF-Token": authed})
    assert bad.status_code == 400

    # 整班批量录入同样接受这两个字段
    batch = client.post("/api/v1/orders/batch",
                        json={"shift_date": "2026-03-01", "items": [
                            {"platform_id": platform["id"], "accepted_time": "23:00",
                             "amount": "60.00", "rebate_amount": "1.50"},
                        ]},
                        headers={"X-CSRF-Token": authed})
    assert batch.status_code == 200
    item = batch.json()["data"]["items"][0]
    assert item["rebate_amount"] == "1.50"
    assert item["platform_fee_amount"] is None


def test_rebate_fee_in_monthly_by_platform(client, authed):
    """月报按平台分解展示返利与单笔抽成合计；均不改变净入口径。"""
    platform = make_platform(client, authed, name="抽成平台")
    make_shift(client, authed, "2026-03-05", start="20:00", end="02:00")
    make_order(client, authed, "2026-03-05", platform["id"], accepted_time="20:30",
               amount="50.00", received_amount="47.00", rebate_amount="7.48",
               platform_fee_amount="3.20")
    make_order(client, authed, "2026-03-05", platform["id"], accepted_time="21:30",
               amount="30.00", received_amount="30.00", platform_fee_amount="1.80")

    data = client.get("/api/v1/reports/monthly?month=2026-03").json()["data"]
    row = data["by_platform"][0]
    assert row["rebate"] == "7.48"
    assert row["platform_fee"] == "5.00"
    # 净入不受返利/抽成影响：75.00 − 0 支出 − 0 卡成本
    assert data["summary"]["received"] == "77.00"
    assert data["summary"]["net"] == "77.00"


def test_patch_update_and_duplicate_check_on_update(client, authed):
    enabled, _ = _prepare(client, authed)
    order = make_order(client, authed, "2026-01-20", enabled["id"], accepted_time="21:00")
    make_order(client, authed, "2026-01-20", enabled["id"], accepted_time="21:30")

    # 把订单移动到另一订单已占用的时间需要确认
    conflict = client.patch(f"/api/v1/orders/{order['id']}", json={"accepted_time": "21:30"},
                            headers={"X-CSRF-Token": authed})
    assert conflict.status_code == 409
    forced = client.patch(f"/api/v1/orders/{order['id']}",
                          json={"accepted_time": "21:30", "confirm_duplicate": True},
                          headers={"X-CSRF-Token": authed})
    assert forced.status_code == 200


def test_settle_and_unsettle(client, authed):
    enabled, _ = _prepare(client, authed)
    order = make_order(client, authed, "2026-01-20", enabled["id"], amount="100.00")
    assert order["status"] == "unsettled"

    settled = client.post(f"/api/v1/orders/{order['id']}/settle",
                          json={"received_amount": "90.00"},
                          headers={"X-CSRF-Token": authed})
    assert settled.status_code == 200
    data = settled.json()["data"]
    assert data["status"] == "settled"
    assert data["received_amount"] == "90.00"

    # 非法结算金额被拒绝
    bad = client.post(f"/api/v1/orders/{order['id']}/settle",
                      json={"received_amount": "-1"}, headers={"X-CSRF-Token": authed})
    assert bad.status_code == 400

    # PATCH 中的显式 null 清空到账金额（回到未结算）
    cleared = client.patch(f"/api/v1/orders/{order['id']}", json={"received_amount": None},
                           headers={"X-CSRF-Token": authed})
    assert cleared.status_code == 200
    assert cleared.json()["data"]["status"] == "unsettled"


def test_list_filters(client, authed):
    p1 = make_platform(client, authed, name="筛选平台甲")
    p2 = make_platform(client, authed, name="筛选平台乙")
    make_shift(client, authed, "2026-01-20")
    make_shift(client, authed, "2026-01-25")
    make_order(client, authed, "2026-01-20", p1["id"], accepted_time="21:00", amount="100.00",
               received_amount="90.00", note="机场单")
    make_order(client, authed, "2026-01-25", p2["id"], accepted_time="22:00", amount="50.00")

    by_platform = client.get(f"/api/v1/orders?platform={p1['id']}").json()["data"]
    assert by_platform["total"] == 1

    settled = client.get("/api/v1/orders?status=settled").json()["data"]
    assert settled["total"] == 1
    unsettled = client.get("/api/v1/orders?status=unsettled").json()["data"]
    assert unsettled["total"] == 1

    date_range = client.get("/api/v1/orders?date_from=2026-01-21&date_to=2026-01-31").json()["data"]
    assert date_range["total"] == 1
    assert date_range["items"][0]["shift_date"] == "2026-01-25"

    by_shift = client.get("/api/v1/orders?shift_date=2026-01-20").json()["data"]
    assert by_shift["total"] == 1

    kw_note = client.get("/api/v1/orders?kw=机场").json()["data"]
    assert kw_note["total"] == 1
    kw_platform = client.get("/api/v1/orders?kw=平台乙").json()["data"]
    assert kw_platform["total"] == 1

    by_amount = client.get("/api/v1/orders?sort=amount&direction=asc").json()["data"]
    assert by_amount["items"][0]["amount"] == "50.00"


def test_delete_order_soft_only(client, authed, db_conn: sqlite3.Connection):
    enabled, _ = _prepare(client, authed)
    order = make_order(client, authed, "2026-01-20", enabled["id"])

    assert client.delete(f"/api/v1/orders/{order['id']}",
                         headers={"X-CSRF-Token": authed}).status_code == 400
    deleted = client.delete(f"/api/v1/orders/{order['id']}?confirm=true",
                            headers={"X-CSRF-Token": authed})
    assert deleted.status_code == 200

    row = db_conn.execute("SELECT deleted_at FROM orders WHERE id = ?", (order["id"],)).fetchone()
    assert row["deleted_at"] is not None  # M1：存储层保留记录供回收站模块使用
    assert client.get("/api/v1/orders").json()["data"]["total"] == 0


def test_deleted_platform_still_shown_in_history(client, authed):
    enabled, _ = _prepare(client, authed)
    order = make_order(client, authed, "2026-01-20", enabled["id"])
    client.delete(f"/api/v1/platforms/{enabled['id']}?confirm=true", headers={"X-CSRF-Token": authed})

    row = client.get("/api/v1/orders").json()["data"]["items"][0]
    assert row["platform_name"] == "订单平台A"  # 关联保留
    assert row["platform_deleted"] is True


def test_order_hour_filter_api_and_report_consistency(client, authed):
    """接单小时筛选：与月报按时段分布同口径，0 点与跨午夜边界正确。"""
    p1 = make_platform(client, authed, name="时段平台甲")
    p2 = make_platform(client, authed, name="时段平台乙")
    make_shift(client, authed, "2026-01-21", start="20:00", end="02:00")
    # 跨午夜订单：归属出门日期 2026-01-21，但按实际钟点 00 归档
    make_order(client, authed, "2026-01-21", p1["id"], accepted_time="00:15", amount="30.00")
    make_order(client, authed, "2026-01-21", p1["id"], accepted_time="21:10", amount="50.00", received_amount="45.00")
    make_order(client, authed, "2026-01-21", p2["id"], accepted_time="21:55", amount="60.00", received_amount="54.00")
    make_shift(client, authed, "2026-01-22", start="20:00", end="23:00")
    make_order(client, authed, "2026-01-22", p1["id"], accepted_time="21:30", amount="40.00", received_amount="36.00")
    make_shift(client, authed, "2026-02-02", start="20:00", end="23:00")
    make_order(client, authed, "2026-02-02", p1["id"], accepted_time="21:20", amount="80.00", received_amount="72.00")

    hour21 = client.get("/api/v1/orders", params={
        "hour": 21, "date_from": "2026-01-01", "date_to": "2026-01-31",
    }).json()["data"]
    assert hour21["total"] == 3  # 01-21 两单 + 01-22 一单，不含 2 月订单

    hour0 = client.get("/api/v1/orders", params={
        "hour": 0, "date_from": "2026-01-01", "date_to": "2026-01-31",
    }).json()["data"]
    assert hour0["total"] == 1
    assert hour0["items"][0]["accepted_time"] == "00:15"

    combo = client.get("/api/v1/orders", params={
        "hour": 21, "date_from": "2026-01-01", "date_to": "2026-01-31", "platform": p2["id"],
    }).json()["data"]
    assert combo["total"] == 1 and combo["items"][0]["platform_id"] == p2["id"]

    # 报表「按时段分布」每一档单量与订单列表 hour 筛选总数一一相等
    report = client.get("/api/v1/reports/monthly", params={"month": "2026-01"}).json()["data"]
    for h in report["hours"]:
        if h["order_count"] > 0:
            matched = client.get("/api/v1/orders", params={
                "hour": int(h["hour"]), "date_from": "2026-01-01", "date_to": "2026-01-31",
            }).json()["data"]
            assert matched["total"] == h["order_count"], h["hour"]

    for bad in ("24", "-1", "abc", ""):
        resp = client.get(f"/api/v1/orders?hour={bad}")
        if bad == "":
            # 空串由页面回退处理，API 严格参数校验返回 400
            assert resp.status_code == 400, bad
        else:
            assert resp.status_code == 400, bad
            body = resp.json()
            assert body["ok"] is False and "hour" in body["error"]


def test_order_hour_service_validation(client, authed, db_conn):
    """服务层直接调用同样校验 hour 类型与范围（防绕过 API）。"""
    for bad in (-1, 24, True, "21", 1.5):
        with pytest.raises(ApiError) as exc:
            orders_svc.list_orders(db_conn, hour=bad)
        assert exc.value.status_code == 400
    assert orders_svc.list_orders(db_conn, hour=0)["total"] == 0


def test_orders_page_hour_dropdown_and_fallback(client, authed):
    p = make_platform(client, authed, name="页面时段平台")
    make_shift(client, authed, "2026-01-20", start="20:00", end="23:00")
    make_order(client, authed, "2026-01-20", p["id"], accepted_time="21:05")

    page21 = client.get("/orders?hour=21")
    assert page21.status_code == 200
    assert '<select class="select" name="hour">' in page21.text
    assert '<option value="21" selected>' in page21.text
    assert 'href="/orders">' in page21.text  # 重置按钮可见

    page0 = client.get("/orders?hour=0")
    assert page0.status_code == 200
    assert '<option value="0" selected>' in page0.text

    for bad in ("99", "-2", "abc"):
        fallback = client.get(f"/orders?hour={bad}")
        assert fallback.status_code == 200
        hour_sel = re.search(r'<select class="select" name="hour">.*?</select>', fallback.text, re.S).group(0)
        assert " selected>" not in hour_sel
