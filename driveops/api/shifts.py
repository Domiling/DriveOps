"""Shift endpoints. Shifts are addressed by their departure date ({date})."""

from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict

from ..services import shifts
from .deps import get_db, require_user
from .response import ok

router = APIRouter(prefix="/api/v1/shifts", tags=["shifts"])


class ShiftIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    work_date: str
    start_time: str
    end_time: str
    note: str = ""


class ShiftPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    work_date: str | None = None
    start_time: str | None = None
    end_time: str | None = None
    note: str | None = None


@router.get("")
def list_shifts(
    conn: sqlite3.Connection = Depends(get_db),
    _user: dict = Depends(require_user),
    date_from: str | None = Query(default=None),
    date_to: str | None = Query(default=None),
    direction: str = Query(default="desc", pattern="^(asc|desc)$"),
    limit: int = Query(default=20, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict:
    return ok(shifts.list_shifts(conn, date_from=date_from, date_to=date_to,
                                 direction=direction, limit=limit, offset=offset))


@router.get("/{work_date}")
def get_shift(
    work_date: str,
    conn: sqlite3.Connection = Depends(get_db),
    _user: dict = Depends(require_user),
) -> dict:
    return ok(shifts.get_with_stats(conn, work_date))


@router.post("")
def create_shift(
    payload: ShiftIn,
    request: Request,
    conn: sqlite3.Connection = Depends(get_db),
    user: dict = Depends(require_user),
) -> dict:
    return ok(shifts.create(conn, actor=user, data=payload.model_dump(),
                            ip=request.client.host if request.client else ""))


@router.patch("/{work_date}")
def update_shift(
    work_date: str,
    payload: ShiftPatch,
    request: Request,
    conn: sqlite3.Connection = Depends(get_db),
    user: dict = Depends(require_user),
) -> dict:
    fields = payload.model_dump(exclude_unset=True)
    return ok(shifts.update(conn, actor=user, work_date=work_date, fields=fields,
                            ip=request.client.host if request.client else ""))


@router.delete("/{work_date}")
def delete_shift(
    work_date: str,
    request: Request,
    conn: sqlite3.Connection = Depends(get_db),
    user: dict = Depends(require_user),
    confirm: bool = Query(default=False),
) -> dict:
    return ok(shifts.delete(conn, actor=user, work_date=work_date, confirm=confirm,
                            ip=request.client.host if request.client else ""))
