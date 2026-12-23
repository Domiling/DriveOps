"""支出与支出分类 API 测试：CRUD、校验、软删除、审计。"""

from __future__ import annotations

import sqlite3

from tests.conftest import make_expense, make_expense_category, make_platform, make_shift

CAT_API = "/api/v1/expense-categories"
EXP_API = "/api/v1/expenses"


# ------------------------------------------------------------ 支出分类 ----

def test_category_crud_roundtrip(client, authed):
    category = make_expense_category(client, authed, name="油费", sort_order=3, remark="fuel")

    got = client.get(f"{CAT_API}/{category['id']}")
    assert got.status_code == 200
    assert got.json()["data"]["name"] == "油费"
    assert got.json()["data"]["sort_order"] == 3
    assert got.json()["data"]["enabled"] is True

    patched = client.patch(f"{CAT_API}/{category['id']}", json={"name": "充电", "enabled": False},
                           headers={"X-CSRF-Token": authed})
    assert patched.status_code == 200
    data = patched.json()["data"]
    assert data["name"] == "充电"
    assert data["enabled"] is False

    listed = client.get(CAT_API, params={"include_disabled": True})
    assert listed.status_code == 200
    assert any(item["name"] == "充电" for item in listed.json()["data"]["items"])
    # 默认列表中隐藏已停用的条目
    assert all(item["name"] != "充电" for item in client.get(CAT_API).json()["data"]["items"])


def test_category_name_dup_and_missing(client, authed):
    make_expense_category(client, authed, name="停车费")
    dup = client.post(CAT_API, json={"name": "停车费"}, headers={"X-CSRF-Token": authed})
    assert dup.status_code == 409
    assert "已存在" in dup.json()["error"]

    missing = client.get(f"{CAT_API}/999")
    assert missing.status_code == 404

    empty = client.post(CAT_API, json={"name": "  "}, headers={"X-CSRF-Token": authed})
    assert empty.status_code == 400


def test_category_delete_requires_confirm_and_soft_deletes(client, authed, db_conn: sqlite3.Connection):
    category = make_expense_category(client, authed, name="过路费")

    refused = client.delete(f"{CAT_API}/{category['id']}", headers={"X-CSRF-Token": authed})
    assert refused.status_code == 400
    assert "confirm" in refused.json()["error"]

    ok = client.delete(f"{CAT_API}/{category['id']}?confirm=true", headers={"X-CSRF-Token": authed})
    assert ok.status_code == 200
    row = db_conn.execute("SELECT deleted_at FROM expense_categories WHERE id = ?", (category["id"],)).fetchone()
    assert row["deleted_at"] is not None

    # 软删除后的名称可以重建（对在用行的部分唯一索引）
    again = client.post(CAT_API, json={"name": "过路费"}, headers={"X-CSRF-Token": authed})
    assert again.status_code == 200


# -------------------------------------------------------------- 支出 ----

def test_expense_crud_roundtrip(client, authed):
    category = make_expense_category(client, authed, name="充电费")
    created = make_expense(client, authed, category["id"], "2026-12-10", amount="18.50",
                           note="快充 20 度")

    assert created["amount"] == "18.50"
    assert created["occurred_date"] == "2026-12-10"
    assert created["category_name"] == "充电费"

    patched = client.patch(f"{EXP_API}/{created['id']}", json={"amount": "20", "note": "补记"},
                           headers={"X-CSRF-Token": authed})
    assert patched.status_code == 200
    assert patched.json()["data"]["amount"] == "20.00"

    got = client.get(f"{EXP_API}/{created['id']}")
    assert got.status_code == 200
    assert got.json()["data"]["note"] == "补记"


def test_expense_requires_live_enabled_category(client, authed):
    # category_id 是模型必填字段 -> 框架会拒绝其缺失
    missing = client.post(EXP_API, json={"occurred_date": "2026-12-10", "amount": "10.00"},
                          headers={"X-CSRF-Token": authed})
    assert missing.status_code == 400
    assert "category_id" in missing.json()["error"]

    bad_id = client.post(EXP_API, json={"category_id": 999, "occurred_date": "2026-12-10", "amount": "10.00"},
                         headers={"X-CSRF-Token": authed})
    assert bad_id.status_code == 400
    assert "不存在" in bad_id.json()["error"]

    category = make_expense_category(client, authed, name="维修")
    client.patch(f"{CAT_API}/{category['id']}", json={"enabled": False}, headers={"X-CSRF-Token": authed})
    disabled = client.post(EXP_API, json={"category_id": category["id"], "occurred_date": "2026-12-10",
                                          "amount": "10.00"}, headers={"X-CSRF-Token": authed})
    assert disabled.status_code == 400
    assert "已停用" in disabled.json()["error"]


