import asyncio
import hashlib
import json

import httpx
import numpy as np
import pytest

from ddocgraph.config import EmbeddingConfig
from ddocgraph.embedding import HttpEmbedder, embedding_source
from ddocgraph.errors import EmbeddingError

URL = "http://embedder.invalid"


@pytest.fixture(autouse=True)
def no_retry_wait(monkeypatch):
    sleep = asyncio.sleep

    async def instant(_seconds):
        await sleep(0)

    monkeypatch.setattr(asyncio, "sleep", instant)


def make_config(**overrides) -> EmbeddingConfig:
    values = {
        "url": URL,
        "dimensions": 3,
        "batch_size": 2,
        "max_concurrency": 2,
        "retry_attempts": 1,
        "timeout_seconds": 5,
        "model": None,
        "query_prefix": None,
        "task_passage": None,
        "task_query": None,
    }
    return EmbeddingConfig(**{**values, **overrides})


def vectors_for(texts: list[str]) -> list[list[float]]:
    # The first component is the text length, so a test can tell vectors apart.
    return [[float(len(text)), 1.0, 0.0] for text in texts]


def ok(request: httpx.Request) -> httpx.Response:
    texts = json.loads(request.content)["input"]
    return httpx.Response(200, json={"embeddings": vectors_for(texts)})


def make_embedder(handler, **overrides) -> tuple[HttpEmbedder, list[httpx.Request]]:
    requests: list[httpx.Request] = []

    def record(request):
        requests.append(request)
        return handler(request)

    client = httpx.AsyncClient(transport=httpx.MockTransport(record))
    return HttpEmbedder(make_config(**overrides), client), requests


def bodies(requests) -> list[dict]:
    return [json.loads(request.content) for request in requests]


async def test_request_omits_task_when_not_configured():
    embedder, requests = make_embedder(ok)

    await embedder.embed(["a"], "passage")
    await embedder.embed(["b"], "query")

    assert [(r.method, str(r.url)) for r in requests] == [("POST", f"{URL}/embed")] * 2
    assert {r.extensions["timeout"]["read"] for r in requests} == {5}
    assert bodies(requests) == [
        {"input": ["a"], "dimensions": 3},
        {"input": ["b"], "dimensions": 3},
    ]


async def test_request_includes_task_when_configured():
    embedder, requests = make_embedder(ok, task_passage="p-task", task_query="q-task")

    await embedder.embed(["a"], "passage")
    await embedder.embed(["b"], "query")

    assert [body["task"] for body in bodies(requests)] == ["p-task", "q-task"]


async def test_request_names_the_model_when_configured():
    embedder, requests = make_embedder(ok, model="some-model")

    await embedder.embed(["a"], "passage")
    await embedder.embed(["b"], "query")

    assert bodies(requests) == [
        {"input": ["a"], "dimensions": 3, "model": "some-model"},
        {"input": ["b"], "dimensions": 3, "model": "some-model"},
    ]


async def test_query_prefix_is_put_before_queries_only():
    embedder, requests = make_embedder(ok, query_prefix="Instruct: find it\nQuery:")

    await embedder.embed(["a"], "passage")
    await embedder.embed(["b", "c"], "query")

    assert [body["input"] for body in bodies(requests)] == [
        ["a"], ["Instruct: find it\nQuery:b", "Instruct: find it\nQuery:c"],
    ]
    # The stored vectors do not depend on it, so changing it embeds nothing again.
    assert embedding_source(make_config(query_prefix="x")) == embedding_source(make_config())


async def test_batches_respect_batch_size():
    embedder, requests = make_embedder(ok)
    texts = ["a", "bb", "ccc", "dddd", "eeeee"]

    vectors = await embedder.embed(texts, "passage")

    assert sorted(len(body["input"]) for body in bodies(requests)) == [1, 2, 2]
    assert [vector[0] for vector in vectors] == [1, 2, 3, 4, 5]
    assert all(vector.dtype == np.float32 for vector in vectors)


async def test_concurrency_is_bounded_by_max_concurrency():
    running = peak = 0

    async def handler(request):
        nonlocal running, peak
        running += 1
        peak = max(peak, running)
        for _ in range(5):
            await asyncio.sleep(0)
        running -= 1
        return ok(request)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    embedder = HttpEmbedder(make_config(batch_size=1), client)

    await embedder.embed(["a", "b", "c", "d", "e"], "passage")

    assert peak == 2


