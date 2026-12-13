"""Order CRUD tests: validations, duplicate confirmation, settle, soft delete."""

from __future__ import annotations

import sqlite3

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

    # editing an existing order's OTHER fields keeps working (history preserved)
    order = make_order(client, authed, "2026-01-20", enabled["id"], amount="30.00")
    patched = client.patch(f"/api/v1/orders/{order['id']}", json={"note": "改备注"},
                           headers={"X-CSRF-Token": authed})
    assert patched.status_code == 200
    # but re-assigning to the disabled platform is rejected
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
    enabled, _ = _prepare(client, authed)  # shift 20:00 -> 02:00 (cross-midnight)

    # before window
    early = client.post("/api/v1/orders",
                        json={"shift_date": "2026-01-20", "platform_id": enabled["id"],
                              "accepted_time": "19:00", "amount": "10.00"},
                        headers={"X-CSRF-Token": authed})
    assert early.status_code == 400
    # after window
    late = client.post("/api/v1/orders",
                       json={"shift_date": "2026-01-20", "platform_id": enabled["id"],
                             "accepted_time": "02:30", "amount": "10.00"},
                       headers={"X-CSRF-Token": authed})
    assert late.status_code == 400
    # completed before accepted (same day side) -> invalid ordering
    order_mismatch = client.post("/api/v1/orders",
                                 json={"shift_date": "2026-01-20", "platform_id": enabled["id"],
                                       "accepted_time": "23:00", "completed_time": "21:00",
                                       "amount": "10.00"},
                                 headers={"X-CSRF-Token": authed})
    assert order_mismatch.status_code == 400
    # cross-midnight ordering is fine: 23:50 -> 00:10 next day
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

    # different accepted time is not a duplicate
    other_time = client.post(
        "/api/v1/orders",
        json={"shift_date": "2026-01-20", "platform_id": enabled["id"],
              "accepted_time": "22:15", "amount": "45.50"},
        headers={"X-CSRF-Token": authed},
    )
    assert other_time.status_code == 200


def test_patch_update_and_duplicate_check_on_update(client, authed):
    enabled, _ = _prepare(client, authed)
    order = make_order(client, authed, "2026-01-20", enabled["id"], accepted_time="21:00")
    make_order(client, authed, "2026-01-20", enabled["id"], accepted_time="21:30")

    # moving this order onto a time already used by another order needs confirmation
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

    # invalid settle amount rejected
    bad = client.post(f"/api/v1/orders/{order['id']}/settle",
                      json={"received_amount": "-1"}, headers={"X-CSRF-Token": authed})
    assert bad.status_code == 400

    # explicit null in PATCH clears the received amount (back to unsettled)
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
    assert row["deleted_at"] is not None  # M1: storage keeps the record for the trash module
    assert client.get("/api/v1/orders").json()["data"]["total"] == 0


def test_deleted_platform_still_shown_in_history(client, authed):
    enabled, _ = _prepare(client, authed)
    order = make_order(client, authed, "2026-01-20", enabled["id"])
    client.delete(f"/api/v1/platforms/{enabled['id']}?confirm=true", headers={"X-CSRF-Token": authed})

    row = client.get("/api/v1/orders").json()["data"]["items"][0]
    assert row["platform_name"] == "订单平台A"  # association preserved
    assert row["platform_deleted"] is True
