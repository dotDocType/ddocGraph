import pytest
from conftest import fedge, fnode

from ddocgraph.engine import load_from_rows
from ddocgraph.models import Constraint, Edge, EdgeType, NodeType, SourceKind
from ddocgraph.view.queries import (
    FAMILIES,
    PAGE,
    NotFound,
    View,
    group_data,
    impact_data,
    link_data,
    map_data,
    search_data,
)

VIEW = View(None, False, None, ())


def table_edge(source, table, line):
    return Edge(
        f"file:{source}",
        f"file:{table}",
        EdgeType.READS,
        SourceKind.RAW_SQL,
        confidence=0.85,
        constraint=Constraint.MUST,
        metadata={"sites": [{"line": line}]},
    )


@pytest.fixture
def shop():
    return load_from_rows(
        [
            fnode("w.cs", "web"),
            fnode("a.cs", "app"),
            fnode("a2.cs", "app"),
            fnode("c.cs", "core"),
            fnode("dbo.orders", "database", NodeType.DB_TABLE),
        ],
        [
            fedge("w.cs", "a.cs", SourceKind.ROSLYN_REF),
            fedge("a.cs", "c.cs", SourceKind.ROSLYN_REF),
            fedge("a2.cs", "c.cs", SourceKind.ROSLYN_REF),
            fedge("a.cs", "c.cs", SourceKind.ROSLYN_INHERIT),
            fedge("c.cs", "a.cs", SourceKind.CS_USING),
            table_edge("c.cs", "dbo.orders", 7),
            fedge("a.cs", "w.cs", SourceKind.GIT_COCHANGE, type_=EdgeType.CO_CHANGES_WITH),
        ],
    )


def test_every_edge_kind_has_a_family_or_is_left_out():
    assert set(FAMILIES) == {str(k) for k in SourceKind} - {"csproj", "git_cochange"}
    assert set(FAMILIES.values()) == {"references", "inheritance", "injection", "messages", "routes", "tables"}


def test_map(shop):
    m = map_data(shop, VIEW)
    assert (m["grain"], m["grains"], m["single_module"]) == ("module", ["module", "folder"], False)
    ids = [x["id"] for x in m["groups"]]
    assert ids == ["web", "app", "core", "db:database"]
    links = {(ids[l["source"]], ids[l["target"]]): l for l in m["links"]}
    assert set(links) == {("web", "app"), ("app", "core"), ("core", "app"), ("core", "db:database")}
    assert sum(e["count"] for e in links["app", "core"]["edges"]) == 3
    assert [k for k, l in links.items() if l["against"]] == [("core", "app")]
    assert m["cycles"] == [2] and [x["cycle"] for x in m["groups"]] == [None, 0, 0, None]
    assert m["layers"] == 3 and [x["layer"] for x in m["groups"]] == [2, 1, 1, 0]
    assert [x["kind"] for x in m["groups"]] == ["code", "code", "code", "tables"]
    assert [x["files"] for x in m["groups"]] == [1, 2, 1, 1]


def test_parallel_kinds_are_counted_by_family_and_tier(shop):
    m = map_data(shop, VIEW)
    [link] = [l for l in m["links"] if (l["source"], l["target"]) == (1, 2)]
    assert link["edges"] == [
        {"family": "inheritance", "tier": "EXTRACTED", "count": 1},
        {"family": "references", "tier": "EXTRACTED", "count": 2},
    ]


def test_link_lists_evidence_with_a_line_only_where_it_is_known(shop):
    [edge] = link_data(shop, VIEW, "core", "db:database", 0)["edges"]
    assert (edge["line"], edge["family"], edge["tier"]) == (7, "tables", "INFERRED")
    assert (edge["source"], edge["target"], edge["kind"]) == ("c.cs", "dbo.orders", "raw_sql")
    assert link_data(shop, VIEW, "core", "app", 0)["edges"][0]["line"] is None


@pytest.mark.parametrize(
    ("metadata", "line"),
    [
        ({"line": 3, "sites": [{"line": 9}]}, 3),
        ({"dispatches": [{"line": 4}, {"line": 8}]}, 4),
        ({"routes": [{"line": 5}]}, 5),
        ({"sites": []}, None),
        ({}, None),
    ],
)
def test_where_the_line_comes_from(metadata, line):
    edge = fedge("a.cs", "b.cs")
    edge.metadata = metadata
    g = load_from_rows([fnode("a.cs", "a"), fnode("b.cs", "b")], [edge])
    assert link_data(g, VIEW, "a", "b", 0)["edges"][0]["line"] == line


def test_link_evidence_starts_with_the_surest_tier():
    g = load_from_rows(
        [fnode("a.cs", "a"), fnode("z.cs", "a"), fnode("b.cs", "b")],
        [fedge("a.cs", "b.cs", SourceKind.CS_USING), fedge("z.cs", "b.cs", SourceKind.ROSLYN_REF)],
    )
    assert [e["source"] for e in link_data(g, VIEW, "a", "b", 0)["edges"]] == ["z.cs", "a.cs"]


def test_a_single_module_is_shown_by_folder_and_says_so():
    g = load_from_rows([fnode("x/a.js", ""), fnode("y/b.js", "")], [fedge("x/a.js", "y/b.js")])
    m = map_data(g, VIEW)
    assert (m["grain"], m["grains"], m["single_module"]) == ("folder", ["folder"], True)
    assert [x["id"] for x in m["groups"]] == ["x", "y"]


