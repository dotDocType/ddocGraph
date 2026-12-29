"""graph_search tool: brute-force cosine search over the node vectors."""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace

import numpy as np

from ddocgraph import engine
from ddocgraph.budget import DEFAULT_MAX_TOKENS, offset_error, page, paging_budget
from ddocgraph.config import Config, EmbeddingConfig
from ddocgraph.embedding import HttpEmbedder, embedding_source
from ddocgraph.errors import EmbeddingError
from ddocgraph.models import NodeType
from ddocgraph.sanitize import clean

DEFAULT_LIMIT = 10
DEFAULT_THRESHOLD = 0.30


def index_error(config: Config, snapshot: engine.Snapshot) -> str | None:
    """Why the vectors of this generation cannot be searched, or None."""
    if not snapshot.vector_ids:
        return "the graph has no vectors; run graph_build with embed=True"
    stored = int(snapshot.meta["embedding_dimensions"])
    if stored != config.embedding.dimensions:
        return (
            f"the graph has embedding dimensions {stored} but the config says "
            f"{config.embedding.dimensions}; run graph_build with force=True"
        )
    return None


def source_warning(config: Config, snapshot: engine.Snapshot) -> str | None:
    """Set when the query is embedded by another source than the stored vectors."""
    if snapshot.meta.get("embedding_source") in (None, embedding_source(config.embedding)):
        return None
    return (
        "the vectors were built with another embedding url, model or task_passage; scores are only "
        "meaningful if the model is the same. graph_build with embed=True re-embeds everything"
    )


async def embed_queries(config: EmbeddingConfig, texts: list[str]) -> list[np.ndarray]:
    """One unit vector per text; EmbeddingError naming the URL when the service gives none.

    A single attempt: the retries of a build would keep a tool call waiting for minutes.
    """
    embedder = HttpEmbedder(replace(config, retry_attempts=0))
    try:
        vectors = await embedder.embed(texts, "query")
    except EmbeddingError as exc:
        raise EmbeddingError(f"the embedding service at {config.url} failed: {exc}") from exc
    if any(vector is None for vector in vectors):
        cause = f": {embedder.last_error}" if embedder.last_error else ""
        raise EmbeddingError(
            f"the embedding service at {config.url} did not return a usable vector{cause}"
        )
    wide = [np.asarray(vector, dtype=np.float64) for vector in vectors]
    return [(v / np.linalg.norm(v)).astype(np.float32) for v in wide]


def rank(snapshot: engine.Snapshot, query: np.ndarray, threshold: float) -> list[tuple[str, float]]:
    """`(node_id, score)` at or above the threshold, best first, ties by node id."""
    scores = snapshot.matrix @ query
    hits = [(node_id, float(score)) for node_id, score in zip(snapshot.vector_ids, scores) if score >= threshold]
    return sorted(hits, key=lambda hit: (-hit[1], hit[0]))


async def graph_search(
    config: Config,
    query: str,
    limit: int = DEFAULT_LIMIT,
    threshold: float = DEFAULT_THRESHOLD,
    type: str = "",
    module: str = "",
    max_tokens: int = DEFAULT_MAX_TOKENS,
    offset: int = 0,
) -> dict:
    """Nodes whose text is semantically close to the query, best first.

    `results` pages the hits inside the `limit` window within max_tokens (0 means unbounded);
    `total_matched` counts every hit at or above `threshold`; `next_offset` continues the window.
    """
    if config.embedding is None:
        return {
            "error": f"graph_search is disabled: no [embedding] section in {config.config_path}. "
            "Structural tools are unaffected."
        }
    if (err := offset_error(offset)) is not None:
        return {"error": err}
    if not query.strip():
        return {"error": "query must be a non-empty string"}
    if type and type not in {str(t) for t in NodeType}:
        return {"error": f"unknown node type {type!r}; supported types: {[str(t) for t in NodeType]}"}
    max_tokens = max(0, max_tokens)

    snapshot = await asyncio.to_thread(engine.get_snapshot, config)
    if (err := index_error(config, snapshot)) is not None:
        return {"error": err}
    try:
        (vector,) = await embed_queries(config.embedding, [query])
    except EmbeddingError as exc:
        return {"error": str(exc)}

    g = snapshot.graph
    matched = [
        (node_id, score)
        for node_id, score in rank(snapshot, vector, threshold)
        if (not type or g.nodes[node_id]["type"] == type)
        and (not module or g.nodes[node_id]["module"] == module)
    ]
    window = [
        {
            **{key: g.nodes[node_id][key] for key in ("id", "path", "name", "type", "module", "summary")},
            "score": score,
        }
        for node_id, score in matched[: max(0, limit)]
    ]
    try:
        results, meta, used = page(window, offset, json.dumps, max_tokens)
    except ValueError as exc:
        return {"error": str(exc)}
    result: dict = {"results": results, "total_matched": len(matched), **meta}
    if budget := paging_budget(
        max_tokens, used, len(window), meta, "narrow with type/module, lower limit or follow next_offset"
    ):
        result["budget"] = budget
    if (warning := source_warning(config, snapshot)) is not None:
        result["embedding_warning"] = warning
    return clean(result)
