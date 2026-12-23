"""订单端点，含结算（回填实收金额 received_amount）。"""

from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict

from ..services import orders
from .deps import get_db, require_user, require_write
from .response import ok

router = APIRouter(prefix="/api/v1/orders", tags=["orders"])


class OrderIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    shift_id: int | None = None
    shift_date: str | None = None
    platform_id: int
    card_id: int | None = None
    accepted_time: str
    completed_time: str | None = None
    amount: str | float
    received_amount: str | float | None = None
    rebate_amount: str | float | None = None
    platform_fee_amount: str | float | None = None
    note: str = ""
    confirm_duplicate: bool = False


class BatchItemIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    platform_id: int
    card_id: int | None = None
    accepted_time: str
    completed_time: str | None = None
    amount: str | float
    received_amount: str | float | None = None
    rebate_amount: str | float | None = None
    platform_fee_amount: str | float | None = None
    note: str = ""
    confirm_duplicate: bool = False


class OrderBatchIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    shift_date: str
    items: list[BatchItemIn]


class OrderPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    shift_id: int | None = None
    shift_date: str | None = None
    platform_id: int | None = None
    card_id: int | None = None
    accepted_time: str | None = None
    completed_time: str | None = None
    amount: str | float | None = None
    received_amount: str | float | None = None
    rebate_amount: str | float | None = None
    platform_fee_amount: str | float | None = None
    note: str | None = None
    confirm_duplicate: bool = False


class SettleIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    received_amount: str | float


@router.get("")
def list_orders(
    conn: sqlite3.Connection = Depends(get_db),
    _user: dict = Depends(require_user),
    date_from: str | None = Query(default=None),
    date_to: str | None = Query(default=None),
    platform: int | None = Query(default=None),
    kw: str | None = Query(default=None, max_length=64),
    status: str | None = Query(default=None),
    shift_id: int | None = Query(default=None),
    shift_date: str | None = Query(default=None),
    hour: int | None = Query(default=None, ge=0, le=23),
    sort: str = Query(default="shift_date", pattern="^(shift_date|accepted|amount)$"),
    direction: str = Query(default="desc", pattern="^(asc|desc)$"),
    limit: int = Query(default=20, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict:
    return ok(orders.list_orders(
        conn,
        date_from=date_from, date_to=date_to, platform_id=platform, kw=kw, status=status,
        shift_id=shift_id, shift_date=shift_date, hour=hour,
        sort=sort, direction=direction, limit=limit, offset=offset,
    ))


@router.get("/{order_id}")
def get_order(
    order_id: int,
    conn: sqlite3.Connection = Depends(get_db),
    _user: dict = Depends(require_user),
) -> dict:
    return ok(orders.get(conn, order_id))


@router.post("")
def create_order(
    payload: OrderIn,
    request: Request,
    conn: sqlite3.Connection = Depends(get_db),
    user: dict = Depends(require_write),
) -> dict:
    return ok(orders.create(conn, actor=user, cfg=request.app.state.config,
                            data=payload.model_dump(), ip=request.client.host if request.client else ""))


@router.post("/batch")
def create_orders_batch(
    payload: OrderBatchIn,
    request: Request,
    conn: sqlite3.Connection = Depends(get_db),
    user: dict = Depends(require_write),
) -> dict:
    """整班批量录入：为一个班次原子性地创建多条订单。"""
    return ok(orders.create_batch(
        conn, actor=user, cfg=request.app.state.config,
        shift_date=payload.shift_date, items=[item.model_dump() for item in payload.items],
        ip=request.client.host if request.client else "",
    ))


@router.patch("/{order_id}")
def update_order(
    order_id: int,
    payload: OrderPatch,
    request: Request,
    conn: sqlite3.Connection = Depends(get_db),
    user: dict = Depends(require_write),
) -> dict:
    fields = payload.model_dump(exclude_unset=True)
    return ok(orders.update(conn, actor=user, cfg=request.app.state.config, order_id=order_id,
                            fields=fields, ip=request.client.host if request.client else ""))


@router.post("/{order_id}/settle")
def settle_order(
    order_id: int,
    payload: SettleIn,
    request: Request,
    conn: sqlite3.Connection = Depends(get_db),
    user: dict = Depends(require_write),
) -> dict:
    return ok(orders.settle(conn, actor=user, cfg=request.app.state.config, order_id=order_id,
                            received_amount=payload.received_amount,
                            ip=request.client.host if request.client else ""))


@router.delete("/{order_id}")
def delete_order(
    order_id: int,
    request: Request,
    conn: sqlite3.Connection = Depends(get_db),
    user: dict = Depends(require_write),
    confirm: bool = Query(default=False),
) -> dict:
    return ok(orders.delete(conn, actor=user, order_id=order_id, confirm=confirm,
                            ip=request.client.host if request.client else ""))
