"""卡片管理 API 测试：卡片 + 卡类型 + 折扣档。"""

from __future__ import annotations

import sqlite3
from datetime import timedelta

from tests.conftest import make_card, make_card_type, make_discount_tier, make_order, make_platform, make_shift

CARD_API = "/api/v1/cards"
TYPE_API = "/api/v1/card-types"
TIER_API = "/api/v1/discount-tiers"


# ------------------------------------------------------------ 卡类型 ----

def test_card_type_crud_and_dup(client, authed):
    card_type = make_card_type(client, authed, name="小时卡", sort_order=2)
    assert card_type["enabled"] is True

    dup = client.post(TYPE_API, json={"name": "小时卡"}, headers={"X-CSRF-Token": authed})
    assert dup.status_code == 409

    patched = client.patch(f"{TYPE_API}/{card_type['id']}", json={"enabled": False},
                           headers={"X-CSRF-Token": authed})
    assert patched.status_code == 200
    assert patched.json()["data"]["enabled"] is False
    assert all(item["id"] != card_type["id"] for item in client.get(TYPE_API).json()["data"]["items"])

    deleted = client.delete(f"{TYPE_API}/{card_type['id']}?confirm=true", headers={"X-CSRF-Token": authed})
    assert deleted.status_code == 200


def test_card_type_delete_requires_confirm(client, authed):
    card_type = make_card_type(client, authed, name="月卡")
    refused = client.delete(f"{TYPE_API}/{card_type['id']}", headers={"X-CSRF-Token": authed})
    assert refused.status_code == 400
    assert "confirm" in refused.json()["error"]


# -------------------------------------------------------- 折扣档 ----

def test_discount_tier_crud_and_rate_validation(client, authed):
    tier = make_discount_tier(client, authed, name="九折", rate="0.90")
    assert tier["rate"] == "0.9"

    too_big = client.post(TIER_API, json={"name": "无效", "rate": "1.5"}, headers={"X-CSRF-Token": authed})
    assert too_big.status_code == 400
    assert "折扣比例" in too_big.json()["error"]

    too_precise = client.post(TIER_API, json={"name": "无效3", "rate": "0.123"}, headers={"X-CSRF-Token": authed})
    assert too_precise.status_code == 400

    # rate = 0 合法：表示佣金全免
    zero = client.post(TIER_API, json={"name": "全免档", "rate": "0"}, headers={"X-CSRF-Token": authed})
    assert zero.status_code == 200
    assert zero.json()["data"]["rate"] == "0"

    # 留空 rate 默认为 1（无折扣）
    default_rate = client.post(TIER_API, json={"name": "无折扣档"}, headers={"X-CSRF-Token": authed})
    assert default_rate.status_code == 200
    assert default_rate.json()["data"]["rate"] == "1"

    patched = client.patch(f"{TIER_API}/{tier['id']}", json={"rate": "0.85"}, headers={"X-CSRF-Token": authed})
    assert patched.status_code == 200
    assert patched.json()["data"]["rate"] == "0.85"


# -------------------------------------------------------- 本卡收益 ----

def test_card_benefit_calculation(client, authed):
    """收益估算：只计已结清挂卡订单；回本进度 = 省下 ÷ 卡成本。"""
    platform = make_platform(client, authed, name="收益平台", commission_rate="15")
    card = make_card(client, authed, platform["id"], "2026-03-01", "2026-03-31", cost="30.00")
    make_shift(client, authed, "2026-03-05", start="20:00", end="02:00")
    # 免佣卡挂卡单：到账 = 流水（平台未抽成）
    make_order(client, authed, "2026-03-05", platform["id"], accepted_time="21:00",
               amount="100.00", received_amount="100.00", card_id=card["id"])
    make_order(client, authed, "2026-03-05", platform["id"], accepted_time="22:00",
               amount="200.00", received_amount="200.00", card_id=card["id"])
    # 未结算订单不计入
    make_order(client, authed, "2026-03-05", platform["id"], accepted_time="23:00",
               amount="50.00", card_id=card["id"])

    got = client.get(f"{CARD_API}/{card['id']}").json()["data"]
    b = got["benefit"]
    assert b["order_count"] == 2
    assert b["expected_commission"] == "45.00"  # (100 + 200) × 15%
    assert b["paid_commission"] == "0.00"
    assert b["saved"] == "45.00"
    assert b["payback"] == "150.0%"  # 45.00 / 30.00


