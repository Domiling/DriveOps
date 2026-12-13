"""安全原语：密码哈希（scrypt）、会话、CSRF、令牌。"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets

from . import i18n
from .errors import ApiError

SCRYPT_N = 2**14
SCRYPT_R = 8
SCRYPT_P = 1
DKLEN = 32

PASSWORD_MIN = 8
PASSWORD_MAX = 128


def hash_password(password: str) -> str:
    """用 scrypt 哈希密码；参数内嵌在结果字符串中。"""
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P, dklen=DKLEN)
    return "scrypt${}${}${}${}${}".format(
        SCRYPT_N, SCRYPT_R, SCRYPT_P,
        base64.b64encode(salt).decode("ascii"),
        base64.b64encode(dk).decode("ascii"),
    )


def verify_password(password: str, stored: str) -> bool:
    """常数时间校验；格式不合法的哈希一律失败。"""
    try:
        algo, n, r, p, salt_b64, dk_b64 = stored.split("$")
        if algo != "scrypt":
            return False
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(dk_b64)
        candidate = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=int(n), r=int(r), p=int(p), dklen=len(expected))
        return hmac.compare_digest(candidate, expected)
    except (ValueError, TypeError):
        return False


def validate_password_strength(password: object) -> str:
    if not isinstance(password, str) or not (PASSWORD_MIN <= len(password) <= PASSWORD_MAX):
        raise ApiError(400, i18n.t("err.password_strength"))
    return password


def new_session_id() -> str:
    return secrets.token_urlsafe(32)


def hash_token(value: str) -> str:
    """对 session id / API 令牌使用 SHA-256；绝不存明文。"""
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def new_csrf_token() -> str:
    return secrets.token_urlsafe(24)


def constant_time_equals(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


def new_api_token() -> tuple[str, str, str]:
    """返回（明文、哈希、展示前缀）。只有哈希会持久化。"""
    raw = "do_" + secrets.token_urlsafe(24)
    return raw, hash_token(raw), raw[:8]
