#!/usr/bin/env python3
"""DriveOps 发布脚本（纯标准库，无第三方依赖）。

职责与纪律（详见 AGENTS.md「发布流程」与 README「发布流程」）：
- 版本事实源：``driveops/version.py`` 的 ``__version__``，tag 固定 ``v{version}``；
- 发布说明：自动提取 ``CHANGELOG.md`` 中 ``## [X.Y.Z]`` 整节 Markdown，杜绝空白正文；
- 发布包：只收 ``driveops/`` 下允许的代码/资源文件，固定排序与时间戳实现可重复打包，
  附带 ``.sha256`` 文件，并在本地按在线升级解压器的同样规则自检；
- 默认 dry-run（只本地检查与打包，零网络写入）；``--publish`` 才推送分支与附注 tag、
  以「草稿态建 Release -> 传齐双附件 -> 转公开」的顺序发布，最后公网下载复核哈希。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from datetime import date
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

VERSION_RE = re.compile(r"""^__version__\s*=\s*["']([^"']+)["']""", re.MULTILINE)
SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+$")
UNRELEASED_RE = re.compile(r"^##\s+\[Unreleased\]\s*$", re.MULTILINE)
SECTION_HEADING_RE = re.compile(r"^##\s+\[(\d+\.\d+\.\d+)\](?:\s+-\s+(\d{4}-\d{2}-\d{2}))?\s*$", re.MULTILINE)
TAG_RE = re.compile(r"^v(\d+\.\d+\.\d+)$")

# 发布包允许的包内文件后缀（代码、模板、迁移 SQL 与静态资源），拦截临时/备份垃圾文件。
ALLOWED_SUFFIXES = {
    ".py", ".sql", ".html", ".css", ".js", ".png",
    ".jpg", ".jpeg", ".svg", ".ico", ".webp", ".gif",
    ".woff", ".woff2",
}
FIXED_ZIP_DATETIME = (1980, 1, 1, 0, 0, 0)
EXTRACTED_MAX_BYTES = 200 * 1024 * 1024
API_TIMEOUT = 60
DOWNLOAD_TIMEOUT = 120


class ReleaseError(Exception):
    """发布流程中可预期的前置检查或远端操作错误。"""


def _redact(text: str) -> str:
    """脱敏可能嵌入 URL 的用户名令牌，避免错误信息泄露凭证。"""
    return re.sub(r"(https?://)[^@/\s]+@", r"\1***@", text or "")


def run_cmd(
    args: list[str],
    *,
    cwd: Path | None = None,
    input_text: str | None = None,
    extra_env: dict[str, str] | None = None,
    timeout: int = 300,
) -> subprocess.CompletedProcess:
    """执行外部命令，失败时抛出脱敏后的 ReleaseError。"""
    env = os.environ.copy()
    if extra_env:
        env.update(extra_env)
    work_dir = cwd if cwd is not None else REPO_ROOT
    proc = subprocess.run(
        args, cwd=str(work_dir), input=input_text, text=True,
        capture_output=True, timeout=timeout, env=env,
    )
    if proc.returncode != 0:
        detail = _redact((proc.stderr or proc.stdout or "").strip())
        raise ReleaseError(f"命令执行失败（{' '.join(args[:4])}）：{detail[:600]}")
    return proc


def read_project_version(version_file: Path) -> str:
    """从 driveops/version.py 提取并校验语义化版本号。"""
    text = version_file.read_text(encoding="utf-8")
    m = VERSION_RE.search(text)
    if not m:
        raise ReleaseError(f"未在 {version_file} 中找到 __version__ 赋值")
    version = m.group(1)
    if not SEMVER_RE.fullmatch(version):
        raise ReleaseError(f"版本号格式非法（应为 X.Y.Z）：{version}")
    return version


def extract_section_body(changelog_text: str, version: str) -> tuple[str, str]:
    """提取 CHANGELOG 中指定版本章节的 Markdown 正文与日期（不含 ## 标题行）。"""
    matches = list(SECTION_HEADING_RE.finditer(changelog_text))
    target = None
    for idx, m in enumerate(matches):
        if m.group(1) == version:
            start = m.end()
            end = matches[idx + 1].start() if idx + 1 < len(matches) else len(changelog_text)
            body = changelog_text[start:end].strip()
            if not body:
                raise ReleaseError(f"CHANGELOG.md 中版本 [{version}] 的章节正文为空，请补充发布说明")
            heading_date = m.group(2)
            return body, heading_date or date.today().isoformat()
    raise ReleaseError(f"CHANGELOG.md 缺少 ## [{version}] - YYYY-MM-DD 章节，禁止无说明发版")


