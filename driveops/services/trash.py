"""Trash: soft-deleted rows, restore and purge.

Every business delete is a soft delete (deleted_at is set, the row stays).
This module provides the trash surface on top of that invariant:
- summary / list: one aggregated feed across all soft-deletable tables
- restore: back to live (deleted_at = NULL) after conflict checks
- purge: physical removal of an ALREADY soft-deleted row, audited

Restore rules (a restored row must be consistent with live data):
- dictionaries restore only when no live row uses the same name
- a shift restores only when its departure date has no live shift
- an order restores only when both its shift and platform are live
  (otherwise it would be invisible in the orders list, which joins them)

Purge reference rules (checked against live AND soft-deleted rows, so that
historical associations always stay resolvable):
- order / expense: no dependents -> purgeable
- shift: cascade-purges its orders (a deleted shift's orders are all in the
  trash by the delete-cascade rule) but refuses while expenses reference it
- platform / card / card_type / discount_tier / expense_category: refuse
  while any referencing rows exist
"""

from __future__ import annotations

import sqlite3

from .. import audit, db, i18n
from ..errors import ApiError
from ..timeutil import utc_now_iso

# Display/listing order of entity types (also used for page filters).
ENTITY_ORDER = (
    "order", "shift", "platform", "expense", "expense_category",
    "card", "card_type", "discount_tier",
)

# One SELECT per entity producing the unified feed shape:
# (entity, id, label, extra, deleted_at). Table names are fixed strings from
# this module only - no user input ever reaches these fragments.
_ENTITIES: dict[str, str] = {
    "platform": """
        SELECT 'platform' AS entity, p.id AS id, p.name AS label,
               p.remark AS extra, p.deleted_at
        FROM platforms p""",
    "shift": """
        SELECT 'shift' AS entity, s.id AS id,
               s.work_date || ' ' || s.start_time || '–' || s.end_time AS label,
               s.note AS extra, s.deleted_at
        FROM shifts s""",
    "order": """
        SELECT 'order' AS entity, o.id AS id,
               s.work_date || ' ' || o.accepted_time || ' ' || COALESCE(p.name, '?') AS label,
               o.note AS extra, o.deleted_at
        FROM orders o
        JOIN shifts s ON s.id = o.shift_id
        LEFT JOIN platforms p ON p.id = o.platform_id""",
    "expense": """
        SELECT 'expense' AS entity, e.id AS id,
               e.occurred_date || ' ' || COALESCE(cat.name, '?') AS label,
               e.note AS extra, e.deleted_at
        FROM expenses e
        LEFT JOIN expense_categories cat ON cat.id = e.category_id""",
    "expense_category": """
        SELECT 'expense_category' AS entity, c.id AS id, c.name AS label,
               c.remark AS extra, c.deleted_at
        FROM expense_categories c""",
    "card": """
        SELECT 'card' AS entity, c.id AS id,
               COALESCE(p.name, '?') || ' ' || c.expires_date AS label,
               c.note AS extra, c.deleted_at
        FROM cards c
        LEFT JOIN platforms p ON p.id = c.platform_id""",
    "card_type": """
        SELECT 'card_type' AS entity, t.id AS id, t.name AS label,
               t.remark AS extra, t.deleted_at
        FROM card_types t""",
    "discount_tier": """
        SELECT 'discount_tier' AS entity, t.id AS id,
               t.name || ' ' || t.rate AS label,
               t.remark AS extra, t.deleted_at
        FROM discount_tiers t""",
}

_TABLES = {
    "platform": "platforms",
    "shift": "shifts",
    "order": "orders",
    "expense": "expenses",
    "expense_category": "expense_categories",
    "card": "cards",
    "card_type": "card_types",
    "discount_tier": "discount_tiers",
}

_FEED = " UNION ALL ".join(
    f"SELECT * FROM ({_ENTITIES[key]}) WHERE deleted_at IS NOT NULL"
    for key in ENTITY_ORDER
)


def escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _resolve_entity(entity: str) -> str:
    if entity not in _TABLES:
        raise ApiError(400, i18n.t("err.validation", detail="entity"))
    return entity


def summary(conn: sqlite3.Connection) -> dict[str, int]:
    """Per-entity counts of soft-deleted rows (for page/API summaries)."""
    counts: dict[str, int] = {}
    for key, table in _TABLES.items():
        counts[key] = conn.execute(
            f"SELECT COUNT(*) AS n FROM {table} WHERE deleted_at IS NOT NULL"
        ).fetchone()["n"]
    return counts


def list_deleted(
    conn: sqlite3.Connection,
    *,
    entity: str | None = None,
    kw: str | None = None,
    limit: int = 20,
    offset: int = 0,
) -> dict:
    where = ["1=1"]
    params: list = []
    if entity:
        _resolve_entity(entity)
        where.append("t.entity = ?")
        params.append(entity)
    if kw:
        where.append("(t.label LIKE ? ESCAPE '\\' OR t.extra LIKE ? ESCAPE '\\')")
        escaped = "%" + escape_like(kw) + "%"
        params += [escaped, escaped]
    where_sql = " AND ".join(where)

    total = conn.execute(
        f"SELECT COUNT(*) AS n FROM ({_FEED}) t WHERE {where_sql}", params
    ).fetchone()["n"]
    cursor = conn.execute(
        f"SELECT t.entity, t.id, t.label, t.extra, t.deleted_at FROM ({_FEED}) t"
        f" WHERE {where_sql} ORDER BY t.deleted_at DESC, t.entity, t.id LIMIT ? OFFSET ?",
        params + [limit, offset],
    )
    return {
        "items": db.rows(cursor),
        "total": total,
        "limit": limit,
        "offset": offset,
        "entities": summary(conn),
    }


def _get_deleted_row(conn: sqlite3.Connection, entity: str, entity_id: int) -> dict:
    table = _TABLES[_resolve_entity(entity)]
    row = db.one(conn.execute(f"SELECT * FROM {table} WHERE id = ?", (entity_id,)))
    if row is None or row["deleted_at"] is None:
        raise ApiError(404, i18n.t("err.trash_missing"))
    return row


def _name_clash(conn: sqlite3.Connection, table: str, name: str, err_key: str, **fmt) -> None:
    row = db.one(
        conn.execute(f"SELECT id FROM {table} WHERE name = ? AND deleted_at IS NULL", (name,))
    )
    if row is not None:
        raise ApiError(409, i18n.t(err_key, **fmt))


def _check_restore_conflicts(conn: sqlite3.Connection, entity: str, row: dict) -> None:
    if entity == "platform":
        _name_clash(conn, "platforms", row["name"], "err.platform_name_dup")
    elif entity == "shift":
        clash = db.one(
            conn.execute("SELECT id FROM shifts WHERE work_date = ? AND deleted_at IS NULL", (row["work_date"],))
        )
        if clash is not None:
            raise ApiError(409, i18n.t("err.shift_exists", date=row["work_date"]))
    elif entity == "expense_category":
        _name_clash(conn, "expense_categories", row["name"], "err.category_name_dup")
    elif entity == "card_type":
        _name_clash(conn, "card_types", row["name"], "err.card_type_name_dup")
    elif entity == "discount_tier":
        _name_clash(conn, "discount_tiers", row["name"], "err.tier_name_dup")
    elif entity == "order":
        shift = db.one(conn.execute("SELECT deleted_at FROM shifts WHERE id = ?", (row["shift_id"],)))
        if shift is None or shift["deleted_at"] is not None:
            raise ApiError(409, i18n.t("err.trash_order_shift_missing"))
        platform = db.one(conn.execute("SELECT deleted_at FROM platforms WHERE id = ?", (row["platform_id"],)))
        if platform is None or platform["deleted_at"] is not None:
            raise ApiError(409, i18n.t("err.trash_order_platform_missing"))


