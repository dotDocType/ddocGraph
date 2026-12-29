"""Tool functions shared by the MCP server and the CLI."""

from ddocgraph.tools.anomalies import graph_anomalies
from ddocgraph.tools.build import graph_build
from ddocgraph.tools.check import graph_check
from ddocgraph.tools.communities import graph_communities
from ddocgraph.tools.cycles import graph_cycles
from ddocgraph.tools.diff import graph_diff, graph_snapshot
from ddocgraph.tools.export import graph_export
from ddocgraph.tools.impact import graph_impact
from ddocgraph.tools.path import graph_path
from ddocgraph.tools.query import graph_query
from ddocgraph.tools.search import graph_search
from ddocgraph.tools.stats import graph_stats
from ddocgraph.tools.uses import graph_uses

TOOLS = {
    "graph_build": graph_build,
    "graph_check": graph_check,
    "graph_stats": graph_stats,
    "graph_query": graph_query,
    "graph_search": graph_search,
    "graph_impact": graph_impact,
    "graph_path": graph_path,
    "graph_cycles": graph_cycles,
    "graph_communities": graph_communities,
    "graph_snapshot": graph_snapshot,
    "graph_diff": graph_diff,
    "graph_export": graph_export,
    "graph_anomalies": graph_anomalies,
    "graph_uses": graph_uses,
}
