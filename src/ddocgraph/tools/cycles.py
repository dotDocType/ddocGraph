"""graph_cycles tool: circular dependencies."""

from __future__ import annotations

import asyncio
import json

from ddocgraph import engine
from ddocgraph.budget import DEFAULT_MAX_TOKENS, offset_error, page, paging_budget
from ddocgraph.config import Config
from ddocgraph.models import NodeType
from ddocgraph.sanitize import clean


def _cycles(
    config: Config, tiers: str, types: str, scope: str, max_cycles: int, max_tokens: int, offset: int
) -> dict:
    if (err := offset_error(offset)) is not None:
        return {"error": err}
    try:
        allowed = engine.parse_tiers(tiers)
    except ValueError as exc:
        return {"error": str(exc)}
    node_types = {t.strip() for t in (types or "").split(",") if t.strip()} or None
    unknown = sorted((node_types or set()) - {str(t) for t in NodeType})
    if unknown:
        return {"error": f"unknown node type(s) {unknown}; use {[str(t) for t in NodeType]}"}
    max_cycles = max(1, max_cycles)
    max_tokens = max(0, max_tokens)
    g = engine.get_graph(config)

    found, truncated = engine.find_cycles(g, allowed, node_types, max_cycles, scope)
    # networkx starts a cycle anywhere, depending on the hash seed; the smallest id makes paging stable.
    starts = [cycle.index(min(cycle)) for cycle in found]
    cycles = [
        [{key: g.nodes[nid][key] for key in ("id", "name", "path", "type", "module")} for nid in cycle]
        for cycle in sorted(cycle[i:] + cycle[:i] for cycle, i in zip(found, starts))
    ]
    total = len(cycles)
    try:
        kept, meta, used = page(cycles, offset, json.dumps, max_tokens)
    except ValueError as exc:
        return {"error": str(exc)}
    result: dict = {"cycles": kept, "count": len(kept), "found": total, "truncated": truncated, **meta}
    if budget := paging_budget(
        max_tokens, used, total, meta, "narrow with types or scope, follow next_offset or raise max_tokens"
    ):
        result["truncated"] = True
        result["budget"] = budget
    result.update(
        scope=scope or "all",
        types=sorted(node_types) if node_types else "all",
        tiers=sorted(allowed),
        max_cycles=max_cycles,
    )
    if truncated:
        result["hint"] = (
            "more cycles exist; file-level cycles are often mutual same-namespace usings, "
            'use types="project" for project-level cycles or narrow with scope'
        )
    return result


async def graph_cycles(
    config: Config,
    tiers: str = "EXTRACTED,INFERRED",
    types: str = "",
    scope: str = "",
    max_cycles: int = 100,
    max_tokens: int = DEFAULT_MAX_TOKENS,
    offset: int = 0,
) -> dict:
    """Circular dependencies, at most max_cycles; co-change edges are never followed.

    `found` counts the cycles found (at most max_cycles); `count` is the number on this page (within max_tokens); `offset` indexes the
    cycles, sorted by node ids, and `next_offset` continues them. When max_cycles cuts the search,
    another process may find other cycles: raise it, or narrow with types or scope, before paging.
    `types` restricts to node types; types="project" (project-level cycles) is the usual use, since
    file-level cycles are dominated by mutual same-namespace usings.
    """
    return clean(await asyncio.to_thread(_cycles, config, tiers, types, scope, max_cycles, max_tokens, offset))
