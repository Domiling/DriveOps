"""Card management endpoints: cards, card types, discount tiers."""

from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict

from ..services import card_types, cards, discount_tiers
from .deps import get_db, require_user
from .response import ok

router = APIRouter(prefix="/api/v1/cards", tags=["cards"])
types_router = APIRouter(prefix="/api/v1/card-types", tags=["cards"])
tiers_router = APIRouter(prefix="/api/v1/discount-tiers", tags=["cards"])


class CardIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    platform_id: int
    card_type_id: int | None = None
    discount_tier_id: int | None = None
    purchased_date: str
    expires_date: str
    cost: str | float | int | None = None
    usage_limit: int | None = None
    note: str = ""


class CardPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    platform_id: int | None = None
    card_type_id: int | None = None
    discount_tier_id: int | None = None
    purchased_date: str | None = None
    expires_date: str | None = None
    cost: str | float | int | None = None
    usage_limit: int | None = None
    note: str | None = None


class CardTypeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    enabled: bool = True
    sort_order: int = 0
    remark: str = ""


class CardTypePatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = None
    enabled: bool | None = None
    sort_order: int | None = None
    remark: str | None = None


class DiscountTierIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    rate: str | float | None = None
    enabled: bool = True
    sort_order: int = 0
    remark: str = ""


class DiscountTierPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = None
    rate: str | float | None = None
    enabled: bool | None = None
    sort_order: int | None = None
    remark: str | None = None


@router.get("")
def list_cards(
    request: Request,
    conn: sqlite3.Connection = Depends(get_db),
    _user: dict = Depends(require_user),
    platform: int | None = Query(default=None),
    card_type: int | None = Query(default=None),
    status: str | None = Query(default=None),
    kw: str | None = Query(default=None, max_length=64),
    limit: int = Query(default=20, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict:
    cfg = request.app.state.config
    return ok(cards.list_cards(conn, today=cfg.today_local(), platform_id=platform,
                               card_type_id=card_type, status=status, kw=kw, limit=limit, offset=offset))


@router.get("/{card_id}")
def get_card(
    card_id: int,
    conn: sqlite3.Connection = Depends(get_db),
    _user: dict = Depends(require_user),
) -> dict:
    return ok(cards.get(conn, card_id))


@router.post("")
def create_card(
    payload: CardIn,
    request: Request,
    conn: sqlite3.Connection = Depends(get_db),
    user: dict = Depends(require_user),
) -> dict:
    return ok(cards.create(conn, actor=user, data=payload.model_dump(),
                           ip=request.client.host if request.client else ""))


@router.patch("/{card_id}")
def update_card(
    card_id: int,
    payload: CardPatch,
    request: Request,
    conn: sqlite3.Connection = Depends(get_db),
    user: dict = Depends(require_user),
) -> dict:
    fields = payload.model_dump(exclude_unset=True)
    return ok(cards.update(conn, actor=user, card_id=card_id, fields=fields,
                           ip=request.client.host if request.client else ""))


@router.delete("/{card_id}")
def delete_card(
    card_id: int,
    request: Request,
    conn: sqlite3.Connection = Depends(get_db),
    user: dict = Depends(require_user),
    confirm: bool = Query(default=False),
) -> dict:
    return ok(cards.delete(conn, actor=user, card_id=card_id, confirm=confirm,
                           ip=request.client.host if request.client else ""))


@types_router.get("")
def list_card_types(
    conn: sqlite3.Connection = Depends(get_db),
    _user: dict = Depends(require_user),
    kw: str | None = Query(default=None, max_length=64),
    include_disabled: bool = Query(default=False),
    limit: int = Query(default=20, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict:
    return ok(card_types.list_card_types(conn, kw=kw, include_disabled=include_disabled,
                                         limit=limit, offset=offset))


@types_router.get("/{card_type_id}")
def get_card_type(
    card_type_id: int,
    conn: sqlite3.Connection = Depends(get_db),
    _user: dict = Depends(require_user),
) -> dict:
    return ok(card_types.get(conn, card_type_id))


@types_router.post("")
def create_card_type(
    payload: CardTypeIn,
    request: Request,
    conn: sqlite3.Connection = Depends(get_db),
    user: dict = Depends(require_user),
) -> dict:
    return ok(card_types.create(conn, actor=user, data=payload.model_dump(),
                                ip=request.client.host if request.client else ""))


@types_router.patch("/{card_type_id}")
def update_card_type(
    card_type_id: int,
    payload: CardTypePatch,
    request: Request,
    conn: sqlite3.Connection = Depends(get_db),
    user: dict = Depends(require_user),
) -> dict:
    fields = payload.model_dump(exclude_unset=True)
    return ok(card_types.update(conn, actor=user, card_type_id=card_type_id, fields=fields,
                                ip=request.client.host if request.client else ""))


@types_router.delete("/{card_type_id}")
def delete_card_type(
    card_type_id: int,
    request: Request,
    conn: sqlite3.Connection = Depends(get_db),
    user: dict = Depends(require_user),
    confirm: bool = Query(default=False),
) -> dict:
    return ok(card_types.delete(conn, actor=user, card_type_id=card_type_id, confirm=confirm,
                                ip=request.client.host if request.client else ""))


@tiers_router.get("")
def list_discount_tiers(
    conn: sqlite3.Connection = Depends(get_db),
    _user: dict = Depends(require_user),
    kw: str | None = Query(default=None, max_length=64),
    include_disabled: bool = Query(default=False),
    limit: int = Query(default=20, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict:
    return ok(discount_tiers.list_tiers(conn, kw=kw, include_disabled=include_disabled,
                                        limit=limit, offset=offset))


@tiers_router.get("/{tier_id}")
def get_discount_tier(
    tier_id: int,
    conn: sqlite3.Connection = Depends(get_db),
    _user: dict = Depends(require_user),
) -> dict:
    return ok(discount_tiers.get(conn, tier_id))


@tiers_router.post("")
def create_discount_tier(
    payload: DiscountTierIn,
    request: Request,
    conn: sqlite3.Connection = Depends(get_db),
    user: dict = Depends(require_user),
) -> dict:
    return ok(discount_tiers.create(conn, actor=user, data=payload.model_dump(),
                                    ip=request.client.host if request.client else ""))


@tiers_router.patch("/{tier_id}")
def update_discount_tier(
    tier_id: int,
    payload: DiscountTierPatch,
    request: Request,
    conn: sqlite3.Connection = Depends(get_db),
    user: dict = Depends(require_user),
) -> dict:
    fields = payload.model_dump(exclude_unset=True)
    return ok(discount_tiers.update(conn, actor=user, tier_id=tier_id, fields=fields,
                                    ip=request.client.host if request.client else ""))


@tiers_router.delete("/{tier_id}")
def delete_discount_tier(
    tier_id: int,
    request: Request,
    conn: sqlite3.Connection = Depends(get_db),
    user: dict = Depends(require_user),
    confirm: bool = Query(default=False),
) -> dict:
    return ok(discount_tiers.delete(conn, actor=user, tier_id=tier_id, confirm=confirm,
                                    ip=request.client.host if request.client else ""))
