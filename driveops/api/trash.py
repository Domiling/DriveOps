"""Trash endpoints: aggregated soft-deleted feed, restore, purge."""

from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Depends, Query, Request

from ..services import trash
from .deps import get_db, require_user
from .response import ok

router = APIRouter(prefix="/api/v1/trash", tags=["trash"])


@router.get("")
def list_trash(
    conn: sqlite3.Connection = Depends(get_db),
    _user: dict = Depends(require_user),
    entity: str | None = Query(default=None),
    kw: str | None = Query(default=None, max_length=64),
    limit: int = Query(default=20, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict:
    return ok(trash.list_deleted(conn, entity=entity, kw=kw, limit=limit, offset=offset))


@router.post("/{entity}/{entity_id}/restore")
def restore_trash_item(
    entity: str,
    entity_id: int,
    request: Request,
    conn: sqlite3.Connection = Depends(get_db),
    user: dict = Depends(require_user),
) -> dict:
    return ok(trash.restore(conn, actor=user, entity=entity, entity_id=entity_id,
                            ip=request.client.host if request.client else ""))


@router.delete("/{entity}/{entity_id}")
def purge_trash_item(
    entity: str,
    entity_id: int,
    request: Request,
    conn: sqlite3.Connection = Depends(get_db),
    user: dict = Depends(require_user),
    confirm: bool = Query(default=False),
) -> dict:
    return ok(trash.purge(conn, actor=user, entity=entity, entity_id=entity_id, confirm=confirm,
                          ip=request.client.host if request.client else ""))
