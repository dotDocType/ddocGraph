"""MCP server (mcp 2.x MCPServer): loads the config once at start and registers the graph tools."""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping
from pathlib import Path

from mcp.server.mcpserver import MCPServer

from ddocgraph.budget import DEFAULT_MAX_TOKENS
from ddocgraph.config import load_config
from ddocgraph.errors import ConfigError
from ddocgraph.tools import (
    anomalies,
    build,
    check,
    communities,
    cycles,
    diff,
    export,
    impact,
    path,
    query,
    search,
    stats,
    uses,
)

ENV_CONFIG = "DDOCGRAPH_CONFIG"


def create_server(env: Mapping[str, str]) -> MCPServer:
    if not env.get(ENV_CONFIG):
        raise ConfigError(f"{ENV_CONFIG} is not set; point it at the ddocgraph TOML config file")
    config = load_config(Path(env[ENV_CONFIG]), env)

    mcp = MCPServer(
        "ddocgraph",
        instructions=(
            "Code knowledge graph for the configured repository. "
            "Use graph_build to (re)build the index, graph_check to see whether it is stale, "
            "graph_stats for health metrics and graph_query to explore nodes and edges. "
            "graph_search finds nodes by meaning and needs an [embedding] section. "
            "graph_uses says who uses a C# type or member and on which line "
            "(needs the roslyn extractor). "
            "graph_impact lists what a change to some files affects; graph_path finds the shortest "
            "dependency path between two files; graph_cycles finds circular dependencies "
            '(types="project" for project-level cycles, the usual use); graph_communities clusters '
            "the graph; graph_snapshot, graph_diff and graph_export write or compare dumps and "
            "diagrams at explicit paths; graph_anomalies reports coupling that structure does not "
            "explain. Project nodes are not linked to file nodes. Results that grow with the graph "
            "are cut to max_tokens (0 means unbounded) with complete counts."
        ),
    )

    @mcp.tool()
    async def graph_build(embed: bool = True, force: bool = False) -> dict:
        """Build the graph and swap it in when healthy; the live DB is untouched on failure."""
        return await build.graph_build(config, embed=embed, force=force)

    @mcp.tool()
    async def graph_check(max_tokens: int = DEFAULT_MAX_TOKENS, offset: int = 0) -> dict:
        """Report whether the live graph is stale; counts are complete.

        The added, removed and changed path lists are paged as one stream in that order within
        max_tokens. When has_more is true, call again with offset=next_offset for the next page.
        """
        return await check.graph_check(config, max_tokens, offset)

    @mcp.tool()
    async def graph_stats(max_tokens: int = DEFAULT_MAX_TOKENS) -> dict:
        """Totals by type, module, edge type, source kind and tier, build counters and the share of
        resolved C# references (with the roslyn extractor)."""
        return await stats.graph_stats(config, max_tokens)

    @mcp.tool()
    async def graph_query(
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

        Node mode pages edges_out then edges_in as one stream within max_tokens; the edge counts
        are complete. List mode pages `nodes` inside the `limit` window: limit caps the list,
        offset and has_more walk that window, total_matched counts every match. When has_more is
        true, call again with offset=next_offset for the next page.
        """
        return await query.graph_query(
            config,
            node_id=node_id,
            path=path,
            type=type,
            module=module,
            role=role,
            name=name,
            route=route,
            limit=limit,
            max_tokens=max_tokens,
            offset=offset,
        )

    @mcp.tool()
    async def graph_search(
        query: str,
        limit: int = search.DEFAULT_LIMIT,
        threshold: float = search.DEFAULT_THRESHOLD,
        type: str = "",
        module: str = "",
        max_tokens: int = DEFAULT_MAX_TOKENS,
        offset: int = 0,
    ) -> dict:
        """Semantic search over graph nodes; needs an [embedding] section and built vectors.

        `results` pages the hits inside the `limit` window within max_tokens; total_matched counts
        every hit at or above threshold. When has_more is true, call again with offset=next_offset.
        """
        return await search.graph_search(
            config, query, limit, threshold, type, module, max_tokens, offset
        )

    @mcp.tool()
    async def graph_impact(
        changed_files: list[str],
        depth: int = 2,
        minimal: bool = False,
        max_tokens: int = DEFAULT_MAX_TOKENS,
        offset: int = 0,
    ) -> dict:
        """Files and projects affected by changing the given files, classed MUST/SHOULD/MAY.

        With an embedder, a file that is not a node is matched semantically and marked as a guess.
        `affected` is paged strongest first within max_tokens; total_affected counts every hit.
        When has_more is true, call again with offset=next_offset for the next page.
        """
        return await impact.graph_impact(config, changed_files, depth, minimal, max_tokens, offset)

    @mcp.tool()
    async def graph_path(
        source_path: str,
        target_path: str,
        tiers: str = "EXTRACTED,INFERRED",
        via_implementations: bool = False,
    ) -> dict:
        """Shortest directed dependency path between two files; co-change edges are never followed.

        via_implementations also steps from an interface file to its implementers.
        """
        return await path.graph_path(
            config, source_path, target_path, tiers, via_implementations
        )

    @mcp.tool()
    async def graph_cycles(
        tiers: str = "EXTRACTED,INFERRED",
        types: str = "",
        scope: str = "",
        max_cycles: int = 100,
        max_tokens: int = DEFAULT_MAX_TOKENS,
        offset: int = 0,
    ) -> dict:
        """Circular dependencies, at most max_cycles; types="project" gives project-level cycles.

        Co-change edges are never followed.

        Cycles are paged within max_tokens in a stable order. When has_more is true, call again
        with offset=next_offset for the next page.
        """
        return await cycles.graph_cycles(config, tiers, types, scope, max_cycles, max_tokens, offset)

    @mcp.tool()
    async def graph_communities(min_size: int = 3, max_tokens: int = DEFAULT_MAX_TOKENS) -> dict:
        """Louvain communities with size, cohesion, label and dominant module, largest first."""
        return await communities.graph_communities(config, min_size, max_tokens)

    @mcp.tool()
    async def graph_snapshot(output_path: str) -> dict:
        """Write the live graph to a JSON snapshot at output_path."""
        return await diff.graph_snapshot(config, output_path)

    @mcp.tool()
    async def graph_diff(
        base_snapshot_path: str, max_tokens: int = DEFAULT_MAX_TOKENS, offset: int = 0
    ) -> dict:
        """Compare the live graph with a snapshot: added and removed nodes and edges.

        The change lists are paged as one stream in output order within max_tokens; the summary
        counts are complete. When has_more is true, call again with offset=next_offset for the
        next page.
        """
        return await diff.graph_diff(config, base_snapshot_path, max_tokens, offset)

    @mcp.tool()
    async def graph_export(
        format: str, output_path: str, scope: str = "", depth: int = 2
    ) -> dict:
        """Write a mermaid or dot diagram to output_path; scope (module or path prefix) plus depth hops."""
        return await export.graph_export(config, format, output_path, scope, depth)

    @mcp.tool()
    async def graph_anomalies(
        rules: str = "", max_tokens: int = DEFAULT_MAX_TOKENS, offset: int = 0
    ) -> dict:
        """Run anomaly rules (comma-separated names, empty for all) and list their findings.

        Findings of all rules are paged as one stream in rule order within max_tokens; per-rule
        totals are complete. When has_more is true, call again with offset=next_offset for the
        next page.
        """
        return await anomalies.graph_anomalies(config, rules, max_tokens, offset)

    @mcp.tool()
    async def graph_uses(
        symbol: str,
        path: str | None = None,
        max_tokens: int = DEFAULT_MAX_TOKENS,
        offset: int = 0,
    ) -> dict:
        """Who uses a C# type or member, and on which line; needs the roslyn extractor.

        symbol is a simple name, a dotted suffix, or, for one overload, a whole display as printed
        here or a documentation id; path, a repo-relative path, keeps the symbols declared in that
        file. Uses through an interface or overridden member are marked with via; names the compiler
        did not bind are possible_uses; registrations say which implementation the type, or the type
        that declares the member, is registered with for dependency injection. Declarations,
        implementations, registrations, uses and possible uses are paged as one stream within max_tokens; counts are complete. Several matching members give
        candidates instead. When has_more is true, call again with offset=next_offset.
        """
        return await uses.graph_uses(config, symbol, path, max_tokens, offset)

    return mcp


def main() -> None:
    try:
        server = create_server(os.environ)
    except ConfigError as exc:
        print(exc, file=sys.stderr)  # stdout belongs to the protocol
        raise SystemExit(2) from None
    server.run()


if __name__ == "__main__":
    main()
