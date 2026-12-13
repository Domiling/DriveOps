"""Trash API tests: aggregated soft-delete feed, restore rules, purge rules."""

from __future__ import annotations

import sqlite3

from tests.conftest import (make_card, make_card_type, make_expense,
                            make_expense_category, make_order, make_platform,
                            make_shift)


def _soft_delete(client, path: str, csrf_token: str) -> None:
    response = client.delete(f"{path}?confirm=true", headers={"X-CSRF-Token": csrf_token})
    assert response.status_code == 200, response.text


def _trash(client) -> dict:
    response = client.get("/api/v1/trash")
    assert response.status_code == 200
    return response.json()["data"]


def test_trash_feed_lists_soft_deleted_entities(client, authed):
    platform = make_platform(client, authed, name="回收平台")
    make_shift(client, authed, "2026-03-01")
    category = make_expense_category(client, authed, name="回收分类")
    make_expense(client, authed, category["id"], "2026-03-02")

    _soft_delete(client, f"/api/v1/platforms/{platform['id']}", authed)
    _soft_delete(client, "/api/v1/shifts/2026-03-01", authed)
    _soft_delete(client, f"/api/v1/expense-categories/{category['id']}", authed)

    data = _trash(client)
    entities = {item["entity"] for item in data["items"]}
    assert entities == {"platform", "shift", "expense_category"}
    assert data["entities"]["platform"] == 1
    assert data["entities"]["shift"] == 1

    # filter by entity type
    only_platform = client.get("/api/v1/trash?entity=platform").json()["data"]
    assert only_platform["total"] == 1
    assert only_platform["items"][0]["label"] == "回收平台"

    unknown = client.get("/api/v1/trash?entity=bogus")
    assert unknown.status_code == 400


def test_trash_kw_filter(client, authed):
    kept = make_platform(client, authed, name="留住平台")
    gone = make_platform(client, authed, name="特别关键词平台")
    _soft_delete(client, f"/api/v1/platforms/{gone['id']}", authed)
    _soft_delete(client, f"/api/v1/platforms/{kept['id']}", authed)

    data = client.get("/api/v1/trash?kw=特别关键词").json()["data"]
    assert data["total"] == 1
    assert data["items"][0]["label"] == "特别关键词平台"


def test_restore_platform(client, authed, db_conn: sqlite3.Connection):
    platform = make_platform(client, authed, name="恢复平台")
    _soft_delete(client, f"/api/v1/platforms/{platform['id']}", authed)

    restored = client.post(f"/api/v1/trash/platform/{platform['id']}/restore",
                           headers={"X-CSRF-Token": authed})
    assert restored.status_code == 200
    assert restored.json()["data"]["restored"] is True

    row = db_conn.execute("SELECT deleted_at FROM platforms WHERE id = ?", (platform["id"],)).fetchone()
    assert row["deleted_at"] is None
    got = client.get(f"/api/v1/platforms/{platform['id']}")
    assert got.status_code == 200


def test_restore_name_conflict(client, authed):
    platform = make_platform(client, authed, name="冲突平台")
    _soft_delete(client, f"/api/v1/platforms/{platform['id']}", authed)
    make_platform(client, authed, name="冲突平台")  # live row with the same name

    restored = client.post(f"/api/v1/trash/platform/{platform['id']}/restore",
                           headers={"X-CSRF-Token": authed})
    assert restored.status_code == 409
    assert "已存在" in restored.json()["error"]
    # still in trash after the failed restore
    assert _trash(client)["entities"]["platform"] == 1


def test_restore_shift_date_conflict(client, authed):
    make_shift(client, authed, "2026-03-10")
    _soft_delete(client, "/api/v1/shifts/2026-03-10", authed)
    make_shift(client, authed, "2026-03-10")

    trash_items = _trash(client)["items"]
    shift_item = next(i for i in trash_items if i["entity"] == "shift")
    restored = client.post(f"/api/v1/trash/shift/{shift_item['id']}/restore",
                           headers={"X-CSRF-Token": authed})
    assert restored.status_code == 409


