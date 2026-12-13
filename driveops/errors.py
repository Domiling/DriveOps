"""Centralized exception types mapped to the uniform API envelope."""

from __future__ import annotations


class ApiError(Exception):
    """Business error carrying an HTTP status and a localized message.

    Rendered by the global handler as:
        {"ok": false, "error": <message>, "code": <status_code>}
    """

    def __init__(self, status_code: int = 400, message: str = ""):
        self.status_code = status_code
        self.message = message or "error"
        super().__init__(self.message)