def test_card_benefit_edge_cases(client, authed):
    """无挂卡订单 -> benefit 为 None；抽成率 0 不产生 NaN；卡成本 0 -> 回本为 None。"""
    zero_platform = make_platform(client, authed, name="零抽成平台", commission_rate="0")
    free_card = make_card(client, authed, zero_platform["id"], "2026-03-01", "2026-03-31")  # 成本 0
    make_shift(client, authed, "2026-03-05", start="20:00", end="02:00")
    make_order(client, authed, "2026-03-05", zero_platform["id"], accepted_time="21:00",
               amount="80.00", received_amount="80.00", card_id=free_card["id"])

    got = client.get(f"{CARD_API}/{free_card['id']}").json()["data"]
    b = got["benefit"]
    assert b["order_count"] == 1
    assert b["expected_commission"] == "0.00"
    assert b["paid_commission"] == "0.00"
    assert b["saved"] == "0.00"
    assert b["payback"] is None

    empty_card = make_card(client, authed, zero_platform["id"], "2026-04-01", "2026-04-30")
    assert client.get(f"{CARD_API}/{empty_card['id']}").json()["data"]["benefit"] is None


# ----------------------------------------------------------------- 卡片 ----

def test_card_crud_roundtrip(client, authed):
    platform = make_platform(client, authed)
    card_type = make_card_type(client, authed, name="次卡")
    tier = make_discount_tier(client, authed, name="八五折", rate="0.85")

    created = make_card(client, authed, platform["id"], "2026-12-01", "2027-01-01",
                        card_type_id=card_type["id"], discount_tier_id=tier["id"],
                        cost="300.00", usage_limit=20, note="十二月主卡")
    assert created["cost"] == "300.00"
    assert created["usage_limit"] == 20
    assert created["card_type_name"] == "次卡"
    assert created["discount_tier_name"] == "八五折"
    assert created["platform_name"] == platform["name"]
    assert created["usage_count"] == 0

    patched = client.patch(f"{CARD_API}/{created['id']}", json={"cost": "280.50", "note": "已摊销"},
                           headers={"X-CSRF-Token": authed})
    assert patched.status_code == 200
    assert patched.json()["data"]["cost"] == "280.50"

    got = client.get(f"{CARD_API}/{created['id']}")
    assert got.status_code == 200
    assert got.json()["data"]["note"] == "已摊销"


def test_card_date_ordering_validation(client, authed):
    platform = make_platform(client, authed)
    bad = client.post(CARD_API, json={"platform_id": platform["id"], "purchased_date": "2027-01-01",
                                      "expires_date": "2026-12-01"}, headers={"X-CSRF-Token": authed})
    assert bad.status_code == 400
    assert "到期日期" in bad.json()["error"]

    bad_format = client.post(CARD_API, json={"platform_id": platform["id"], "purchased_date": "2026/12/01",
                                             "expires_date": "2027-01-01"}, headers={"X-CSRF-Token": authed})
    assert bad_format.status_code == 400

    missing_platform = client.post(CARD_API, json={"purchased_date": "2026-12-01", "expires_date": "2027-01-01"},
                                   headers={"X-CSRF-Token": authed})
    assert missing_platform.status_code == 400


