"""Audit log endpoints (read-only)."""

from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Depends, Query

from ..services import auditlog
from .deps import get_db, require_user
from .response import ok

router = APIRouter(prefix="/api/v1/audit", tags=["audit"])


@router.get("")
def list_audit(
    conn: sqlite3.Connection = Depends(get_db),
    _user: dict = Depends(require_user),
    action: str | None = Query(default=None, max_length=64),
    username: str | None = Query(default=None, max_length=64),
    date_from: str | None = Query(default=None),
    date_to: str | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict:
    return ok(auditlog.list_events(conn, action=action, username=username,
                                   date_from=date_from, date_to=date_to,
                                   limit=limit, offset=offset))
