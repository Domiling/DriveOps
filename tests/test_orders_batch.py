"""整班批量录入测试：原子性、逐行报错、重复规则。"""

from __future__ import annotations

import sqlite3

from tests.conftest import make_platform, make_shift


def _prepare(client, authed) -> dict:
    shift = make_shift(client, authed, "2026-01-20", start="20:00", end="02:00")
    platform_a = make_platform(client, authed, name="批量平台A")
    platform_b = make_platform(client, authed, name="批量平台B")
    return {"shift": shift, "a": platform_a, "b": platform_b}


def _post_batch(client, csrf_token: str, shift_date: str, items: list[dict]) -> object:
    return client.post(
        "/api/v1/orders/batch",
        json={"shift_date": shift_date, "items": items},
        headers={"X-CSRF-Token": csrf_token},
    )


def _row(platform_id: int, accepted: str = "21:00", amount: str = "40.00", **overrides) -> dict:
    payload = {"platform_id": platform_id, "accepted_time": accepted, "amount": amount}
    payload.update(overrides)
    return payload


def test_batch_creates_orders_atomically(client, authed, db_conn: sqlite3.Connection):
    ctx = _prepare(client, authed)
    response = _post_batch(client, authed, "2026-01-20", [
        _row(ctx["a"]["id"], "20:30", "38.50"),
        _row(ctx["b"]["id"], "21:15", "52.00", received_amount="52.00"),
        _row(ctx["a"]["id"], "23:40", "31.20", completed_time="23:59"),
    ])
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["created"] == 3
    assert data["shift_date"] == "2026-01-20"
    assert len(data["items"]) == 3
    assert data["items"][0]["amount"] == "38.50"
    assert data["items"][1]["status"] == "settled"
    assert data["items"][2]["completed_time"] == "23:59"

    # 班次聚合反映批量结果
    shift = client.get("/api/v1/shifts/2026-01-20").json()["data"]
    assert shift["order_count"] == 3
    assert shift["flow"] == "121.70"
    assert shift["received"] == "52.00"

    # 每笔创建的订单一条审计记录
    rows = db_conn.execute(
        "SELECT COUNT(*) AS n FROM audit_log WHERE action = 'order.create'"
    ).fetchone()
    assert rows["n"] == 3


def test_batch_is_all_or_nothing_on_invalid_row(client, authed, db_conn: sqlite3.Connection):
    ctx = _prepare(client, authed)
    response = _post_batch(client, authed, "2026-01-20", [
        _row(ctx["a"]["id"], "20:30", "40.00"),
        _row(ctx["b"]["id"], "19:00", "10.00"),  # 接单时间早于班次窗口
    ])
    assert response.status_code == 400
    assert "第 2 行" in response.json()["error"]
    # 未写入任何数据
    count = db_conn.execute("SELECT COUNT(*) AS n FROM orders").fetchone()["n"]
    assert count == 0


def test_batch_row_error_mentions_row_number(client, authed):
    ctx = _prepare(client, authed)
    response = _post_batch(client, authed, "2026-01-20", [
        _row(ctx["a"]["id"], "20:30", "40.00"),
        _row(ctx["b"]["id"], "21:00", "abc"),  # 金额非法
    ])
    assert response.status_code == 400
    assert "第 2 行" in response.json()["error"]


def test_batch_requires_existing_shift(client, authed):
    ctx = _prepare(client, authed)
    response = _post_batch(client, authed, "2030-06-01", [_row(ctx["a"]["id"])])
    assert response.status_code == 400
    assert "班次" in response.json()["error"]


def test_batch_rejects_empty_and_oversized(client, authed):
    ctx = _prepare(client, authed)
    empty = _post_batch(client, authed, "2026-01-20", [])
    assert empty.status_code == 400
    assert "至少" in empty.json()["error"]

    oversized = _post_batch(client, authed, "2026-01-20",
                            [_row(ctx["a"]["id"], f"2{i % 10}:0{i % 10}") for i in range(101)])
    assert oversized.status_code == 400
    assert "100" in oversized.json()["error"]


def test_batch_in_batch_duplicate_rows_rejected(client, authed):
    ctx = _prepare(client, authed)
    response = _post_batch(client, authed, "2026-01-20", [
        _row(ctx["a"]["id"], "21:00", "40.00"),
        _row(ctx["a"]["id"], "21:00", "40.00"),  # 同平台 + 同接单时间 + 同金额
    ])
    assert response.status_code == 400
    assert "第 1 行" in response.json()["error"] and "第 2 行" in response.json()["error"]
    # 同一时间不同金额可共存（重复键包含金额）
    ok = _post_batch(client, authed, "2026-01-20", [
        _row(ctx["a"]["id"], "21:00", "40.00"),
        _row(ctx["a"]["id"], "21:00", "50.00"),
    ])
    assert ok.status_code == 200
    # 同一时间在不同平台是允许的（重复规则按平台判定）
    other_platform = _post_batch(client, authed, "2026-01-20", [
        _row(ctx["a"]["id"], "22:00", "40.00"),
        _row(ctx["b"]["id"], "22:00", "40.00"),
    ])
    assert other_platform.status_code == 200


def test_batch_db_duplicate_needs_row_confirmation(client, authed, db_conn: sqlite3.Connection):
    ctx = _prepare(client, authed)
    existing = client.post(
        "/api/v1/orders",
        json={"shift_date": "2026-01-20", "platform_id": ctx["a"]["id"],
              "accepted_time": "21:00", "amount": "40.00"},
        headers={"X-CSRF-Token": authed},
    )
    assert existing.status_code == 200

    blocked = _post_batch(client, authed, "2026-01-20", [
        _row(ctx["a"]["id"], "21:00", "40.00"),
    ])
    assert blocked.status_code == 409
    assert "第 1 行" in blocked.json()["error"]
    count = db_conn.execute("SELECT COUNT(*) AS n FROM orders").fetchone()["n"]
    assert count == 1

    confirmed = _post_batch(client, authed, "2026-01-20", [
        _row(ctx["a"]["id"], "21:00", "40.00", confirm_duplicate=True),
    ])
    assert confirmed.status_code == 200
    count = db_conn.execute("SELECT COUNT(*) AS n FROM orders").fetchone()["n"]
    assert count == 2


def test_batch_requires_auth(client):
    response = client.post(
        "/api/v1/orders/batch",
        json={"shift_date": "2026-01-20", "items": []},
    )
    assert response.status_code == 401


def test_batch_rejects_unknown_fields(client, authed):
    ctx = _prepare(client, authed)
    response = client.post(
        "/api/v1/orders/batch",
        json={"shift_date": "2026-01-20", "items": [_row(ctx["a"]["id"], oops=1)]},
        headers={"X-CSRF-Token": authed},
    )
    # 模型为 extra="forbid"；全局异常处理器将校验错误映射为 400
    assert response.status_code == 400
    assert "oops" in response.json()["error"]
