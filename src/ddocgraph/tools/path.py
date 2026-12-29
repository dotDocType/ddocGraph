"""graph_path tool: tier-filtered directed shortest path between two files."""

from __future__ import annotations

import asyncio

from ddocgraph import engine
from ddocgraph.config import Config
from ddocgraph.models import NodeType
from ddocgraph.sanitize import clean
from ddocgraph.tools.impact import PROJECT_NOTE


def _is_project(g, node_id: str) -> bool:
    return g.nodes[node_id]["type"] == str(NodeType.PROJECT)


def _path(
    config: Config, source_path: str, target_path: str, tiers: str, via_implementations: bool
) -> dict:
    try:
        allowed = engine.parse_tiers(tiers)
    except ValueError as exc:
        return {"error": str(exc)}
    g = engine.get_graph(config)
    source_id = engine.find_node_by_path(g, source_path)
    if source_id is None:
        return {"error": f"source not found: {source_path}"}
    target_id = engine.find_node_by_path(g, target_path)
    if target_id is None:
        return {"error": f"target not found: {target_path}"}

    ambiguous = {
        arg: found
        for arg in (source_path, target_path)
        if len(found := engine.suffix_matches(g, arg)) > 1
    }
    node_ids = engine.shortest_path(g, source_id, target_id, allowed, via_implementations)
    if node_ids is None:
        result = {
            "error": "no path",
            "source": source_path,
            "target": target_path,
            "tiers": sorted(allowed),
        }
        if "INFERRED" not in allowed:
            result["hint"] = "retry with the default tiers to include INFERRED edges"
        if _is_project(g, source_id) != _is_project(g, target_id):
            result["note"] = PROJECT_NOTE
        if ambiguous:
            result["ambiguous"] = ambiguous
        return result

    hops = [
        {key: g.nodes[nid][key] for key in ("name", "path", "type", "module")} for nid in node_ids
    ]
    edges = []
    for u, v in zip(node_ids, node_ids[1:]):
        parallel = (
            engine.dependency_edges(g.edges[u, v], allowed) if g.has_edge(u, v) else []
        )
        implemented_by = not parallel
        if implemented_by:
            parallel = engine.implements_edges(g, v, u, allowed)
        edge = parallel[0]
        edges.append(
            {
                "type": "implemented_by" if implemented_by else edge["type"],
                "source_kind": edge["source_kind"],
                "tier": edge["tier"],
                "constraint": edge["constraint"],
                "label": edge["label"],
                "parallel_kinds": sorted({e["source_kind"] for e in parallel}),
            }
        )
    result = {"hops": hops, "edges": edges, "length": len(hops) - 1, "tiers": sorted(allowed)}
    if ambiguous:
        result["ambiguous"] = ambiguous
    return result


async def graph_path(
    config: Config,
    source_path: str,
    target_path: str,
    tiers: str = "EXTRACTED,INFERRED",
    via_implementations: bool = False,
) -> dict:
    """Shortest directed dependency path between two files; co-change edges are never followed.

    via_implementations also steps from an interface file to its implementers.
    """
    return clean(
        await asyncio.to_thread(
            _path, config, source_path, target_path, tiers, via_implementations
        )
    )
