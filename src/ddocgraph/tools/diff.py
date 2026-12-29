"""graph_snapshot and graph_diff tools: dump the graph to JSON and compare against a dump."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import networkx as nx

from ddocgraph import engine
from ddocgraph.budget import DEFAULT_MAX_TOKENS, offset_error, page_lists, paging_budget
from ddocgraph.config import Config
from ddocgraph.sanitize import clean
from ddocgraph.store import SCHEMA_VERSION

_EdgeKey = tuple[str, str, str, str]
_LISTS = (
    "added_nodes",
    "removed_nodes",
    "added_edges",
    "removed_edges",
    "changed_constraints",
    "changed_tiers",
)


def _serialize(g: nx.DiGraph) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    nodes = [
        {key: data[key] for key in ("id", "type", "path", "name", "module", "summary", "metadata")}
        for _, data in sorted(g.nodes(data=True))
    ]
    edges = [
        {"source_id": source, "target_id": target, **attrs}
        for source, target, data in sorted(g.edges(data=True), key=lambda e: (e[0], e[1]))
        for attrs in sorted(data["all"], key=lambda a: (a["type"], a["source_kind"]))
    ]
    return nodes, edges


def _edge_key(edge: dict[str, Any]) -> _EdgeKey:
    return (edge["source_id"], edge["target_id"], edge["type"], edge["source_kind"])


def _snapshot(config: Config, output_path: str) -> dict:
    if not output_path or not output_path.strip():
        return {"error": "output_path is required: the snapshot is written only to the path you give"}
    g, meta = engine.get_graph_and_meta(config)
    nodes, edges = _serialize(g)
    snapshot = {"schema_version": SCHEMA_VERSION, "meta": meta, "nodes": nodes, "edges": edges}
    path = Path(output_path).expanduser().resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(snapshot, indent=2, sort_keys=True), encoding="utf-8", newline="\n")
    return {"snapshot_path": str(path), "node_count": len(nodes), "edge_count": len(edges)}


def _load_snapshot(path: str) -> dict[str, Any]:
    data = json.loads(Path(path).expanduser().read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict) or data.get("schema_version") != SCHEMA_VERSION:
        found = data.get("schema_version") if isinstance(data, dict) else None
        raise ValueError(f"unsupported snapshot schema_version {found}; expected {SCHEMA_VERSION}")
    return data


def _diff(config: Config, base_snapshot_path: str, max_tokens: int, offset: int) -> dict:
    if (err := offset_error(offset)) is not None:
        return {"error": err}
    try:
        base = _load_snapshot(base_snapshot_path)
        base_nodes = {n["id"]: n for n in base.get("nodes", [])}
        base_edges = {_edge_key(e): e for e in base.get("edges", [])}
    except FileNotFoundError:
        return {"error": f"Snapshot not found: {base_snapshot_path}"}
    except (OSError, ValueError) as exc:  # includes json.JSONDecodeError
        return {"error": f"Failed to load snapshot: {exc}"}
    except (KeyError, TypeError) as exc:
        return {"error": f"Failed to load snapshot: malformed node or edge entry ({exc!r})"}

    nodes, edges = _serialize(engine.get_graph(config))
    curr_nodes = {n["id"]: n for n in nodes}
    curr_edges = {_edge_key(e): e for e in edges}

    added_nodes = [curr_nodes[i] for i in sorted(curr_nodes.keys() - base_nodes.keys())]
    removed_nodes = [base_nodes[i] for i in sorted(base_nodes.keys() - curr_nodes.keys())]
    added_edges = [curr_edges[k] for k in sorted(curr_edges.keys() - base_edges.keys())]
    removed_edges = [base_edges[k] for k in sorted(base_edges.keys() - curr_edges.keys())]

    changed_constraints: list[dict[str, Any]] = []
    changed_tiers: list[dict[str, Any]] = []
    for key in sorted(base_edges.keys() & curr_edges.keys()):
        before, after = base_edges[key], curr_edges[key]
        ident = dict(zip(("source_id", "target_id", "type", "source_kind"), key, strict=True))
        if before.get("constraint") != after.get("constraint"):
            changed_constraints.append(
                {**ident, "before": before.get("constraint"), "after": after.get("constraint")}
            )
        if before.get("tier") != after.get("tier"):
            changed_tiers.append({**ident, "before": before.get("tier"), "after": after.get("tier")})

    result: dict[str, Any] = {
        "base_snapshot": {
            "path": str(Path(base_snapshot_path).expanduser().resolve()),
            "node_count": len(base_nodes),
            "edge_count": len(base_edges),
        },
        "current": {"node_count": len(curr_nodes), "edge_count": len(curr_edges)},
        "summary": {
            "added_nodes": len(added_nodes),
            "removed_nodes": len(removed_nodes),
            "added_edges": len(added_edges),
            "removed_edges": len(removed_edges),
            "changed_constraints": len(changed_constraints),
            "changed_tiers": len(changed_tiers),
        },
        "added_nodes": added_nodes,
        "removed_nodes": removed_nodes,
        "added_edges": added_edges,
        "removed_edges": removed_edges,
        "changed_constraints": changed_constraints,
        "changed_tiers": changed_tiers,
    }
    try:
        lists, meta, used = page_lists(
            {key: result[key] for key in _LISTS}, offset, json.dumps, max(0, max_tokens)
        )
    except ValueError as exc:
        return {"error": str(exc)}
    result.update(lists)
    result.update(meta)
    if budget := paging_budget(
        max_tokens,
        used,
        sum(result["summary"].values()),
        meta,
        "summary counts are complete; follow next_offset or raise max_tokens",
    ):
        result["budget"] = budget
    return result


async def graph_snapshot(config: Config, output_path: str) -> dict:
    """Write the full graph (meta, nodes, every edge) as JSON to output_path, and nowhere else."""
    return clean(await asyncio.to_thread(_snapshot, config, output_path))


async def graph_diff(
    config: Config, base_snapshot_path: str, max_tokens: int = DEFAULT_MAX_TOKENS, offset: int = 0
) -> dict:
    """Diff the live graph against a snapshot; edges are keyed by (source, target, type, source_kind).

    The change lists are paged as one stream in output order: `offset` indexes it, `next_offset`
    continues it; the summary counts are always complete (0 max_tokens means unbounded).
    """
    return clean(await asyncio.to_thread(_diff, config, base_snapshot_path, max_tokens, offset))
