"""API token 端点：列表、创建（明文仅展示一次）、吊销、删除。创建时可选
scope（'read' 仅读 / 'write' 可写，默认 'read'）。"""

from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict

from ..services import tokens
from .deps import get_db, require_user, require_write
from .response import ok

router = APIRouter(prefix="/api/v1/tokens", tags=["tokens"])


class TokenIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    scope: str = "read"


@router.get("")
def list_tokens(
    conn: sqlite3.Connection = Depends(get_db),
    _user: dict = Depends(require_user),
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict:
    return ok(tokens.list_tokens(conn, limit=limit, offset=offset))


@router.post("")
def create_token(
    payload: TokenIn,
    request: Request,
    conn: sqlite3.Connection = Depends(get_db),
    user: dict = Depends(require_write),
) -> dict:
    return ok(tokens.create(conn, actor=user, data=payload.model_dump(),
                            ip=request.client.host if request.client else ""))


@router.post("/{token_id}/revoke")
def revoke_token(
    token_id: int,
    request: Request,
    conn: sqlite3.Connection = Depends(get_db),
    user: dict = Depends(require_write),
) -> dict:
    return ok(tokens.revoke(conn, actor=user, token_id=token_id,
                            ip=request.client.host if request.client else ""))


@router.delete("/{token_id}")
def delete_token(
    token_id: int,
    request: Request,
    conn: sqlite3.Connection = Depends(get_db),
    user: dict = Depends(require_write),
    confirm: bool = Query(default=False),
) -> dict:
    return ok(tokens.delete(conn, actor=user, token_id=token_id, confirm=confirm,
                            ip=request.client.host if request.client else ""))
