"""``paths`` aliases and ``baseUrl`` of a JS/TS project, from its tsconfig or jsconfig.

Deliberate simplifications (this parses real-world configs, not the full TS spec):
- JSONC tolerance is regex-based: ``/* ... */`` and ``//`` comments are stripped,
  then trailing commas, both skipping string literals (``"@/*"`` and
  ``"src/**/*.ts"`` are not comments).
- ``extends`` is followed only for one relative reference (``.``/``..``); package
  references and arrays end the chain silently, and ``references`` is not read.
  The chain is bounded at 5 hops with a visited set so cycles terminate.
- Merge is per ``compilerOptions`` key, child wins: ``paths`` replaces wholesale,
  ``baseUrl`` replaces.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

_MAX_EXTENDS_HOPS = 5
# String literals are matched first, so comment markers inside them are skipped.
_STRING_OR_COMMENT = re.compile(r'("(?:\\.|[^"\\])*")|/\*.*?\*/|//[^\n]*', re.DOTALL)
_STRING_OR_TRAILING_COMMA = re.compile(r'("(?:\\.|[^"\\])*")|,(?=\s*[}\]])')


@dataclass(frozen=True)
class JsProject:
    aliases: dict[str, list[Path]]  # alias prefix -> base dirs
    base_url: Path | None
    exact_aliases: frozenset[str] = frozenset()  # keys written without `*`
    unreadable: tuple[Path, ...] = ()  # config files that were found or extended but not read


_cache: dict[Path, JsProject] = {}


def clear_cache() -> None:
    """Forget every project read so far, so that config edits are picked up."""
    _cache.clear()


def read_project(project_dir: Path) -> JsProject:
    """Read ``tsconfig.json``, else ``jsconfig.json``; without either, no aliases."""
    key = project_dir.resolve()
    if key not in _cache:
        _cache[key] = _compute(project_dir)
    return _cache[key]


def _compute(project_dir: Path) -> JsProject:
    config_path = None
    for name in ("tsconfig.json", "jsconfig.json"):
        candidate = project_dir / name
        if candidate.is_file():
            config_path = candidate
            break
    if config_path is None:
        return JsProject(aliases={}, base_url=None)

    paths: dict = {}
    paths_dir: Path | None = None
    base_url: Path | None = None
    chain, unreadable = _load_chain(config_path)
    for cfg_dir, data in reversed(chain):  # parent first; child overwrites
        options = data.get("compilerOptions")
        if not isinstance(options, dict):
            continue
        if isinstance(options.get("paths"), dict):
            paths = options["paths"]
            paths_dir = cfg_dir
        if isinstance(options.get("baseUrl"), str):
            base_url = cfg_dir / options["baseUrl"]

    aliases: dict[str, list[Path]] = {}
    for raw_key, values in paths.items():
        if not isinstance(values, list):
            continue
        base = base_url or paths_dir
        dirs = [base / v.removesuffix("*") for v in values if isinstance(v, str)]
        if dirs:
            aliases[raw_key.removesuffix("*")] = dirs

    exact = frozenset(aliases) - {k.removesuffix("*") for k in paths if k.endswith("*")}
    return JsProject(aliases=aliases, base_url=base_url, exact_aliases=exact, unreadable=unreadable)


def _load_chain(leaf_path: Path) -> tuple[list[tuple[Path, dict]], tuple[Path, ...]]:
    """Follow relative ``extends`` from the leaf, leaf first, bounded and acyclic.

    The second item is the file that was not read (missing, malformed or past the bound), if any.
    """
    chain: list[tuple[Path, dict]] = []
    visited: set[Path] = set()
    path = leaf_path
    for _ in range(_MAX_EXTENDS_HOPS + 1):
        resolved = path.resolve()
        if resolved in visited:
            break
        visited.add(resolved)
        data = _load_jsonc(path)
        if data is None:
            return chain, (path,)
        chain.append((path.parent, data))
        extends = data.get("extends")
        if not isinstance(extends, str) or not extends.startswith("."):
            break
        path = path.parent / (extends if extends.endswith(".json") else extends + ".json")
    else:
        return chain, (path,)  # longer than the bound: the next file is not read
    return chain, ()


def _load_jsonc(path: Path) -> dict | None:
    """Read a (possibly JSONC) config file. Returns the dict, or None on failure."""
    try:
        text = path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError as exc:
        logger.warning("jsconfig: cannot read %s: %s", path, exc)
        return None
    text = _STRING_OR_COMMENT.sub(lambda m: m[1] or "", text)
    text = _STRING_OR_TRAILING_COMMA.sub(lambda m: m[1] or "", text)
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        logger.warning("jsconfig: cannot parse %s after JSONC strip: %s", path, exc)
        return None
    return data if isinstance(data, dict) else None
