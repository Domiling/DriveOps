"""Platform dictionary endpoints."""

from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict

from ..services import platforms
from .deps import get_db, require_user
from .response import ok

router = APIRouter(prefix="/api/v1/platforms", tags=["platforms"])


class PlatformIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    alias: str = ""
    commission_rate: str | float | None = None
    enabled: bool = True
    sort_order: int = 0
    remark: str = ""


class PlatformPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = None
    alias: str | None = None
    commission_rate: str | float | None = None
    enabled: bool | None = None
    sort_order: int | None = None
    remark: str | None = None


@router.get("")
def list_platforms(
    conn: sqlite3.Connection = Depends(get_db),
    _user: dict = Depends(require_user),
    kw: str | None = Query(default=None, max_length=64),
    include_disabled: bool = Query(default=False),
    limit: int = Query(default=20, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict:
    return ok(platforms.list_platforms(conn, kw=kw, include_disabled=include_disabled,
                                       limit=limit, offset=offset))


@router.get("/{platform_id}")
def get_platform(
    platform_id: int,
    conn: sqlite3.Connection = Depends(get_db),
    _user: dict = Depends(require_user),
) -> dict:
    return ok(platforms.get(conn, platform_id))


@router.post("")
def create_platform(
    payload: PlatformIn,
    request: Request,
    conn: sqlite3.Connection = Depends(get_db),
    user: dict = Depends(require_user),
) -> dict:
    data = payload.model_dump()
    return ok(platforms.create(conn, actor=user, data=data, ip=request.client.host if request.client else ""))


@router.patch("/{platform_id}")
def update_platform(
    platform_id: int,
    payload: PlatformPatch,
    request: Request,
    conn: sqlite3.Connection = Depends(get_db),
    user: dict = Depends(require_user),
) -> dict:
    fields = payload.model_dump(exclude_unset=True)
    return ok(platforms.update(conn, actor=user, platform_id=platform_id, fields=fields,
                               ip=request.client.host if request.client else ""))


@router.delete("/{platform_id}")
def delete_platform(
    platform_id: int,
    request: Request,
    conn: sqlite3.Connection = Depends(get_db),
    user: dict = Depends(require_user),
    confirm: bool = Query(default=False),
) -> dict:
    return ok(platforms.delete(conn, actor=user, platform_id=platform_id, confirm=confirm,
                               ip=request.client.host if request.client else ""))