def restore(conn: sqlite3.Connection, *, actor: dict | None, entity: str, entity_id: int, ip: str = "") -> dict:
    row = _get_deleted_row(conn, entity, entity_id)
    _check_restore_conflicts(conn, entity, row)

    table = _TABLES[entity]
    with db.tx(conn):
        conn.execute(
            f"UPDATE {table} SET deleted_at = NULL, updated_at = ? WHERE id = ?",
            (utc_now_iso(), entity_id),
        )

    audit.record(conn, actor=actor, action="trash.restore", entity_type=entity, entity_id=entity_id,
                 before=dict(row), ip=ip)
    return {"restored": True, "entity": entity, "id": entity_id}


def _blocked(what: list[tuple[str, int]]) -> ApiError:
    parts = "、".join(f"{i18n.t('trash.entity.' + name)}×{count}" for name, count in what if count > 0)
    return ApiError(409, i18n.t("err.trash_purge_blocked", what=parts))


def _check_purge_references(conn: sqlite3.Connection, entity: str, entity_id: int) -> None:
    def count(sql: str) -> int:
        return conn.execute(sql, (entity_id,)).fetchone()["n"]

    if entity == "shift":
        live_orders = count("SELECT COUNT(*) AS n FROM orders WHERE shift_id = ? AND deleted_at IS NULL")
        expense_refs = count("SELECT COUNT(*) AS n FROM expenses WHERE shift_id = ?")
        if live_orders or expense_refs:
            raise _blocked([("order", live_orders), ("expense", expense_refs)])
    elif entity == "platform":
        order_refs = count("SELECT COUNT(*) AS n FROM orders WHERE platform_id = ?")
        card_refs = count("SELECT COUNT(*) AS n FROM cards WHERE platform_id = ?")
        if order_refs or card_refs:
            raise _blocked([("order", order_refs), ("card", card_refs)])
    elif entity == "card":
        order_refs = count("SELECT COUNT(*) AS n FROM orders WHERE card_id = ?")
        if order_refs:
            raise _blocked([("order", order_refs)])
    elif entity == "card_type":
        card_refs = count("SELECT COUNT(*) AS n FROM cards WHERE card_type_id = ?")
        if card_refs:
            raise _blocked([("card", card_refs)])
    elif entity == "discount_tier":
        card_refs = count("SELECT COUNT(*) AS n FROM cards WHERE discount_tier_id = ?")
        if card_refs:
            raise _blocked([("card", card_refs)])
    elif entity == "expense_category":
        expense_refs = count("SELECT COUNT(*) AS n FROM expenses WHERE category_id = ?")
        if expense_refs:
            raise _blocked([("expense", expense_refs)])


def purge(conn: sqlite3.Connection, *, actor: dict | None, entity: str, entity_id: int,
          confirm: bool, ip: str = "") -> dict:
    if not confirm:
        raise ApiError(400, i18n.t("err.confirm_required"))
    row = _get_deleted_row(conn, entity, entity_id)
    _check_purge_references(conn, entity, entity_id)

    table = _TABLES[entity]
    deleted_children = 0
    with db.tx(conn):
        if entity == "shift":
            # Orders of a deleted shift are all soft-deleted (delete cascade),
            # so they go away with their shift.
            cursor = conn.execute("DELETE FROM orders WHERE shift_id = ?", (entity_id,))
            deleted_children = cursor.rowcount if cursor.rowcount and cursor.rowcount > 0 else 0
        conn.execute(f"DELETE FROM {table} WHERE id = ?", (entity_id,))

    audit.record(conn, actor=actor, action="trash.purge", entity_type=entity, entity_id=entity_id,
                 before=dict(row), after={"deleted_children": deleted_children} if deleted_children else None, ip=ip)
    return {"purged": True, "entity": entity, "id": entity_id, "deleted_children": deleted_children}
