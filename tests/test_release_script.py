"""发布脚本 scripts/release.py 离线单元测试（禁止真实网络与远端写入）。"""
from __future__ import annotations

import importlib.util
import subprocess
from pathlib import Path

import pytest

from driveops.services import upgrade as upg

SCRIPT_PATH = Path(__file__).resolve().parents[1] / "scripts" / "release.py"
spec = importlib.util.spec_from_file_location("driveops_release_script", SCRIPT_PATH)
assert spec and spec.loader
rel_mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rel_mod)


def test_read_version_and_semver_validation(tmp_path):
    vf = tmp_path / "version.py"
    vf.write_text('APP = "x"\n__version__ = "0.7.1"\n', encoding="utf-8")
    assert rel_mod.read_project_version(vf) == "0.7.1"
    vf.write_text('__version__ = "1.2"\n', encoding="utf-8")
    with pytest.raises(rel_mod.ReleaseError):
        rel_mod.read_project_version(vf)


def test_changelog_section_and_unreleased_guards():
    good = (
        "# 变更日志\n\n## [Unreleased]\n\n## [0.7.0] - 2026-12-24\n\n### 新增\n\n- **功能 A**：说明\n\n## [0.6.1] - 2026-12-20\n\n### 修复\n\n- 旧项\n"
    )
    body, day = rel_mod.extract_section_body(good, "0.7.0")
    assert "功能 A" in body and day == "2026-12-24"
    rel_mod.assert_no_unreleased_content(good)

    # 正文为空的章节拒绝发版
    empty = "## [0.7.0] - 2026-12-24\n\n## [0.6.1] - 2026-12-20\n\n- x\n"
    with pytest.raises(rel_mod.ReleaseError):
        rel_mod.extract_section_body(empty, "0.7.0")

    # 缺章节拒绝
    with pytest.raises(rel_mod.ReleaseError):
        rel_mod.extract_section_body(good, "9.9.9")

    # [Unreleased] 有遗留条目时阻止正式发版
    dirty = good.replace("## [Unreleased]\n\n", "## [Unreleased]\n\n- 还没归档的改动\n")
    with pytest.raises(rel_mod.ReleaseError):
        rel_mod.assert_no_unreleased_content(dirty)


def test_build_package_deterministic_and_passes_upgrade_extractor(tmp_path):
    pkg = tmp_path / "driveops"
    (pkg / "migrations").mkdir(parents=True)
    (pkg / "web" / "templates").mkdir(parents=True)
    (pkg / "__pycache__").mkdir()
    (pkg / "app.py").write_text("print('ok')\n", encoding="utf-8")
    (pkg / "version.py").write_text('__version__ = "0.7.1"\n', encoding="utf-8")
    (pkg / "migrations" / "0001_core.sql").write_text("SELECT 1;\n", encoding="utf-8")
    (pkg / "web" / "templates" / "a.html").write_text("<p>ok</p>\n", encoding="utf-8")
    # 应被忽略的缓存文件
    (pkg / "a.pyc").write_bytes(b"\x00")
    (pkg / "__pycache__" / "app.cpython-312.pyc").write_bytes(b"\x00")

    out = tmp_path / "out"
    zip1, sha_file, count, digest1 = rel_mod.build_package_zip(pkg, out, "0.7.1")
    assert count == 4
    assert sha_file.read_text(encoding="ascii") == f"{digest1}  driveops-0.7.1.zip\n"

    # 再次打包哈希完全一致（可重复构建）
    zip2, _, _, digest2 = rel_mod.build_package_zip(pkg, out, "0.7.1")
    assert zip1.read_bytes() == zip2.read_bytes() and digest1 == digest2

    rel_mod.validate_package_zip(zip1, "0.7.1")
    # 直接通过线上升级器自身的 _extract_archive 解压与版本校验
    upg._extract_archive(zip1, tmp_path / "extracted", "0.7.1")
    assert (tmp_path / "extracted" / "driveops" / "app.py").is_file()

    # 版本不匹配时本地预检拒绝
    with pytest.raises(rel_mod.ReleaseError):
        rel_mod.validate_package_zip(zip1, "0.7.2")


def test_unexpected_suffix_rejected(tmp_path):
    pkg = tmp_path / "driveops"
    pkg.mkdir()
    (pkg / "app.py").write_text("x = 1\n", encoding="utf-8")
    (pkg / "version.py").write_text('__version__ = "1.0.0"\n', encoding="utf-8")
    (pkg / "backup.bak").write_text("junk\n", encoding="utf-8")
    with pytest.raises(rel_mod.ReleaseError):
        rel_mod.collect_package_files(pkg)


def test_parse_github_remote_formats():
    for url in (
        "https://github.com/Domiling/DriveOps.git",
        "https://github.com/Domiling/DriveOps",
        "git@github.com:Domiling/DriveOps.git",
        "ssh://git@github.com/Domiling/DriveOps.git",
    ):
        host, slug, web = rel_mod.parse_github_remote(url)
        assert host == "github.com" and slug == "Domiling/DriveOps"
        assert web == "https://github.com/Domiling/DriveOps"
    with pytest.raises(rel_mod.ReleaseError):
        rel_mod.parse_github_remote("not-a-url")