def test_restore_order_requires_live_shift_and_platform(client, authed):
    platform = make_platform(client, authed, name="订单平台")
    make_shift(client, authed, "2026-03-11")
    order = make_order(client, authed, "2026-03-11", platform["id"], amount="30.00")

    # deleting the shift cascades to the order
    _soft_delete(client, "/api/v1/shifts/2026-03-11", authed)

    blocked = client.post(f"/api/v1/trash/order/{order['id']}/restore",
                          headers={"X-CSRF-Token": authed})
    assert blocked.status_code == 409
    assert "班次" in blocked.json()["error"]

    # after the shift is back, the order restores fine
    trash_items = _trash(client)["items"]
    shift_item = next(i for i in trash_items if i["entity"] == "shift")
    assert client.post(f"/api/v1/trash/shift/{shift_item['id']}/restore",
                       headers={"X-CSRF-Token": authed}).status_code == 200

    ok = client.post(f"/api/v1/trash/order/{order['id']}/restore",
                     headers={"X-CSRF-Token": authed})
    assert ok.status_code == 200

    # and once the platform is deleted, restoring the order is blocked again
    _soft_delete(client, f"/api/v1/platforms/{platform['id']}", authed)
    _soft_delete(client, f"/api/v1/orders/{order['id']}", authed)
    blocked2 = client.post(f"/api/v1/trash/order/{order['id']}/restore",
                           headers={"X-CSRF-Token": authed})
    assert blocked2.status_code == 409
    assert "平台" in blocked2.json()["error"]


def test_restore_missing_item(client, authed):
    assert client.post("/api/v1/trash/order/9999/restore",
                       headers={"X-CSRF-Token": authed}).status_code == 404
    unknown_entity = client.post("/api/v1/trash/gadget/1/restore",
                                 headers={"X-CSRF-Token": authed})
    assert unknown_entity.status_code == 400


def test_purge_requires_confirm(client, authed):
    platform = make_platform(client, authed, name="确认删除平台")
    _soft_delete(client, f"/api/v1/platforms/{platform['id']}", authed)
    response = client.delete(f"/api/v1/trash/platform/{platform['id']}",
                             headers={"X-CSRF-Token": authed})
    assert response.status_code == 400
    assert response.json()["code"] == 400


def test_purge_order_and_expense(client, authed, db_conn: sqlite3.Connection):
    platform = make_platform(client, authed, name="清除平台")
    make_shift(client, authed, "2026-03-12")
    order = make_order(client, authed, "2026-03-12", platform["id"])
    category = make_expense_category(client, authed, name="清除分类")
    expense = make_expense(client, authed, category["id"], "2026-03-12")

    _soft_delete(client, f"/api/v1/orders/{order['id']}", authed)
    _soft_delete(client, f"/api/v1/expenses/{expense['id']}", authed)

    purged_order = client.delete(f"/api/v1/trash/order/{order['id']}?confirm=true",
                                 headers={"X-CSRF-Token": authed})
    assert purged_order.status_code == 200
    assert purged_order.json()["data"]["purged"] is True

    purged_expense = client.delete(f"/api/v1/trash/expense/{expense['id']}?confirm=true",
                                   headers={"X-CSRF-Token": authed})
    assert purged_expense.status_code == 200

    assert db_conn.execute("SELECT COUNT(*) AS n FROM orders WHERE id = ?", (order["id"],)).fetchone()["n"] == 0
    assert db_conn.execute("SELECT COUNT(*) AS n FROM expenses WHERE id = ?", (expense["id"],)).fetchone()["n"] == 0
    # audit entries survive the purge (trail is never purged)
    assert db_conn.execute(
        "SELECT COUNT(*) AS n FROM audit_log WHERE action = 'trash.purge'"
    ).fetchone()["n"] == 2


def test_purge_platform_with_references_refused(client, authed, db_conn: sqlite3.Connection):
    platform = make_platform(client, authed, name="引用平台")
    make_shift(client, authed, "2026-03-13")
    order = make_order(client, authed, "2026-03-13", platform["id"])
    _soft_delete(client, f"/api/v1/orders/{order['id']}", authed)
    _soft_delete(client, f"/api/v1/platforms/{platform['id']}", authed)

    refused = client.delete(f"/api/v1/trash/platform/{platform['id']}?confirm=true",
                            headers={"X-CSRF-Token": authed})
    assert refused.status_code == 409
    assert "订单" in refused.json()["error"]
    # row must still be there (soft-deleted)
    row = db_conn.execute("SELECT deleted_at FROM platforms WHERE id = ?", (platform["id"],)).fetchone()
    assert row["deleted_at"] is not None


def test_purge_platform_without_references(client, authed, db_conn: sqlite3.Connection):
    platform = make_platform(client, authed, name="孤岛平台")
    _soft_delete(client, f"/api/v1/platforms/{platform['id']}", authed)
    purged = client.delete(f"/api/v1/trash/platform/{platform['id']}?confirm=true",
                           headers={"X-CSRF-Token": authed})
    assert purged.status_code == 200
    assert db_conn.execute("SELECT COUNT(*) AS n FROM platforms WHERE id = ?", (platform["id"],)).fetchone()["n"] == 0


