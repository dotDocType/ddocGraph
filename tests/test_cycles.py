import time
import json

import pytest

from conftest import fedge, fnode, serve_graph
from ddocgraph.models import EdgeType, NodeType, SourceKind
from ddocgraph.tools.cycles import graph_cycles


def _ring(monkeypatch, tmp_path, kind, extra_nodes=(), extra_edges=()):
    nodes = [fnode("A", module="web"), fnode("B", module="web"), fnode("C", module="core"), *extra_nodes]
    edges = [fedge("A", "B", kind), fedge("B", "C", kind), fedge("C", "A", kind), *extra_edges]
    return serve_graph(monkeypatch, tmp_path, nodes, edges)


async def test_detect_simple_cycle(monkeypatch, tmp_path):
    result = await graph_cycles(_ring(monkeypatch, tmp_path, SourceKind.CSPROJ))
    assert result["count"] == 1 and not result["truncated"]
    assert {h["path"] for h in result["cycles"][0]} == {"A", "B", "C"}


async def test_acyclic_graph(monkeypatch, tmp_path):
    config = serve_graph(monkeypatch, tmp_path, [fnode("A"), fnode("B")], [fedge("A", "B")])
    assert (await graph_cycles(config))["cycles"] == []


async def test_default_tiers_include_inferred(monkeypatch, tmp_path):
    inferred = await graph_cycles(_ring(monkeypatch, tmp_path, SourceKind.CS_USING))
    assert inferred["count"] == 1
    assert inferred["tiers"] == ["EXTRACTED", "INFERRED"]
    assert (await graph_cycles(_ring(monkeypatch, tmp_path, SourceKind.CS_USING), tiers="EXTRACTED"))["count"] == 0


async def test_mixed_tier_cycle_needs_every_edge_in_tier(monkeypatch, tmp_path):
    nodes = [fnode("A"), fnode("B")]
    edges = [fedge("A", "B", SourceKind.CSPROJ), fedge("B", "A", SourceKind.CS_USING)]
    config = serve_graph(monkeypatch, tmp_path, nodes, edges)
    assert (await graph_cycles(config, tiers="EXTRACTED"))["count"] == 0
    assert (await graph_cycles(config))["count"] == 1


async def test_cycles_start_at_their_smallest_node(monkeypatch, tmp_path):
    """networkx starts them anywhere, so the order would differ between two CLI calls."""
    nodes = [fnode(n) for n in "ABCDE"]
    edges = [fedge(a.name, b.name) for a in nodes for b in nodes if a is not b]
    config = serve_graph(monkeypatch, tmp_path, nodes, edges)
    ids = [[n["id"] for n in c] for c in (await graph_cycles(config, max_tokens=0))["cycles"]]
    assert len(ids) == 84 and ids == sorted(ids)
    assert all(cycle[0] == min(cycle) for cycle in ids)


async def test_co_change_edges_make_no_cycle_in_any_tier(monkeypatch, tmp_path):
    """Their direction is alphabetical order, not a dependency."""
    nodes = [fnode("A"), fnode("Z")]
    edges = [fedge("Z", "A"), fedge("A", "Z", SourceKind.GIT_COCHANGE, type_=EdgeType.CO_CHANGES_WITH)]
    config = serve_graph(monkeypatch, tmp_path, nodes, edges)
    assert (await graph_cycles(config, tiers="all"))["count"] == 0


async def test_cycles_types_filter_project_only(monkeypatch, tmp_path):
    projects = [fnode("P1", type_=NodeType.PROJECT), fnode("P2", type_=NodeType.PROJECT)]
    edges = [fedge("P1", "P2", SourceKind.CSPROJ), fedge("P2", "P1", SourceKind.CSPROJ)]
    config = _ring(monkeypatch, tmp_path, SourceKind.CS_USING, projects, edges)
    assert (await graph_cycles(config))["count"] == 2
    only = await graph_cycles(config, types="project")
    assert only["count"] == 1
    assert {h["type"] for h in only["cycles"][0]} == {"project"}
    assert only["types"] == ["project"]
    assert (await graph_cycles(config, types="code_file"))["count"] == 1


