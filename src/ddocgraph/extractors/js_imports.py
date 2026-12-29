"""File-to-file import edges for JS, TS and Vue (static, dynamic, require, module-reference calls).

Regex extraction. Known limits: import text inside a string literal or JSX prose counts as an
import; `require`/`import()` with a computed argument is ignored (only the configured
module-reference calls count those); a `/*` inside a nested template literal or a regex character
class opens a comment, so imports up to the next `*/` are lost; `<script src>` of a `.vue` file gives
no edge; of chained module-reference calls (`jest.mock("a").mock("b")`) only the first is seen, and
`jest.mock?.("a")` is not seen at all. Specifiers resolve on disk, so on a case-insensitive volume one
in the wrong case counts as `import_target_not_in_graph`.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Iterator
from enum import Enum
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING

from ddocgraph.errors import ConfigError
from ddocgraph.extractors.base import ExtractionResult
from ddocgraph.extractors.csharp_refs import skip_space
from ddocgraph.jsconfig import JsProject, clear_cache, read_project
from ddocgraph.models import Constraint, Edge, EdgeType, SourceKind, file_id

if TYPE_CHECKING:
    from ddocgraph.context import BuildContext


class Bare(Enum):
    """A bare specifier that resolves to no file and is not local code."""

    EXTERNAL = "external"
    UNKNOWN_PACKAGE = "unknown_package"


EXTERNAL = Bare.EXTERNAL
UNKNOWN_PACKAGE = Bare.UNKNOWN_PACKAGE

_SCRIPT = re.compile(
    r"<script(?![\w-])(?:[^>\"']|\"[^\"]*\"|'[^']*')*>(?P<body>[\s\S]*?)</script\s*>", re.IGNORECASE
)
# Strings and escapes (`\/` in a regex literal) are matched so that comment markers in them survive.
_COMMENT_OR_LITERAL = re.compile(
    r"\"(?:\\.|[^\"\\\n])*\"|'(?:\\.|[^'\\\n])*'|`(?:\\[\s\S]|[^`\\])*`|\\."
    r"|(?P<comment>//[^\n]*|/\*[\s\S]*?\*/)"
)
_STATIC = re.compile(
    r"(?<![\w$.])(?:"
    r"import(?![\w$])(?:[\w$\s,*{}]*?(?<![\w$])from(?![\w$]))?"
    r"|export(?![\w$])\s*(?:type(?![\w$])\s*)?(?:\{[^}]*\}|\*(?:\s*as\s+[\w$]+)?)\s*from"
    r")\s*(?:'([^'\n]+)'|\"([^\"\n]+)\")"
)
# The whole first argument: a string, or a template literal without holes.
_LITERAL_ARGUMENT = re.compile(
    r"\s*(?:'([^'\n]+)'|\"([^\"\n]+)\"|`((?:(?!\$\{)[^`\n])+)`)\s*(?=[,)])"
)
_DEPENDENCY_KEYS = (
    "dependencies",
    "devDependencies",
    "peerDependencies",
    "optionalDependencies",
    "bundleDependencies",
    "bundledDependencies",
)


def script_blocks(vue_text: str) -> str:
    """Contents of every `<script>` block, each starting on the line it has in the file."""
    out = ""
    for match in _SCRIPT.finditer(vue_text):
        padding = vue_text.count("\n", 0, match.start("body")) - out.count("\n")
        out += (";" if out else "") + "\n" * padding + match.group("body")
    return out


def _strip_comments(text: str) -> str:
    def blank(match: re.Match[str]) -> str:
        if match.group("comment") is None:
            return match.group()
        return re.sub(r"[^\n]", " ", match.group())

    return _COMMENT_OR_LITERAL.sub(blank, text)


def _skip_type_argument(code: str, start: int) -> int:
    """Offset after the `<...>` at `start`; the `>` of an arrow (`<() => void>`) closes nothing."""
    depth = 0
    for i in range(start, len(code)):
        if code[i] == "<":
            depth += 1
        elif code[i] == ">" and code[i - 1] != "=":
            depth -= 1
            if depth == 0:
                return i + 1
    return len(code)


def _calls(code: str, name: str) -> Iterator[tuple[int, str | None]]:
    """`(offset, literal first argument or None)` of every call of the whole dotted `name`."""
    # A preceding dot makes it a member of something else; a spread (`...name`) does not.
    dotted = r"\s*\??\.\s*".join(re.escape(part) for part in name.split("."))
    pattern = rf"(?<![\w$])(?:(?<=\.\.\.)|(?<!\.)){dotted}(?![\w$])"
    for match in re.finditer(pattern, code):
        i = skip_space(code, match.end())
        if code.startswith("<", i):
            i = skip_space(code, _skip_type_argument(code, i))
        if not code.startswith("(", i):
            continue
        argument = _LITERAL_ARGUMENT.match(code, i + 1)
        yield match.start(), argument[argument.lastindex] if argument else None


def import_specifiers(text: str) -> list[str]:
    """Module specifiers of imports, re-exports, `import()` and `require()`, in source order."""
    code = _strip_comments(text)
    found = [(m.start(), m[m.lastindex]) for m in _STATIC.finditer(code)]
    for name in ("import", "require"):
        found.extend((pos, spec) for pos, spec in _calls(code, name) if spec is not None)
    return [spec for _, spec in sorted(found)]


def _candidate(base: Path, extensions: list[str]) -> Path | None:
    base = Path(os.path.normpath(base))
    for path in (
        base,
        *(Path(f"{base}{ext}") for ext in extensions),
        *(base / f"index{ext}" for ext in extensions),
    ):
        if os.path.isfile(path):  # `Path.is_file` raises on a too long name before Python 3.14
            return path
    return None


@lru_cache(maxsize=None)
def _dependencies(project_dir: Path) -> frozenset[str] | None:
    """Every package named in `package.json`, None when the file is missing or unreadable."""
    try:
        data = json.loads((project_dir / "package.json").read_text(encoding="utf-8-sig", errors="replace"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    names: set[str] = set()
    for key in _DEPENDENCY_KEYS:
        value = data.get(key)
        if isinstance(value, (dict, list)):
            names.update(n for n in value if isinstance(n, str))
    return frozenset(names)


def resolve(
    spec: str,
    source: Path,
    project: JsProject,
    project_dir: Path,
    module_dirs: list[Path],
    extensions: list[str],
) -> Path | None | Bare:
    """The file `spec` names, None when it is local code that is missing, else a `Bare` kind."""
    if spec in (".", "..") or spec.startswith(("./", "../")):
        return _candidate(source.parent / spec, extensions)

    matching = (
        p for p in project.aliases if (spec == p if p in project.exact_aliases else spec.startswith(p))
    )
    alias = max(matching, key=len, default=None)
    roots = ([project.base_url] if project.base_url is not None else []) + list(module_dirs)
    bases = [root / spec for root in roots]
    if alias is not None:
        rest = spec[len(alias) :].lstrip("/")
        bases = [directory / rest for directory in project.aliases[alias]] + bases
    for base in bases:
        found = _candidate(base, extensions)
        if found is not None:
            return found
    if alias:  # the catch-all key `*` (empty prefix) says nothing about where a package lives
        return None

    parts = spec.split("/")
    for root in roots:
        first = root / parts[0]
        if os.path.exists(first) or _candidate(first, extensions) is not None:
            return None
    package = "/".join(parts[:2]) if spec.startswith("@") else parts[0]
    if spec.startswith("node:") or package in (_dependencies(project_dir) or ()):
        return EXTERNAL
    return UNKNOWN_PACKAGE


def extract(ctx: BuildContext) -> ExtractionResult:
    result = ExtractionResult()
    config = ctx.config.js
    root = ctx.config.project.root
    clear_cache()
    _dependencies.cache_clear()
    for project_path in config.projects:
        project_dir = Path(os.path.normpath(root / project_path))
        if not project_dir.is_dir() or not project_dir.is_relative_to(root):
            raise ConfigError(
                f"js.projects entry is not a directory under the root: {project_path}"
                f" (config file: {ctx.config.config_path})"
            )
    # Deepest first: a file under nested projects belongs to the nearest one.
    projects = sorted(
        (Path(os.path.normpath(root / p)) for p in config.projects),
        key=lambda p: len(p.parts),
        reverse=True,
    )
    extensions = list(config.extensions)
    edges: dict[tuple[str, str, str, str], Edge] = {}
    for project_dir in projects:
        if _dependencies(project_dir) is None:
            result.bump("js_package_json_unreadable", str(project_dir / "package.json"))
        for path in read_project(project_dir).unreadable:
            result.bump("js_config_unreadable", str(path))

    for entry in ctx.files_with_suffix(*extensions):
        project_dir = next((p for p in projects if entry.abs_path.is_relative_to(p)), None)
        if project_dir is None:
            result.bump("js_files_outside_projects", entry.path)
            continue
        text = ctx.text(entry.path)
        if entry.path.lower().endswith(".vue"):
            if not _SCRIPT.search(text):
                result.bump("vue_files_without_script", entry.path)
            text = script_blocks(text)
        code = _strip_comments(text)
        specs = import_specifiers(code)
        for name in config.module_ref_calls:
            for pos, spec in _calls(code, name):
                if spec is None:
                    line = code.count("\n", 0, pos) + 1
                    result.bump("module_ref_not_literal", f"{entry.path}:{line}")
                else:
                    result.bump("module_refs_total", f"{entry.path} -> {spec}")
                    specs.append(spec)

        project = read_project(project_dir)
        module_dirs = [project_dir / d for d in config.module_dirs]
        source = file_id(entry.path)
        for spec in specs:
            sample = f"{entry.path} -> {spec}"
            result.bump("imports_total", sample)
            found = resolve(spec, entry.abs_path, project, project_dir, module_dirs, extensions)
            if found is None:
                result.bump("imports_unresolved", sample)
                continue
            if isinstance(found, Bare):
                result.bump(f"imports_{found.value}", sample)
                continue
            target = found.relative_to(root).as_posix() if found.is_relative_to(root) else None
            if target is None or not ctx.has_file(target):
                result.bump("import_target_not_in_graph", sample)
                continue
            result.bump("imports_linked", sample)
            if target == entry.path:
                continue
            edge = Edge(
                source_id=source,
                target_id=file_id(target),
                type=EdgeType.DEPENDS_ON,
                source_kind=SourceKind.JS_IMPORT,
                confidence=0.9,
                constraint=Constraint.MUST,
                label=f"import {spec}",
            )
            edges.setdefault(edge.key, edge)

    result.edges.extend(edges.values())
    return result
