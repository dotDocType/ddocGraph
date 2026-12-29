"""Offset pagination shared by graph_impact, graph_cycles, graph_check, graph_diff, graph_anomalies, graph_query."""

import pytest

from conftest import fedge, fnode, serve_graph
from ddocgraph import engine
from ddocgraph.store import SCHEMA_VERSION
from ddocgraph.tools import anomalies, check
from ddocgraph.tools.anomalies import graph_anomalies
from ddocgraph.tools.check import graph_check
from ddocgraph.tools.cycles import graph_cycles
from ddocgraph.tools.diff import graph_diff, graph_snapshot
from ddocgraph.tools.impact import graph_impact
from ddocgraph.tools.query import graph_query

PAD = "x" * 60


def _hub(monkeypatch, tmp_path):
    leaves = [fnode(f"L{i:03d}{PAD}") for i in range(40)]
    edges = [fedge("Hub", leaf.name) for leaf in leaves[:20]]
    edges += [fedge(leaf.name, "Hub") for leaf in leaves[20:]]
    return serve_graph(monkeypatch, tmp_path, [fnode("Hub"), *leaves], edges)


async def _impact(monkeypatch, tmp_path):
    config = _hub(monkeypatch, tmp_path)
    return (lambda **kw: graph_impact(config, ["Hub"], depth=1, minimal=True, **kw)), ("affected",)


async def _cycles(monkeypatch, tmp_path):
    names = [f"F{i}{PAD}" for i in range(12)]
    edges = [fedge(names[i], names[i + 1]) for i in range(11)]
    edges += [fedge(names[i + 1], names[i]) for i in range(11)]
    config = serve_graph(monkeypatch, tmp_path, [fnode(n) for n in names], edges)
    return (lambda **kw: graph_cycles(config, **kw)), ("cycles",)


async def _query_list(monkeypatch, tmp_path):
    config = _hub(monkeypatch, tmp_path)
    return (lambda **kw: graph_query(config, limit=100, **kw)), ("nodes",)


async def _query_node(monkeypatch, tmp_path):
    config = _hub(monkeypatch, tmp_path)
    return (lambda **kw: graph_query(config, node_id="file:Hub", **kw)), ("edges_out", "edges_in")


async def _anomalies(monkeypatch, tmp_path):
    def big(tag):
        return lambda g, config: [{"id": i, "tag": tag, "pad": PAD} for i in range(30)]

    monkeypatch.setattr(anomalies, "RULES", {"first": big("a"), "second": big("b")})
    config = serve_graph(monkeypatch, tmp_path, [fnode("A")], [])
    return (lambda **kw: graph_anomalies(config, **kw)), ("first", "second")


async def _check(monkeypatch, tmp_path):
    def report(config):
        return {
            "is_stale": True,
            "added": [f"a{i:03d}{PAD}" for i in range(25)],
            "removed": [f"r{i:03d}{PAD}" for i in range(25)],
            "changed": [f"c{i:03d}{PAD}" for i in range(25)],
        }

    monkeypatch.setattr(check, "check_staleness", report)
    config = serve_graph(monkeypatch, tmp_path, [fnode("A")], [])
    return (lambda **kw: graph_check(config, **kw)), ("added", "removed", "changed")


def _serve(monkeypatch, tmp_path, nodes):
    config = serve_graph(monkeypatch, tmp_path, nodes, [])
    graph = engine.get_graph(config)
    monkeypatch.setattr(engine, "get_graph_and_meta", lambda c: (graph, {"schema_version": str(SCHEMA_VERSION)}))
    return config


async def _diff(monkeypatch, tmp_path):
    config = _serve(monkeypatch, tmp_path, [fnode(f"O{i:03d}{PAD}") for i in range(25)])
    snap = tmp_path / "snap.json"
    await graph_snapshot(config, str(snap))
    config = _serve(monkeypatch, tmp_path, [fnode(f"N{i:03d}{PAD}") for i in range(25)])
    return (lambda **kw: graph_diff(config, str(snap), **kw)), ("added_nodes", "removed_nodes")


SCENARIOS = [_impact, _cycles, _query_list, _query_node, _anomalies, _check, _diff]


def _lists(result, keys):
    if keys == ("first", "second"):
        return {k: result["rules"][k]["findings"] for k in keys}
    return {k: result[k] for k in keys}


@pytest.mark.parametrize("scenario", SCENARIOS)
async def test_paging_walks_every_item_once(scenario, monkeypatch, tmp_path):
    call, keys = await scenario(monkeypatch, tmp_path)
    full = await call(max_tokens=0)
    expected = _lists(full, keys)
    assert sum(len(v) for v in expected.values()) > 10
    assert full["has_more"] is False and full["next_offset"] is None and full["offset"] == 0
    walked = {k: [] for k in keys}
    offset, pages = 0, 0
    while True:
        result = await call(max_tokens=150, offset=offset)
        assert "error" not in result, result
        assert result["offset"] == offset
        got = _lists(result, keys)
        assert result["returned"] == sum(len(v) for v in got.values()) > 0
        for k in keys:
            walked[k].extend(got[k])
        pages += 1
        if not result["has_more"]:
            assert result["next_offset"] is None
            break
        assert result["next_offset"] == offset + result["returned"]
        offset = result["next_offset"]
        assert pages < 200
    assert pages > 1
    assert walked == expected


@pytest.mark.parametrize("scenario", [_check, _diff])
async def test_multi_list_stream_crosses_list_boundary(scenario, monkeypatch, tmp_path):
    call, keys = await scenario(monkeypatch, tmp_path)
    first, second = keys[0], keys[1]
    full = await call(max_tokens=0)
    page1 = await call(max_tokens=150)
    assert page1["has_more"] and 0 < len(page1[first]) < len(full[first]) and page1[second] == []
    assert page1[first] == full[first][: len(page1[first])]
    offset = page1["next_offset"]
    while True:
        page = await call(max_tokens=150, offset=offset)
        if page[second]:
            break
        assert page[first] == full[first][offset : offset + len(page[first])]
        offset = page["next_offset"]
    assert offset + len(page[first]) == len(full[first])
    assert page[second] == full[second][: len(page[second])]


@pytest.mark.parametrize("scenario", SCENARIOS)
async def test_item_larger_than_budget_is_error(scenario, monkeypatch, tmp_path):
    call, _ = await scenario(monkeypatch, tmp_path)
    result = await call(max_tokens=1)
    assert "error" in result and "max_tokens" in result["error"]


@pytest.mark.parametrize("scenario", SCENARIOS)
async def test_negative_offset_is_error(scenario, monkeypatch, tmp_path):
    call, _ = await scenario(monkeypatch, tmp_path)
    assert "offset" in (await call(offset=-1))["error"]


@pytest.mark.parametrize("scenario", SCENARIOS)
async def test_offset_past_end_is_empty_without_more(scenario, monkeypatch, tmp_path):
    call, keys = await scenario(monkeypatch, tmp_path)
    result = await call(max_tokens=150, offset=10_000)
    assert "error" not in result
    assert all(v == [] for v in _lists(result, keys).values())
    assert result["returned"] == 0 and result["has_more"] is False and result["next_offset"] is None
