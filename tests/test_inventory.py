import os
import shutil
import subprocess
from pathlib import Path

import pytest

from conftest import make_config
from ddocgraph.extractors.base import ExtractionResult
from ddocgraph.inventory import assign_modules, discover_owners, match_glob, walk

FIXTURE = Path(__file__).parent / "fixtures" / "dotnet_small"

BASE_INCLUDE = ["**/*.cs", "**/*.csproj", "**/*.sln", "**/*.md"]
BASE_EXCLUDE = ["**/bin/**", "**/obj/**", "**/Migrations/**", "**/*.Designer.cs"]


def _scan(**over):
    scan = {
        "include": BASE_INCLUDE,
        "exclude": BASE_EXCLUDE,
        "test_globs": ["backend/App.Tests/**"],
        "respect_gitignore": False,
    }
    scan.update(over)
    return scan


def _walk(tmp_path, root=FIXTURE, **over):
    config = make_config(tmp_path, root, scan=_scan(**over))
    result = ExtractionResult()
    return walk(config, result), result


def _paths(entries):
    return {e.path for e in entries}


def test_match_glob_semantics():
    assert match_glob("a/b/c.cs", "**/*.cs")
    assert match_glob("c.cs", "**/*.cs")
    assert not match_glob("a/b/c.cs", "*.cs")
    assert match_glob("c.cs", "*.cs")
    assert match_glob("a/bin/x/y.dll", "**/bin/**")
    assert match_glob("bin/x", "**/bin/**")
    assert not match_glob("a/binx/y", "**/bin/**")


def test_include_exclude_globs(tmp_path):
    entries, result = _walk(tmp_path)
    assert _paths(entries) == {
        "README.md",
        "backend/App.sln",
        "backend/App.Web/App.Web.csproj",
        "backend/App.Web/Controllers/HomeController.cs",
        "backend/App.Domain/App.Domain.csproj",
        "backend/App.Domain/Order.cs",
        "backend/App.Tests/App.Tests.csproj",
        "backend/App.Tests/OrderTests.cs",
    }
    assert result.counters["files_included"] == 8
    # The .resx is visited but matches no include glob.
    assert result.counters["files_excluded"] >= 1


def test_excluded_directory_is_never_descended(tmp_path, monkeypatch):
    visited: list[str] = []
    real_walk = os.walk

    def recording_walk(top, *args, **kwargs):
        for dirpath, dirnames, filenames in real_walk(top, *args, **kwargs):
            visited.append(dirpath)
            yield dirpath, dirnames, filenames

    monkeypatch.setattr(os, "walk", recording_walk)
    _walk(tmp_path)
    assert any(d.endswith("App.Web") for d in visited)
    assert not any(os.sep + "bin" in d for d in visited)
    assert not any("sentinel_huge" in d for d in visited)
    assert not any("Migrations" in d for d in visited)


def test_single_star_exclude_does_not_prune_directory(tmp_path):
    root = tmp_path / "repo"
    (root / "a" / "bin" / "sub").mkdir(parents=True)
    (root / "a" / "bin" / "top.cs").write_text("x")
    (root / "a" / "bin" / "sub" / "deep.cs").write_text("x")
    entries, result = _walk(tmp_path, root, include=["**/*.cs"], exclude=["**/bin/*"])
    assert _paths(entries) == {"a/bin/sub/deep.cs"}
    assert result.counters["files_excluded"] == 1


@pytest.mark.skipif(os.name != "posix" or os.geteuid() == 0, reason="POSIX permissions, non-root")
def test_unreadable_directory_is_counted(tmp_path):
    root = tmp_path / "repo"
    locked = root / "locked"
    locked.mkdir(parents=True)
    (locked / "a.cs").write_text("x")
    (root / "b.cs").write_text("x")
    locked.chmod(0)
    try:
        entries, result = _walk(tmp_path, root, include=["**/*.cs"], exclude=[])
    finally:
        locked.chmod(0o755)
    assert _paths(entries) == {"b.cs"}
    assert result.counters["dirs_unreadable"] == 1
    assert result.samples["dirs_unreadable"] == ["locked"]


