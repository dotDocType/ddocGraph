import json

import httpx
import numpy as np

from conftest import fedge, fnode, make_config, serve_graph
from ddocgraph import engine
from ddocgraph.embedding import HttpEmbedder, embedding_source
from ddocgraph.models import Constraint, EdgeType, NodeType, SourceKind
from ddocgraph.store import BuildDb, swap
from ddocgraph.tools import search
from ddocgraph.tools.impact import graph_impact
from ddocgraph.tools.search import graph_search
from ddocgraph.tools.stats import graph_stats

URL = "http://embedder.invalid"


def _config(tmp_path, **over):
    section = {
        "url": URL,
        "dimensions": 3,
        "batch_size": 8,
        "max_concurrency": 1,
        "retry_attempts": 0,
        "timeout_seconds": 5,
        **over,
    }
    return make_config(tmp_path, tmp_path, embedding=section)


def _write_db(config, nodes, vectors, edges=(), dimensions=3, source=None):
    """A live DB with the given nodes, edges and one unit vector per entry of `vectors`."""
    build = BuildDb(config.storage.db_path)
    build.write_nodes(nodes)
    build.write_edges(edges)
    rows = []
    for name, vector in vectors.items():
        wide = np.asarray(vector, dtype=np.float64)
        rows.append((f"file:{name}", "hash", (wide / np.linalg.norm(wide)).astype("<f4").tobytes()))
    build.write_vectors(rows)
    if vectors:
        build.set_meta("embedding_dimensions", str(dimensions))
        build.set_meta("embedding_source", source or embedding_source(config.embedding))
    swap(build.finalize(), config.storage.db_path)


class FakeEmbedder:
    """Returns the vector registered for a text, or the default one."""

    def __init__(self):
        self.vectors: dict[str, list[float]] = {}
        self.default = [1.0, 0.0, 0.0]
        self.calls: list[tuple[list[str], str]] = []
        self.last_error = None

    async def embed(self, texts, kind):
        self.calls.append((texts, kind))
        return [np.asarray(self.vectors.get(t, self.default), dtype=np.float32) for t in texts]


def _fake(monkeypatch) -> FakeEmbedder:
    fake = FakeEmbedder()
    monkeypatch.setattr(search, "HttpEmbedder", lambda config: fake)
    return fake


def _down(monkeypatch):
    """The real client over a transport that refuses every connection."""

    def refuse(request):
        raise httpx.ConnectError("refused", request=request)

    monkeypatch.setattr(
        search,
        "HttpEmbedder",
        lambda config: HttpEmbedder(config, httpx.AsyncClient(transport=httpx.MockTransport(refuse))),
    )


def _three(config):
    nodes = [fnode("near"), fnode("mid", module="web"), fnode("far", type_=NodeType.DOC_FILE)]
    _write_db(config, nodes, {"near": [1, 0, 0], "mid": [1, 1, 0], "far": [1, 3, 0]})


async def test_search_disabled_message_without_embedding_section(tmp_path):
    config = make_config(tmp_path, tmp_path)
    assert await graph_search(config, "anything") == {
        "error": f"graph_search is disabled: no [embedding] section in {config.config_path}. "
        "Structural tools are unaffected."
    }


async def test_search_orders_by_cosine(monkeypatch, tmp_path):
    config = _config(tmp_path)
    _three(config)
    fake = _fake(monkeypatch)
    fake.default = [5.0, 0.0, 0.0]  # the query is normalised before the product
    result = await graph_search(config, "q")
    assert [r["id"] for r in result["results"]] == ["file:near", "file:mid", "file:far"]
    assert [round(r["score"], 3) for r in result["results"]] == [1.0, 0.707, 0.316]
    assert result["total_matched"] == 3 and result["has_more"] is False
    assert fake.calls == [(["q"], "query")]


