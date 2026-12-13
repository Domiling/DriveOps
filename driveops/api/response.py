"""Uniform API envelope helpers.

Every /api/v1 response is exactly one of:
    {"ok": true,  "data": ...}
    {"ok": false, "error": "...", "code": <http status>}
"""

from __future__ import annotations

from fastapi.responses import JSONResponse

from .. import i18n
from ..errors import ApiError


def ok(data=None) -> JSONResponse:
    return JSONResponse({"ok": True, "data": data})


def error_response(status_code: int, message: str) -> JSONResponse:
    return JSONResponse({"ok": False, "error": message, "code": status_code}, status_code=status_code)


def server_error_response() -> JSONResponse:
    return error_response(500, i18n.t("err.server"))


def not_found_response() -> JSONResponse:
    return error_response(404, i18n.t("err.not_found"))


def api_error_response(exc: ApiError) -> JSONResponse:
    return error_response(exc.status_code, exc.message)