def assert_no_unreleased_content(changelog_text: str) -> None:
    """正式发版前检查 [Unreleased] 段没有遗留未归档条目。"""
    m = UNRELEASED_RE.search(changelog_text)
    if not m:
        return
    following = re.search(r"^##\s+\[", changelog_text[m.end():], re.MULTILINE)
    rest = changelog_text[m.end(): m.end() + following.start()] if following else changelog_text[m.end():]
    if rest.strip():
        raise ReleaseError("CHANGELOG.md 的 [Unreleased] 段仍有内容，请先归入当前版本章节再发布")


def build_release_notes(changelog_text: str, version: str, web_url: str, prev_tag: str | None) -> str:
    """由 CHANGELOG 章节生成 Release 正文：说明 + 日期 + 版本对比链接。"""
    section_md, release_date = extract_section_body(changelog_text, version)
    if prev_tag:
        link_label = "提交对比"
        link_url = f"{web_url}/compare/{prev_tag}...v{version}"
    else:
        link_label = "查看提交"
        link_url = f"{web_url}/commit/v{version}"
    return f"{section_md}\n\n---\n\n发布日期：{release_date} · [{link_label}]({link_url})\n"


def semver_tuple(text: str) -> tuple[int, int, int]:
    """把 X.Y.Z 转为整数元组用于版本比较。"""
    return tuple(int(part) for part in text.split("."))


def collect_package_files(pkg_dir: Path) -> list[Path]:
    """收集 driveops/ 包内文件；忽略 __pycache__/.pyc，遇到意外后缀直接报错。"""
    if not pkg_dir.is_dir():
        raise ReleaseError(f"包目录不存在：{pkg_dir}")
    files: list[Path] = []
    unexpected: list[str] = []
    for p in sorted(pkg_dir.rglob("*")):
        if not p.is_file():
            continue
        if "__pycache__" in p.parts or p.suffix.lower() in (".pyc", ".pyo"):
            continue
        if p.suffix.lower() not in ALLOWED_SUFFIXES:
            unexpected.append(p.relative_to(pkg_dir).as_posix())
            continue
        files.append(p)
    if unexpected:
        raise ReleaseError("包目录含不允许打入发布包的文件后缀：" + "、".join(unexpected[:10]))
    if not files:
        raise ReleaseError("包目录为空，无法打包")
    return sorted(files, key=lambda p: p.relative_to(pkg_dir).as_posix())


