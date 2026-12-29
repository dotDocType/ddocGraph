"""graph_communities tool: Louvain clusters of the dependency graph."""

from __future__ import annotations

import asyncio
import json

from ddocgraph import engine
from ddocgraph.budget import DEFAULT_MAX_TOKENS, truncate_list
from ddocgraph.config import Config
from ddocgraph.sanitize import clean


SAMPLE_MEMBERS = 5


def _summary(g, community: dict) -> dict:
    """A community without its member list: the count plus the best-connected few members."""
    members = community["members"]
    ranked = sorted(members, key=lambda n: (-g.degree(n), n))[:SAMPLE_MEMBERS]
    summary = {k: v for k, v in community.items() if k != "members"}
    summary["member_count"] = len(members)
    summary["sample_members"] = ranked
    return summary


def _communities(config: Config, min_size: int, max_tokens: int) -> dict:
    max_tokens = max(0, max_tokens)
    g = engine.get_graph(config)
    communities = [_summary(g, c) for c in engine.detect_communities(g, min_size=min_size)]
    total = len(communities)
    result: dict = {"min_size": min_size, "total_communities": total}
    dropped = used = 0
    if max_tokens > 0:
        communities, used, dropped = truncate_list(communities, json.dumps, max_tokens)
    result["communities"] = communities
    result["count"] = len(communities)
    if dropped:
        result["budget"] = {
            "max_tokens": max_tokens,
            "estimated_tokens": used,
            "dropped": dropped,
            "hint": "raise max_tokens or min_size",
        }
    return result


async def graph_communities(
    config: Config, min_size: int = 3, max_tokens: int = DEFAULT_MAX_TOKENS
) -> dict:
    """Louvain communities with size, cohesion, label, dominant module and a member sample, largest first.

    Communities beyond max_tokens are dropped from the tail (0 means unbounded).
    """
    return clean(await asyncio.to_thread(_communities, config, min_size, max_tokens))
