"""Config-driven file inventory and module ownership."""

from __future__ import annotations

import json
import os
import re
import subprocess
from functools import lru_cache
from pathlib import PurePosixPath

from ddocgraph.config import Config
from ddocgraph.extractors.base import ExtractionResult
from ddocgraph.models import FileEntry

ROOT_MODULE = "(root)"


@lru_cache(maxsize=512)
def _compile(pattern: str) -> re.Pattern[str]:
    out: list[str] = []
    i = 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif pattern[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(pattern[i]))
            i += 1
    return re.compile("".join(out) + r"\Z", re.DOTALL)


def match_glob(path: str, pattern: str) -> bool:
    """Match a repo-relative posix path; `**` crosses directories, `*` does not."""
    return _compile(pattern).match(path) is not None


def _any(path: str, patterns: tuple[str, ...]) -> bool:
    return any(match_glob(path, p) for p in patterns)


def _git_ignored(root: os.PathLike | str) -> set[str] | None:
    """Ignored files under root, or None when root is not a git work tree (or git is missing)."""
    try:
        inside = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "--is-inside-work-tree"],
            capture_output=True, text=True, check=False,
        )  # fmt: skip
        if inside.returncode != 0 or inside.stdout.strip() != "true":
            return None
        listed = subprocess.run(
            ["git", "-C", str(root), "ls-files", "-z", "--others", "--ignored", "--exclude-standard"],
            capture_output=True, check=False,
        )  # fmt: skip
    except OSError:
        return None
    if listed.returncode != 0:
        return None
    return {p for p in listed.stdout.decode("utf-8", errors="replace").split("\0") if p}


def walk(config: Config, result: ExtractionResult) -> list[FileEntry]:
    """Walk the project root; `files_excluded` counts every visited file that was not kept."""
    scan = config.scan
    root = config.project.root
    ignored: set[str] = set()
    if scan.respect_gitignore:
        found = _git_ignored(root)
        if found is None:
            result.bump("gitignore_unavailable")
        else:
            ignored = found

    # A directory is pruned only when a `<dir glob>/**` exclude covers everything below it.
    prune = tuple(p[:-3] for p in scan.exclude if p.endswith("/**"))

    def unreadable(err: OSError) -> None:
        rel = os.path.relpath(err.filename, root).replace(os.sep, "/")
        result.bump("dirs_unreadable", rel)

    entries: list[FileEntry] = []
    for dirpath, dirnames, filenames in os.walk(root, onerror=unreadable):
        rel_dir = os.path.relpath(dirpath, root).replace(os.sep, "/")
        prefix = "" if rel_dir == "." else rel_dir + "/"
        dirnames[:] = sorted(d for d in dirnames if not _any(f"{prefix}{d}", prune))
        for name in sorted(filenames):
            rel = prefix + name
            if not _any(rel, scan.include) or _any(rel, scan.exclude) or rel in ignored:
                result.bump("files_excluded")
                continue
            abs_path = root / rel
            try:
                st = abs_path.stat()
            except OSError:
                result.bump("files_stat_failed", rel)
                continue
            result.bump("files_included")
            entries.append(
                FileEntry(
                    path=rel,
                    abs_path=abs_path,
                    size=st.st_size,
                    mtime_ns=st.st_mtime_ns,
                    is_test=_any(rel, scan.test_globs),
                    module="",
                )
            )
    return entries


def discover_owners(entries: list[FileEntry]) -> dict[str, str]:
    """Map each directory holding a .csproj or package.json to its module name."""
    owners: dict[str, str] = {}
    for entry in sorted(entries, key=lambda e: e.path):
        pure = PurePosixPath(entry.path)
        directory = "" if str(pure.parent) == "." else str(pure.parent)
        if directory in owners:
            continue
        if pure.suffix == ".csproj":
            owners[directory] = pure.stem
        elif pure.name == "package.json":
            owners[directory] = _package_name(entry) or entry.abs_path.parent.name
    return owners


def _package_name(entry: FileEntry) -> str | None:
    try:
        data = json.loads(entry.abs_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    name = data.get("name") if isinstance(data, dict) else None
    return name if isinstance(name, str) and name else None


def assign_modules(entries: list[FileEntry], owners: dict[str, str]) -> list[FileEntry]:
    out: list[FileEntry] = []
    for entry in entries:
        parts = PurePosixPath(entry.path).parts
        module = None
        for depth in range(len(parts) - 1, -1, -1):
            module = owners.get("/".join(parts[:depth]))
            if module is not None:
                break
        if module is None:
            module = parts[0] if len(parts) > 1 else ROOT_MODULE
        out.append(
            FileEntry(entry.path, entry.abs_path, entry.size, entry.mtime_ns, entry.is_test, module)
        )
    return out