def test_fifteen_digit_migration_excluded_by_glob_not_regex(tmp_path):
    entries, _ = _walk(tmp_path)
    assert not any("202304181800574" in p for p in _paths(entries))
    # With the exclusion globs removed the same files are inventoried.
    entries, _ = _walk(tmp_path, exclude=["**/bin/**"])
    assert "backend/App.Domain/Migrations/202304181800574_X.cs" in _paths(entries)
    assert "backend/App.Domain/Migrations/202304181800574_X.Designer.cs" in _paths(entries)


def test_resx_excluded_only_when_configured(tmp_path):
    include = BASE_INCLUDE + ["**/*.resx"]
    entries, _ = _walk(tmp_path, include=include)
    assert "backend/App.Domain/Properties/Resources.resx" in _paths(entries)
    entries, _ = _walk(tmp_path, include=include, exclude=BASE_EXCLUDE + ["**/*.resx"])
    assert "backend/App.Domain/Properties/Resources.resx" not in _paths(entries)


def test_test_globs_mark_is_test(tmp_path):
    entries, _ = _walk(tmp_path)
    flags = {e.path: e.is_test for e in entries}
    assert flags["backend/App.Tests/OrderTests.cs"] is True
    assert flags["backend/App.Domain/Order.cs"] is False


def test_module_is_nearest_csproj(tmp_path):
    entries, _ = _walk(tmp_path)
    modules = {e.path: e.module for e in assign_modules(entries, discover_owners(entries))}
    assert modules["backend/App.Web/Controllers/HomeController.cs"] == "App.Web"
    assert modules["backend/App.Domain/Order.cs"] == "App.Domain"
    assert modules["backend/App.Tests/OrderTests.cs"] == "App.Tests"
    # No owner above the solution file: first path segment.
    assert modules["backend/App.sln"] == "backend"


def test_root_file_module_is_root(tmp_path):
    entries, _ = _walk(tmp_path)
    modules = {e.path: e.module for e in assign_modules(entries, discover_owners(entries))}
    assert modules["README.md"] == "(root)"


def test_package_json_owner_name_and_directory_fallback(tmp_path):
    root = tmp_path / "repo"
    (root / "web").mkdir(parents=True)
    (root / "lib").mkdir()
    (root / "web" / "package.json").write_text('{"name": "@acme/web"}', encoding="utf-8")
    (root / "lib" / "package.json").write_text("{}", encoding="utf-8")
    (root / "web" / "a.js").write_text("x", encoding="utf-8")
    (root / "lib" / "b.js").write_text("x", encoding="utf-8")
    entries, _ = _walk(tmp_path, root=root, include=["**/*.js", "**/package.json"], exclude=[])
    owners = discover_owners(entries)
    assert owners == {"web": "@acme/web", "lib": "lib"}
    assert {e.path: e.module for e in assign_modules(entries, owners)}["web/a.js"] == "@acme/web"


def test_gitignore_requested_without_git_is_counted(tmp_path):
    root = tmp_path / "plain"
    root.mkdir()
    (root / "a.cs").write_text("x", encoding="utf-8")
    entries, result = _walk(tmp_path, root=root, respect_gitignore=True)
    assert _paths(entries) == {"a.cs"}
    assert result.counters["gitignore_unavailable"] == 1


@pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")
def test_gitignore_drops_ignored_files(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    (root / ".gitignore").write_text("secret.cs\n", encoding="utf-8")
    (root / "secret.cs").write_text("x", encoding="utf-8")
    (root / "keep.cs").write_text("x", encoding="utf-8")
    entries, result = _walk(tmp_path, root=root, respect_gitignore=True)
    assert _paths(entries) == {"keep.cs"}
    assert "gitignore_unavailable" not in result.counters