def test_expense_validation_amount_and_date(client, authed):
    category = make_expense_category(client, authed, name="洗车")

    bad_amount = client.post(EXP_API, json={"category_id": category["id"], "occurred_date": "2026-12-10",
                                            "amount": "-1"}, headers={"X-CSRF-Token": authed})
    assert bad_amount.status_code == 400

    missing_amount = client.post(EXP_API, json={"category_id": category["id"], "occurred_date": "2026-12-10"},
                                 headers={"X-CSRF-Token": authed})
    assert missing_amount.status_code == 400
    assert "amount" in missing_amount.json()["error"]

    bad_date = client.post(EXP_API, json={"category_id": category["id"], "occurred_date": "2026/12/10",
                                          "amount": "10.00"}, headers={"X-CSRF-Token": authed})
    assert bad_date.status_code == 400

    bad_shift = client.post(EXP_API, json={"category_id": category["id"], "occurred_date": "2026-12-10",
                                           "amount": "10.00", "shift_date": "2026-12-25"},
                            headers={"X-CSRF-Token": authed})
    assert bad_shift.status_code == 400
    assert "班次" in bad_shift.json()["error"]


def test_expense_shift_link_and_shift_reference_survives_shift_delete(client, authed):
    platform = make_platform(client, authed)
    shift = make_shift(client, authed, "2026-12-10")
    category = make_expense_category(client, authed, name="油费")

    created = make_expense(client, authed, category["id"], "2026-12-10", shift_date="2026-12-10")
    assert created["shift_date"] == "2026-12-10"

    # 删除班次不会级联到支出（关联保留）
    deleted = client.delete("/api/v1/shifts/2026-12-10?confirm=true", headers={"X-CSRF-Token": authed})
    assert deleted.status_code == 200
    got = client.get(f"{EXP_API}/{created['id']}")
    assert got.status_code == 200
    assert got.json()["data"]["shift_id"] == shift["id"]
    assert got.json()["data"]["shift_deleted"] is True


def test_expense_list_filters_and_sort(client, authed):
    cat_a = make_expense_category(client, authed, name="分类A")
    cat_b = make_expense_category(client, authed, name="分类B")
    make_expense(client, authed, cat_a["id"], "2026-12-01", amount="10.00", note="洗车")
    make_expense(client, authed, cat_a["id"], "2026-12-05", amount="30.00")
    make_expense(client, authed, cat_b["id"], "2026-12-10", amount="20.00")

    by_date = client.get(EXP_API, params={"date_from": "2026-12-04", "date_to": "2026-12-09"})
    assert [i["occurred_date"] for i in by_date.json()["data"]["items"]] == ["2026-12-05"]

    by_category = client.get(EXP_API, params={"category": cat_b["id"]})
    assert len(by_category.json()["data"]["items"]) == 1

    by_kw = client.get(EXP_API, params={"kw": "洗车"})
    assert len(by_kw.json()["data"]["items"]) == 1

    by_amount = client.get(EXP_API, params={"sort": "amount", "direction": "desc"})
    assert by_amount.json()["data"]["items"][0]["amount"] == "30.00"


def test_expense_delete_soft_and_audit(client, authed, db_conn: sqlite3.Connection):
    category = make_expense_category(client, authed, name="罚款")
    expense = make_expense(client, authed, category["id"], "2026-12-10", amount="50.00")

    refused = client.delete(f"{EXP_API}/{expense['id']}", headers={"X-CSRF-Token": authed})
    assert refused.status_code == 400

    ok = client.delete(f"{EXP_API}/{expense['id']}?confirm=true", headers={"X-CSRF-Token": authed})
    assert ok.status_code == 200

    row = db_conn.execute("SELECT deleted_at FROM expenses WHERE id = ?", (expense["id"],)).fetchone()
    assert row["deleted_at"] is not None

    audit_rows = db_conn.execute(
        "SELECT action FROM audit_log WHERE entity_type = 'expense' ORDER BY id"
    ).fetchall()
    assert [r["action"] for r in audit_rows] == ["expense.create", "expense.delete"]


def test_expense_uncategorized_filter_param(client, authed):
    """未分类支出筛选：API uncategorized 与页面 category=none 参数可用且行为确定。"""
    cat = make_expense_category(client, authed, name="分类筛选测试")
    make_expense(client, authed, cat["id"], "2026-03-05", amount="33.00")

    all_rows = client.get(EXP_API, params={"category": cat["id"]}).json()["data"]["total"]
    assert all_rows == 1

    # 当前模型支出必有分类（category_id NOT NULL），uncategorized=true 命中 0 条且不报错；
    # 与 category 同时传入时优先按未分类口径执行。
    uncat = client.get(EXP_API, params={"uncategorized": "true"}).json()["data"]
    assert uncat["total"] == 0
    both = client.get(EXP_API, params={"uncategorized": "true", "category": cat["id"]}).json()["data"]
    assert both["total"] == 0

    page = client.get("/expenses?category=none")
    assert page.status_code == 200
    assert '<option value="none" selected>未分类</option>' in page.text
    assert 'href="/expenses">' in page.text  # 重置按钮可见

    page_cat = client.get(f"/expenses?category={cat['id']}")
    assert page_cat.status_code == 200
    assert f'<option value="{cat["id"]}" selected>' in page_cat.text
