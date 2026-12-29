from pathlib import Path

import pytest
from conftest import make_config
from ddocgraph.context import BuildContext
from ddocgraph.errors import ConfigError
from ddocgraph.extractors.base import ExtractionResult
from ddocgraph.extractors.dotnet_projects import extract
from ddocgraph.inventory import assign_modules, walk
from ddocgraph.models import Constraint, EdgeType, NodeType, SourceKind

FIXTURE = Path(__file__).parent / "fixtures" / "dotnet_small"


def _ctx(tmp_path, root, solutions):
    scan = {
        "include": ["**/*.cs", "**/*.csproj"],
        "exclude": ["**/bin/**", "**/obj/**"],
        "test_globs": ["**/*.Tests/**"],
        "respect_gitignore": False,
    }
    config = make_config(
        tmp_path,
        root,
        scan=scan,
        dotnet={"solutions": solutions, "namespace_prefixes": ["App"]},
        extractors={"enabled": ["files", "dotnet_projects"]},
    )
    return BuildContext(config, assign_modules(walk(config, ExtractionResult()), {}))


def _csproj(root, rel, refs=()):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    items = "".join(f'<ProjectReference Include="{r}" />' for r in refs)
    path.write_text(f'<Project Sdk="Microsoft.NET.Sdk"><ItemGroup>{items}</ItemGroup></Project>')


def _sln(root, rel, csprojs):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = ["Microsoft Visual Studio Solution File"]
    for i, c in enumerate(csprojs):
        lines.append(f'Project("{{FAE04EC0}}") = "P{i}", "{c}", "{{G{i}}}"')
        lines.append("EndProject")
    path.write_text("\n".join(lines))


def test_sln_paths_resolve_relative_to_sln_dir_with_repo_root_above(tmp_path):
    ctx = _ctx(tmp_path, FIXTURE, ["backend/App.sln"])
    nodes = {n.id: n for n in extract(ctx).nodes}
    assert set(nodes) == {
        "project:backend/App.Domain/App.Domain.csproj",
        "project:backend/App.Web/App.Web.csproj",
        "project:backend/App.Tests/App.Tests.csproj",
    }
    web = nodes["project:backend/App.Web/App.Web.csproj"]
    assert web.type == NodeType.PROJECT
    assert web.module == "App.Web"
    assert web.metadata == {"solution": "backend/App.sln", "in_solution": True}
    # The test project gets a project node.
    assert "project:backend/App.Tests/App.Tests.csproj" in nodes


def test_project_reference_edge(tmp_path):
    result = extract(_ctx(tmp_path, FIXTURE, ["backend/App.sln"]))
    edges = {(e.source_id, e.target_id): e for e in result.edges}
    edge = edges[
        ("project:backend/App.Web/App.Web.csproj", "project:backend/App.Domain/App.Domain.csproj")
    ]
    assert edge.type == EdgeType.DEPENDS_ON
    assert edge.source_kind == SourceKind.CSPROJ
    assert edge.confidence == 1.0
    assert edge.constraint == Constraint.MUST
    assert len(edges) == 2
    assert result.counters == {}


def test_csproj_outside_solution_is_node_and_counted(tmp_path):
    root = tmp_path / "repo"
    _csproj(root, "src/A/A.csproj")
    _csproj(root, "tools/B/B.csproj")
    _sln(root, "src/App.sln", ["A/A.csproj"])
    result = extract(_ctx(tmp_path, root, ["src/App.sln"]))
    nodes = {n.id: n for n in result.nodes}
    assert nodes["project:src/A/A.csproj"].metadata["in_solution"] is True
    assert nodes["project:tools/B/B.csproj"].metadata == {"solution": None, "in_solution": False}
    assert result.counters == {"csproj_not_in_solution": 1}
    assert result.samples["csproj_not_in_solution"] == ["tools/B/B.csproj"]


def test_two_solutions_share_a_project_once(tmp_path):
    root = tmp_path / "repo"
    _csproj(root, "src/A/A.csproj")
    _csproj(root, "src/B/B.csproj")
    _sln(root, "src/One.sln", ["A/A.csproj"])
    _sln(root, "src/Two.sln", ["A/A.csproj", "B/B.csproj"])
    result = extract(_ctx(tmp_path, root, ["src/One.sln", "src/Two.sln"]))
    assert sorted(n.id for n in result.nodes) == ["project:src/A/A.csproj", "project:src/B/B.csproj"]
    nodes = {n.id: n for n in result.nodes}
    assert nodes["project:src/A/A.csproj"].metadata["solution"] == "src/One.sln"
    assert result.counters == {}