def test_card_dictionary_references_validated(client, authed):
    platform = make_platform(client, authed)
    card_type = make_card_type(client, authed, name="有效类型")

    missing_type = client.post(CARD_API, json={"platform_id": platform["id"], "purchased_date": "2026-12-01",
                                               "expires_date": "2027-01-01", "card_type_id": 999},
                               headers={"X-CSRF-Token": authed})
    assert missing_type.status_code == 400
    assert "卡类型" in missing_type.json()["error"]

    # 已停用的卡类型不能用于新建卡片
    client.patch(f"{TYPE_API}/{card_type['id']}", json={"enabled": False}, headers={"X-CSRF-Token": authed})
    disabled_type = client.post(CARD_API, json={"platform_id": platform["id"], "purchased_date": "2026-12-01",
                                                "expires_date": "2027-01-01", "card_type_id": card_type["id"]},
                                headers={"X-CSRF-Token": authed})
    assert disabled_type.status_code == 400
    assert "已停用" in disabled_type.json()["error"]

    # 已停用的平台也不能用于新建卡片
    disabled_platform = client.post(CARD_API, json={"platform_id": 999, "purchased_date": "2026-12-01",
                                                    "expires_date": "2027-01-01"},
                                    headers={"X-CSRF-Token": authed})
    assert disabled_platform.status_code == 400


def test_card_usage_count_and_order_reference_survives_delete(client, authed):
    platform = make_platform(client, authed)
    card = make_card(client, authed, platform["id"], "2026-12-01", "2027-01-01")
    card2 = make_card(client, authed, platform["id"], "2026-12-02", "2027-01-02")
    make_shift(client, authed, "2026-12-10")
    make_order(client, authed, "2026-12-10", platform["id"], card_id=card["id"])

    listed = client.get(CARD_API)
    usage = {item["id"]: item["usage_count"] for item in listed.json()["data"]["items"]}
    assert usage[card["id"]] == 1
    assert usage[card2["id"]] == 0

    deleted = client.delete(f"{CARD_API}/{card['id']}?confirm=true", headers={"X-CSRF-Token": authed})
    assert deleted.status_code == 200

    # 历史订单保留卡片引用；标签仍可解析
    orders = client.get("/api/v1/orders", params={"shift_date": "2026-12-10"})
    order = orders.json()["data"]["items"][0]
    assert order["card_id"] == card["id"]
    assert order["card_label"] and "至" in order["card_label"]


def test_card_list_filters(client, cfg, authed):
    platform = make_platform(client, authed)
    today = cfg.today_local()
    make_card(client, authed, platform["id"], (today - timedelta(days=20)).isoformat(),
              (today + timedelta(days=5)).isoformat())   # 在用，窗口内
    make_card(client, authed, platform["id"], (today - timedelta(days=10)).isoformat(),
              (today + timedelta(days=60)).isoformat())  # 在用，距离到期远
    make_card(client, authed, platform["id"], (today - timedelta(days=30)).isoformat(),
              (today - timedelta(days=1)).isoformat())   # 已过期

    active = client.get(CARD_API, params={"status": "active"})
    assert len(active.json()["data"]["items"]) == 2

    expired = client.get(CARD_API, params={"status": "expired"})
    assert len(expired.json()["data"]["items"]) == 1

    bad_status = client.get(CARD_API, params={"status": "bogus"})
    assert bad_status.status_code == 400

    by_kw = client.get(CARD_API, params={"kw": platform["name"]})
    assert by_kw.json()["data"]["total"] == 3


def test_card_delete_soft_and_audit(client, authed, db_conn: sqlite3.Connection):
    platform = make_platform(client, authed)
    card = make_card(client, authed, platform["id"], "2026-12-01", "2027-01-01")

    refused = client.delete(f"{CARD_API}/{card['id']}", headers={"X-CSRF-Token": authed})
    assert refused.status_code == 400

    ok = client.delete(f"{CARD_API}/{card['id']}?confirm=true", headers={"X-CSRF-Token": authed})
    assert ok.status_code == 200

    row = db_conn.execute("SELECT deleted_at FROM cards WHERE id = ?", (card["id"],)).fetchone()
    assert row["deleted_at"] is not None

    audit_rows = db_conn.execute(
        "SELECT action FROM audit_log WHERE entity_type = 'card' ORDER BY id"
    ).fetchall()
    assert [r["action"] for r in audit_rows] == ["card.create", "card.delete"]
