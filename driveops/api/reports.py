"""Report endpoints: monthly settlement, yearly breakdown, efficiency."""

from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Depends, Query, Request

from ..services import reports
from .deps import get_db, require_user
from .response import ok

router = APIRouter(prefix="/api/v1/reports", tags=["reports"])


@router.get("/monthly")
def monthly_report(
    request: Request,
    conn: sqlite3.Connection = Depends(get_db),
    _user: dict = Depends(require_user),
    month: str | None = Query(default=None, description="YYYY-MM; defaults to the current month"),
) -> dict:
    return ok(reports.monthly(conn, request.app.state.config, month))


@router.get("/yearly")
def yearly_report(
    request: Request,
    conn: sqlite3.Connection = Depends(get_db),
    _user: dict = Depends(require_user),
    year: int | None = Query(default=None, description="YYYY; defaults to the current year"),
) -> dict:
    return ok(reports.yearly(conn, request.app.state.config, year))


@router.get("/efficiency")
def efficiency_report(
    request: Request,
    conn: sqlite3.Connection = Depends(get_db),
    _user: dict = Depends(require_user),
    year: int | None = Query(default=None, description="YYYY; defaults to the current year"),
) -> dict:
    return ok(reports.efficiency(conn, request.app.state.config, year))