def test_hidden_counts_what_is_not_on_the_map():
    kinds = [NodeType.TEST_FILE, NodeType.TEST_FILE, NodeType.DOC_FILE, NodeType.CONFIG_FILE, NodeType.PROJECT]
    g = load_from_rows([fnode("a.cs"), *(fnode(f"{i}", type_=k) for i, k in enumerate(kinds))], [])
    assert map_data(g, VIEW)["hidden"] == {"config_file": 1, "doc_file": 1, "project": 1, "test_file": 2}
    assert "test_file" not in map_data(g, VIEW._replace(tests=True))["hidden"]


def test_a_long_link_comes_in_pages():
    n = PAGE + 1
    g = load_from_rows(
        [fnode("b.cs", "b"), *(fnode(f"{i}.cs", "a") for i in range(n))],
        [fedge(f"{i}.cs", "b.cs") for i in range(n)],
    )
    first = link_data(g, VIEW, "a", "b", 0)
    assert (len(first["edges"]), first["total"], first["next_offset"]) == (PAGE, n, PAGE)
    rest = link_data(g, VIEW, "a", "b", PAGE)
    assert (len(rest["edges"]), rest["next_offset"]) == (1, None)
    with pytest.raises(ValueError, match="offset"):
        link_data(g, VIEW, "a", "b", -1)


def test_link_leaves_out_the_filtered_evidence_before_it_makes_pages():
    g = load_from_rows(
        [fnode("b.cs", "b"), *(fnode(f"{i:03}.cs", "a") for i in range(PAGE + 5))],
        [
            *(fedge(f"{i:03}.cs", "b.cs", SourceKind.ROSLYN_REF) for i in range(PAGE + 4)),
            fedge(f"{PAGE + 4}.cs", "b.cs", SourceKind.CS_USING),
        ],
    )
    assert {e["tier"] for e in link_data(g, VIEW, "a", "b", 0)["edges"]} == {"EXTRACTED"}
    rest = link_data(g, VIEW, "a", "b", 0, off={"EXTRACTED"})
    assert rest["total"] == len(rest["edges"]) == 1 and rest["next_offset"] is None
    assert link_data(g, VIEW, "a", "b", 0, off={"references"})["total"] == 0


def test_unknown_names_are_not_found(shop):
    for ask in (
        lambda: link_data(shop, VIEW, "web", "nope", 0),
        lambda: link_data(shop, VIEW, "nope", "web", 0),
        lambda: group_data(shop, VIEW, "nope"),
        lambda: impact_data(shop, VIEW, "nope.cs"),
    ):
        with pytest.raises(NotFound, match="nope"):
            ask()


def test_group_lists_its_most_used_files_first(shop):
    # c.cs is used by a.cs (two kinds of edge, one file) and a2.cs
    assert group_data(shop, VIEW, "core") == {
        "total": 1,
        "files": [{"path": "c.cs", "type": "code_file", "used_by": 2, "uses": 2}],
    }
    app = group_data(shop, VIEW, "app")
    assert [(f["path"], f["used_by"], f["uses"]) for f in app["files"]] == [("a.cs", 2, 1), ("a2.cs", 0, 1)]


def test_use_counts_do_not_shrink_with_the_scope(shop):
    view = View("file", False, "module", ("core",))
    assert group_data(shop, view, "c.cs")["files"][0]["used_by"] == 2


def test_impact_lists_must_and_should_and_counts_may(shop):
    data = impact_data(shop, VIEW, "w.cs")
    assert (data["path"], data["depth"]) == ("w.cs", 2)
    assert [(f["path"], f["group"], f["impact"], f["distance"]) for f in data["files"]] == [
        ("a.cs", "app", "SHOULD_CHECK", 1)
    ]
    assert data["groups"] == [
        {"id": "app", "must": 0, "should": 1, "may": 0},
        {"id": "core", "must": 0, "should": 0, "may": 1},
    ]
    assert data["total"] == 2


def test_impact_outside_the_scope_has_no_group(shop):
    view = View("file", False, "module", ("web",))
    data = impact_data(shop, view, "w.cs")
    assert [f["group"] for f in data["files"]] == [""]
    assert data["groups"] == [{"id": "", "must": 0, "should": 1, "may": 1}]


def test_search_puts_names_first_and_ignores_case():
    g = load_from_rows([fnode("a/order/x.cs", "m"), fnode("z/Order.cs", "n"), fnode("a/b.cs", "m")], [])
    for data in g.nodes.values():
        data["name"] = data["path"].rsplit("/")[-1]
    found = search_data(g, VIEW, " oRDer ")
    assert found["total"] == 2
    assert found["files"] == [
        {"path": "z/Order.cs", "name": "Order.cs", "group": "n"},
        {"path": "a/order/x.cs", "name": "x.cs", "group": "m"},
    ]
    assert search_data(g, VIEW, "  ") == {"total": 0, "files": []}


def test_search_returns_fifty_files_and_the_full_total():
    g = load_from_rows([fnode(f"o{i}.cs") for i in range(60)], [])
    found = search_data(g, VIEW, "o")
    assert (found["total"], len(found["files"])) == (60, 50)
