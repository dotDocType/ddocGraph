"""Optional HTTP embedding client.

Requests are batched, with bounded concurrency and retry. The configuration is
injected, `model` and `task` are sent only when configured, and a failed text gets no vector
instead of a zero one.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from contextlib import asynccontextmanager
from typing import AsyncIterator, Literal, Protocol

import httpx
import numpy as np

from ddocgraph.config import EmbeddingConfig
from ddocgraph.errors import EmbeddingError

Kind = Literal["passage", "query"]

# What a failed request or an unreadable response raises; all of it is retried.
_BATCH_ERRORS = (httpx.HTTPError, httpx.InvalidURL, KeyError, TypeError, ValueError, OverflowError)


def embedding_source(config: EmbeddingConfig) -> str:
    """Identifies where vectors come from; hashed so that no URL is stored."""
    # The client ignores a trailing slash of the URL as well.
    parts = [config.url.rstrip("/"), config.task_passage]
    if config.model is not None:
        parts.append(config.model)
    return hashlib.sha256(json.dumps(parts).encode("utf-8")).hexdigest()


class Embedder(Protocol):
    dimensions: int
    last_error: str | None  # why the latest text without a vector got none

    async def embed(self, texts: list[str], kind: Kind) -> list[np.ndarray | None]: ...

    async def preflight(self) -> None: ...


class HttpEmbedder:
    def __init__(self, config: EmbeddingConfig, client: httpx.AsyncClient | None = None) -> None:
        self.dimensions = config.dimensions
        self.last_error: str | None = None
        self._config = config
        self._client = client

    async def embed(self, texts: list[str], kind: Kind) -> list[np.ndarray | None]:
        """One float32 vector per text, in order; None where there is no usable vector."""
        size = self._config.batch_size
        batches = [texts[start : start + size] for start in range(0, len(texts), size)]
        limit = asyncio.Semaphore(self._config.max_concurrency)

        async with self._session() as client:

            async def run(batch: list[str]) -> list[np.ndarray | None]:
                async with limit:
                    try:
                        return await self._request_with_retry(client, batch, kind)
                    except _BATCH_ERRORS as exc:
                        # httpx appends a second line with a documentation link.
                        self.last_error = f"{type(exc).__name__}: {exc}".splitlines()[0]
                        return [None] * len(batch)

            tasks = [asyncio.create_task(run(batch)) for batch in batches]
            try:
                results = await asyncio.gather(*tasks)
            finally:
                # After an EmbeddingError no request may outlive the client.
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
        return [vector for batch in results for vector in batch]

    async def preflight(self) -> None:
        """Raise EmbeddingError unless the service returns a usable vector."""
        failed = f"Embedding preflight failed for {self._config.url}"
        try:
            async with self._session() as client:
                vectors = await self._request_with_retry(client, ["preflight"], "passage")
        except (EmbeddingError, *_BATCH_ERRORS) as exc:
            raise EmbeddingError(f"{failed}: {type(exc).__name__}: {exc}") from exc
        if vectors[0] is None:
            raise EmbeddingError(f"{failed}: the returned vector is all zeros or not finite")

    @asynccontextmanager
    async def _session(self) -> AsyncIterator[httpx.AsyncClient]:
        if self._client is not None:
            yield self._client
            return
        # A client is bound to one event loop, so it is not kept between calls.
        async with httpx.AsyncClient() as client:
            yield client

    async def _request_with_retry(
        self, client: httpx.AsyncClient, batch: list[str], kind: Kind
    ) -> list[np.ndarray | None]:
        for attempt in range(self._config.retry_attempts):
            try:
                return await self._request(client, batch, kind)
            except _BATCH_ERRORS:
                await asyncio.sleep(0.5 * 2**attempt)
        return await self._request(client, batch, kind)

    async def _request(
        self, client: httpx.AsyncClient, batch: list[str], kind: Kind
    ) -> list[np.ndarray | None]:
        prefix = (self._config.query_prefix or "") if kind == "query" else ""
        body: dict = {"input": [prefix + text for text in batch], "dimensions": self.dimensions}
        if self._config.model is not None:
            body["model"] = self._config.model
        task = self._config.task_passage if kind == "passage" else self._config.task_query
        if task is not None:
            body["task"] = task
        response = await client.post(
            f"{self._config.url.rstrip('/')}/embed",
            json=body,
            timeout=self._config.timeout_seconds,
        )
        response.raise_for_status()
        rows = response.json()["embeddings"]
        if not isinstance(rows, list) or len(rows) != len(batch):
            raise ValueError(f"expected {len(batch)} vectors in the response")
        return [self._vector(row) for row in rows]

    def _vector(self, row: object) -> np.ndarray | None:
        vector = np.asarray(row, dtype=np.float32)
        if vector.shape != (self.dimensions,):
            raise EmbeddingError(
                f"Embedding service returned a vector of length {vector.size}, "
                f"expected {self.dimensions}"
            )
        if not np.isfinite(vector).all() or not vector.any():
            self.last_error = "the service returned a vector that is all zeros or not finite"
            return None
        return vector