async def test_search_filters_by_type_and_module(monkeypatch, tmp_path):
    config = _config(tmp_path)
    _three(config)
    _fake(monkeypatch)
    by_type = await graph_search(config, "q", type="doc_file")
    assert [r["id"] for r in by_type["results"]] == ["file:far"]
    by_module = await graph_search(config, "q", module="web")
    assert [r["id"] for r in by_module["results"]] == ["file:mid"]
    assert "bogus" in (await graph_search(config, "q", type="bogus"))["error"]


async def test_search_threshold(monkeypatch, tmp_path):
    config = _config(tmp_path)
    _three(config)
    _fake(monkeypatch)
    result = await graph_search(config, "q", threshold=0.5)
    assert [r["id"] for r in result["results"]] == ["file:near", "file:mid"]
    assert result["total_matched"] == 2


async def test_search_pages_inside_the_limit_window_with_ties_by_id(monkeypatch, tmp_path):
    config = _config(tmp_path)
    _write_db(config, [fnode(n) for n in "dcab"], {n: [1, 0, 0] for n in "dcab"})
    _fake(monkeypatch)
    first = await graph_search(config, "q", limit=3, max_tokens=40)
    assert [r["name"] for r in first["results"]] == ["a"]
    assert first["total_matched"] == 4 and first["next_offset"] == 1
    assert first["budget"]["dropped"] == 2
    rest = await graph_search(config, "q", limit=3, offset=1, max_tokens=0)
    assert [r["name"] for r in rest["results"]] == ["b", "c"] and rest["has_more"] is False


async def test_search_rejects_empty_query_and_negative_offset(tmp_path):
    config = _config(tmp_path)
    assert "query" in (await graph_search(config, "  "))["error"]
    assert "offset" in (await graph_search(config, "q", offset=-1))["error"]


async def test_search_dimension_mismatch_error(monkeypatch, tmp_path):
    config = _config(tmp_path, dimensions=4)
    _three(config)
    fake = _fake(monkeypatch)
    error = (await graph_search(config, "q"))["error"]
    assert "3" in error and "4" in error and "dimensions" in error
    assert fake.calls == []


async def test_search_on_db_without_vectors(monkeypatch, tmp_path):
    config = _config(tmp_path)
    _write_db(config, [fnode("a")], {})
    fake = _fake(monkeypatch)
    error = (await graph_search(config, "q"))["error"]
    assert "no vectors" in error and "graph_build" in error
    assert fake.calls == []


async def test_vector_index_reloads_after_swap(tmp_path):
    config = _config(tmp_path)
    _write_db(config, [fnode("a")], {"a": [1, 0, 0]})
    ids, matrix = engine.get_vector_index(config)
    assert ids == ["file:a"] and matrix.shape == (1, 3)
    assert engine.get_vector_index(config)[1] is matrix
    _write_db(config, [fnode("a"), fnode("b")], {"a": [1, 0, 0], "b": [0, 1, 0]})
    ids, matrix = engine.get_vector_index(config)
    assert ids == ["file:a", "file:b"] and matrix.shape == (2, 3)


async def test_search_service_down_is_an_error_not_an_empty_result(monkeypatch, tmp_path):
    config = _config(tmp_path)
    _three(config)
    _down(monkeypatch)
    result = await graph_search(config, "q")
    assert set(result) == {"error"} and URL in result["error"] and "ConnectError" in result["error"]


async def test_search_wrong_size_query_vector_is_an_error(monkeypatch, tmp_path):
    config = _config(tmp_path)
    _three(config)

    def handler(request):
        return httpx.Response(200, json={"embeddings": [[1.0, 0.0]]})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(search, "HttpEmbedder", lambda c: HttpEmbedder(c, client))
    error = (await graph_search(config, "q"))["error"]
    assert URL in error and "length 2" in error


