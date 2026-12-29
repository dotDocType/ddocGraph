from conftest import fedge, fnode, serve_graph
from ddocgraph.tools.export import graph_export


async def test_export_mermaid_scoped(monkeypatch, tmp_path):
    nodes = [fnode("A", "web"), fnode("B", "web"), fnode("C", "core"), fnode("D", "core")]
    edges = [fedge("A", "B"), fedge("B", "C"), fedge("C", "D")]
    config = serve_graph(monkeypatch, tmp_path, nodes, edges)
    out = tmp_path / "web.mmd"

    result = await graph_export(config, "mermaid", str(out), scope="web", depth=1)
    assert result["nodes_exported"] == 3 and result["edges_exported"] == 2
    text = out.read_text(encoding="utf-8")
    assert text.startswith("graph LR")
    assert '["A"]' in text and '["C"]' in text and '["D"]' not in text

    only = await graph_export(config, "mermaid", str(out), scope="web", depth=0)
    assert only["nodes_exported"] == 2 and only["edges_exported"] == 1

    dot = await graph_export(config, "dot", str(tmp_path / "web.dot"), scope="web", depth=0)
    assert dot["format"] == "dot"
    assert (tmp_path / "web.dot").read_text(encoding="utf-8").startswith("digraph")


async def test_export_refuses_unscoped_large_graph(monkeypatch, tmp_path):
    config = serve_graph(monkeypatch, tmp_path, [fnode(f"F{i}") for i in range(501)], [])
    out = tmp_path / "big.mmd"
    result = await graph_export(config, "mermaid", str(out))
    assert "scope" in result["error"] and not out.exists()
    assert (await graph_export(config, "mermaid", str(out), scope="m"))["nodes_exported"] == 501


async def test_export_d3_is_rejected_with_supported_list(monkeypatch, tmp_path):
    config = serve_graph(monkeypatch, tmp_path, [fnode("A")], [])
    for fmt in ("d3", "svg"):
        out = tmp_path / "x.html"
        error = (await graph_export(config, fmt, str(out)))["error"]
        assert "dot" in error and "mermaid" in error and not out.exists()


async def test_export_scope_path_prefix_matches_whole_segments(monkeypatch, tmp_path):
    nodes = [fnode("web/A", "x"), fnode("website/B", "x")]
    config = serve_graph(monkeypatch, tmp_path, nodes, [])
    result = await graph_export(config, "mermaid", str(tmp_path / "w.mmd"), scope="web", depth=0)
    assert result["nodes_exported"] == 1