def test_release_notes_contains_changelog_and_compare_link():
    text = "## [0.7.1] - 2026-12-25\n\n### 改进\n\n- **速度提升** 20%\n"
    notes = rel_mod.build_release_notes(text, "0.7.1", "https://github.com/Domiling/DriveOps", "v0.7.0")
    assert notes.startswith("### 改进")
    assert "速度提升" in notes
    assert "https://github.com/Domiling/DriveOps/compare/v0.7.0...v0.7.1" in notes


def _make_temp_repo(tmp_path, monkeypatch, changelog_text: str) -> Path:
    """在临时目录创建一个干净的本地 git 仓库（origin 指向不存在的示例地址，dry-run 不访问它）。"""
    import subprocess

    repo = tmp_path / "repo"
    (repo / "driveops" / "migrations").mkdir(parents=True)
    (repo / "driveops" / "app.py").write_text("APP = 1\n", encoding="utf-8")
    (repo / "driveops" / "version.py").write_text('__version__ = "9.8.7"\n', encoding="utf-8")
    (repo / "driveops" / "migrations" / "0001_init.sql").write_text("SELECT 1;\n", encoding="utf-8")
    (repo / "CHANGELOG.md").write_text(changelog_text, encoding="utf-8")
    subprocess.run(["git", "init", "-b", "master"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "remote", "add", "origin", "https://github.com/Example/DemoRepo.git"], cwd=repo, check=True)
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(
        ["git", "-c", "user.name=Test", "-c", "user.email=test@example.com", "commit", "-m", "init"],
        cwd=repo, check=True, capture_output=True,
    )
    monkeypatch.setattr(rel_mod, "REPO_ROOT", repo)
    return repo


def test_cli_dry_run_in_clean_temp_git_repo(tmp_path, monkeypatch, capsys):
    """干净临时仓库内 dry-run 通过并产出包到指定临时目录，不访问网络、不打 tag、不 push。"""
    changelog = "# 变更日志\n\n## [Unreleased]\n\n## [9.8.7] - 2026-12-24\n\n### 新增\n\n- 测试发布说明\n"
    repo = _make_temp_repo(tmp_path, monkeypatch, changelog)
    out_dir = tmp_path / "dist"
    rc = rel_mod.main(["--skip-tests", "--out-dir", str(out_dir)])
    assert rc == 0
    assert "本地预演（dry-run）全部通过" in capsys.readouterr().out
    assert (out_dir / "driveops-9.8.7.zip").is_file()
    # 预演不产生任何 tag
    tags = subprocess.check_output(["git", "tag"], cwd=repo, text=True)
    assert tags.strip() == ""


def test_cli_refuses_dirty_worktree_and_leftover_unreleased(tmp_path, monkeypatch, capsys):
    import subprocess

    changelog = "# 变更日志\n\n## [Unreleased]\n\n## [9.8.7] - 2026-12-24\n\n### 新增\n\n- 测试发布说明\n"
    repo = _make_temp_repo(tmp_path, monkeypatch, changelog)
    # 1. 未提交改动拒绝
    (repo / "CHANGELOG.md").write_text(changelog + "\n追加未提交行\n", encoding="utf-8")
    assert rel_mod.main(["--skip-tests", "--out-dir", str(tmp_path / "out1")]) == 1
    assert "未提交改动" in capsys.readouterr().err

    # 2. 提交后若 [Unreleased] 仍有内容：dry-run 提示但继续，--publish 在访问网络前硬拦截
    dirty_ch = changelog.replace("## [Unreleased]\n\n", "## [Unreleased]\n\n- 未归档条目\n")
    (repo / "CHANGELOG.md").write_text(dirty_ch, encoding="utf-8")
    subprocess.run(["git", "add", "CHANGELOG.md"], cwd=repo, check=True)
    subprocess.run(
        ["git", "-c", "user.name=Test", "-c", "user.email=test@example.com", "commit", "-m", "dirty unreleased"],
        cwd=repo, check=True, capture_output=True,
    )
    assert rel_mod.main(["--skip-tests", "--out-dir", str(tmp_path / "out2")]) == 0
    assert "[Unreleased]" in capsys.readouterr().out
    # --publish 在首行本地门槛即拦截返回 1，不会发起任何网络或推送
    assert rel_mod.main(["--skip-tests", "--publish", "--out-dir", str(tmp_path / "out3")]) == 1
    assert "[Unreleased]" in capsys.readouterr().err


def test_token_never_leaked_in_error_redaction():
    assert rel_mod._redact("fatal: unable to access 'https://ghp_secret123@github.com/x.git/'") == "fatal: unable to access 'https://***@github.com/x.git/'"
