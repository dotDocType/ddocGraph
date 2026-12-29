import pytest
from conftest import fedge, fnode

from ddocgraph.engine import load_from_rows
from ddocgraph.models import NodeType
from ddocgraph.view.groups import group_nodes, split_folders


def test_the_largest_folder_is_split_first():
    paths = [f"src/big/{d}/{i}.js" for d in "ab" for i in range(5)] + ["src/small/x/1.js", "src/small/y/1.js"]
    assert set(split_folders(paths, limit=3).values()) == {"src/big/a", "src/big/b", "src/small"}


def test_files_directly_in_a_split_folder_form_their_own_group():
    groups = split_folders(["src/a/1.js", "src/b/1.js", "src/main.js", "readme.js"], limit=10)
    assert groups == {"src/a/1.js": "src/a", "src/b/1.js": "src/b", "src/main.js": "src/*", "readme.js": "*"}


def test_a_flat_repository_is_one_group():
    assert split_folders(["a.js", "b.js"]) == {"a.js": "*", "b.js": "*"}


def test_a_folder_with_too_many_subfolders_is_split_as_far_as_the_limit_allows():
    paths = [f"src/{name}/{i}.js" for name, size in (("a", 3), ("b", 2), ("c", 1), ("d", 1)) for i in range(size)]
    groups = split_folders([*paths, "src/main.js"], limit=3)
    assert groups["src/a/0.js"] == "src/a" and groups["src/b/0.js"] == "src/b"  # the largest ones
    assert {groups[p] for p in ("src/c/0.js", "src/d/0.js", "src/main.js")} == {"src/**"}
    assert len(set(split_folders([f"src/{i}/x.js" for i in range(200)]).values())) == 150


def test_which_nodes_are_grouped():
    g = load_from_rows(
        [
            fnode("a.cs", "web"),
            fnode("t.cs", "web", NodeType.TEST_FILE),
            fnode("r.md", "web", NodeType.DOC_FILE),
            fnode("dbo.orders", "database", NodeType.DB_TABLE),
        ],
        [],
    )
    assert group_nodes(g, "module", tests=False) == {"file:a.cs": "web", "file:dbo.orders": "db:database"}
    assert group_nodes(g, "module", tests=True)["file:t.cs"] == "web"
    assert group_nodes(g, "folder", tests=False)["file:dbo.orders"] == "db:database"


def test_file_grain_needs_a_scope_and_keeps_only_it():
    g = load_from_rows(
        [fnode("a.cs", "web"), fnode("b.cs", "web"), fnode("c.cs", "core"), fnode("d.cs", "core")],
        [fedge("a.cs", "c.cs")],
    )
    with pytest.raises(ValueError, match="scope"):
        group_nodes(g, "file", tests=False)
    assert group_nodes(g, "file", tests=False, within="module", scope=("web",)) == {
        "file:a.cs": "a.cs",
        "file:b.cs": "b.cs",
    }
    # two groups: only the files that link them
    assert set(group_nodes(g, "file", tests=False, within="module", scope=("web", "core"))) == {
        "file:a.cs",
        "file:c.cs",
    }
    with pytest.raises(ValueError, match="unknown scope"):
        group_nodes(g, "file", tests=False, within="module", scope=("nope",))


def test_a_scope_above_the_limit_says_its_size():
    g = load_from_rows([fnode(f"{i}.cs") for i in range(1001)], [])
    with pytest.raises(ValueError, match="1001 files.*1000"):
        group_nodes(g, "file", tests=False, within="module", scope=("m",))


@pytest.mark.parametrize(
    ("grain", "within", "scope"),
    [
        ("galaxy", None, ()),
        ("module", "module", ()),
        ("folder", None, ("web",)),
        ("file", "file", ("web",)),
        ("file", "module", ("web", "core", "web2")),
    ],
)
def test_bad_combinations_are_refused(grain, within, scope):
    g = load_from_rows([fnode("a.cs", "web"), fnode("c.cs", "core"), fnode("d.cs", "web2")], [])
    with pytest.raises(ValueError):
        group_nodes(g, grain, tests=False, within=within, scope=scope)


def test_tables_have_their_own_ids_at_file_grain():
    g = load_from_rows([fnode("a.cs", "web"), fnode("dbo.orders", "database", NodeType.DB_TABLE)], [])
    assert group_nodes(g, "file", tests=False, within="module", scope=("db:database",)) == {
        "file:dbo.orders": "db:dbo.orders"
    }
