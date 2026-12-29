"""The `roslyn` extractor on exports built by hand: no test here starts `dotnet`."""

from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest

from conftest import make_config
from ddocgraph.context import BuildContext
from ddocgraph.errors import BuildError
from ddocgraph.extractors import REGISTRY, roslyn
from ddocgraph.extractors.base import ExtractionResult
from ddocgraph.inventory import assign_modules, discover_owners, walk
from ddocgraph.models import Constraint, SourceKind, Tier
from ddocgraph.pipeline import run_build
from ddocgraph.roslyn_export import ProjectResult, RoslynExport, Symbol, Use
from ddocgraph.store import open_reader, read_meta

PROJECT = "src/App.csproj"
FILES = {
    "App.sln": "",
    PROJECT: "<Project />",
    "src/A.cs": "class A {}",
    "src/B.cs": "class B {}",
    "src/C.cs": "class C {}",
    "tests/ATests.cs": "class ATests {}",
}
SECTIONS = {
    "scan": {
        "include": ["**/*.cs", "**/*.csproj", "**/*.sln"],
        "exclude": [],
        "test_globs": ["tests/**"],
        "respect_gitignore": False,
    },
    "extractors": {"enabled": ["files", "roslyn"]},
    "dotnet": {"solutions": ["App.sln"], "namespace_prefixes": []},
    "roslyn": {"timeout_seconds": 90},
}
A, B, C = "file:src/A.cs", "file:src/B.cs", "file:src/C.cs"


def symbol(name: str, file: str = "src/B.cs", kind: str = "method", type_: str = "Repo") -> Symbol:
    """A symbol of `type_` whose id is its name, or the type itself for a type kind."""
    is_type = kind in ("class", "interface")
    qualified = f"App.{name}" if is_type else f"App.{type_}.{name}"
    ident = qualified if kind == "constructor" else name
    return Symbol(ident, PROJECT, name, qualified, qualified, kind, file, 1)


def use(of: Symbol, line: int, form: str = "ref", file: str = "src/A.cs", by: str | None = None) -> Use:
    return Use(of.id, of.project, file, line, by, form)


def export_of(symbols=(), uses=(), **fields) -> RoslynExport:
    fields.setdefault("files", {path for path in FILES if path.endswith(".cs")})
    return RoslynExport(symbols=list(symbols), uses=list(uses), **fields)


@pytest.fixture
def config(tmp_path):
    root = tmp_path / "repo"
    for rel, content in FILES.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8", newline="\n")
    return make_config(tmp_path, root, **SECTIONS)


def fake_run(monkeypatch, export: RoslynExport) -> list[tuple]:
    calls: list[tuple] = []

    def run(request, timeout_seconds, cancelled):
        calls.append((request, timeout_seconds, cancelled))
        return export

    monkeypatch.setattr(roslyn, "run_exporter", run)
    return calls


def context(config, cancelled: threading.Event | None = None) -> BuildContext:
    walked = walk(config, ExtractionResult())
    return BuildContext(config, assign_modules(walked, discover_owners(walked)), cancelled)


def extract(monkeypatch, config, export: RoslynExport) -> ExtractionResult:
    fake_run(monkeypatch, export)
    return roslyn.extract(context(config))


def edges_of(result: ExtractionResult, kind: SourceKind) -> dict:
    return {(e.source_id, e.target_id): e for e in result.edges if e.source_kind == kind}


def test_registered_between_dotnet_projects_and_csharp_refs():
    names = list(REGISTRY)
    assert names.index("dotnet_projects") < names.index("roslyn") < names.index("csharp_refs")


def test_request_holds_the_inventory_and_solutions(monkeypatch, config):
    export = export_of()
    calls = fake_run(monkeypatch, export)
    cancelled = threading.Event()
    ctx = context(config, cancelled)

    roslyn.extract(ctx)

    [(request, timeout_seconds, passed)] = calls
    assert request == {
        "root": str(config.project.root),
        "solutions": ["App.sln"],
        "projects": [PROJECT],
        "files": ["src/A.cs", "src/B.cs", "src/C.cs", "tests/ATests.cs"],
    }
    assert timeout_seconds == 90
    assert passed is cancelled
    assert ctx.roslyn is export


def test_edges_per_form(monkeypatch, config):
    interface = symbol("IFoo", "src/B.cs", "interface")
    base = symbol("Base", "src/C.cs", "class")
    injected = symbol("IRepo", "tests/ATests.cs", "interface")
    result = extract(
        monkeypatch,
        config,
        export_of(
            [interface, base, injected],
            [use(interface, 3, "implement"), use(base, 4, "inherit"), use(injected, 5, "inject")],
        ),
    )
    tests = "file:tests/ATests.cs"

    inherit = edges_of(result, SourceKind.ROSLYN_INHERIT)
    assert set(inherit) == {(A, B), (A, C)}
    assert (inherit[A, B].constraint, inherit[A, B].label) == (Constraint.MUST, "implements IFoo")
    assert (inherit[A, C].constraint, inherit[A, C].label) == (Constraint.SHOULD, "inherits Base")
    di = edges_of(result, SourceKind.ROSLYN_DI)
    assert set(di) == {(A, tests)}
    assert (di[A, tests].constraint, di[A, tests].label) == (Constraint.SHOULD, "injects IRepo")
    assert di[A, tests].metadata == {"line": 5, "others": 0}
    refs = edges_of(result, SourceKind.ROSLYN_REF)
    assert set(refs) == {(A, B), (A, C), (A, tests)}
    assert {e.constraint for e in refs.values()} == {Constraint.SHOULD}
    assert len(result.edges) == 6
    assert {(e.confidence, e.tier) for e in result.edges} == {(1.0, Tier.EXTRACTED)}


