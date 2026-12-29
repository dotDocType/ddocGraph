import pytest

from conftest import fedge, fnode
from ddocgraph import engine
from ddocgraph.models import Constraint, EdgeType, NodeType, SourceKind, Tier


def _graph(names, edges):
    return engine.load_from_rows([fnode(n) for n in names], edges)


def test_direct_dependency_must_extracted_is_must_update():
    g = _graph("AB", [fedge("A", "B", SourceKind.CSPROJ, constraint=Constraint.MUST)])
    affected = engine.get_impact(g, ["file:A"], depth=1)
    assert len(affected) == 1
    assert affected[0]["node"]["id"] == "file:B"
    assert affected[0]["impact"] == "MUST_UPDATE"
    assert affected[0]["distance"] == 1


def test_transitive_dependency_and_depth_limit():
    g = _graph("ABCD", [fedge("A", "B"), fedge("B", "C"), fedge("C", "D")])
    assert [a["node"]["name"] for a in engine.get_impact(g, ["file:A"], depth=1)] == ["B"]
    two = engine.get_impact(g, ["file:A"], depth=2)
    assert [a["node"]["name"] for a in two] == ["B", "C"]
    assert [a["impact"] for a in two] == ["SHOULD_CHECK", "MAY_AFFECT"]
    assert two[1]["path"] == ["file:A->file:B", "file:B->file:C"]


def test_reverse_dependency_is_affected():
    g = _graph("AB", [fedge("B", "A")])
    affected = engine.get_impact(g, ["file:A"], depth=1)
    assert [a["node"]["name"] for a in affected] == ["B"]


def test_impact_sorted_must_first_and_ignores_unknown_start():
    g = _graph(
        "ABC",
        [fedge("A", "B"), fedge("A", "C", SourceKind.CSPROJ, constraint=Constraint.MUST)],
    )
    affected = engine.get_impact(g, ["file:A", "file:missing"], depth=1)
    assert [a["node"]["name"] for a in affected] == ["C", "B"]


def test_inferred_must_edge_classifies_should_check():
    g = _graph("AB", [fedge("A", "B", SourceKind.CS_USING, constraint=Constraint.MUST)])
    assert g.edges["file:A", "file:B"]["tier"] == str(Tier.INFERRED)
    assert engine.classify_impact(g, ["file:A"], "file:B", 1) == "SHOULD_CHECK"


def test_classify_uses_the_strongest_parallel_edge():
    g = _graph(
        "AB",
        [
            fedge("A", "B", SourceKind.CS_USING, constraint=Constraint.SHOULD),
            fedge("A", "B", SourceKind.CSPROJ, constraint=Constraint.MUST, type_=EdgeType.MAPS_TO),
        ],
    )
    assert engine.classify_impact(g, ["file:A"], "file:B", 1) == "MUST_UPDATE"


def _implementation():
    edge = fedge("Impl", "IFoo", SourceKind.ROSLYN_INHERIT, constraint=Constraint.MUST)
    return _graph(["Impl", "IFoo"], [edge])


def test_changed_interface_must_update_its_implementer():
    assert engine.classify_impact(_implementation(), ["file:IFoo"], "file:Impl", 1) == "MUST_UPDATE"


def test_changed_implementer_only_checks_its_interface():
    assert engine.classify_impact(_implementation(), ["file:Impl"], "file:IFoo", 1) == "SHOULD_CHECK"


def test_other_must_edges_keep_both_directions():
    g = _graph("AB", [fedge("A", "B", SourceKind.CSPROJ, constraint=Constraint.MUST)])
    assert engine.classify_impact(g, ["file:A"], "file:B", 1) == "MUST_UPDATE"
    assert engine.classify_impact(g, ["file:B"], "file:A", 1) == "MUST_UPDATE"


def test_may_edge_falls_back_to_distance():
    g = _graph("AB", [fedge("A", "B", SourceKind.GIT_COCHANGE, constraint=Constraint.MAY)])
    assert engine.classify_impact(g, ["file:A"], "file:B", 1) == "SHOULD_CHECK"
    assert engine.classify_impact(g, ["file:A"], "file:B", 2) == "MAY_AFFECT"


def test_find_node_by_path_exact_then_suffix():
    nodes = [fnode("src/a/X.cs"), fnode("src/b/X.cs"), fnode("src/XY.cs")]
    g = engine.load_from_rows(nodes, [])
    assert engine.find_node_by_path(g, "src/b/X.cs") == "file:src/b/X.cs"
    assert engine.find_node_by_path(g, "b/X.cs") == "file:src/b/X.cs"
    assert engine.find_node_by_path(g, "Y.cs") is None
    assert engine.find_node_by_path(g, "nope.cs") is None


def test_parse_tiers():
    assert engine.parse_tiers("") == {"EXTRACTED", "INFERRED"}
    assert engine.parse_tiers("extracted") == {"EXTRACTED"}
    assert engine.parse_tiers("all") == {"EXTRACTED", "INFERRED", "AMBIGUOUS"}
    with pytest.raises(ValueError, match="BOGUS"):
        engine.parse_tiers("EXTRACTED,bogus")


