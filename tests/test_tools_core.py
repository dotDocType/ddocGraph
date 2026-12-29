import asyncio
import contextlib
import sqlite3
import threading

import pytest

from conftest import make_config
from ddocgraph import engine, server
from ddocgraph.errors import BuildError, ConfigError
from ddocgraph.extractors import roslyn
from ddocgraph.models import Constraint, Edge, EdgeType, Node, NodeType, SourceKind, Tier
from ddocgraph.roslyn_export import ProjectResult, RoslynExport
from ddocgraph.server import create_server
from ddocgraph.store import open_reader, read_meta
from ddocgraph.tools.build import graph_build
from ddocgraph.tools.query import graph_query
from ddocgraph.tools.stats import graph_stats

SCAN = {"include": ["**/*"], "exclude": [], "test_globs": ["tests/**"], "respect_gitignore": False}


def _repo(tmp_path):
    root = tmp_path / "repo"
    (root / "web").mkdir(parents=True)
    (root / "core").mkdir()
    (root / "web" / "A.cs").write_text("class A {}")
    (root / "web" / "notes.md").write_text("# notes")
    (root / "core" / "B.cs").write_text("class B {}")
    return root


def _config(tmp_path, root):
    return make_config(tmp_path, root, scan=SCAN)


def _node(id_, module="m"):
    return Node(id=id_, type=NodeType.CODE_FILE, path=id_, name=id_, module=module)


def _edge(kind, confidence, constraint=Constraint.SHOULD, type_=EdgeType.DEPENDS_ON):
    return Edge("a", "b", type_, kind, confidence=confidence, constraint=constraint)


async def test_engine_reloads_after_swap(tmp_path):
    root = _repo(tmp_path)
    config = _config(tmp_path, root)
    await graph_build(config)
    first = engine.get_graph(config)
    assert engine.get_graph(config) is first
    (root / "core" / "C.cs").write_text("class C {}")
    await graph_build(config)
    second = engine.get_graph(config)
    assert second is not first
    assert second.number_of_nodes() == first.number_of_nodes() + 1


async def test_engine_swap_after_reader_exits_is_not_cached_as_current(tmp_path, monkeypatch):
    root = _repo(tmp_path)
    config = _config(tmp_path, root)
    await graph_build(config)
    real = engine.open_reader
    swapped = []

    @contextlib.contextmanager
    def reader_then_swap(db_path):
        with real(db_path) as conn:
            yield conn
        if not swapped:
            swapped.append(True)
            (root / "core" / "C.cs").write_text("class C {}")
            worker = threading.Thread(target=lambda: asyncio.run(graph_build(config)))
            worker.start()
            worker.join()

    monkeypatch.setattr(engine, "open_reader", reader_then_swap)
    first = engine.get_graph(config)
    monkeypatch.setattr(engine, "open_reader", real)
    second = engine.get_graph(config)
    assert second is not first
    assert second.number_of_nodes() == first.number_of_nodes() + 1


def test_parallel_edges_collapse_to_strongest_and_keep_all():
    edges = [
        _edge(SourceKind.CS_USING, 0.9, Constraint.MUST),
        _edge(SourceKind.CSPROJ, 1.0, Constraint.MUST),
        _edge(SourceKind.CS_DI, 0.85, type_=EdgeType.READS),
    ]
    g = engine.load_from_rows([_node("a"), _node("b")], edges)
    assert g.number_of_edges() == 1
    data = g.edges["a", "b"]
    assert data["source_kind"] == "csproj"
    assert data["tier"] == str(Tier.EXTRACTED)
    assert len(data["all"]) == 3
    assert {e["source_kind"] for e in data["all"]} == {"csproj", "cs_using", "cs_di"}


async def test_query_by_module_and_type(tmp_path):
    config = _config(tmp_path, _repo(tmp_path))
    await graph_build(config)
    result = await graph_query(config, module="web", type="code_file")
    assert [n["id"] for n in result["nodes"]] == ["file:web/A.cs"]
    one = await graph_query(config, node_id="file:web/A.cs")
    assert one["node"]["module"] == "web"
    assert one["edges_out"] == [] and one["edges_in"] == []
    assert "error" in await graph_query(config, node_id="file:nope")


