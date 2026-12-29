"""Project nodes from configured solutions and csproj ProjectReference edges.

Only inventoried .csproj files become project nodes. Solution and ProjectReference paths are
matched to the inventoried spelling case-insensitively, so the result does not depend on the
file system's case sensitivity.

When a directory holds several .csproj files, each one is its own project node, while the
files in that directory take the module of the first csproj by path (see discover_owners).
The case is counted as csproj_shared_directory.
"""

from __future__ import annotations

import posixpath
import re
import xml.etree.ElementTree as ET
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING

from ddocgraph.errors import ConfigError
from ddocgraph.extractors.base import ExtractionResult
from ddocgraph.models import Constraint, Edge, EdgeType, Node, NodeType, SourceKind, project_id

if TYPE_CHECKING:
    from ddocgraph.context import BuildContext

_SLN_PROJECT = re.compile(r'^\s*Project\("[^"]*"\)\s*=\s*"[^"]*"\s*,\s*"([^"]+)"', re.MULTILINE)


def _resolve(base_dir: str, relative: str) -> str | None:
    """Repo-relative posix path of `relative` seen from `base_dir`; None when it leaves the repo."""
    joined = posixpath.normpath(posixpath.join(base_dir, relative.strip().replace("\\", "/")))
    if joined == ".." or joined.startswith("../") or posixpath.isabs(joined):
        return None
    return joined


def _read(ctx: BuildContext, path: str) -> str:
    if ctx.has_file(path):
        return ctx.text(path)
    return (ctx.config.project.root / path).read_bytes().decode("utf-8-sig", errors="replace")


def _project_references(text: str) -> list[str]:
    root = ET.fromstring(text)
    includes = []
    for element in root.iter():
        if element.tag.rsplit("}", 1)[-1] == "ProjectReference" and element.get("Include"):
            includes.append(element.get("Include"))
    return includes


def extract(ctx: BuildContext) -> ExtractionResult:
    result = ExtractionResult()
    root: Path = ctx.config.project.root
    projects: dict[str, str | None] = {}  # csproj path -> solution path (None: outside solutions)
    inventoried: dict[str, str] = {}  # lowercased csproj path -> inventoried path
    for entry in ctx.files_with_suffix(".csproj", include_tests=True):
        inventoried.setdefault(entry.path.lower(), entry.path)

    for sln in ctx.config.dotnet.solutions:
        sln_path = _resolve("", sln)
        if sln_path is None or not (root / sln_path).is_file():
            raise ConfigError(
                f"dotnet.solutions entry does not exist: {sln} (config file: {ctx.config.config_path})"
            )
        sln_dir = posixpath.dirname(sln_path)
        text = _read(ctx, sln_path)
        for match in _SLN_PROJECT.finditer(text):
            entry_path = match.group(1)
            sample = f"{sln_path}: {entry_path.replace(chr(92), '/')}"
            if not entry_path.lower().endswith(".csproj"):
                if entry_path.lower().endswith("proj"):
                    result.bump("sln_non_csproj_project", sample)
                continue  # solution folders
            resolved = _resolve(sln_dir, entry_path)
            csproj = inventoried.get(resolved.lower()) if resolved else None
            if csproj is None:
                if resolved is not None and (root / resolved).is_file():
                    result.bump("sln_project_not_inventoried", sample)
                else:
                    result.bump("sln_project_missing_on_disk", sample)
                continue
            projects.setdefault(csproj, sln_path)

    for csproj in inventoried.values():
        if csproj not in projects:
            projects[csproj] = None
            result.bump("csproj_not_in_solution", csproj)

    by_directory: dict[str, list[str]] = {}
    for csproj in projects:
        by_directory.setdefault(posixpath.dirname(csproj), []).append(csproj)
    for directory, members in by_directory.items():
        if len(members) > 1:
            result.bump("csproj_shared_directory", directory)

    for csproj, sln_path in projects.items():
        stem = PurePosixPath(csproj).stem
        result.add_node(
            Node(
                id=project_id(csproj),
                type=NodeType.PROJECT,
                path=csproj,
                name=stem,
                module=stem,
                metadata={"solution": sln_path, "in_solution": sln_path is not None},
            )
        )

    for csproj in projects:
        try:
            includes = _project_references(_read(ctx, csproj))
        except ET.ParseError:
            result.bump("csproj_parse_error", csproj)
            continue
        seen: set[str] = set()
        for include in includes:
            resolved = _resolve(posixpath.dirname(csproj), include)
            target = inventoried.get(resolved.lower()) if resolved else None
            if target is None:
                result.bump("project_reference_unresolved", f"{csproj} -> {include}")
                continue
            if target in seen:
                continue
            seen.add(target)
            result.add_edge(
                Edge(
                    source_id=project_id(csproj),
                    target_id=project_id(target),
                    type=EdgeType.DEPENDS_ON,
                    source_kind=SourceKind.CSPROJ,
                    confidence=1.0,
                    constraint=Constraint.MUST,
                )
            )
    return result