async def test_search_makes_a_single_attempt(monkeypatch, tmp_path):
    config = _config(tmp_path, retry_attempts=3)
    _three(config)
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(503)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(search, "HttpEmbedder", lambda c: HttpEmbedder(c, client))
    assert "503" in (await graph_search(config, "q"))["error"]
    assert len(requests) == 1


async def test_vectors_of_another_source_are_searched_with_a_warning(monkeypatch, tmp_path):
    config = _config(tmp_path)
    fake = _fake(monkeypatch)
    for source, warned in ((None, False), ("other", True)):
        _write_db(config, [fnode("a"), fnode("b")], {"a": [1, 0, 0]}, [fedge("b", "a")], source=source)
        found = await graph_search(config, "q")
        impact = await graph_impact(config, ["ghost.cs"])
        assert len(found["results"]) == len(impact["affected"]) == 1
        assert ("embedding_warning" in found) == ("embedding_warning" in impact) == warned

    # A changed model most likely gives no hit at all; the warning explains the empty answer.
    fake.default = [0.0, 1.0, 0.0]
    for files in (["ghost.cs"], ["a", "ghost.cs"]):
        impact = await graph_impact(config, files)
        assert "semantic_matches" not in impact and "embedding_warning" in impact


async def test_search_result_carries_the_path(monkeypatch, tmp_path):
    config = _config(tmp_path)
    node = fnode("web/a/index.js", module="web")
    node.summary = "text"
    _write_db(config, [node], {"web/a/index.js": [1, 0, 0]})
    _fake(monkeypatch)
    (hit,) = (await graph_search(config, "q"))["results"]
    assert hit.pop("score") > 0.99
    assert hit == {
        "id": "file:web/a/index.js",
        "path": "web/a/index.js",
        "name": "web/a/index.js",
        "type": "code_file",
        "module": "web",
        "summary": "text",
    }


async def test_stats_reports_vector_count_and_coverage(tmp_path):
    config = _config(tmp_path)
    _write_db(config, [fnode("a"), fnode("b")], {"a": [1, 0, 0]})
    assert (await graph_stats(config))["vectors"] == {"count": 1, "coverage": 0.5}


async def test_impact_without_embedder_makes_no_embedding_call(monkeypatch, tmp_path):
    def forbidden(config):
        raise AssertionError("no embedder is configured")

    monkeypatch.setattr(search, "HttpEmbedder", forbidden)
    config = serve_graph(monkeypatch, tmp_path, [fnode("a")], [])
    result = await graph_impact(config, ["ghost.cs"])
    assert result["unresolved"] == ["ghost.cs"] and "semantic_matches" not in result


def _impact_world(config):
    """real <- user, guess <- caller (an EXTRACTED MUST edge); `guess` is near the ghost file."""
    nodes = [fnode(n) for n in ("real", "user", "guess", "caller")]
    edges = [
        fedge("user", "real"),
        fedge("caller", "guess", SourceKind.CSPROJ, constraint=Constraint.MUST, type_=EdgeType.DEPENDS_ON),
    ]
    vectors = {"real": [0, 0, 1], "user": [0, 0, 1], "guess": [1, 0, 0], "caller": [0, 1, 0]}
    _write_db(config, nodes, vectors, edges)


async def test_impact_semantic_fallback_is_marked_as_a_guess(monkeypatch, tmp_path):
    config = _config(tmp_path)
    _impact_world(config)
    fake = _fake(monkeypatch)
    result = await graph_impact(config, ["real", "ghost.cs"])
    assert fake.calls == [(["ghost.cs"], "query")]
    assert result["unresolved"] == ["ghost.cs"]
    assert [s["id"] for s in result["start_nodes"]] == ["file:real"]
    assert result["semantic_matches"] == {
        "ghost.cs": [{"id": "file:guess", "name": "guess", "path": "guess", "score": 1.0}]
    }
    by_name = {a["name"]: a for a in result["affected"]}
    assert set(by_name) == {"user", "caller"}
    assert "semantic_guess" not in by_name["user"]
    assert by_name["caller"]["semantic_guess"] is True
    assert by_name["caller"]["impact"] == "SHOULD_CHECK"  # a guess never asserts MUST_UPDATE

    only_guess = await graph_impact(config, ["ghost.cs"], minimal=True)
    assert only_guess["start_nodes"] == []
    assert only_guess["affected"] == ["[SHOULD] caller (code_file, d=1, semantic guess)"]