def test_ref_metadata_is_small(monkeypatch, config):
    get_all, save = symbol("GetAll"), symbol("Save")
    repo = symbol("Order", "src/C.cs", "class")
    ctor = symbol(".ctor", "src/C.cs", "constructor", type_="Order")
    beta, alpha = symbol("beta", "tests/ATests.cs"), symbol("Zeta", "tests/ATests.cs")
    result = extract(
        monkeypatch,
        config,
        export_of(
            [get_all, save, repo, ctor, beta, alpha],
            [
                use(save, 2),
                use(get_all, 80),
                use(get_all, 57),
                use(get_all, 90),
                use(ctor, 7),
                use(repo, 7),
                use(beta, 1),
                use(alpha, 9),
            ],
        ),
    )
    refs = edges_of(result, SourceKind.ROSLYN_REF)

    assert refs[A, B].label == "GetAll"
    assert refs[A, B].metadata == {"references": 4, "members": 2, "example": "GetAll", "line": 57}
    assert refs[A, C].label == "Order"
    assert refs[A, C].metadata == {"references": 1, "members": 1, "example": "Order", "line": 7}
    # Ordinal order: upper case sorts first.
    assert refs[A, "file:tests/ATests.cs"].label == "Zeta"


def test_files_shared_by_projects_count_once(monkeypatch, config):
    """The exporter writes one symbol and one use per declaring project."""
    contract = symbol("IFoo", kind="interface")
    save = symbol("Save")
    symbols = [s._replace(project=p) for p in ("P1.csproj", "P2.csproj") for s in (contract, save)]
    uses = [
        u._replace(project=p)
        for p in ("P1.csproj", "P2.csproj")
        for u in (use(contract, 2, "implement"), use(contract, 3, "inject"), use(save, 5))
    ]
    result = extract(monkeypatch, config, export_of(symbols, uses))

    assert sorted(e.source_kind for e in result.edges) == sorted(
        [SourceKind.ROSLYN_INHERIT, SourceKind.ROSLYN_DI, SourceKind.ROSLYN_REF]
    )
    assert edges_of(result, SourceKind.ROSLYN_REF)[A, B].metadata == {
        "references": 3,
        "members": 2,
        "example": "IFoo",
        "line": 2,
    }


def test_linked_call_is_one_reference(monkeypatch, config):
    save = symbol("Save")
    symbols = [save._replace(project=p) for p in ("P1.csproj", "P2.csproj")]
    uses = [use(s, 5) for s in symbols]
    result = extract(monkeypatch, config, export_of(symbols, uses))

    [edge] = result.edges
    assert edge.metadata == {"references": 1, "members": 1, "example": "Save", "line": 5}


def test_same_id_in_two_projects_stays_apart(monkeypatch, config):
    one = symbol("Save", "src/B.cs")._replace(project="P1.csproj")
    two = one._replace(project="P2.csproj", file="tests/ATests.cs")
    result = extract(
        monkeypatch, config, export_of([one, two], [use(one, 5), use(two, 6, file="src/C.cs")])
    )

    assert set(edges_of(result, SourceKind.ROSLYN_REF)) == {(A, B), (C, "file:tests/ATests.cs")}


def test_several_names_with_one_kind(monkeypatch, config):
    second, first = symbol("ISecond", kind="interface"), symbol("IFirst", kind="interface")
    base, contract = symbol("Base", "src/C.cs", "class"), symbol("IZed", "src/C.cs", "interface")
    result = extract(
        monkeypatch,
        config,
        export_of(
            [second, first, base, contract],
            [
                use(second, 3, "implement"),
                use(first, 4, "implement"),
                use(base, 5, "inherit"),
                use(contract, 6, "implement"),
            ],
        ),
    )
    inherit = edges_of(result, SourceKind.ROSLYN_INHERIT)

    assert inherit[A, B].label == "implements IFirst"
    assert inherit[A, B].metadata == {"line": 4, "others": 1}
    assert (inherit[A, C].constraint, inherit[A, C].label) == (Constraint.MUST, "implements IZed")
    assert inherit[A, C].metadata == {"line": 6, "others": 1}


def test_type_with_parts_links_every_part(monkeypatch, config):
    part = symbol("Order", "src/B.cs", "class")
    other = part._replace(file="src/C.cs")
    result = extract(monkeypatch, config, export_of([part, other], [use(part, 2)]))

    assert set(edges_of(result, SourceKind.ROSLYN_REF)) == {(A, B), (A, C)}