async def test_scope_by_module_and_path_prefix(monkeypatch, tmp_path):
    nodes = [fnode("x/A", module="web"), fnode("x/B", module="web"), fnode("y/C", module="core"), fnode("y/D", module="core")]
    edges = [fedge("x/A", "x/B"), fedge("x/B", "x/A"), fedge("y/C", "y/D"), fedge("y/D", "y/C")]
    config = serve_graph(monkeypatch, tmp_path, nodes, edges)
    assert (await graph_cycles(config))["count"] == 2
    assert (await graph_cycles(config, scope="core"))["count"] == 1
    assert (await graph_cycles(config, scope="x/"))["count"] == 1
    assert (await graph_cycles(config, scope="nope"))["count"] == 0


async def test_mutual_pairs_are_bounded_with_hint(monkeypatch, tmp_path):
    names = [f"F{i}" for i in range(30)]
    edges = [fedge(names[i], names[i + 1]) for i in range(29)] + [fedge(names[i + 1], names[i]) for i in range(29)]
    config = serve_graph(monkeypatch, tmp_path, [fnode(n) for n in names], edges)
    result = await graph_cycles(config, max_cycles=5)
    assert result["count"] == 5 and result["truncated"]
    assert result["max_cycles"] == 5
    assert "project" in result["hint"]
    assert (await graph_cycles(config))["count"] == 29


async def test_budget_drops_cycles_and_reports(monkeypatch, tmp_path):
    names = [f"F{i}" for i in range(12)]
    edges = [fedge(names[i], names[i + 1]) for i in range(11)] + [fedge(names[i + 1], names[i]) for i in range(11)]
    config = serve_graph(monkeypatch, tmp_path, [fnode(n) for n in names], edges)
    result = await graph_cycles(config, max_tokens=60)
    assert 0 < result["count"] < 11 == result["found"]
    assert result["budget"]["dropped"] == result["found"] - result["count"]
    assert result["truncated"]
    assert len(json.dumps(result["cycles"])) // 4 <= 120


async def test_unknown_tier_is_an_error(monkeypatch, tmp_path):
    config = serve_graph(monkeypatch, tmp_path, [fnode("A")], [])
    assert "BOGUS" in (await graph_cycles(config, tiers="bogus"))["error"]


async def test_scope_ignores_dense_out_of_scope_clique(monkeypatch, tmp_path):
    clique = [f"K{i}" for i in range(14)]
    nodes = [fnode(n, module="other") for n in clique] + [fnode("A", module="web"), fnode("B", module="web")]
    edges = [fedge(a, b) for a in clique for b in clique if a != b] + [fedge("A", "B"), fedge("B", "A")]
    config = serve_graph(monkeypatch, tmp_path, nodes, edges)
    start = time.monotonic()
    result = await graph_cycles(config, scope="web")
    assert time.monotonic() - start < 5
    assert result["count"] == 1 and not result["truncated"]


async def test_examined_cap_truncates_dense_mixed_scc(monkeypatch, tmp_path):
    clique = [f"K{i}" for i in range(14)]
    nodes = [fnode(n, module="other") for n in clique] + [fnode("A", module="web")]
    edges = [fedge(a, b) for a in clique for b in clique if a != b] + [fedge("A", "K0"), fedge("K0", "A")]
    config = serve_graph(monkeypatch, tmp_path, nodes, edges)
    start = time.monotonic()
    result = await graph_cycles(config, scope="web", max_cycles=2)
    assert time.monotonic() - start < 10
    assert result["truncated"]


async def test_unknown_node_type_is_an_error(monkeypatch, tmp_path):
    config = _ring(monkeypatch, tmp_path, SourceKind.CS_USING)
    result = await graph_cycles(config, types="projects")
    assert "projects" in result["error"] and "'code_file'" in result["error"]


def test_cycles_and_anomalies_default_budget_is_bounded():
    import inspect

    from ddocgraph.budget import DEFAULT_MAX_TOKENS
    from ddocgraph.tools.anomalies import graph_anomalies

    for tool in (graph_cycles, graph_anomalies):
        assert inspect.signature(tool).parameters["max_tokens"].default == DEFAULT_MAX_TOKENS > 0


async def test_scope_path_prefix_matches_whole_segments(monkeypatch, tmp_path):
    nodes = [fnode("web/A"), fnode("web/B"), fnode("website/C"), fnode("website/D")]
    edges = [fedge("web/A", "web/B"), fedge("web/B", "web/A"), fedge("website/C", "website/D"), fedge("website/D", "website/C")]
    config = serve_graph(monkeypatch, tmp_path, nodes, edges)
    assert (await graph_cycles(config, scope="web"))["count"] == 1
    assert (await graph_cycles(config, scope="web/"))["count"] == 1