async def test_stats_groups_by_module(tmp_path):
    config = _config(tmp_path, _repo(tmp_path))
    await graph_build(config)
    stats = await graph_stats(config)
    assert stats["total_nodes"] == 3
    assert stats["nodes_by_module"] == {"core": 1, "web": 2}
    assert stats["nodes_by_type"] == {"code_file": 2, "doc_file": 1}
    assert stats["vectors"]["coverage"] is None
    assert stats["counters"]["inventory"]["files_included"]["count"] == 3
    assert "roslyn" not in stats


@pytest.mark.parametrize(
    ("projects", "share", "worst"),
    [
        (
            [ProjectResult("a.csproj", True, True, 2, 1), ProjectResult("b.csproj", True, True, 5, 0)],
            0.875,
            [{"project": "a.csproj", "resolved": 2, "unresolved": 1, "share": 0.6667}],
        ),
        ([ProjectResult("a.csproj", False, False, 0, 0)], None, []),
    ],
)
async def test_stats_reports_reference_share(tmp_path, monkeypatch, projects, share, worst):
    monkeypatch.setattr(roslyn, "run_exporter", lambda *args: RoslynExport(projects=projects))
    config = make_config(
        tmp_path,
        _repo(tmp_path),
        scan=SCAN,
        extractors={"enabled": ["files", "roslyn"]},
        dotnet={"solutions": [], "namespace_prefixes": []},
        roslyn={"timeout_seconds": 90},
    )
    assert (await graph_build(config))["status"] == "ok"

    for _ in range(2):  # the second call reads the cached meta
        stats = await graph_stats(config)
        assert stats["roslyn"] == {
            "resolved": sum(p.resolved for p in projects),
            "unresolved": sum(p.unresolved for p in projects),
            "share": share,
            "files_not_compiled": 2,
            "worst": worst,
        }
        assert "roslyn" not in stats["meta"]
        assert stats["meta"]["build_id"]


async def test_engine_rejects_other_schema_version(tmp_path):
    config = _config(tmp_path, _repo(tmp_path))
    await graph_build(config)
    conn = sqlite3.connect(config.storage.db_path)
    conn.execute("UPDATE meta SET value = '999' WHERE key = 'schema_version'")
    conn.commit()
    conn.close()
    with pytest.raises(BuildError, match="rebuild"):
        engine.get_graph(config)


def test_server_requires_DDOCGRAPH_CONFIG():
    with pytest.raises(ConfigError, match="DDOCGRAPH_CONFIG"):
        create_server({})


def test_server_module_main_requires_DDOCGRAPH_CONFIG(monkeypatch, capsys):
    import runpy
    import sys

    monkeypatch.delenv("DDOCGRAPH_CONFIG", raising=False)
    monkeypatch.delitem(sys.modules, "ddocgraph.server", raising=False)
    with pytest.raises(SystemExit) as exc:
        runpy.run_module("ddocgraph.server", run_name="__main__")
    assert exc.value.code == 2 and "DDOCGRAPH_CONFIG is not set" in capsys.readouterr().err


async def test_get_graph_and_meta_cold_then_cached_matches_db(tmp_path):
    config = _config(tmp_path, _repo(tmp_path))
    await graph_build(config)
    engine._cache.clear()
    graph, meta = engine.get_graph_and_meta(config)
    again, meta_again = engine.get_graph_and_meta(config)
    assert again is graph and meta_again == meta
    with open_reader(config.storage.db_path) as conn:
        assert meta == read_meta(conn)


async def test_get_graph_and_meta_pairs_meta_with_swapped_generation(tmp_path, monkeypatch):
    root = _repo(tmp_path)
    config = _config(tmp_path, root)
    await graph_build(config)
    first, _ = engine.get_graph_and_meta(config)
    (root / "core" / "C.cs").write_text("class C {}")
    await graph_build(config)
    graph, meta = engine.get_graph_and_meta(config)
    assert graph is not first and graph.number_of_nodes() == first.number_of_nodes() + 1
    with open_reader(config.storage.db_path) as conn:
        assert meta == read_meta(conn)


def _collapsed(edges):
    return engine.load_from_rows([_node("a"), _node("b")], edges).edges["a", "b"]


def test_collapse_stronger_tier_wins_alone():
    weak = Edge("a", "b", EdgeType.DEPENDS_ON, SourceKind.CS_USING, confidence=0.99, tier=Tier.INFERRED)
    strong = Edge("a", "b", EdgeType.DEPENDS_ON, SourceKind.CSPROJ, confidence=0.5, tier=Tier.EXTRACTED)
    data = _collapsed([weak, strong])
    assert (data["source_kind"], data["tier"]) == ("csproj", "EXTRACTED")
    assert len(data["all"]) == 2


