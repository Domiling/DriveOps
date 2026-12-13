"""版本更新检查：向配置的更新源（默认 GitHub Releases API）查询最新版本。

约定：
- 不引入任何 HTTP 依赖，使用标准库 urllib；
- 无内置定时任务——仅在用户点击「检查更新」时发起；
- 网络失败向上抛 OSError/ValueError，由 API 层转换为带文案的 502。
"""

from __future__ import annotations

import json
import urllib.request

from ..config import Config
from ..version import __version__

RELEASE_TIMEOUT_SECONDS = 10


def fetch_latest_release(url: str, *, timeout: int = RELEASE_TIMEOUT_SECONDS) -> dict:
    """请求更新源并取出最新 release 的关键字段；任何失败向上抛异常。"""
    request = urllib.request.Request(url, headers={
        "User-Agent": f"DriveOps/{__version__}",
        "Accept": "application/vnd.github+json",
    })
    with urllib.request.urlopen(request, timeout=timeout) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    if not isinstance(payload, dict) or not payload.get("tag_name"):
        raise ValueError("unexpected release payload")
    return {
        "tag_name": str(payload["tag_name"]),
        "html_url": str(payload.get("html_url") or ""),
        "published_at": str(payload.get("published_at") or ""),
    }


def normalize_tag(tag: str) -> str:
    """去掉版本号惯用的 v/V 前缀（仅当前缀后是数字时）。"""
    if len(tag) > 1 and tag[0] in ("v", "V") and tag[1].isdigit():
        return tag[1:]
    return tag


def compare_versions(current: str, latest: str) -> int:
    """按数字段比较两个版本号；无法解析的段按 0 处理。返回 -1/0/1。"""
    def parts(version: str) -> list[int]:
        out: list[int] = []
        for piece in version.strip().split("."):
            digits = "".join(ch for ch in piece if ch.isdigit())
            out.append(int(digits) if digits else 0)
        return out

    a, b = parts(current), parts(latest)
    length = max(len(a), len(b))
    a += [0] * (length - len(a))
    b += [0] * (length - len(b))
    return (a > b) - (a < b)


def check(cfg: Config) -> dict:
    """执行一次更新检查。更新源为空表示已禁用，返回未检查状态。"""
    if not cfg.update_url:
        return {
            "current": __version__,
            "checked": False,
            "disabled": True,
            "update_available": False,
            "latest": None,
            "release_url": None,
            "published_at": None,
        }
    release = fetch_latest_release(cfg.update_url)
    latest = normalize_tag(release["tag_name"])
    return {
        "current": __version__,
        "checked": True,
        "disabled": False,
        "update_available": compare_versions(__version__, latest) < 0,
        "latest": latest,
        "release_url": release["html_url"],
        "published_at": release["published_at"],
    }
