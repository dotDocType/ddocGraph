from conftest import fedge, fnode, serve_graph
from ddocgraph.models import EdgeType, NodeType, SourceKind
from ddocgraph.tools.path import graph_path


def _world(monkeypatch, tmp_path):
    nodes = [fnode("A"), fnode("B"), fnode("C"), fnode("D"), fnode("P", type_=NodeType.PROJECT)]
    edges = [
        fedge("A", "B", SourceKind.CSPROJ),
        fedge("B", "C", SourceKind.CS_USING),
        fedge("C", "D", SourceKind.GIT_COCHANGE, type_=EdgeType.CO_CHANGES_WITH),
    ]
    return serve_graph(monkeypatch, tmp_path, nodes, edges)


async def test_found_path_with_edge_details(monkeypatch, tmp_path):
    result = await graph_path(_world(monkeypatch, tmp_path), "A", "C")
    assert [h["path"] for h in result["hops"]] == ["A", "B", "C"]
    assert result["length"] == 2
    assert [e["tier"] for e in result["edges"]] == ["EXTRACTED", "INFERRED"]
    assert result["edges"][1]["parallel_kinds"] == ["cs_using"]


async def test_default_tiers_include_inferred_and_co_change_is_never_followed(monkeypatch, tmp_path):
    config = _world(monkeypatch, tmp_path)
    assert (await graph_path(config, "A", "C"))["length"] == 2
    for tiers in ("", "all"):
        blocked = await graph_path(config, "A", "D", tiers=tiers)
        assert blocked["error"] == "no path" and "hint" not in blocked
    extracted = await graph_path(config, "A", "C", tiers="EXTRACTED")
    assert extracted["error"] == "no path" and "INFERRED" in extracted["hint"]


async def test_co_change_beside_a_dependency_is_not_reported(monkeypatch, tmp_path):
    edges = [fedge("A", "B"), fedge("A", "B", SourceKind.GIT_COCHANGE, type_=EdgeType.CO_CHANGES_WITH)]
    config = serve_graph(monkeypatch, tmp_path, [fnode("A"), fnode("B")], edges)
    (edge,) = (await graph_path(config, "A", "B", tiers="all"))["edges"]
    assert edge["parallel_kinds"] == ["cs_using"]


async def test_direction_matters(monkeypatch, tmp_path):
    assert (await graph_path(_world(monkeypatch, tmp_path), "C", "A"))["error"] == "no path"


async def test_unresolved_endpoints_and_bad_tier(monkeypatch, tmp_path):
    config = _world(monkeypatch, tmp_path)
    assert (await graph_path(config, "zzz", "A"))["error"] == "source not found: zzz"
    assert (await graph_path(config, "A", "zzz"))["error"] == "target not found: zzz"
    assert "BOGUS" in (await graph_path(config, "A", "B", tiers="bogus"))["error"]


async def test_file_to_project_has_no_path_and_says_why(monkeypatch, tmp_path):
    result = await graph_path(_world(monkeypatch, tmp_path), "A", "P")
    assert result["error"] == "no path"
    assert "not linked" in result["note"]


async def test_path_between_projects_sharing_a_path_with_files(monkeypatch, tmp_path):
    from ddocgraph.models import Edge, Node

    def pair(path):
        return [
            Node(id=f"file:{path}", type=NodeType.CODE_FILE, path=path, name=path, module="m"),
            Node(id=f"project:{path}", type=NodeType.PROJECT, path=path, name=path, module="m"),
        ]

    edges = [Edge("project:a/A.csproj", "project:b/B.csproj", EdgeType.DEPENDS_ON, SourceKind.CSPROJ)]
    config = serve_graph(monkeypatch, tmp_path, pair("a/A.csproj") + pair("b/B.csproj"), edges)
    result = await graph_path(config, "a/A.csproj", "b/B.csproj")
    assert result["length"] == 1
    assert [h["type"] for h in result["hops"]] == ["project", "project"]
    by_id = await graph_path(config, "project:a/A.csproj", "project:b/B.csproj")
    assert by_id["length"] == 1


async def test_ambiguous_short_path_lists_candidates(monkeypatch, tmp_path):
    nodes = [fnode("a/X.cs"), fnode("b/X.cs"), fnode("c.cs")]
    config = serve_graph(monkeypatch, tmp_path, nodes, [fedge("c.cs", "a/X.cs")])
    result = await graph_path(config, "c.cs", "X.cs")
    assert result["length"] == 1
    assert result["ambiguous"] == {"X.cs": ["a/X.cs", "b/X.cs"]}


def _impl_world(monkeypatch, tmp_path, base_verb="implements", inherit=SourceKind.CS_INHERIT):
    nodes = [fnode("Ctl"), fnode("IFoo"), fnode("Foo"), fnode("Repo")]
    edges = [
        fedge("Ctl", "IFoo", SourceKind.CS_DI),
        fedge("Foo", "IFoo", inherit),
        fedge("Foo", "Repo", SourceKind.CS_DI),
    ]
    edges[1].label = f"{base_verb} IFoo"
    return serve_graph(monkeypatch, tmp_path, nodes, edges)


async def test_path_reaches_implementation_through_interface_when_enabled(monkeypatch, tmp_path):
    config = _impl_world(monkeypatch, tmp_path)
    result = await graph_path(config, "Ctl", "Repo", via_implementations=True)
    assert [h["path"] for h in result["hops"]] == ["Ctl", "IFoo", "Foo", "Repo"]
    assert [e["type"] for e in result["edges"]] == ["depends_on", "implemented_by", "depends_on"]
    assert result["edges"][1]["source_kind"] == "cs_inherit"
    assert result["edges"][1]["label"] == "implements IFoo"


async def test_via_implementations_follows_roslyn_inherit(monkeypatch, tmp_path):
    config = _impl_world(monkeypatch, tmp_path, inherit=SourceKind.ROSLYN_INHERIT)
    result = await graph_path(config, "Ctl", "Repo", via_implementations=True)
    assert [h["path"] for h in result["hops"]] == ["Ctl", "IFoo", "Foo", "Repo"]
    assert result["edges"][1]["source_kind"] == "roslyn_inherit"


async def test_path_does_not_cross_implements_by_default(monkeypatch, tmp_path):
    config = _impl_world(monkeypatch, tmp_path)
    assert (await graph_path(config, "Ctl", "Repo"))["error"] == "no path"


async def test_implementers_ignores_base_class_inheritance(monkeypatch, tmp_path):
    from ddocgraph import engine

    config = _impl_world(monkeypatch, tmp_path, base_verb="inherits")
    g = engine.get_graph(config)
    assert engine.implementers(g, "file:IFoo") == []
    assert (await graph_path(config, "Ctl", "Repo", via_implementations=True))["error"] == "no path"
    config = _impl_world(monkeypatch, tmp_path)
    assert engine.implementers(engine.get_graph(config), "file:IFoo") == ["file:Foo"]