def test_shortest_path_respects_tiers_and_direction():
    g = _graph(
        "ABC",
        [fedge("A", "B", SourceKind.CSPROJ), fedge("B", "C", SourceKind.CS_USING)],
    )
    extracted = {"EXTRACTED"}
    everything = {"EXTRACTED", "INFERRED", "AMBIGUOUS"}
    assert engine.shortest_path(g, "file:A", "file:B", extracted) == ["file:A", "file:B"]
    assert engine.shortest_path(g, "file:A", "file:C", extracted) is None
    assert engine.shortest_path(g, "file:A", "file:C", everything) == ["file:A", "file:B", "file:C"]
    assert engine.shortest_path(g, "file:C", "file:A", everything) is None


def test_tier_filter_looks_at_every_parallel_edge():
    g = _graph(
        "AB",
        [fedge("A", "B", SourceKind.CSPROJ), fedge("A", "B", SourceKind.CS_USING)],
    )
    assert engine.shortest_path(g, "file:A", "file:B", {"INFERRED"}) == ["file:A", "file:B"]


def test_find_cycles_node_types_and_cap():
    nodes = [fnode("A"), fnode("B"), fnode("P1", type_=NodeType.PROJECT), fnode("P2", type_=NodeType.PROJECT)]
    g = engine.load_from_rows(
        nodes, [fedge("A", "B"), fedge("B", "A"), fedge("P1", "P2"), fedge("P2", "P1")]
    )
    tiers = {"EXTRACTED", "INFERRED"}
    all_cycles, truncated = engine.find_cycles(g, tiers, None)
    assert len(all_cycles) == 2 and not truncated
    project_only, _ = engine.find_cycles(g, tiers, {"project"})
    assert [sorted(c) for c in project_only] == [["file:P1", "file:P2"]]
    capped, truncated = engine.find_cycles(g, tiers, None, max_cycles=1)
    assert len(capped) == 1 and truncated


def test_find_cycles_scope_by_module_or_path_prefix():
    nodes = [fnode("x/A", module="web"), fnode("x/B", module="web"), fnode("y/C", module="core"), fnode("y/D", module="core")]
    g = engine.load_from_rows(
        nodes, [fedge("x/A", "x/B"), fedge("x/B", "x/A"), fedge("y/C", "y/D"), fedge("y/D", "y/C")]
    )
    tiers = {"INFERRED"}
    by_module, _ = engine.find_cycles(g, tiers, None, scope="core")
    assert [sorted(c) for c in by_module] == [["file:y/C", "file:y/D"]]
    by_path, _ = engine.find_cycles(g, tiers, None, scope="x/")
    assert [sorted(c) for c in by_path] == [["file:x/A", "file:x/B"]]


def _clique(prefix, size):
    names = [f"{prefix}{i}" for i in range(1, size + 1)]
    edges = [fedge(names[i], names[j]) for i in range(size) for j in range(i + 1, size)]
    return names, edges


def _two_cliques():
    a, a_edges = _clique("a", 5)
    b, b_edges = _clique("b", 5)
    fillers = [f"f{i}" for i in range(1, 13)]
    nodes = [fnode(n, module="web" if n[0] == "a" else "core") for n in a + b + ["c1", "c2"] + fillers]
    edges = a_edges + b_edges + [fedge("a1", "b1"), fedge("c1", "c2")]
    return engine.load_from_rows(nodes, edges)


def test_communities_deterministic_and_min_size():
    g = _two_cliques()
    assert engine.detect_communities(g) == engine.detect_communities(g)
    assert [c for c in engine.detect_communities(g, min_size=3) if c["size"] == 2] == []
    pairs = [c for c in engine.detect_communities(g, min_size=2) if c["size"] == 2]
    assert [p["members"] for p in pairs] == [["file:c1", "file:c2"]]


def test_community_cohesion_label_and_dominant_module():
    communities = engine.detect_communities(_two_cliques())
    a = next(c for c in communities if "file:a1" in c["members"])
    b = next(c for c in communities if "file:b1" in c["members"])
    assert a["cohesion"] == round(10 / 11, 3)
    assert a["label"] == "a1 / a2"
    assert b["label"] == "b1 / b2"
    assert (a["dominant_module"], b["dominant_module"]) == ("web", "core")


def test_split_oversized_replaces_and_keeps_small():
    import networkx as nx

    ug = nx.Graph([("m1", "m2"), ("m3", "m4"), ("m2", "m3")])
    split = engine._split_oversized(ug, [{"m1", "m2", "m3", "m4"}], total_nodes=4, resolution=1.0)
    assert {frozenset(s) for s in split} == {frozenset({"m1", "m2"}), frozenset({"m3", "m4"})}
    small = [{"m1", "m2"}, {"m3"}]
    assert engine._split_oversized(ug, small, total_nodes=10, resolution=1.0) == small


def test_community_bridges_ranking_and_top_n():
    g = _two_cliques()
    communities = engine.detect_communities(g)
    bridges = engine.community_bridges(g, communities, top_n=10)
    assert [b["path"] for b in bridges] == ["a1", "b1"]
    assert all(b["neighbor_communities"] == 2 for b in bridges)
    assert [b["path"] for b in engine.community_bridges(g, communities, top_n=1)] == ["a1"]