async def test_impact_semantic_matches_stay_inside_the_budget(monkeypatch, tmp_path):
    config = _config(tmp_path)
    nodes = [fnode("guess"), *(fnode(f"caller{i:03}") for i in range(200))]
    _write_db(config, nodes, {"guess": [1, 0, 0]}, [fedge(n.name, "guess") for n in nodes[1:]])
    _fake(monkeypatch)
    ghosts = [f"ghost{i:03}.cs" for i in range(200)]
    result = await graph_impact(config, ghosts, max_tokens=1000)
    shown = result["semantic_matches"]
    assert shown and len(shown) + result["semantic_matches_omitted"] == 200
    assert len(json.dumps(shown)) // 4 <= 500
    assert len(json.dumps([shown, result["affected"]])) // 4 <= 1100
    assert result["total_affected"] == 200 and result["has_more"] is True
    assert result["budget"]["estimated_tokens"] <= 1000
    names, offset = [a["name"] for a in result["affected"]], result["next_offset"]
    while offset is not None:
        later = await graph_impact(config, ghosts, max_tokens=1000, offset=offset)
        assert "semantic_matches" not in later
        names += [a["name"] for a in later["affected"]]
        offset = later["next_offset"]
    assert names == [n.name for n in nodes[1:]]
    everything = await graph_impact(config, ghosts, max_tokens=0)
    assert len(everything["semantic_matches"]) == 200 and "semantic_matches_omitted" not in everything


async def test_impact_semantic_matches_give_way_to_a_large_item(monkeypatch, tmp_path):
    config = _config(tmp_path)
    nodes = [fnode("guess"), fnode("c" * 500)]
    _write_db(config, nodes, {"guess": [1, 0, 0]}, [fedge("c" * 500, "guess")])
    _fake(monkeypatch)
    alone = len(json.dumps((await graph_impact(config, ["ghost.cs"], max_tokens=0))["affected"][0])) // 4
    result = await graph_impact(config, ["ghost.cs"], max_tokens=alone + 5)
    assert len(result["affected"]) == 1
    assert result["semantic_matches"] == {} and result["semantic_matches_omitted"] == 1


async def test_impact_service_lost_between_pages_says_to_restart(monkeypatch, tmp_path):
    config = _config(tmp_path)
    _impact_world(config)
    _down(monkeypatch)
    first = await graph_impact(config, ["real", "ghost.cs"])
    later = await graph_impact(config, ["real", "ghost.cs"], offset=1)
    assert "offset 0" in later["semantic_error"] and "offset 0" not in first["semantic_error"]


async def test_impact_semantic_fallback_failure_keeps_the_structural_answer(monkeypatch, tmp_path):
    config = _config(tmp_path)
    _impact_world(config)
    _down(monkeypatch)
    result = await graph_impact(config, ["real", "ghost.cs"])
    assert [a["name"] for a in result["affected"]] == ["user"]
    assert result["unresolved"] == ["ghost.cs"] and URL in result["semantic_error"]
    nothing = await graph_impact(config, ["ghost.cs"])
    assert nothing["unresolved"] == ["ghost.cs"] and URL in nothing["message"]


async def test_impact_semantic_fallback_on_db_without_vectors_says_why(monkeypatch, tmp_path):
    config = _config(tmp_path)
    _write_db(config, [fnode("a")], {})
    fake = _fake(monkeypatch)
    result = await graph_impact(config, ["ghost.cs"])
    assert "no vectors" in result["semantic_error"] and fake.calls == []