def build_package_zip(pkg_dir: Path, out_dir: Path, version: str) -> tuple[Path, Path, int, str]:
    """生成确定性 driveops-<version>.zip 与 .sha256 文件，返回 (zip, sha文件, 文件数, sha256)。"""
    files = collect_package_files(pkg_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    zip_path = out_dir / f"driveops-{version}.zip"
    sha_path = out_dir / f"driveops-{version}.zip.sha256"

    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for p in files:
            arcname = p.relative_to(pkg_dir.parent).as_posix()
            info = zipfile.ZipInfo(arcname, date_time=FIXED_ZIP_DATETIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            # 固定普通文件权限位（0644），避免跨平台权限属性导致可执行/特殊位不一致。
            info.external_attr = 0o100644 << 16
            zf.writestr(info, p.read_bytes(), compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)

    digest = hashlib.sha256(zip_path.read_bytes()).hexdigest()
    sha_path.write_text(f"{digest}  {zip_path.name}\n", encoding="ascii", newline="\n")
    return zip_path, sha_path, len(files), digest


def validate_package_zip(zip_path: Path, expected_version: str) -> None:
    """按 services/upgrade.py 的 _extract_archive 规则在本地预检升级包。"""
    total = 0
    names: list[str] = []
    version_text = ""
    try:
        with zipfile.ZipFile(zip_path) as zf:
            for info in zf.infolist():
                name = info.filename.replace("\\", "/")
                if not name:
                    continue
                parts = [part for part in name.split("/") if part not in ("", ".")]
                if name.startswith("/") or not parts or parts[0] != "driveops" or ".." in parts:
                    raise ReleaseError(f"包内存在非法路径：{name}")
                mode = info.external_attr >> 16
                if mode and stat.S_ISLNK(mode):
                    raise ReleaseError(f"包内不允许包含软链接：{name}")
                if info.is_dir():
                    continue
                total += int(info.file_size or 0)
                if total > EXTRACTED_MAX_BYTES:
                    raise ReleaseError("解压后总大小超出升级器上限")
                rel_path = "/".join(parts)
                names.append(rel_path)
                if rel_path == "driveops/version.py":
                    version_text = zf.read(info).decode("utf-8")
    except zipfile.BadZipFile as exc:
        raise ReleaseError("生成的 zip 文件损坏") from exc

    name_set = set(names)
    if "driveops/app.py" not in name_set or "driveops/version.py" not in name_set:
        raise ReleaseError("包内缺少 driveops/app.py 或 driveops/version.py")
    if not any(n.startswith("driveops/migrations/") and n.endswith(".sql") for n in name_set):
        raise ReleaseError("包内缺少 migrations/*.sql")
    m = VERSION_RE.search(version_text)
    found = m.group(1) if m else ""
    if found != expected_version:
        raise ReleaseError(f"包内 version.py 版本号 ({found}) 与目标版本 ({expected_version}) 不一致")


def parse_github_remote(remote_url: str) -> tuple[str, str, str]:
    """解析 GitHub 远端 URL，返回 (host, owner/repo slug, 网页根 URL)。"""
    url = remote_url.strip()
    patterns = (
        r"^(?:https?|ssh)://(?:[^@/]+@)?([^/]+)/(.+?)(?:\.git)?/?$",
        r"^git@([^:/]+):(.+?)(?:\.git)?$",
    )
    for pat in patterns:
        m = re.match(pat, url)
        if m:
            host, slug = m.group(1).lower(), m.group(2).strip("/")
            slug = re.sub(r"\.git$", "", slug)
            if slug.count("/") == 1 and slug:
                web_url = f"https://{host}/{slug}"
                return host, slug, web_url
    raise ReleaseError(f"无法解析的远端地址（仅支持 GitHub 远端）：{remote_url}")


def api_base_for(host: str) -> tuple[str, str]:
    """返回 (REST API 基地址, 上传基地址)。"""
    if host == "github.com":
        return "https://api.github.com/repos", "https://uploads.github.com/repos"
    return f"https://{host}/api/v3/repos", f"https://{host}/uploads/repos"


def find_previous_tag(current_version: str) -> str | None:
    """在本地已有 v* 标签中找出小于当前版本的最大语义化版本标签。"""
    out = run_cmd(["git", "tag", "--list", "v*"]).stdout
    cur = semver_tuple(current_version)
    candidates: list[tuple[int, int, int, str]] = []
    for line in out.splitlines():
        m = TAG_RE.fullmatch(line.strip())
        if m and semver_tuple(m.group(1)) < cur:
            candidates.append((*semver_tuple(m.group(1)), line.strip()))
    return max(candidates)[3] if candidates else None


def find_test_python() -> str:
    """优先选择仓库 .venv 中的 Python 跑 pytest（避免系统解释器缺依赖）。"""
    candidates = (
        [REPO_ROOT / ".venv" / "Scripts" / "python.exe", REPO_ROOT / ".venv" / "bin" / "python"]
        if sys.platform.startswith("win") else
        [REPO_ROOT / ".venv" / "bin" / "python"]
    )
    for c in candidates:
        if c.is_file():
            return str(c)
    return sys.executable


def resolve_github_token(host: str) -> str:
    """优先读环境变量 GITHUB_TOKEN / GH_TOKEN，其次通过 git credential 获取缓存凭证。"""
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if token:
        return token.strip()
    env = {"GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never"}
    proc = run_cmd(
        ["git", "credential", "fill"],
        input_text=f"protocol=https\nhost={host}\n\n",
        extra_env=env,
        timeout=30,
    )
    creds = dict(line.split("=", 1) for line in proc.stdout.splitlines() if "=" in line)
    token = (creds.get("password") or "").strip()
    if not token:
        raise ReleaseError(f"未获取到 {host} 的推送凭证（可设置 GITHUB_TOKEN 或先 git push 一次缓存凭证）")
    return token


class GitHubClient:
    """GitHub REST API 最小客户端（仅使用标准库 urllib）。"""

    def __init__(self, host: str, slug: str, token: str | None, proxy: str | None) -> None:
        self.api_root, self.upload_root = api_base_for(host)
        self.repo_api = f"{self.api_root}/{slug}"
        self.token = token
        handlers = [urllib.request.ProxyHandler({"http": proxy, "https": proxy})] if proxy else []
        self.opener = urllib.request.build_opener(*handlers)

    def request_json(
        self,
        method: str,
        url: str,
        *,
        payload: dict | None = None,
        raw: bytes | None = None,
        content_type: str = "application/json; charset=utf-8",
        allow_404: bool = False,
    ) -> dict | None:
        headers = {"Accept": "application/vnd.github+json", "User-Agent": f"DriveOps-release/{read_project_version(REPO_ROOT / 'driveops' / 'version.py')}"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        data = raw
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        if data is not None:
            headers["Content-Type"] = content_type
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with self.opener.open(req, timeout=API_TIMEOUT) as resp:
                body = resp.read()
                return json.loads(body.decode("utf-8")) if body else {}
        except urllib.error.HTTPError as exc:
            if allow_404 and exc.code == 404:
                return None
            body_text = exc.read().decode("utf-8", "replace")[:400]
            raise ReleaseError(f"GitHub API {method} 失败（HTTP {exc.code}）：{_redact(body_text)}") from None
        except (urllib.error.URLError, OSError) as exc:
            raise ReleaseError(f"GitHub API 网络请求失败：{_redact(str(exc))}") from None

    def release_by_tag(self, tag: str) -> dict | None:
        return self.request_json("GET", f"{self.repo_api}/releases/tags/{urllib.parse.quote(tag)}", allow_404=True)

    def create_draft_release(self, tag: str, commit_sha: str, body_md: str) -> dict:
        payload = {
            "tag_name": tag, "target_commitish": commit_sha, "name": tag,
            "body": body_md, "draft": True, "prerelease": False,
        }
        result = self.request_json("POST", f"{self.repo_api}/releases", payload=payload)
        assert result is not None
        return result

    def upload_asset(self, upload_url: str, path: Path, content_type: str) -> dict:
        prefix = upload_url.split("{", 1)[0]
        full_url = f"{prefix}?{urllib.parse.urlencode({'name': path.name})}"
        result = self.request_json("POST", full_url, raw=path.read_bytes(), content_type=content_type)
        assert result is not None
        return result

    def update_release(self, release_id: int, payload: dict) -> dict:
        result = self.request_json("PATCH", f"{self.repo_api}/releases/{release_id}", payload=payload)
        assert result is not None
        return result

    def verify_public_release(self, version: str, zip_path: Path, expected_sha: str) -> str:
        """用无凭证请求检查 releases/latest、下载公网 zip 并核对哈希与解压规则。"""
        # 请求头不附带 Authorization，验证公网匿名可见性。
        tag = f"v{version}"
        latest = None
        for _ in range(10):
            url = f"{self.repo_api}/releases/latest?_cb={int(time.time() * 1000)}"
            req = urllib.request.Request(url, headers={"User-Agent": "DriveOps-release-verify", "Cache-Control": "no-cache"})
            with self.opener.open(req, timeout=API_TIMEOUT) as resp:
                latest = json.loads(resp.read().decode("utf-8"))
            if latest.get("tag_name") == tag:
                break
            time.sleep(2)
        if not latest or latest.get("tag_name") != tag:
            raise ReleaseError(f"发布后 latest 接口未指向 {tag}：{latest.get('tag_name') if latest else None}")
        assets = {a.get("name"): a for a in latest.get("assets", [])}
        expected_name = zip_path.name
        asset = assets.get(expected_name)
        if not asset:
            raise ReleaseError(f"公开 Release 缺少资产 {expected_name}")
        if asset.get("size") != zip_path.stat().st_size:
            raise ReleaseError(f"公开资产大小不一致：{asset.get('size')} != {zip_path.stat().st_size}")

        # 下载公网 zip 校验实际内容 SHA-256 与解压规则。
        dl_req = urllib.request.Request(asset["browser_download_url"], headers={"User-Agent": f"DriveOps-release-verify"})
        with self.opener.open(dl_req, timeout=DOWNLOAD_TIMEOUT) as resp:
            data = resp.read()
        actual_sha = hashlib.sha256(data).hexdigest()
        if actual_sha != expected_sha:
            raise ReleaseError(f"公网下载 zip 的 SHA-256 ({actual_sha}) 与本地不一致")
        verify_dir = zip_path.parent / f".verify-{tag}"
        try:
            if verify_dir.exists():
                shutil.rmtree(verify_dir)
            verify_zip = verify_dir / expected_name
            verify_dir.mkdir(parents=True, exist_ok=True)
            verify_zip.write_bytes(data)
            validate_package_zip(verify_zip, version)
        finally:
            shutil.rmtree(verify_dir, ignore_errors=True)
        return str(latest.get("html_url") or f"{self.repo_api}/releases/tag/{tag}")


def git_cmd(args: list[str], proxy: str | None, **kwargs) -> subprocess.CompletedProcess:
    """带可选代理参数执行 git 子命令（不修改全局 git 配置）。"""
    full = ["git"] + (["-c", f"http.proxy={proxy}"] if proxy else []) + args
    return run_cmd(full, **kwargs)


def check_local_git_state(branch: str, strict_branch: bool) -> tuple[str, str]:
    """检查工作区干净并返回 (当前分支, HEAD sha)。"""
    status = git_cmd(["status", "--porcelain"], None).stdout
    if status.strip():
        raise ReleaseError("工作区存在未提交改动，请先提交（或 stash）后再运行发布脚本")
    branch_name = git_cmd(["rev-parse", "--abbrev-ref", "HEAD"], None).stdout.strip()
    if strict_branch and branch_name != branch:
        raise ReleaseError(f"当前分支是 {branch_name}，正式发版要求处于 {branch} 分支（或用 --branch 指定）")
    head_sha = git_cmd(["rev-parse", "HEAD"], None).stdout.strip()
    return branch_name, head_sha


def run_tests() -> None:
    """离线运行项目全量 pytest（使用仓库 .venv 优先）。"""
    py = find_test_python()
    print(f"[1/4] 运行离线测试：{py} -m pytest -q")
    proc = subprocess.run([py, "-m", "pytest", "-q"], cwd=str(REPO_ROOT))
    if proc.returncode != 0:
        raise ReleaseError("pytest 未通过，中止发布")


def prepare_notes_and_version() -> tuple[str, str, str, str]:
    """读取版本号与 CHANGELOG，返回 (version, tag, section_date, changelog_text)。"""
    version = read_project_version(REPO_ROOT / "driveops" / "version.py")
    changelog = (REPO_ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    _, release_date = extract_section_body(changelog, version)
    return version, f"v{version}", release_date, changelog


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="DriveOps 发布工具：默认仅本地预演（dry-run），加 --publish 才推送与建 GitHub Release。",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--publish", action="store_true", help="正式执行发布（推送分支与附注 tag、创建并公开 Release）")
    mode.add_argument("--update-notes", action="store_true", help="只更新已存在 GitHub Release 的标题与 CHANGELOG 正文（不动 tag 与附件）")
    parser.add_argument("--branch", default="master", help="发布分支（默认 master）")
    parser.add_argument("--remote", default="origin", help="git 远端名（默认 origin）")
    parser.add_argument("--skip-tests", action="store_true", help="跳过 pytest（仅特殊情况下使用）")
    parser.add_argument("--proxy", default=None, help="可选代理 URL（如 http://127.0.0.1:7890），同时作用于 git 与 GitHub API")
    parser.add_argument("--out-dir", default=str(REPO_ROOT / "dist"), help="打包输出目录（默认 dist/）")
    args = parser.parse_args(argv)

    try:
        version, tag, _, changelog_text = prepare_notes_and_version()
        out_dir = Path(args.out_dir).resolve()

        if args.update_notes:
            # 只修正已发布 Release 的标题/正文，完全不触碰 git 工作区与附件。
            return _run_update_notes(tag, version, changelog_text, args)

        print(f"发布版本：{version}（tag: {tag}）  模式：{'正式发版 --publish' if args.publish else '本地预演 dry-run'}")
        if args.publish:
            assert_no_unreleased_content(changelog_text)
        else:
            try:
                assert_no_unreleased_content(changelog_text)
            except ReleaseError as exc:
                print(f"提示：{exc}（仅预演允许继续；--publish 正式发版会硬拦截）")
        branch_name, head_sha = check_local_git_state(args.branch, strict_branch=args.publish)
        if branch_name != args.branch and not args.publish:
            print(f"提示：当前分支 {branch_name} 不是发布分支 {args.branch}（预演允许）")

        if not args.skip_tests:
            run_tests()
        else:
            print("警告：已按 --skip-tests 跳过 pytest")

        zip_path, sha_path, count, digest = build_package_zip(REPO_ROOT / "driveops", out_dir, version)
        validate_package_zip(zip_path, version)
        prev_tag = find_previous_tag(version)

        # 从远端 URL 推导仓库 slug（纯本地 git 配置读取，不访问网络）。
        remote_url = git_cmd(["remote", "get-url", args.remote], None).stdout.strip()
        host, slug, web_url = parse_github_remote(remote_url)
        notes_md = build_release_notes(changelog_text, version, web_url, prev_tag)

        print(f"[打包通过] {zip_path.name}：{count} 个文件，{zip_path.stat().st_size} 字节")
        print(f"[SHA-256] {digest}（已写入 {sha_path.name} 并通过升级解压规则预检）")
        print(f"[Release 正文] 已提取 CHANGELOG 章节（{len(notes_md)} 字符），对比上一版本：{prev_tag or '无'}")

        if not args.publish:
            local_tags = git_cmd(["tag", "--list", tag], None).stdout.strip()
            if local_tags:
                print(f"提示：tag {tag} 已存在于本地仓库，正式发布前请使用新的未发布版本号。")
            print("\n本地预演（dry-run）全部通过：未推送代码、未打 tag、未访问/修改远端 Release。正式执行请加 --publish。")
            return 0

        return _run_publish(
            version=version, tag=tag, head_sha=head_sha,
            host=host, slug=slug, web_url=web_url,
            zip_path=zip_path, sha_path=sha_path, digest=digest, notes_md=notes_md,
            args=args,
        )
    except ReleaseError as exc:
        print(f"\n发布中止：{exc}", file=sys.stderr)
        return 1


def _run_update_notes(tag: str, version: str, changelog_text: str, args: argparse.Namespace) -> int:
    """只修正已存在 Release 的标题和正文，附件与 tag 保持不变。"""
    remote_url = git_cmd(["remote", "get-url", args.remote], None).stdout.strip()
    host, slug, web_url = parse_github_remote(remote_url)
    prev_tag = find_previous_tag(version)
    notes_md = build_release_notes(changelog_text, version, web_url, prev_tag)
    token = resolve_github_token(host)
    client = GitHubClient(host, slug, token, args.proxy)
    rel = client.release_by_tag(tag)
    if not rel:
        raise ReleaseError(f"GitHub 上不存在 Release {tag}，无法只更新正文")
    old_assets = [(a["name"], a["size"], a.get("digest")) for a in rel.get("assets", [])]
    updated = client.update_release(int(rel["id"]), {"name": tag, "body": notes_md})
    new_assets = [(a["name"], a["size"], a.get("digest")) for a in updated.get("assets", [])]
    if old_assets != new_assets:
        raise ReleaseError("警告：更新正文前后附件列表发生变化，请立即人工检查 Release")
    print(f"已更新 Release {tag} 标题与正文（{len(updated['body'])} 字符）；附件保持不变：{updated['html_url']}")
    return 0


def _run_publish(
    *, version: str, tag: str, head_sha: str, host: str, slug: str, web_url: str,
    zip_path: Path, sha_path: Path, digest: str, notes_md: str, args: argparse.Namespace,
) -> int:
    """执行远端发布：预检 -> 快进 push 分支 -> 推送附注 tag -> 草稿 Release 传齐附件 -> 公开 -> 公网复核。"""
    proxy = args.proxy
    git_cmd(["fetch", args.remote, f"refs/heads/{args.branch}"], proxy)
    remote_sha_proc = subprocess.run(
        ["git", "rev-parse", "FETCH_HEAD"], cwd=str(REPO_ROOT), text=True, capture_output=True, check=True
    )
    remote_sha = remote_sha_proc.stdout.strip()

    # 确保远端分支是本地 HEAD 的祖先（快进安全），且目标 tag 在本地与远端均不存在。
    anc = subprocess.run(
        (["git"] + (["-c", f"http.proxy={proxy}"] if proxy else []) + ["merge-base", "--is-ancestor", remote_sha, head_sha]),
        cwd=str(REPO_ROOT),
    )
    if anc.returncode != 0:
        raise ReleaseError(f"远端 {args.branch}（{remote_sha[:8]}）不是本地 HEAD 的祖先，拒绝非快进覆盖推送")

    if git_cmd(["tag", "--list", tag], proxy).stdout.strip():
        raise ReleaseError(f"本地 tag {tag} 已存在，禁止重复发版或覆盖 tag；请递增版本号")
    if git_cmd(["ls-remote", "--tags", args.remote, f"refs/tags/{tag}"], proxy).stdout.strip():
        raise ReleaseError(f"远端 tag {tag} 已存在，禁止覆盖已发布 tag；请递增版本号")

    token = resolve_github_token(host)
    client = GitHubClient(host, slug, token, proxy)
    if client.release_by_tag(tag) is not None:
        raise ReleaseError(f"GitHub 上已存在 {tag} 的 Release，禁止重复发布；如只需补正文请用 --update-notes")

    print("[推送] 推送分支与创建/推送附注 tag（附注 tag 携带发布信息，类型统一）")
    git_cmd(["push", args.remote, f"HEAD:refs/heads/{args.branch}"], proxy)
    git_cmd(["tag", "-a", tag, "-m", f"DriveOps {version}"], proxy)
    try:
        git_cmd(["push", args.remote, f"refs/tags/{tag}"], proxy)
    except ReleaseError:
        print(f"提示：远端 tag 推送失败。本地已创建 tag {tag}，排查后手动处理或执行 git tag -d {tag} 清理。", file=sys.stderr)
        raise

    print("[Release] 以草稿态创建 Release 并上传双附件，确认完整后再转为公开")
    draft = client.create_draft_release(tag, head_sha, notes_md)
    rel_id = int(draft["id"])
    try:
        for path, ctype in ((zip_path, "application/zip"), (sha_path, "text/plain; charset=utf-8")):
            asset = client.upload_asset(str(draft["upload_url"]), path, ctype)
            if asset.get("state") != "uploaded" or asset.get("size") != path.stat().st_size:
                raise ReleaseError(f"附件上传后状态/大小异常：{asset.get('name')} state={asset.get('state')}")
            print(f"  已上传并确认：{asset['name']}（{asset['size']} 字节）")
        client.update_release(rel_id, {"draft": False})
    except Exception as exc:
        raise ReleaseError(f"Release 仍处于草稿态（id={rel_id}），未对外公开，未影响线上升级。修复后可在 GitHub 删除该草稿与远端 tag 再重发。原始错误：{exc}") from exc

    public_url = client.verify_public_release(version, zip_path, digest)
    print(f"\n发布成功：{tag} 已公开上线并通过公网下载哈希与升级解压复核。")
    print(f"Release 地址：{public_url or f'{web_url}/releases/tag/{tag}'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
