import json

from conftest import fedge, fnode, serve_graph
from ddocgraph.models import Constraint, EdgeType, NodeType, SourceKind
from ddocgraph.tools.impact import graph_impact


def _chain(n):
    names = [f"N{i}" for i in range(n)]
    return [fnode(x) for x in names], [fedge(names[i], names[i + 1]) for i in range(n - 1)]


async def test_full_format_has_tier_and_trace(monkeypatch, tmp_path):
    nodes, edges = _chain(3)
    config = serve_graph(monkeypatch, tmp_path, nodes, edges)
    result = await graph_impact(config, ["N0"], depth=2)
    assert result["format"] == "full"
    assert [a["name"] for a in result["affected"]] == ["N1", "N2"]
    first = result["affected"][0]
    assert first["impact"] == "SHOULD_CHECK"
    assert first["via_edges"][0]["tier"] == "INFERRED"
    assert first["path_trace"] == ["file:N0->file:N1"]
    assert result["start_nodes"] == [{"id": "file:N0", "name": "N0", "path": "N0"}]


async def test_minimal_format_one_line_each(monkeypatch, tmp_path):
    nodes, edges = _chain(3)
    config = serve_graph(monkeypatch, tmp_path, nodes, edges)
    result = await graph_impact(config, ["N0"], minimal=True)
    assert result["affected"] == [
        "[SHOULD] N1 (code_file, d=1)",
        "[MAY] N2 (code_file, d=2)",
    ]


async def test_depth_is_clamped(monkeypatch, tmp_path):
    nodes, edges = _chain(6)
    config = serve_graph(monkeypatch, tmp_path, nodes, edges)
    assert (await graph_impact(config, ["N0"], depth=99))["depth"] == 3
    assert (await graph_impact(config, ["N0"], depth=0))["depth"] == 1


async def test_impact_unknown_file_reports_not_in_graph_without_embedder(monkeypatch, tmp_path):
    nodes, edges = _chain(2)
    config = serve_graph(monkeypatch, tmp_path, nodes, edges)
    result = await graph_impact(config, ["ghost.cs"])
    assert result["affected"] == []
    assert result["unresolved"] == ["ghost.cs"]
    assert "Not in the graph" in result["message"]
    assert "embedder" in result["message"]


async def test_partially_unresolved_files_are_listed(monkeypatch, tmp_path):
    nodes, edges = _chain(2)
    config = serve_graph(monkeypatch, tmp_path, nodes, edges)
    result = await graph_impact(config, ["N0", "ghost.cs"])
    assert result["unresolved"] == ["ghost.cs"]
    assert result["total_affected"] == 1


async def test_impact_requires_files(monkeypatch, tmp_path):
    config = serve_graph(monkeypatch, tmp_path, *_chain(2))
    assert "error" in await graph_impact(config, [])


async def test_impact_via_edge_lists_all_parallel_edges(monkeypatch, tmp_path):
    nodes = [fnode("A"), fnode("B")]
    edges = [
        fedge("A", "B", SourceKind.CS_USING),
        fedge("A", "B", SourceKind.CS_INHERIT, type_=EdgeType.DEPENDS_ON, confidence=0.9),
        fedge("A", "B", SourceKind.CS_DI, confidence=0.8),
    ]
    config = serve_graph(monkeypatch, tmp_path, nodes, edges)
    item = (await graph_impact(config, ["A"]))["affected"][0]
    assert {e["source_kind"] for e in item["via_edges"]} == {"cs_using", "cs_inherit", "cs_di"}


async def test_regex_derived_file_edges_never_reach_must_update(monkeypatch, tmp_path):
    nodes = [fnode("A"), fnode("B")]
    edges = [fedge("A", "B", SourceKind.CS_INHERIT, constraint=Constraint.MUST)]
    config = serve_graph(monkeypatch, tmp_path, nodes, edges)
    assert (await graph_impact(config, ["A"]))["affected"][0]["impact"] == "SHOULD_CHECK"


async def test_budget_drops_tail_and_reports(monkeypatch, tmp_path):
    nodes, edges = _chain(12)
    config = serve_graph(monkeypatch, tmp_path, nodes, edges)
    result = await graph_impact(config, ["N0"], depth=3, minimal=True, max_tokens=10)
    full = await graph_impact(config, ["N0"], depth=3, minimal=True, max_tokens=0)
    assert result["total_affected"] == full["total_affected"] == full["returned"] == 3
    assert result["returned"] == len(result["affected"]) < 3
    assert result["budget"]["truncated_count"] == full["total_affected"] - result["returned"]
    assert "budget" not in full
    assert len(json.dumps(result["affected"])) // 4 <= 20


async def test_file_start_notes_project_subgraph_is_separate(monkeypatch, tmp_path):
    nodes = [fnode("A"), fnode("B"), fnode("P1", type_=NodeType.PROJECT), fnode("P2", type_=NodeType.PROJECT)]
    edges = [fedge("A", "B"), fedge("P1", "P2", SourceKind.CSPROJ)]
    config = serve_graph(monkeypatch, tmp_path, nodes, edges)
    from_file = await graph_impact(config, ["A"])
    assert "not linked" in from_file["note"]
    from_project = await graph_impact(config, ["P1"])
    assert "note" not in from_project
    assert [a["name"] for a in from_project["affected"]] == ["P2"]


def _shared_path_world():
    from ddocgraph.models import Edge, Node

    def pair(path):
        return [
            Node(id=f"file:{path}", type=NodeType.CODE_FILE, path=path, name=path, module="m"),
            Node(id=f"project:{path}", type=NodeType.PROJECT, path=path, name=path, module="m"),
        ]

    nodes = pair("a/A.csproj") + pair("b/B.csproj")
    edges = [Edge("project:a/A.csproj", "project:b/B.csproj", EdgeType.DEPENDS_ON, SourceKind.CSPROJ)]
    return nodes, edges


async def test_impact_reaches_project_nodes_sharing_a_path_with_a_file(monkeypatch, tmp_path):
    nodes, edges = _shared_path_world()
    config = serve_graph(monkeypatch, tmp_path, nodes, edges)
    result = await graph_impact(config, ["a/A.csproj"])
    assert {s["id"] for s in result["start_nodes"]} == {"file:a/A.csproj", "project:a/A.csproj"}
    assert [a["name"] for a in result["affected"]] == ["b/B.csproj"]
    explicit = await graph_impact(config, ["project:b/B.csproj"])
    assert [a["name"] for a in explicit["affected"]] == ["a/A.csproj"]


async def test_impact_default_budget_is_bounded():
    import inspect

    from ddocgraph.budget import DEFAULT_MAX_TOKENS

    assert inspect.signature(graph_impact).parameters["max_tokens"].default == DEFAULT_MAX_TOKENS > 0


async def test_ambiguous_suffix_match_lists_other_candidates(monkeypatch, tmp_path):
    nodes = [fnode("a/IBus.cs"), fnode("b/IBus.cs"), fnode("c.cs")]
    config = serve_graph(monkeypatch, tmp_path, nodes, [fedge("c.cs", "a/IBus.cs")])
    result = await graph_impact(config, ["IBus.cs"])
    assert [s["path"] for s in result["start_nodes"]] == ["a/IBus.cs"]
    assert result["ambiguous"] == {"IBus.cs": ["a/IBus.cs", "b/IBus.cs"]}
