import json


from test_engine import _two_cliques

from conftest import serve_graph
from ddocgraph import engine
from ddocgraph.tools.communities import graph_communities


def _config(monkeypatch, tmp_path):
    g = _two_cliques()
    config = serve_graph(monkeypatch, tmp_path, [], [])
    monkeypatch.setattr(engine, "get_graph", lambda c: g)
    return config


async def test_tool_returns_communities_sorted_size_desc(monkeypatch, tmp_path):
    result = await graph_communities(_config(monkeypatch, tmp_path))
    sizes = [c["size"] for c in result["communities"]]
    assert sizes == sorted(sizes, reverse=True)
    assert result["count"] == result["total_communities"] == len(sizes)
    assert result["min_size"] == 3
    assert "budget" not in result


async def test_tool_min_size_filter(monkeypatch, tmp_path):
    config = _config(monkeypatch, tmp_path)
    assert (await graph_communities(config, min_size=6))["count"] == 0
    assert (await graph_communities(config, min_size=2))["count"] > (await graph_communities(config))["count"]


async def test_tool_budget_truncation_drops_smallest(monkeypatch, tmp_path):
    config = _config(monkeypatch, tmp_path)
    full = await graph_communities(config, min_size=2)
    cut = await graph_communities(config, min_size=2, max_tokens=60)
    assert cut["count"] < full["count"]
    assert cut["total_communities"] == full["total_communities"]
    assert cut["budget"]["dropped"] == full["count"] - cut["count"]
    assert cut["communities"] == full["communities"][: cut["count"]]


def _big_clique_graph(size=40, fillers=200):
    from conftest import fedge, fnode

    names = [f"big{i:02d}" for i in range(size)]
    nodes = [fnode(n) for n in names] + [fnode(f"lone{i}") for i in range(fillers)]
    edges = [fedge(a, b) for i, a in enumerate(names) for b in names[i + 1 :]]
    return engine.load_from_rows(nodes, edges)


async def test_tool_returns_count_and_sample_not_full_member_list(monkeypatch, tmp_path):
    config = _config(monkeypatch, tmp_path)
    result = await graph_communities(config)
    for community in result["communities"]:
        assert "members" not in community
        assert community["member_count"] == community["size"]
        assert 0 < len(community["sample_members"]) <= 5


async def test_largest_community_over_budget_still_returns_summaries(monkeypatch, tmp_path):
    g = _big_clique_graph()
    config = serve_graph(monkeypatch, tmp_path, [], [])
    monkeypatch.setattr(engine, "get_graph", lambda c: g)
    full_members_tokens = len(json.dumps(engine.detect_communities(g)[0]["members"])) // 4
    budget = full_members_tokens // 2
    result = await graph_communities(config, max_tokens=budget)
    assert result["count"] == result["total_communities"] == 1
    assert result["communities"][0]["size"] == 40


async def test_default_budget_is_bounded(monkeypatch, tmp_path):
    import inspect

    from ddocgraph.budget import DEFAULT_MAX_TOKENS

    assert inspect.signature(graph_communities).parameters["max_tokens"].default == DEFAULT_MAX_TOKENS > 0
