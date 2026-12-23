"""支出与支出类别端点。"""

from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict

from ..services import expense_categories, expenses
from .deps import get_db, require_user, require_write
from .response import ok

router = APIRouter(prefix="/api/v1/expenses", tags=["expenses"])
categories_router = APIRouter(prefix="/api/v1/expense-categories", tags=["expenses"])


class ExpenseIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    category_id: int
    occurred_date: str
    amount: str | float | int
    shift_date: str | None = None
    note: str = ""


class ExpensePatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    category_id: int | None = None
    occurred_date: str | None = None
    amount: str | float | int | None = None
    shift_date: str | None = None
    note: str | None = None


class ExpenseCategoryIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    enabled: bool = True
    sort_order: int = 0
    remark: str = ""


class ExpenseCategoryPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = None
    enabled: bool | None = None
    sort_order: int | None = None
    remark: str | None = None


@router.get("")
def list_expenses(
    conn: sqlite3.Connection = Depends(get_db),
    _user: dict = Depends(require_user),
    date_from: str | None = Query(default=None),
    date_to: str | None = Query(default=None),
    shift_date: str | None = Query(default=None),
    category: int | None = Query(default=None),
    uncategorized: bool = Query(default=False),
    kw: str | None = Query(default=None, max_length=64),
    sort: str = Query(default="date", pattern="^(date|amount)$"),
    direction: str = Query(default="desc", pattern="^(asc|desc)$"),
    limit: int = Query(default=20, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict:
    return ok(expenses.list_expenses(conn, date_from=date_from, date_to=date_to, shift_date=shift_date,
                                     category_id=category, uncategorized=uncategorized,
                                     kw=kw, sort=sort, direction=direction,
                                     limit=limit, offset=offset))


@router.get("/{expense_id}")
def get_expense(
    expense_id: int,
    conn: sqlite3.Connection = Depends(get_db),
    _user: dict = Depends(require_user),
) -> dict:
    return ok(expenses.get(conn, expense_id))


@router.post("")
def create_expense(
    payload: ExpenseIn,
    request: Request,
    conn: sqlite3.Connection = Depends(get_db),
    user: dict = Depends(require_write),
) -> dict:
    return ok(expenses.create(conn, actor=user, cfg=request.app.state.config,
                              data=payload.model_dump(),
                              ip=request.client.host if request.client else ""))


@router.patch("/{expense_id}")
def update_expense(
    expense_id: int,
    payload: ExpensePatch,
    request: Request,
    conn: sqlite3.Connection = Depends(get_db),
    user: dict = Depends(require_write),
) -> dict:
    fields = payload.model_dump(exclude_unset=True)
    return ok(expenses.update(conn, actor=user, cfg=request.app.state.config, expense_id=expense_id,
                              fields=fields, ip=request.client.host if request.client else ""))


@router.delete("/{expense_id}")
def delete_expense(
    expense_id: int,
    request: Request,
    conn: sqlite3.Connection = Depends(get_db),
    user: dict = Depends(require_write),
    confirm: bool = Query(default=False),
) -> dict:
    return ok(expenses.delete(conn, actor=user, expense_id=expense_id, confirm=confirm,
                              ip=request.client.host if request.client else ""))


@categories_router.get("")
def list_expense_categories(
    conn: sqlite3.Connection = Depends(get_db),
    _user: dict = Depends(require_user),
    kw: str | None = Query(default=None, max_length=64),
    include_disabled: bool = Query(default=False),
    limit: int = Query(default=20, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict:
    return ok(expense_categories.list_categories(conn, kw=kw, include_disabled=include_disabled,
                                                 limit=limit, offset=offset))


@categories_router.get("/{category_id}")
def get_expense_category(
    category_id: int,
    conn: sqlite3.Connection = Depends(get_db),
    _user: dict = Depends(require_user),
) -> dict:
    return ok(expense_categories.get(conn, category_id))


@categories_router.post("")
def create_expense_category(
    payload: ExpenseCategoryIn,
    request: Request,
    conn: sqlite3.Connection = Depends(get_db),
    user: dict = Depends(require_write),
) -> dict:
    return ok(expense_categories.create(conn, actor=user, data=payload.model_dump(),
                                        ip=request.client.host if request.client else ""))


@categories_router.patch("/{category_id}")
def update_expense_category(
    category_id: int,
    payload: ExpenseCategoryPatch,
    request: Request,
    conn: sqlite3.Connection = Depends(get_db),
    user: dict = Depends(require_write),
) -> dict:
    fields = payload.model_dump(exclude_unset=True)
    return ok(expense_categories.update(conn, actor=user, category_id=category_id, fields=fields,
                                        ip=request.client.host if request.client else ""))


@categories_router.delete("/{category_id}")
def delete_expense_category(
    category_id: int,
    request: Request,
    conn: sqlite3.Connection = Depends(get_db),
    user: dict = Depends(require_write),
    confirm: bool = Query(default=False),
) -> dict:
    return ok(expense_categories.delete(conn, actor=user, category_id=category_id, confirm=confirm,
                                        ip=request.client.host if request.client else ""))
