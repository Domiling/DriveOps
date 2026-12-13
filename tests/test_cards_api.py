"""Card management API tests: cards + card types + discount tiers."""

from __future__ import annotations

import sqlite3
from datetime import timedelta

from tests.conftest import make_card, make_card_type, make_discount_tier, make_order, make_platform, make_shift

CARD_API = "/api/v1/cards"
TYPE_API = "/api/v1/card-types"
TIER_API = "/api/v1/discount-tiers"


# ------------------------------------------------------------ card types ----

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


# -------------------------------------------------------- discount tiers ----

def test_discount_tier_crud_and_rate_validation(client, authed):
    tier = make_discount_tier(client, authed, name="九折", rate="0.90")
    assert tier["rate"] == "0.9"

    too_big = client.post(TIER_API, json={"name": "无效", "rate": "1.5"}, headers={"X-CSRF-Token": authed})
    assert too_big.status_code == 400
    assert "折扣比例" in too_big.json()["error"]

    zero = client.post(TIER_API, json={"name": "无效2", "rate": "0"}, headers={"X-CSRF-Token": authed})
    assert zero.status_code == 400

    too_precise = client.post(TIER_API, json={"name": "无效3", "rate": "0.123"}, headers={"X-CSRF-Token": authed})
    assert too_precise.status_code == 400

    # empty rate defaults to 1 (no discount)
    default_rate = client.post(TIER_API, json={"name": "无折扣档"}, headers={"X-CSRF-Token": authed})
    assert default_rate.status_code == 200
    assert default_rate.json()["data"]["rate"] == "1"

    patched = client.patch(f"{TIER_API}/{tier['id']}", json={"rate": "0.85"}, headers={"X-CSRF-Token": authed})
    assert patched.status_code == 200
    assert patched.json()["data"]["rate"] == "0.85"


# ----------------------------------------------------------------- cards ----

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

    # a disabled card type cannot be used for NEW cards
    client.patch(f"{TYPE_API}/{card_type['id']}", json={"enabled": False}, headers={"X-CSRF-Token": authed})
    disabled_type = client.post(CARD_API, json={"platform_id": platform["id"], "purchased_date": "2026-12-01",
                                                "expires_date": "2027-01-01", "card_type_id": card_type["id"]},
                                headers={"X-CSRF-Token": authed})
    assert disabled_type.status_code == 400
    assert "已停用" in disabled_type.json()["error"]

    # a disabled platform cannot be used for NEW cards either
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

    # historical orders keep their card reference; label still resolves
    orders = client.get("/api/v1/orders", params={"shift_date": "2026-12-10"})
    order = orders.json()["data"]["items"][0]
    assert order["card_id"] == card["id"]
    assert order["card_label"] and "至" in order["card_label"]


def test_card_list_filters(client, cfg, authed):
    platform = make_platform(client, authed)
    today = cfg.today_local()
    make_card(client, authed, platform["id"], (today - timedelta(days=20)).isoformat(),
              (today + timedelta(days=5)).isoformat())   # active, inside window
    make_card(client, authed, platform["id"], (today - timedelta(days=10)).isoformat(),
              (today + timedelta(days=60)).isoformat())  # active, far away
    make_card(client, authed, platform["id"], (today - timedelta(days=30)).isoformat(),
              (today - timedelta(days=1)).isoformat())   # expired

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