def test_missing_solution_is_config_error(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    ctx = _ctx(tmp_path, root, ["nope/Missing.sln"])
    with pytest.raises(ConfigError, match="Missing.sln") as excinfo:
        extract(ctx)
    assert str(ctx.config.config_path) in str(excinfo.value)


def test_two_csproj_in_one_directory_are_counted(tmp_path):
    root = tmp_path / "repo"
    _csproj(root, "src/A/A.csproj")
    _csproj(root, "src/A/B.csproj")
    _sln(root, "src/App.sln", ["A/A.csproj", "A/B.csproj"])
    result = extract(_ctx(tmp_path, root, ["src/App.sln"]))
    assert {n.id for n in result.nodes} == {"project:src/A/A.csproj", "project:src/A/B.csproj"}
    assert result.counters["csproj_shared_directory"] == 1


def test_reference_to_missing_project_is_counted(tmp_path):
    root = tmp_path / "repo"
    _csproj(root, "src/A/A.csproj", refs=["..\\Gone\\Gone.csproj", "..\\..\\..\\outside.csproj"])
    _sln(root, "src/App.sln", ["A/A.csproj", "Ghost/Ghost.csproj"])
    (root / "src/Bad").mkdir()
    (root / "src/Bad/Bad.csproj").write_text("<Project><oops")
    result = extract(_ctx(tmp_path, root, ["src/App.sln"]))
    assert result.edges == []
    assert result.counters["project_reference_unresolved"] == 2
    assert result.counters["sln_project_missing_on_disk"] == 1
    assert result.counters["csproj_parse_error"] == 1
    assert result.samples["sln_project_missing_on_disk"] == ["src/App.sln: Ghost/Ghost.csproj"]


def test_test_project_outside_solution_gets_project_node(tmp_path):
    # Pins include_tests=True: the csproj sits under a test glob and in no solution.
    root = tmp_path / "repo"
    _csproj(root, "src/A/A.csproj")
    _csproj(root, "src/App.Tests/App.Tests.csproj")
    _sln(root, "src/App.sln", ["A/A.csproj"])
    ctx = _ctx(tmp_path, root, ["src/App.sln"])
    assert ctx.files_with_suffix(".csproj", include_tests=False)[0].path == "src/A/A.csproj"
    result = extract(ctx)
    nodes = {n.id: n for n in result.nodes}
    assert nodes["project:src/App.Tests/App.Tests.csproj"].metadata == {
        "solution": None,
        "in_solution": False,
    }
    assert result.counters == {"csproj_not_in_solution": 1}


def test_sln_entry_with_other_casing_maps_to_inventoried_path(tmp_path):
    root = tmp_path / "repo"
    _csproj(root, "src/A/A.csproj")
    _csproj(root, "src/B/B.csproj", refs=["..\\a\\a.csproj"])
    _sln(root, "src/App.sln", ["a/a.csproj", "B/B.csproj"])
    result = extract(_ctx(tmp_path, root, ["src/App.sln"]))
    nodes = {n.id: n for n in result.nodes}
    assert set(nodes) == {"project:src/A/A.csproj", "project:src/B/B.csproj"}
    assert nodes["project:src/A/A.csproj"].metadata["in_solution"] is True
    assert {(e.source_id, e.target_id) for e in result.edges} == {
        ("project:src/B/B.csproj", "project:src/A/A.csproj")
    }
    assert result.counters == {}


def test_sln_entry_not_inventoried_is_counted_not_a_node(tmp_path):
    root = tmp_path / "repo"
    _csproj(root, "src/A/A.csproj")
    _csproj(root, "src/bin/Gen/Gen.csproj")
    _sln(root, "src/App.sln", ["A/A.csproj", "bin/Gen/Gen.csproj"])
    result = extract(_ctx(tmp_path, root, ["src/App.sln"]))
    assert {n.id for n in result.nodes} == {"project:src/A/A.csproj"}
    assert result.counters == {"sln_project_not_inventoried": 1}
    assert result.samples["sln_project_not_inventoried"] == ["src/App.sln: bin/Gen/Gen.csproj"]


def test_sln_non_csproj_project_is_counted(tmp_path):
    root = tmp_path / "repo"
    _csproj(root, "src/A/A.csproj")
    _sln(root, "src/App.sln", ["A/A.csproj", "Db/Db.sqlproj", "Solution Items"])
    result = extract(_ctx(tmp_path, root, ["src/App.sln"]))
    assert {n.id for n in result.nodes} == {"project:src/A/A.csproj"}
    assert result.counters == {"sln_non_csproj_project": 1}
    assert result.samples["sln_non_csproj_project"] == ["src/App.sln: Db/Db.sqlproj"]
