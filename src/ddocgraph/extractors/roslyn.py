"""File-to-file C# edges from the references the compiler resolved (see roslyn_export).

At most one edge of each kind per pair of files; an edge goes to every file that declares a part
of the symbol used. Edges to files without a node are left for the pipeline to count.
"""

from __future__ import annotations

from pathlib import PureWindowsPath
from typing import TYPE_CHECKING

from ddocgraph.errors import BuildError
from ddocgraph.extractors.base import ExtractionResult
from ddocgraph.models import Constraint, Edge, EdgeType, SourceKind, file_id
from ddocgraph.roslyn_export import RoslynExport, Symbol, run_exporter

if TYPE_CHECKING:
    from ddocgraph.context import BuildContext

_WORST_PROJECTS = 5
_VERBS = {"implement": "implements", "inherit": "inherits", "inject": "injects"}

Pair = tuple[str, str]  # source and target file node ids


def shown_name(symbol: Symbol) -> str:
    """The name a label shows; a constructor is called like its type."""
    if symbol.kind != "constructor":
        return symbol.name
    return symbol.qualified.removesuffix(f".{symbol.name}").rsplit(".", 1)[-1]


def _declarations(export: RoslynExport) -> dict[tuple[str, str], tuple[str, list[str]]]:
    """`(id, project)` -> shown name and declaring file node ids."""
    declared: dict[tuple[str, str], tuple[str, list[str]]] = {}
    for symbol in export.symbols:
        key = (symbol.id, symbol.project)
        entry = declared.get(key)
        if entry is None:
            declared[key] = (shown_name(symbol), [file_id(symbol.file)])
        else:
            entry[1].append(file_id(symbol.file))
    return declared


def _edge(pair: Pair, kind: SourceKind, constraint: Constraint, label: str, metadata: dict) -> Edge:
    return Edge(
        source_id=pair[0],
        target_id=pair[1],
        type=EdgeType.DEPENDS_ON,
        source_kind=kind,
        confidence=1.0,
        constraint=constraint,
        label=label,
        metadata=metadata,
    )


def _typed_edge(
    pair: Pair, kind: SourceKind, constraint: Constraint, form: str, forms: dict[str, dict[str, int]]
) -> Edge:
    """An edge labelled with the first name, in ordinal order, used in `form`; `forms` holds all of the kind."""
    name = min(forms[form])
    others = len(set().union(*forms.values())) - 1
    metadata = {"line": forms[form][name], "others": others}
    return _edge(pair, kind, constraint, f"{_VERBS[form]} {name}", metadata)


def _edges(export: RoslynExport) -> list[Edge]:
    declared = _declarations(export)
    # A file shared by projects has one use per project, so references are lines, not uses.
    refs: dict[Pair, dict[str, set[int]]] = {}  # name -> lines it is used on
    bases: dict[Pair, dict[str, dict[str, int]]] = {}  # form -> name -> first line
    injected: dict[Pair, dict[str, dict[str, int]]] = {}
    for use in export.uses:
        declaration = declared.get((use.symbol, use.project))
        if declaration is None:
            raise BuildError(f"exporter output: use of unknown symbol {use.symbol} in {use.project}")
        name, targets = declaration
        source = file_id(use.file)
        for target in targets:
            if target == source:
                continue
            pair = (source, target)
            refs.setdefault(pair, {}).setdefault(name, set()).add(use.line)
            if use.form != "ref":
                typed = injected if use.form == "inject" else bases
                lines = typed.setdefault(pair, {}).setdefault(use.form, {})
                lines[name] = min(lines.get(name, use.line), use.line)

    edges: list[Edge] = []
    for pair, forms in bases.items():
        must = "implement" in forms
        edges.append(
            _typed_edge(
                pair,
                SourceKind.ROSLYN_INHERIT,
                Constraint.MUST if must else Constraint.SHOULD,
                "implement" if must else "inherit",
                forms,
            )
        )
    for pair, forms in injected.items():
        edges.append(_typed_edge(pair, SourceKind.ROSLYN_DI, Constraint.SHOULD, "inject", forms))
    for pair, names in refs.items():
        example = min(names, key=lambda n: (-len(names[n]), n))
        metadata = {
            "references": sum(map(len, names.values())),
            "members": len(names),
            "example": example,
            "line": min(names[example]),
        }
        edges.append(_edge(pair, SourceKind.ROSLYN_REF, Constraint.SHOULD, example, metadata))
    return edges


def _leaves_root(path: str) -> bool:
    """True for a `../` path, or an absolute one: on Windows a project on another drive has no relative path."""
    return path.startswith("../") or PureWindowsPath(path).is_absolute()


def _not_compiled(ctx: BuildContext, export: RoslynExport) -> list[str]:
    """Inventoried .cs files that no project compiles."""
    return [f.path for f in ctx.files_with_suffix(".cs") if f.path not in export.files]


def summary(ctx: BuildContext) -> dict:
    """The `roslyn` meta value: totals and the projects with the lowest share of resolved names."""
    export = ctx.roslyn
    worst = sorted(
        (p for p in export.projects if p.unresolved),
        key=lambda p: (p.resolved / (p.resolved + p.unresolved), p.path),
    )[:_WORST_PROJECTS]
    return {
        "resolved": sum(p.resolved for p in export.projects),
        "unresolved": sum(p.unresolved for p in export.projects),
        "files_not_compiled": len(_not_compiled(ctx, export)),
        "worst": [
            {"project": p.path, "resolved": p.resolved, "unresolved": p.unresolved} for p in worst
        ],
    }


def extract(ctx: BuildContext) -> ExtractionResult:
    request = {
        "root": str(ctx.config.project.root),
        "solutions": list(ctx.config.dotnet.solutions),
        "projects": [f.path for f in ctx.files_with_suffix(".csproj")],
        "files": [f.path for f in ctx.files_with_suffix(".cs")],
    }
    export = run_exporter(request, ctx.config.roslyn.timeout_seconds, ctx.cancelled)
    ctx.roslyn = export

    result = ExtractionResult(edges=_edges(export))
    result.counters.update(export.counters)
    result.samples.update({key: list(samples) for key, samples in export.samples.items()})
    for project in export.projects:
        if not project.loaded:
            result.bump("projects_failed", project.path)
        if _leaves_root(project.path):
            result.bump("projects_outside_root", project.path)
    result.counters["projects_loaded"] = sum(p.loaded for p in export.projects)
    result.counters["references_resolved"] = sum(p.resolved for p in export.projects)
    result.counters["references_unresolved"] = sum(p.unresolved for p in export.projects)
    for path in _not_compiled(ctx, export):
        result.bump("files_not_compiled", path)
        result.node_metadata[file_id(path)] = {"compiled": False}
    return result
