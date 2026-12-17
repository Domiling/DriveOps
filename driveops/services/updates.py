"""版本更新检查：向配置的更新源（默认 GitHub Releases API）查询最新版本。

约定：
- 不引入任何 HTTP 依赖，使用标准库 urllib；
- 无内置定时任务——仅在用户点击「检查更新」时发起；
- 网络失败向上抛 OSError/ValueError，由 API 层转换为带文案的 502。
"""

from __future__ import annotations

import json
import urllib.request
from pathlib import Path

from ..config import Config
from ..version import __version__

RELEASE_TIMEOUT_SECONDS = 10
DOWNLOAD_TIMEOUT_SECONDS = 60
DOWNLOAD_CHUNK_SIZE = 64 * 1024
MAX_ASSET_BYTES = 100 * 1024 * 1024
UPGRADE_ASSET_CANDIDATES = ("driveops-{version}.zip", "driveops.zip")


def _headers() -> dict[str, str]:
    return {
        "User-Agent": f"DriveOps/{__version__}",
        "Accept": "application/vnd.github+json",
    }


def _normalize_assets(payload: dict) -> list[dict]:
    """把 GitHub Release 的 assets 规范为仅含所需字段的列表。"""
    raw_assets = payload.get("assets")
    if not isinstance(raw_assets, list):
        return []
    assets: list[dict] = []
    for item in raw_assets:
        if not isinstance(item, dict):
            continue
        url = item.get("browser_download_url")
        if not isinstance(url, str) or not url:
            continue
        assets.append({
            "name": str(item.get("name") or ""),
            "url": url,
            "digest": str(item.get("digest") or ""),
            "size": item.get("size") if isinstance(item.get("size"), int) else None,
        })
    return assets


def fetch_latest_release(url: str, *, timeout: int = RELEASE_TIMEOUT_SECONDS) -> dict:
    """请求更新源并取出最新 release 的关键字段；任何失败向上抛异常。"""
    request = urllib.request.Request(url, headers=_headers())
    with urllib.request.urlopen(request, timeout=timeout) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    if not isinstance(payload, dict) or not payload.get("tag_name"):
        raise ValueError("unexpected release payload")
    return {
        "tag_name": str(payload["tag_name"]),
        "html_url": str(payload.get("html_url") or ""),
        "published_at": str(payload.get("published_at") or ""),
        "assets": _normalize_assets(payload),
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


def pick_release_asset(release: dict, version: str) -> dict:
    """从发布资产中按约定命名挑选升级包：优先版本化 zip，其次固定名 zip。"""
    assets = release.get("assets") or []
    by_name = {str(a.get("name") or "").lower(): a for a in assets if isinstance(a, dict)}
    for pattern in UPGRADE_ASSET_CANDIDATES:
        name = pattern.format(version=version).lower()
        if name in by_name:
            return by_name[name]
    raise ValueError("release asset missing")


def fetch_text(url: str, *, timeout: int = RELEASE_TIMEOUT_SECONDS) -> str:
    """下载小体积文本资产（如 .sha256 校验文件）。"""
    request = urllib.request.Request(url, headers=_headers())
    with urllib.request.urlopen(request, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


def download_file(
    url: str,
    dest_path: str,
    *,
    timeout: int = DOWNLOAD_TIMEOUT_SECONDS,
    max_bytes: int = MAX_ASSET_BYTES,
    progress_cb=None,
) -> int:
    """流式下载升级包到本地文件；按 Content-Length 回报进度，超限立即中止。"""
    request = urllib.request.Request(url, headers=_headers())
    downloaded = 0
    with urllib.request.urlopen(request, timeout=timeout) as resp, open(dest_path, "wb") as fh:
        length_raw = resp.headers.get("Content-Length") or ""
        try:
            total = int(length_raw)
        except (TypeError, ValueError):
            total = 0
        if total > max_bytes:
            raise ValueError("asset too large")
        while True:
            chunk = resp.read(DOWNLOAD_CHUNK_SIZE)
            if not chunk:
                break
            downloaded += len(chunk)
            if downloaded > max_bytes:
                raise ValueError("asset too large")
            fh.write(chunk)
            if progress_cb is not None:
                progress_cb(downloaded, total)
        if total > 0 and downloaded != total:
            raise ValueError("incomplete download")
    return downloaded


def _source_deployed() -> bool:
    """程序目录是否为 git 源码部署（决定升级提示，不改变升级流程）。"""
    return (Path(__file__).resolve().parents[2] / ".git").is_dir()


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
            "source_deployed": _source_deployed(),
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
        "source_deployed": _source_deployed(),
    }