def test_collapse_stronger_constraint_wins_alone():
    weak = _edge(SourceKind.CS_USING, 0.99, Constraint.SHOULD)
    strong = _edge(SourceKind.CS_DI, 0.5, Constraint.MUST)
    data = _collapsed([weak, strong])
    assert (data["source_kind"], data["constraint"]) == ("cs_di", "MUST")
    assert len(data["all"]) == 2


def test_collapse_tier_outranks_constraint():
    extracted_may = Edge(
        "a", "b", EdgeType.DEPENDS_ON, SourceKind.CSPROJ, constraint=Constraint.MAY, tier=Tier.EXTRACTED
    )
    inferred_must = _edge(SourceKind.CS_USING, 1.0, Constraint.MUST)
    data = _collapsed([inferred_must, extracted_may])
    assert (data["tier"], data["constraint"]) == ("EXTRACTED", "MAY")


def test_collapse_keeps_using_inherit_and_di_of_one_pair_visible():
    edges = [
        _edge(SourceKind.CS_USING, 0.9),
        _edge(SourceKind.CS_INHERIT, 0.9, Constraint.MUST),
        _edge(SourceKind.CS_DI, 0.9),
    ]
    data = _collapsed(edges)
    assert data["source_kind"] == "cs_inherit"
    assert sorted(e["source_kind"] for e in data["all"]) == ["cs_di", "cs_inherit", "cs_using"]


async def test_stats_reads_graph_counters_and_meta_of_one_generation(tmp_path, monkeypatch):
    from ddocgraph.tools import stats as stats_tool

    root = _repo(tmp_path)
    config = _config(tmp_path, root)
    first_build = await graph_build(config)
    engine._cache.clear()
    swapped = []

    def swap_once():
        if not swapped:
            swapped.append(True)
            (root / "core" / "C.cs").write_text("class C {}")
            worker = threading.Thread(target=lambda: asyncio.run(graph_build(config)))
            worker.start()
            worker.join()

    for module in (engine, stats_tool):
        if not hasattr(module, "open_reader"):
            continue
        real = module.open_reader

        @contextlib.contextmanager
        def reader_then_swap(db_path, _real=real):
            with _real(db_path) as conn:
                yield conn
            swap_once()

        monkeypatch.setattr(module, "open_reader", reader_then_swap)
    stats = await graph_stats(config)
    files = stats["counters"]["inventory"]["files_included"]["count"]
    assert swapped
    assert stats["total_nodes"] == files == 3
    assert stats["meta"]["build_id"] == first_build["build_id"]


async def test_server_tools_mirror_TOOLS_names_and_defaults(tmp_path):
    import inspect

    from conftest import write_config
    from ddocgraph.tools import TOOLS

    cfg = write_config(tmp_path, tmp_path)
    server = create_server({"DDOCGRAPH_CONFIG": str(cfg)})
    listed = {t.name: t.input_schema for t in await server.list_tools()}
    assert set(listed) == set(TOOLS)
    for name, schema in listed.items():
        params = list(inspect.signature(TOOLS[name]).parameters.values())[1:]
        props = schema.get("properties", {})
        assert list(props) == [p.name for p in params], name
        for p in params:
            if p.default is inspect.Parameter.empty:
                assert p.name in schema.get("required", []), (name, p.name)
            else:
                assert props[p.name].get("default") == p.default, (name, p.name)


async def test_check_lists_are_budgeted_after_staleness_is_decided(tmp_path):
    from ddocgraph.tools.check import graph_check

    root = _repo(tmp_path)
    config = _config(tmp_path, root)
    await graph_build(config)
    for i in range(300):
        (root / "core" / f"New{i:03d}.cs").write_text("class N {}")
    result = await graph_check(config, max_tokens=300)
    assert result["is_stale"] is True and "300 files added" in result["reason"]
    assert result["counts"] == {"added": 300, "removed": 0, "changed": 0}
    assert 0 < len(result["added"]) < 300
    assert result["budget"]["dropped"] == 300 - len(result["added"])
    full = await graph_check(config, max_tokens=0)
    assert len(full["added"]) == 300 and "budget" not in full


