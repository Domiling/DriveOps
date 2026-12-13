"""集中式异常类型，映射到统一的 API 响应包。"""

from __future__ import annotations


class ApiError(Exception):
    """业务错误，携带 HTTP 状态码与本地化后的消息。

    由全局处理器渲染为：
        {"ok": false, "error": <message>, "code": <status_code>}
    """

    def __init__(self, status_code: int = 400, message: str = ""):
        self.status_code = status_code
        self.message = message or "error"
        super().__init__(self.message)
