import json

from conftest import fedge, fnode, make_config, serve_graph
from ddocgraph.budget import estimate_tokens
from ddocgraph.models import EdgeType, SourceKind
from ddocgraph.config import Config
from ddocgraph.tools import anomalies
from ddocgraph.tools.anomalies import graph_anomalies


def _co(a, b):
    return fedge(a, b, SourceKind.GIT_COCHANGE, confidence=0.5, type_=EdgeType.CO_CHANGES_WITH)


async def test_cross_module_rule_flags_ambiguous_edge_across_modules(monkeypatch, tmp_path):
    nodes = [fnode("A", module="web"), fnode("B", module="core"), fnode("C", module="web")]
    config = serve_graph(monkeypatch, tmp_path, nodes, [_co("A", "B"), _co("A", "C")])
    result = await graph_anomalies(config)
    rule = result["rules"]["cross_module_ambiguous_coupling"]
    assert rule["count"] == 1
    assert (rule["findings"][0]["source"], rule["findings"][0]["target"]) == ("A", "B")


async def test_cross_module_rule_ignores_pairs_with_structural_edge(monkeypatch, tmp_path):
    nodes = [fnode("A", module="web"), fnode("B", module="core"), fnode("C", module="core")]
    edges = [_co("A", "B"), fedge("A", "B"), _co("A", "C"), fedge("C", "A")]
    config = serve_graph(monkeypatch, tmp_path, nodes, edges)
    result = await graph_anomalies(config, rules="cross_module_ambiguous_coupling")
    assert result["rules"]["cross_module_ambiguous_coupling"]["count"] == 0


async def test_unknown_rule_lists_supported(monkeypatch, tmp_path):
    config = serve_graph(monkeypatch, tmp_path, [fnode("A")], [])
    result = await graph_anomalies(config, rules="nope")
    assert "cross_module_ambiguous_coupling" in result["error"]


async def test_rules_receive_config(monkeypatch, tmp_path):
    seen = []
    monkeypatch.setitem(anomalies.RULES, "probe", lambda g, config: seen.append(config) or [])
    config = serve_graph(monkeypatch, tmp_path, [fnode("A")], [])
    await graph_anomalies(config, rules="probe")
    assert len(seen) == 1 and isinstance(seen[0], Config) and seen[0] is config


async def test_rules_share_one_budget(monkeypatch, tmp_path):
    big = lambda g, config: [{"id": i, "pad": "x" * 400} for i in range(50)]  # noqa: E731
    monkeypatch.setattr(anomalies, "RULES", {"first": big, "second": big})
    config = serve_graph(monkeypatch, tmp_path, [fnode("A")], [])
    result = await graph_anomalies(config, max_tokens=200)
    first, second = result["rules"]["first"], result["rules"]["second"]
    spent = sum(estimate_tokens(json.dumps(f)) for rule in (first, second) for f in rule["findings"])
    assert 0 < spent <= 200 and result["budget"]["estimated_tokens"] == spent
    assert 0 < first["count"] < 50 and first["total"] == 50
    assert second["count"] == 0 and second["total"] == 50
    assert result["budget"]["dropped"] == 100 - first["count"]
    assert result["has_more"] and result["next_offset"] == first["count"]


async def test_duplicate_rule_names_run_once(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setitem(anomalies.RULES, "probe", lambda g, config: calls.append(1) or [{"id": 1}])
    config = serve_graph(monkeypatch, tmp_path, [fnode("A")], [])
    result = await graph_anomalies(config, rules="probe, cross_module_ambiguous_coupling,probe")
    assert calls == [1]
    assert list(result["rules"]) == ["probe", "cross_module_ambiguous_coupling"]
    assert result["rules"]["probe"]["count"] == 1 and result["returned"] == 1


async def test_rule_blocks_say_what_the_rule_means(monkeypatch, tmp_path):
    serve_graph(monkeypatch, tmp_path, [fnode("A")], [])
    routes = {"controller_globs": ["**/*Controller.cs"], "auth_attributes": ["Authorize"]}
    config = make_config(tmp_path, tmp_path, routes=routes)
    out = await graph_anomalies(config, rules="handler_never_dispatched,endpoint_without_auth")
    assert "no dispatch of a handled message was resolved" in out["hints"]["handler_never_dispatched"]
    assert "global filters and base-class attributes are not seen" in out["hints"]["endpoint_without_auth"]
    assert all("hint" not in block for block in out["rules"].values())


async def test_hints_only_on_the_first_page(monkeypatch, tmp_path):
    big = lambda g, config: [{"id": i, "pad": "x" * 200} for i in range(50)]  # noqa: E731
    monkeypatch.setattr(anomalies, "RULES", {"handler_never_dispatched": big})
    config = serve_graph(monkeypatch, tmp_path, [fnode("A")], [])
    first = await graph_anomalies(config, max_tokens=200)
    assert "handler_never_dispatched" in first["hints"] and first["has_more"]
    second = await graph_anomalies(config, max_tokens=200, offset=first["next_offset"])
    assert "hints" not in second


async def test_rule_applies_predicate_gates_default_selection(monkeypatch, tmp_path):
    rule = lambda g, config: []  # noqa: E731
    rule.applies = lambda config: False
    monkeypatch.setattr(anomalies, "RULES", {"gated": rule, "open": lambda g, config: []})
    config = serve_graph(monkeypatch, tmp_path, [fnode("A")], [])
    assert list((await graph_anomalies(config))["rules"]) == ["open"]
    assert list((await graph_anomalies(config, rules="gated"))["rules"]) == ["gated"]