async def test_stats_module_list_is_budgeted(tmp_path):
    root = tmp_path / "repo"
    for i in range(200):
        (root / f"mod{i:03d}").mkdir(parents=True)
        (root / f"mod{i:03d}" / "A.cs").write_text("class A {}")
    (root / "mod000" / "B.cs").write_text("class B {}")
    config = _config(tmp_path, root)
    await graph_build(config)
    stats = await graph_stats(config, max_tokens=100)
    assert stats["modules_total"] == 200
    assert 0 < len(stats["nodes_by_module"]) < 200
    assert next(iter(stats["nodes_by_module"])) == "mod000"
    assert stats["budget"]["dropped"] == 200 - len(stats["nodes_by_module"])
    full = await graph_stats(config, max_tokens=0)
    assert len(full["nodes_by_module"]) == 200 and "budget" not in full


async def test_engine_reports_schema_mismatch_before_reading_counters(tmp_path):
    config = _config(tmp_path, _repo(tmp_path))
    await graph_build(config)
    engine._cache.clear()
    conn = sqlite3.connect(config.storage.db_path)
    conn.execute("UPDATE meta SET value = '999' WHERE key = 'schema_version'")
    conn.execute("DROP TABLE counters")
    conn.commit()
    conn.close()
    with pytest.raises(BuildError, match="rebuild"):
        engine.get_graph(config)


@pytest.mark.parametrize(
    ("tool", "kwargs", "supported"),
    [
        ("graph_query", {"type": "bogus"}, "code_file"),
        ("graph_cycles", {"tiers": "bogus"}, "EXTRACTED"),
        ("graph_cycles", {"types": "bogus"}, "project"),
        ("graph_anomalies", {"rules": "bogus"}, "cross_module_ambiguous_coupling"),
        ("graph_export", {"format": "bogus", "output_path": "x"}, "mermaid"),
    ],
)
async def test_unknown_enum_values_are_errors(monkeypatch, tmp_path, tool, kwargs, supported):
    from conftest import fnode, serve_graph
    from ddocgraph.tools import TOOLS

    config = serve_graph(monkeypatch, tmp_path, [fnode("A")], [])
    result = await TOOLS[tool](config, **kwargs)
    assert "bogus" in result["error"].lower() and supported in result["error"]


async def test_query_node_mode_budgeted_by_default_with_complete_counts(monkeypatch, tmp_path):
    from conftest import fedge, fnode, serve_graph

    hub = fnode("Hub")
    leaves = [fnode(f"L{i:03d}" + "x" * 80) for i in range(300)]
    edges = [fedge("Hub", leaf.name) for leaf in leaves[:20]]
    edges += [fedge(leaf.name, "Hub") for leaf in reversed(leaves[20:])]
    config = serve_graph(monkeypatch, tmp_path, [hub, *leaves], edges)
    result = await graph_query(config, node_id="file:Hub")
    assert result["out_count"] == 20 and result["in_count"] == 280
    assert result["total_connections"] == 300
    # the budget cuts inside edges_in: all of edges_out fits, a strict part of edges_in follows
    assert len(result["edges_out"]) == 20 and 0 < len(result["edges_in"]) < 280
    kept = len(result["edges_out"]) + len(result["edges_in"])
    assert result["budget"]["dropped"] == 300 - kept
    assert [e["target_id"] for e in result["edges_out"]] == sorted(
        e["target_id"] for e in result["edges_out"]
    )
    in_ids = [e["source_id"] for e in result["edges_in"]]
    assert in_ids == sorted(in_ids)
    assert in_ids == sorted(f"file:{leaf.name}" for leaf in leaves[20:])[: len(in_ids)]
    unbounded = await graph_query(config, node_id="file:Hub", max_tokens=0)
    assert len(unbounded["edges_out"]) == 20 and len(unbounded["edges_in"]) == 280
    assert "budget" not in unbounded


def test_server_reports_a_config_error_without_a_traceback(tmp_path, monkeypatch, capsys):
    path = tmp_path / "ddocgraph.toml"
    path.write_text("[nope]", encoding="utf-8")
    monkeypatch.setattr(server.os, "environ", {"DDOCGRAPH_CONFIG": str(path)})
    with pytest.raises(SystemExit) as exc:
        server.main()
    captured = capsys.readouterr()
    assert exc.value.code == 2 and captured.out == ""
    assert "nope" in captured.err and "Traceback" not in captured.err
