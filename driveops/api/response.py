"""统一的 API 响应包辅助函数。

每个 /api/v1 响应必然是以下二者之一：
    {"ok": true,  "data": ...}
    {"ok": false, "error": "...", "code": <http 状态码>}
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
