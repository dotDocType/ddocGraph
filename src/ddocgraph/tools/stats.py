"""graph_stats tool."""

from __future__ import annotations

import asyncio
import json

from ddocgraph import engine
from ddocgraph.budget import DEFAULT_MAX_TOKENS, truncate_list
from ddocgraph.config import Config
from ddocgraph.sanitize import clean


def _stats(config: Config, max_tokens: int) -> dict:
    g, meta, counters, vector_ids, _ = engine.get_snapshot(config)
    stats = engine.get_stats(g, counters, meta, len(vector_ids))
    modules = sorted(stats["nodes_by_module"].items(), key=lambda kv: (-kv[1], kv[0]))
    stats["modules_total"] = len(modules)
    if max(0, max_tokens) > 0:
        modules, used, dropped = truncate_list(modules, json.dumps, max_tokens)
        if dropped:
            stats["budget"] = {
                "max_tokens": max_tokens,
                "estimated_tokens": used,
                "dropped": dropped,
                "hint": "nodes_by_module keeps the largest modules; raise max_tokens for all",
            }
    stats["nodes_by_module"] = dict(modules)
    return stats


async def graph_stats(config: Config, max_tokens: int = DEFAULT_MAX_TOKENS) -> dict:
    """Totals by type, module, edge type, source kind and tier, build counters and the share of
    resolved C# references (with the roslyn extractor).

    nodes_by_module lists the largest modules first within max_tokens (0 means unbounded).
    """
    return clean(await asyncio.to_thread(_stats, config, max_tokens))
