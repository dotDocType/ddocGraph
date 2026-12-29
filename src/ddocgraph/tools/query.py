"""graph_query tool: explore nodes and their edges."""

from __future__ import annotations

import asyncio
import json

import networkx as nx

from ddocgraph import engine
from ddocgraph.budget import DEFAULT_MAX_TOKENS, offset_error, page, page_lists, paging_budget
from ddocgraph.config import Config
from ddocgraph.models import NodeType
from ddocgraph.sanitize import clean


def _node(g: nx.DiGraph, node_id: str) -> dict:
    return {**g.nodes[node_id], "degree": g.degree(node_id)}


def _query(
    config: Config,
    node_id: str | None,
    path: str | None,
    type: str | None,
    module: str | None,
    role: str | None,
    name: str | None,
    route: str | None,
    limit: int,
    max_tokens: int,
    offset: int,
) -> dict:
    if (err := offset_error(offset)) is not None:
        return {"error": err}
    if type and type not in {str(t) for t in NodeType}:
        return {"error": f"unknown node type {type!r}; supported types: {[str(t) for t in NodeType]}"}
    max_tokens = max(0, max_tokens)
    g = engine.get_graph(config)

    if node_id:
        if node_id not in g:
            return {"error": f"Node {node_id} not found"}
        edges_out = [
            {"target_id": succ, "target_name": g.nodes[succ]["name"], **g.edges[node_id, succ]}
            for succ in sorted(g.successors(node_id))
        ]
        edges_in = [
            {"source_id": pred, "source_name": g.nodes[pred]["name"], **g.edges[pred, node_id]}
            for pred in sorted(g.predecessors(node_id))
        ]
        result = {
            "node": _node(g, node_id),
            "edges_out": edges_out,
            "edges_in": edges_in,
            "out_count": len(edges_out),
            "in_count": len(edges_in),
            "total_connections": len(edges_out) + len(edges_in),
        }
        try:
            lists, meta, used = page_lists(
                {"edges_out": edges_out, "edges_in": edges_in}, offset, json.dumps, max_tokens
            )
        except ValueError as exc:
            return {"error": str(exc)}
        result.update(lists)
        result.update(meta)
        if budget := paging_budget(
            max_tokens,
            used,
            result["total_connections"],
            meta,
            "edges_out then edges_in are paged as one stream; counts are complete, follow next_offset",
        ):
            result["budget"] = budget
        return result

    matched = engine.find_nodes(g, path=path, type=type, module=module, role=role, name=name, route=route)
    nodes = [_node(g, nid) for nid in matched[: max(0, limit)]]
    try:
        nodes, meta, used = page(nodes, offset, json.dumps, max_tokens)
    except ValueError as exc:
        return {"error": str(exc)}
    result: dict = {"nodes": nodes, "total_matched": len(matched), **meta}
    if budget := paging_budget(
        max_tokens,
        used,
        min(len(matched), max(0, limit)),
        meta,
        "narrow with path/type/module/role/name/route, lower limit or follow next_offset",
    ):
        result["budget"] = budget
    result["total_nodes"] = len(result["nodes"])
    return result


async def graph_query(
    config: Config,
    node_id: str | None = None,
    path: str | None = None,
    type: str | None = None,
    module: str | None = None,
    role: str | None = None,
    name: str | None = None,
    route: str | None = None,
    limit: int = 20,
    max_tokens: int = DEFAULT_MAX_TOKENS,
    offset: int = 0,
) -> dict:
    """Look up one node with all its in/out edges, or list nodes by filters.

    Node mode pages edges_out then edges_in as one stream; list mode pages `nodes` inside the
    `limit` window (`limit` caps the list, `total_matched` counts every match). `offset` indexes
    the stream or window and `next_offset` continues it.
    """
    return clean(
        await asyncio.to_thread(
            _query, config, node_id, path, type, module, role, name, route, limit, max_tokens, offset
        )
    )
