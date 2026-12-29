import json

from conftest import fedge, fnode, serve_graph
from ddocgraph import engine
from ddocgraph.models import SourceKind
from ddocgraph.store import SCHEMA_VERSION
from ddocgraph.tools.diff import graph_diff, graph_snapshot


def _serve(monkeypatch, tmp_path, nodes, edges):
    config = serve_graph(monkeypatch, tmp_path, nodes, edges)
    graph = engine.get_graph(config)
    monkeypatch.setattr(engine, "get_graph_and_meta", lambda c: (graph, {"schema_version": str(SCHEMA_VERSION)}))
    return config


async def test_snapshot_requires_output_path_and_writes_only_there(monkeypatch, tmp_path):
    config = _serve(monkeypatch, tmp_path, [fnode("A"), fnode("B")], [fedge("A", "B")])
    before = sorted(p.name for p in tmp_path.iterdir())

    assert "output_path" in (await graph_snapshot(config, ""))["error"]
    assert sorted(p.name for p in tmp_path.iterdir()) == before

    target = tmp_path / "out" / "snap.json"
    result = await graph_snapshot(config, str(target))
    assert result["node_count"] == 2 and result["edge_count"] == 1
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted([*before, "out"])
    assert [p.name for p in target.parent.iterdir()] == ["snap.json"]
    data = json.loads(target.read_text(encoding="utf-8"))
    assert set(data) == {"schema_version", "meta", "nodes", "edges"}
    assert data["meta"] == {"schema_version": str(SCHEMA_VERSION)}


async def test_diff_detects_added_removed_nodes_and_edges(monkeypatch, tmp_path):
    base = _serve(monkeypatch, tmp_path, [fnode("A"), fnode("B")], [fedge("A", "B")])
    snap = tmp_path / "base.json"
    await graph_snapshot(base, str(snap))

    config = _serve(monkeypatch, tmp_path, [fnode("A"), fnode("C")], [fedge("A", "C")])
    result = await graph_diff(config, str(snap))
    assert [n["id"] for n in result["added_nodes"]] == ["file:C"]
    assert [n["id"] for n in result["removed_nodes"]] == ["file:B"]
    assert [e["target_id"] for e in result["added_edges"]] == ["file:C"]
    assert [e["target_id"] for e in result["removed_edges"]] == ["file:B"]

    same = _serve(monkeypatch, tmp_path, [fnode("A"), fnode("B")], [fedge("A", "B")])
    assert all(v == 0 for v in (await graph_diff(same, str(snap)))["summary"].values())


async def test_diff_distinguishes_edges_by_source_kind(monkeypatch, tmp_path):
    base = _serve(
        monkeypatch, tmp_path, [fnode("A"), fnode("B")], [fedge("A", "B", SourceKind.CS_USING)]
    )
    snap = tmp_path / "base.json"
    await graph_snapshot(base, str(snap))

    config = _serve(
        monkeypatch,
        tmp_path,
        [fnode("A"), fnode("B")],
        [fedge("A", "B", SourceKind.CS_USING), fedge("A", "B", SourceKind.CS_INHERIT)],
    )
    result = await graph_diff(config, str(snap))
    assert [e["source_kind"] for e in result["added_edges"]] == ["cs_inherit"]
    assert result["removed_edges"] == []


async def test_diff_reports_missing_or_unsupported_snapshot(monkeypatch, tmp_path):
    config = _serve(monkeypatch, tmp_path, [fnode("A")], [])
    assert "not found" in (await graph_diff(config, str(tmp_path / "none.json")))["error"]
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"schema_version": 99}), encoding="utf-8")
    assert "schema_version" in (await graph_diff(config, str(bad)))["error"]
    bad.write_text("{", encoding="utf-8")
    assert "Failed to load" in (await graph_diff(config, str(bad)))["error"]
    bad.write_text(json.dumps({"schema_version": SCHEMA_VERSION, "nodes": [{"name": "A"}], "edges": []}), encoding="utf-8")
    assert "Failed to load" in (await graph_diff(config, str(bad)))["error"]


async def test_snapshot_from_real_db_matches_meta_and_ignores_sidecars(tmp_path):
    from ddocgraph.store import open_reader, read_meta
    from ddocgraph.tools.build import graph_build
    from conftest import make_config

    root = tmp_path / "repo"
    root.mkdir()
    (root / "A.cs").write_text("class A {}")
    scan = {"include": ["**/*"], "exclude": [], "test_globs": [], "respect_gitignore": False}
    config = make_config(tmp_path, root, scan=scan)
    await graph_build(config)
    db = config.storage.db_path
    for suffix in ("-wal", "-shm"):
        (db.parent / (db.name + suffix)).write_text("junk")
    target = tmp_path / "snap.json"
    result = await graph_snapshot(config, str(target))
    assert result["node_count"] >= 1
    with open_reader(db) as conn:
        expected = read_meta(conn)
    assert json.loads(target.read_text(encoding="utf-8"))["meta"] == expected
    diff = await graph_diff(config, str(target))
    assert set(diff["summary"].values()) == {0}


async def test_diff_accepts_snapshot_with_bom(monkeypatch, tmp_path):
    config = _serve(monkeypatch, tmp_path, [fnode("A")], [])
    snap = tmp_path / "snap.json"
    await graph_snapshot(config, str(snap))
    snap.write_bytes(b"\xef\xbb\xbf" + snap.read_bytes())
    assert set((await graph_diff(config, str(snap)))["summary"].values()) == {0}


async def test_diff_lists_are_budgeted_and_summary_is_full(monkeypatch, tmp_path):
    config = _serve(monkeypatch, tmp_path, [], [])
    snap = tmp_path / "snap.json"
    await graph_snapshot(config, str(snap))
    _serve(monkeypatch, tmp_path, [fnode(f"N{i:03d}") for i in range(300)], [])
    result = await graph_diff(config, str(snap), max_tokens=500)
    assert result["summary"]["added_nodes"] == 300
    assert 0 < len(result["added_nodes"]) < 300
    assert result["budget"]["dropped"] == 300 - len(result["added_nodes"])


async def test_snapshot_returns_absolute_path(monkeypatch, tmp_path):
    config = _serve(monkeypatch, tmp_path, [fnode("A")], [])
    monkeypatch.chdir(tmp_path)
    result = await graph_snapshot(config, "rel/snap.json")
    assert result["snapshot_path"] == str((tmp_path / "rel" / "snap.json").resolve())