def test_no_edge_to_itself(monkeypatch, config):
    part = symbol("Order", "src/A.cs", "class")
    other = part._replace(file="src/C.cs")
    result = extract(monkeypatch, config, export_of([part, other], [use(part, 2, "inherit")]))

    assert [(e.source_id, e.target_id) for e in result.edges] == [(A, C), (A, C)]


def test_use_of_an_unknown_symbol_is_a_build_error(monkeypatch, config):
    fake_run(monkeypatch, export_of(uses=[Use("M:Gone", PROJECT, "src/A.cs", 1, None, "ref")]))

    with pytest.raises(BuildError, match="unknown symbol M:Gone in src/App.csproj"):
        roslyn.extract(context(config))


def test_files_no_project_compiles_are_marked(monkeypatch, config):
    result = extract(monkeypatch, config, export_of(files={"src/A.cs", "src/B.cs"}))

    assert result.node_metadata == {C: {"compiled": False}, "file:tests/ATests.cs": {"compiled": False}}
    assert result.counters["files_not_compiled"] == 2
    assert result.samples["files_not_compiled"] == ["src/C.cs", "tests/ATests.cs"]


def test_counters(monkeypatch, config):
    result = extract(
        monkeypatch,
        config,
        export_of(
            projects=[
                ProjectResult(PROJECT, True, False, 10, 2),
                ProjectResult("x/Broken.csproj", False, False, 0, 0),
                ProjectResult("y/Other.csproj", True, True, 5, 1),
            ],
            counters={"packages_missing": 7},
            samples={"packages_missing": ["Foo 1.0.0"]},
        ),
    )

    assert result.counters == {
        "packages_missing": 7,
        "projects_loaded": 2,
        "projects_failed": 1,
        "references_resolved": 15,
        "references_unresolved": 3,
    }
    assert result.samples == {
        "packages_missing": ["Foo 1.0.0"],
        "projects_failed": ["x/Broken.csproj"],
    }


def test_projects_outside_the_root_are_counted(monkeypatch, config):
    inside = [PROJECT, "App.csproj", "..Odd/Odd.csproj"]
    # On another Windows drive or share no relative path exists.
    outside = ["../Shared/S.csproj", "D:/Shared/T.csproj", "//server/share/U.csproj"]
    result = extract(
        monkeypatch,
        config,
        export_of(projects=[ProjectResult(p, True, False, 0, 0) for p in inside + outside]),
    )

    assert result.counters["projects_outside_root"] == 3
    assert result.samples["projects_outside_root"] == outside


def test_build_writes_the_summary_and_the_tables(monkeypatch, config):
    projects = [
        ProjectResult("all.csproj", True, True, 50, 0),
        ProjectResult("unloaded.csproj", False, False, 0, 0),
        ProjectResult("f.csproj", True, True, 9, 1),
        ProjectResult("e.csproj", True, True, 8, 2),
        ProjectResult("d.csproj", True, True, 1, 1),
        ProjectResult("b.csproj", True, True, 1, 3),
        ProjectResult("a.csproj", True, True, 2, 6),
        ProjectResult("c.csproj", True, True, 0, 4),
    ]
    get_all = symbol("GetAll")
    fake_run(
        monkeypatch,
        export_of([get_all], [use(get_all, 3)], projects=projects, files={"src/A.cs", "src/B.cs"}),
    )

    report = run_build(config)

    assert report.status == "ok", report.error
    with open_reader(config.storage.db_path) as conn:
        meta = json.loads(read_meta(conn)["roslyn"])
        compiled = dict(conn.execute("SELECT id, json_extract(metadata, '$.compiled') FROM nodes"))
        assert conn.execute("SELECT COUNT(*) FROM uses").fetchone()[0] == 1
    assert (meta["resolved"], meta["unresolved"], meta["files_not_compiled"]) == (71, 17, 2)
    assert meta["worst"] == [
        {"project": "c.csproj", "resolved": 0, "unresolved": 4},
        {"project": "a.csproj", "resolved": 2, "unresolved": 6},
        {"project": "b.csproj", "resolved": 1, "unresolved": 3},
        {"project": "d.csproj", "resolved": 1, "unresolved": 1},
        {"project": "e.csproj", "resolved": 8, "unresolved": 2},
    ]
    assert compiled[C] == 0 and compiled[A] is None


def test_no_summary_without_the_extractor(tmp_path, config):
    sections = {**SECTIONS, "extractors": {"enabled": ["files"]}}
    without = make_config(tmp_path, config.project.root, **sections)

    assert run_build(without).status == "ok"
    with open_reader(without.storage.db_path) as conn:
        assert "roslyn" not in read_meta(conn)


def test_failure_keeps_the_live_graph(monkeypatch, config):
    fake_run(monkeypatch, export_of())
    assert run_build(config).status == "ok"
    live = Path(config.storage.db_path).read_bytes()

    def broken(request, timeout_seconds, cancelled):
        raise BuildError("the exporter failed with exit code 1")

    monkeypatch.setattr(roslyn, "run_exporter", broken)

    with pytest.raises(BuildError, match="exit code 1"):
        run_build(config)
    assert Path(config.storage.db_path).read_bytes() == live
