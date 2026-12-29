"""Command line mirror of the MCP tools. Output is JSON on stdout."""

from __future__ import annotations

import argparse
import asyncio
import inspect
import json
import os
import sys
from collections import Counter
from collections.abc import Mapping, Sequence
from pathlib import Path

from ddocgraph.config import Config, load_config
from ddocgraph.errors import BuildError, ConfigError
from ddocgraph.tools import TOOLS

# Directories that are never worth scanning; init skips them and suggests excluding them.
_SKIP_DIRS = ("bin", "obj", ".git", "node_modules", "dist", "build", ".venv", "__pycache__")
# Extensions the files extractor knows how to type; others only appear in the histogram.
_SCAN_SUFFIXES = (
    ".cs", ".csproj", ".sln", ".md", ".mdx", ".txt", ".json", ".yml", ".yaml", ".toml",
    ".xml", ".config", ".props", ".sql", ".js", ".jsx", ".ts", ".tsx", ".vue",
)  # fmt: skip


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ddocgraph")
    parser.add_argument("--config", help="path to the ddocgraph TOML config")
    sub = parser.add_subparsers(dest="command", required=True)
    build = sub.add_parser("build", help="build the graph")
    build.add_argument("--no-embed", action="store_true")
    build.add_argument("--force", action="store_true")
    sub.add_parser("check", help="report staleness")
    sub.add_parser("stats", help="graph statistics")
    view = sub.add_parser("view", help="open the map of the graph in the browser; local and read-only")
    view.add_argument("--no-open", action="store_true", help="print the address, open no browser")
    tool = sub.add_parser("tool", help="run a tool by name")
    tool.add_argument("name")
    tool.add_argument("--args", default="{}", help="JSON object of tool arguments")
    init = sub.add_parser("init", help="print a starter config for ROOT; writes nothing")
    init.add_argument("root")
    setup = sub.add_parser("setup", help="check and install what ddocGraph uses, then prepare projects")
    setup.add_argument("--check", action="store_true", help="only report; ask, install and write nothing")
    setup.add_argument("--config-dir", help="folder for the configs and graphs, outside the projects")
    setup.add_argument("projects", nargs="*", metavar="PROJECT", help="folder of a project to prepare")
    return parser


def _toml_list(values: Sequence[str]) -> str:
    return "[" + ", ".join(json.dumps(v) for v in values) + "]"


def _starter(root: Path) -> str:
    root = root.resolve()
    if not root.is_dir():
        raise ConfigError(f"init root is not a directory: {root}")
    suffixes: Counter[str] = Counter()
    solutions: list[str] = []
    package_dirs: list[str] = []
    test_dirs: list[str] = []
    skipped: list[str] = []
    for current, dirs, names in os.walk(root):
        rel_dir = Path(current).relative_to(root).as_posix()
        for d in sorted(dirs):
            if d in _SKIP_DIRS:
                skipped.append(d)
            elif "test" in d.lower():
                test_dirs.append(f"{d}/**" if rel_dir == "." else f"{rel_dir}/{d}/**")
        dirs[:] = sorted(d for d in dirs if d not in _SKIP_DIRS)
        for name in names:
            rel = name if rel_dir == "." else f"{rel_dir}/{name}"
            suffixes[Path(name).suffix.lower()] += 1
            if name.endswith(".sln"):
                solutions.append(rel)
            if name == "package.json":
                package_dirs.append(rel_dir)

    include = [f"**/*{s}" for s in sorted(suffixes) if s in _SCAN_SUFFIXES]
    if solutions or suffixes[".csproj"]:  # the roslyn extractor creates these; they may not exist yet
        skipped += ["bin", "obj"]
    exclude = sorted({f"**/{d}/**" for d in skipped})
    lines = [
        "# Starter config printed by `ddocgraph init`; review every value before use.",
        "[project]",
        f"name = {json.dumps(root.name)}",
        f"root = {json.dumps(root.as_posix())}",
        "",
        "[storage]",
        "# Relative to this file; DDOCGRAPH_DB_PATH overrides it.",
        'db_path = "ddocgraph.db"',
        "",
        "[scan]",
        f"include = {_toml_list(include)}",
        f"exclude = {_toml_list(exclude)}",
        f"test_globs = {_toml_list(sorted(test_dirs))}",
        f"respect_gitignore = {'true' if (root / '.git').exists() else 'false'}",
        "",
        "[extractors]",
        'enabled = ["files"]',
        "",
        "# Detected solutions; fill namespace_prefixes before enabling the .NET extractors.",
        "[dotnet]",
        f"solutions = {_toml_list(sorted(solutions))}",
        "namespace_prefixes = []",
    ]
    if package_dirs:
        lines += [
            "",
            "# Detected package.json directories.",
            "[js]",
            f"projects = {_toml_list(sorted(package_dirs))}",
            "module_dirs = []",
            'extensions = [".js", ".jsx", ".ts", ".tsx", ".vue"]',
            "module_ref_calls = []",
        ]
    histogram = ", ".join(f"{s or '(none)'}={n}" for s, n in suffixes.most_common(15))
    lines += ["", f"# File extension histogram: {histogram}", ""]
    return "\n".join(lines)


def _load(args: argparse.Namespace, env: Mapping[str, str]) -> Config:
    if not args.config:
        raise ConfigError("--config PATH is required for this command")
    return load_config(Path(args.config), env)


def main(argv: Sequence[str] | None = None, env: Mapping[str, str] | None = None) -> int:
    env = os.environ if env is None else env
    args = _parser().parse_args(sys.argv[1:] if argv is None else list(argv))
    try:
        if args.command == "init":
            sys.stdout.write(_starter(Path(args.root)))
            return 0
        if args.command == "setup":
            from ddocgraph.setup import run_setup

            try:
                return run_setup(args.projects, args.config_dir, args.check)
            except KeyboardInterrupt:
                print("\nStopped.")
                return 130
        config = _load(args, env)
        if args.command == "view":
            from ddocgraph.view.serve import run_view

            return run_view(config, open_browser=not args.no_open)
        if args.command == "build":
            result = asyncio.run(TOOLS["graph_build"](config, embed=not args.no_embed, force=args.force))
        elif args.command == "check":
            result = asyncio.run(TOOLS["graph_check"](config))
        elif args.command == "stats":
            result = asyncio.run(TOOLS["graph_stats"](config))
        else:
            if args.name not in TOOLS:
                raise ConfigError(f"unknown tool '{args.name}'; known: {', '.join(TOOLS)}")
            try:
                tool_args = json.loads(args.args)
            except json.JSONDecodeError as exc:
                raise ConfigError(f"--args is not valid JSON: {exc}") from exc
            if not isinstance(tool_args, dict):
                raise ConfigError("--args must be a JSON object")
            tool = TOOLS[args.name]
            try:
                inspect.signature(tool).bind(config, **tool_args)
            except TypeError as exc:
                raise ConfigError(f"bad arguments for {args.name}: {exc}") from exc
            result = asyncio.run(tool(config, **tool_args))
    except (ConfigError, BuildError) as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2))
    return 1 if result.get("status") == "failed" else 0