def test_purge_shift_cascades_orders_but_refuses_expenses(client, authed, db_conn: sqlite3.Connection):
    platform = make_platform(client, authed, name="班次清除平台")
    make_shift(client, authed, "2026-03-14")
    order_a = make_order(client, authed, "2026-03-14", platform["id"], accepted_time="21:00")
    order_b = make_order(client, authed, "2026-03-14", platform["id"], accepted_time="22:00")
    category = make_expense_category(client, authed, name="班次清除分类")
    expense = make_expense(client, authed, category["id"], "2026-03-14",
                           shift_date="2026-03-14")

    _soft_delete(client, "/api/v1/shifts/2026-03-14", authed)  # cascades to orders

    trash_items = _trash(client)["items"]
    shift_item = next(i for i in trash_items if i["entity"] == "shift")

    # expense still links to the shift -> purge refused
    refused = client.delete(f"/api/v1/trash/shift/{shift_item['id']}?confirm=true",
                            headers={"X-CSRF-Token": authed})
    assert refused.status_code == 409
    assert "支出" in refused.json()["error"]

    # soft-deleting the expense is not enough: the FK row must actually go
    # away, so purge the expense from the trash first
    still_refused = client.delete(f"/api/v1/trash/shift/{shift_item['id']}?confirm=true",
                                  headers={"X-CSRF-Token": authed})
    assert still_refused.status_code == 409
    _soft_delete(client, f"/api/v1/expenses/{expense['id']}", authed)
    purged_expense = client.delete(f"/api/v1/trash/expense/{expense['id']}?confirm=true",
                                   headers={"X-CSRF-Token": authed})
    assert purged_expense.status_code == 200

    purged = client.delete(f"/api/v1/trash/shift/{shift_item['id']}?confirm=true",
                           headers={"X-CSRF-Token": authed})
    assert purged.status_code == 200
    assert purged.json()["data"]["deleted_children"] == 2

    for order_id in (order_a["id"], order_b["id"]):
        assert db_conn.execute("SELECT COUNT(*) AS n FROM orders WHERE id = ?", (order_id,)).fetchone()["n"] == 0
    assert db_conn.execute("SELECT COUNT(*) AS n FROM shifts").fetchone()["n"] == 0
    # the expense was purged from the trash beforehand (FK requires it)
    assert db_conn.execute("SELECT COUNT(*) AS n FROM expenses WHERE id = ?", (expense["id"],)).fetchone()["n"] == 0


def test_purge_card_with_order_references_refused(client, authed):
    platform = make_platform(client, authed, name="卡片引用平台")
    card_type = make_card_type(client, authed, name="卡片引用类型")
    card = make_card(client, authed, platform["id"], "2026-03-01", "2027-03-01",
                     card_type_id=card_type["id"])
    make_shift(client, authed, "2026-03-15")
    make_order(client, authed, "2026-03-15", platform["id"], card_id=card["id"])
    _soft_delete(client, f"/api/v1/cards/{card['id']}", authed)

    trash_items = _trash(client)["items"]
    card_item = next(i for i in trash_items if i["entity"] == "card")
    refused = client.delete(f"/api/v1/trash/card/{card_item['id']}?confirm=true",
                            headers={"X-CSRF-Token": authed})
    assert refused.status_code == 409

    # card type is referenced by the (soft-deleted) card as well
    _soft_delete(client, f"/api/v1/card-types/{card_type['id']}", authed)
    trash_items = _trash(client)["items"]
    type_item = next(i for i in trash_items if i["entity"] == "card_type")
    refused_type = client.delete(f"/api/v1/trash/card_type/{type_item['id']}?confirm=true",
                                 headers={"X-CSRF-Token": authed})
    assert refused_type.status_code == 409


def test_restore_and_purge_are_audited(client, authed, db_conn: sqlite3.Connection):
    platform = make_platform(client, authed, name="审计平台")
    _soft_delete(client, f"/api/v1/platforms/{platform['id']}", authed)
    client.post(f"/api/v1/trash/platform/{platform['id']}/restore", headers={"X-CSRF-Token": authed})
    _soft_delete(client, f"/api/v1/platforms/{platform['id']}", authed)
    client.delete(f"/api/v1/trash/platform/{platform['id']}?confirm=true",
                  headers={"X-CSRF-Token": authed})

    actions = {r["action"] for r in db_conn.execute(
        "SELECT action FROM audit_log WHERE entity_type = 'platform' AND entity_id = ?",
        (str(platform["id"]),),
    ).fetchall()}
    assert "trash.restore" in actions
    assert "trash.purge" in actions


# conftest import reuse
from tests.conftest import make_card, make_card_type  # noqa: E402


def test_trash_page_renders(client, authed):
    platform = make_platform(client, authed, name="页面回收平台")
    _soft_delete(client, f"/api/v1/platforms/{platform['id']}", authed)
    page = client.get("/trash")
    assert page.status_code == 200
    assert "回收站" in page.text
    assert "页面回收平台" in page.text
    assert "彻底删除" in page.text
