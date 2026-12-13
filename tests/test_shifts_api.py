"""Shift CRUD tests: uniqueness per date, cross-midnight duration, cascade delete."""

from __future__ import annotations

import sqlite3

from tests.conftest import make_order, make_platform, make_shift


def test_create_shift_computes_duration(client, authed):
    shift = make_shift(client, authed, "2026-01-10", start="19:30", end="02:10")
    assert shift["duration_minutes"] == 400
    assert shift["crosses_midnight"] is True
    assert shift["order_count"] == 0
    assert shift["flow"] == "0.00"


def test_shift_aggregates_reflect_orders(client, authed):
    platform = make_platform(client, authed, name="聚合平台")
    make_shift(client, authed, "2026-01-18", start="20:00", end="02:00")
    make_order(client, authed, "2026-01-18", platform["id"], accepted_time="21:00",
               amount="50.00", received_amount="45.00")
    make_order(client, authed, "2026-01-18", platform["id"], accepted_time="22:00",
               amount="30.00")  # unsettled

    detail = client.get("/api/v1/shifts/2026-01-18").json()["data"]
    assert detail["order_count"] == 2
    assert detail["flow"] == "80.00"
    assert detail["received"] == "45.00"
    assert detail["unsettled_count"] == 1


def test_one_shift_per_date(client, authed):
    make_shift(client, authed, "2026-01-11")
    dup = client.post("/api/v1/shifts",
                      json={"work_date": "2026-01-11", "start_time": "09:00", "end_time": "12:00"},
                      headers={"X-CSRF-Token": authed})
    assert dup.status_code == 409


def test_shift_validation(client, authed):
    # invalid calendar date
    assert client.post("/api/v1/shifts",
                       json={"work_date": "2026-02-30", "start_time": "09:00", "end_time": "12:00"},
                       headers={"X-CSRF-Token": authed}).status_code == 400
    # equal start/end is ambiguous -> rejected
    equal = client.post("/api/v1/shifts",
                        json={"work_date": "2026-01-12", "start_time": "09:00", "end_time": "09:00"},
                        headers={"X-CSRF-Token": authed})
    assert equal.status_code == 400
    # bad time format
    assert client.post("/api/v1/shifts",
                       json={"work_date": "2026-01-12", "start_time": "9:00", "end_time": "12:00"},
                       headers={"X-CSRF-Token": authed}).status_code == 400


def test_get_update_and_delete_shift(client, authed):
    make_shift(client, authed, "2026-01-13", start="18:00", end="23:00")

    got = client.get("/api/v1/shifts/2026-01-13")
    assert got.status_code == 200
    assert got.json()["data"]["duration_minutes"] == 300

    patched = client.patch("/api/v1/shifts/2026-01-13",
                           json={"end_time": "01:00", "note": "跨午夜"},
                           headers={"X-CSRF-Token": authed})
    assert patched.status_code == 200
    assert patched.json()["data"]["duration_minutes"] == 420

    # rename the shift to another free date
    moved = client.patch("/api/v1/shifts/2026-01-13", json={"work_date": "2026-01-14"},
                         headers={"X-CSRF-Token": authed})
    assert moved.status_code == 200
    assert client.get("/api/v1/shifts/2026-01-13").status_code == 404
    assert client.get("/api/v1/shifts/2026-01-14").status_code == 200

    assert client.delete("/api/v1/shifts/2026-01-14",
                         headers={"X-CSRF-Token": authed}).status_code == 400  # needs confirm
    deleted = client.delete("/api/v1/shifts/2026-01-14?confirm=true", headers={"X-CSRF-Token": authed})
    assert deleted.status_code == 200
    assert client.get("/api/v1/shifts/2026-01-14").status_code == 404


def test_list_filters_sorting(client, authed):
    make_shift(client, authed, "2026-01-05")
    make_shift(client, authed, "2026-01-10")
    make_shift(client, authed, "2026-02-01")

    jan = client.get("/api/v1/shifts?date_from=2026-01-01&date_to=2026-01-31").json()["data"]
    assert jan["total"] == 2
    assert [s["work_date"] for s in jan["items"]] == ["2026-01-10", "2026-01-05"]

    asc = client.get("/api/v1/shifts?direction=asc").json()["data"]
    assert asc["items"][0]["work_date"] == "2026-01-05"


def test_delete_shift_cascades_to_orders(client, authed, db_conn: sqlite3.Connection):
    platform = make_platform(client, authed, name="级联平台")
    make_shift(client, authed, "2026-01-15")
    order = make_order(client, authed, "2026-01-15", platform["id"], amount="88.00")

    deleted = client.delete("/api/v1/shifts/2026-01-15?confirm=true", headers={"X-CSRF-Token": authed})
    assert deleted.status_code == 200
    assert deleted.json()["data"]["deleted_orders"] == 1

    shift_row = db_conn.execute("SELECT deleted_at FROM shifts WHERE id = ?",
                                (order["shift_id"],)).fetchone()
    order_row = db_conn.execute("SELECT deleted_at FROM orders WHERE id = ?", (order["id"],)).fetchone()
    assert shift_row["deleted_at"] is not None
    assert order_row["deleted_at"] is not None  # soft-deleted together, nothing lost

    orders = client.get("/api/v1/orders").json()["data"]
    assert orders["total"] == 0
