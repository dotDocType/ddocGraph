"""graph_export tool: Mermaid and Graphviz DOT diagrams."""

from __future__ import annotations

import asyncio
from collections import deque
from pathlib import Path

import networkx as nx

from ddocgraph import engine
from ddocgraph.config import Config
from ddocgraph.sanitize import clean

SUPPORTED_FORMATS = ("dot", "mermaid")
MAX_UNSCOPED_NODES = 500


def _select(g: nx.DiGraph, scope: str, depth: int) -> list[str]:
    """Nodes of the scope plus the nodes within `depth` hops of them in either direction."""
    if not scope:
        return sorted(g.nodes)
    seeds = [n for n, data in g.nodes(data=True) if engine.in_scope(data, scope)]
    seen = set(seeds)
    queue = deque((n, 0) for n in seeds)
    while queue:
        node, dist = queue.popleft()
        if dist >= depth:
            continue
        for neighbour in (*g.successors(node), *g.predecessors(node)):
            if neighbour not in seen:
                seen.add(neighbour)
                queue.append((neighbour, dist + 1))
    return sorted(seen)


def _label(text: str) -> str:
    return text.replace("\\", "/").replace('"', "'")


def _mermaid(g: nx.DiGraph, ids: list[str], index: dict[str, str]) -> tuple[str, int]:
    lines = ["graph LR"]
    for node_id in ids:
        lines.append(f'    {index[node_id]}["{_label(g.nodes[node_id]["name"])}"]')
    edges = 0
    for source in ids:
        for target in g.successors(source):
            if target not in index:
                continue
            edge = g.edges[source, target]
            if edge["constraint"] == "MUST":
                arrow = "==>"
            elif edge["constraint"] == "MAY":
                arrow = f"-.->|{edge['type']}|"
            else:
                arrow = f"-->|{edge['type']}|"
            lines.append(f"    {index[source]} {arrow} {index[target]}")
            edges += 1
    return "\n".join(lines) + "\n", edges


def _dot(g: nx.DiGraph, ids: list[str], index: dict[str, str]) -> tuple[str, int]:
    lines = [
        "digraph DependencyGraph {",
        "    rankdir=LR;",
        '    node [shape=box, style="rounded,filled", fontsize=10];',
        "    edge [fontsize=8];",
    ]
    modules = sorted({g.nodes[n]["module"] for n in ids})
    for number, module in enumerate(modules):
        lines.append(f"    subgraph cluster_{number} {{")
        lines.append(f'        label="{_label(module)}";')
        for node_id in ids:
            if g.nodes[node_id]["module"] == module:
                lines.append(f'        {index[node_id]} [label="{_label(g.nodes[node_id]["name"])}"];')
        lines.append("    }")
    edges = 0
    for source in ids:
        for target in g.successors(source):
            if target not in index:
                continue
            edge = g.edges[source, target]
            style = ""
            if edge["constraint"] == "MUST":
                style = ", style=bold"
            elif edge["constraint"] == "MAY":
                style = ", style=dashed"
            lines.append(f'    {index[source]} -> {index[target]} [label="{edge["type"]}"{style}];')
            edges += 1
    lines.append("}")
    return "\n".join(lines) + "\n", edges


def _export(config: Config, format: str, output_path: str, scope: str, depth: int) -> dict:
    fmt = (format or "").strip().lower()
    if fmt not in SUPPORTED_FORMATS:
        return {"error": f"Unsupported format: {format}. Supported formats: {', '.join(SUPPORTED_FORMATS)}"}
    if not output_path or not output_path.strip():
        return {"error": "output_path is required: the diagram is written only to the path you give"}
    g = engine.get_graph(config)
    if not scope and g.number_of_nodes() > MAX_UNSCOPED_NODES:
        return {
            "error": (
                f"The graph has {g.number_of_nodes()} nodes, more than {MAX_UNSCOPED_NODES}; "
                "pass a scope (a module name or a path prefix) to export a part of it"
            )
        }
    ids = _select(g, scope, max(0, depth))
    if not ids:
        return {"error": f"No node matches scope {scope!r}"}
    index = {node_id: f"n{i}" for i, node_id in enumerate(ids)}
    content, edges = (_mermaid if fmt == "mermaid" else _dot)(g, ids, index)
    path = Path(output_path).expanduser().resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8", newline="\n")
    return {
        "format": fmt,
        "output_path": str(path),
        "scope": scope or "all",
        "depth": max(0, depth),
        "nodes_exported": len(ids),
        "edges_exported": edges,
    }


async def graph_export(
    config: Config, format: str, output_path: str, scope: str = "", depth: int = 2
) -> dict:
    """Write a mermaid or dot diagram to output_path; scope (module or path prefix) plus depth hops."""
    return clean(await asyncio.to_thread(_export, config, format, output_path, scope, depth))