async def test_failed_batch_yields_none_not_zero_vectors():
    def handler(request):
        if "bad" in json.loads(request.content)["input"]:
            return httpx.Response(500)
        return ok(request)

    embedder, requests = make_embedder(handler)

    vectors = await embedder.embed(["a", "bb", "bad", "cc"], "passage")

    assert [v is None for v in vectors] == [False, False, True, True]
    assert sum("bad" in body["input"] for body in bodies(requests)) == 2


async def test_wrong_length_vector_raises():
    def handler(request):
        return httpx.Response(200, json={"embeddings": [[1.0, 2.0]]})

    embedder, requests = make_embedder(handler)

    with pytest.raises(EmbeddingError, match="2.*3"):
        await embedder.embed(["a"], "passage")
    assert len(requests) == 1


@pytest.mark.parametrize("bad", ["[0, 0, 0]", "[1, NaN, 0]", "[1, Infinity, 0]"])
async def test_zero_or_non_finite_vector_yields_none(bad):
    def handler(request):
        return httpx.Response(200, content=f'{{"embeddings": [{bad}, [1, 0, 0]]}}')

    embedder, _ = make_embedder(handler)

    vectors = await embedder.embed(["a", "b"], "passage")

    assert vectors[0] is None
    assert vectors[1].tolist() == [1, 0, 0]


@pytest.mark.parametrize("count", [1, 3])
async def test_vector_count_mismatch_is_a_failed_batch(count):
    def handler(request):
        return httpx.Response(200, json={"embeddings": [[1.0, 0.0, 0.0]] * count})

    embedder, requests = make_embedder(handler)

    assert await embedder.embed(["a", "b"], "passage") == [None, None]
    assert len(requests) == 2


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(500),
        httpx.Response(200, content=b"not json"),
        httpx.Response(200, json={"other": []}),
        httpx.Response(200, json={"embeddings": [[1.0]]}),
        httpx.Response(200, json={"embeddings": [[0.0, 0.0, 0.0]]}),
        httpx.ConnectError("refused"),
    ],
)
async def test_preflight_failure_message_names_configured_url(response):
    def handler(request):
        if isinstance(response, Exception):
            raise response
        return response

    embedder, _ = make_embedder(handler)

    with pytest.raises(EmbeddingError) as excinfo:
        await embedder.preflight()

    assert URL in str(excinfo.value)


async def test_preflight_embeds_one_string():
    embedder, requests = make_embedder(ok)

    await embedder.preflight()

    assert [len(body["input"]) for body in bodies(requests)] == [1]


async def test_retry_then_success():
    responses = [httpx.Response(503)]

    def handler(request):
        return responses.pop() if responses else ok(request)

    embedder, requests = make_embedder(handler)

    vectors = await embedder.embed(["a"], "passage")

    assert vectors[0].tolist() == [1, 1, 0]
    assert len(requests) == 2


def test_embedder_without_client_works_across_event_loops(monkeypatch):
    real_client = httpx.AsyncClient
    clients = []

    def new_client():
        clients.append(real_client(transport=httpx.MockTransport(ok)))
        return clients[-1]

    monkeypatch.setattr(httpx, "AsyncClient", new_client)
    embedder = HttpEmbedder(make_config())

    asyncio.run(embedder.preflight())
    asyncio.run(embedder.embed(["a"], "passage"))

    assert len(clients) == 2
    assert all(client.is_closed for client in clients)


async def test_unusable_vector_leaves_its_cause():
    def zeros(request):
        return httpx.Response(200, json={"embeddings": [[0.0, 0.0, 0.0]]})

    embedder, _ = make_embedder(zeros)
    assert await embedder.embed(["a"], "passage") == [None]
    assert "all zeros" in embedder.last_error


def test_embedding_source_ignores_a_trailing_slash():
    assert embedding_source(make_config(url=URL + "/")) == embedding_source(make_config())


def test_embedding_source_depends_on_the_model():
    sources = {embedding_source(make_config(model=model)) for model in (None, "a", "b")}
    assert len(sources) == 3
    # Without a model the value stays as it was, so existing vectors are not embedded again.
    assert embedding_source(make_config()) == hashlib.sha256(f'["{URL}", null]'.encode()).hexdigest()


async def test_failed_batch_leaves_its_cause():
    embedder, _ = make_embedder(lambda request: httpx.Response(422))
    assert embedder.last_error is None

    assert await embedder.embed(["a"], "passage") == [None]

    assert "HTTPStatusError" in embedder.last_error and "422" in embedder.last_error
    assert "\n" not in embedder.last_error
