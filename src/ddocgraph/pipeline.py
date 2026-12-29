"""Full build with a health-gated swap, and stat-based staleness."""

from __future__ import annotations

import asyncio
import hashlib
import json
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import numpy as np

from ddocgraph.config import Config, EmbeddingConfig
from ddocgraph.context import BuildContext
from ddocgraph.embedding import Embedder, HttpEmbedder, embedding_source
from ddocgraph.errors import BuildError, ConfigError, EmbeddingError
from ddocgraph.extractors import REGISTRY, roslyn
from ddocgraph.extractors.base import ExtractionResult
from ddocgraph.inventory import assign_modules, discover_owners, walk
from ddocgraph.models import Node
from ddocgraph.roslyn_export import RoslynExport
from ddocgraph.store import (
    SCHEMA_VERSION,
    BuildDb,
    build_lock,
    open_reader,
    read_files,
    read_meta,
    read_vector_rows,
    swap,
)

SHRINK_GUARD_MIN_NODES = 50
SHRINK_GUARD_RATIO = 0.5
MIN_VECTOR_COVERAGE = 0.95
_FLOAT32_BYTES = 4
_NAMES_CHARS = 1200
_TYPE_KINDS = {"class", "record", "struct", "interface", "enum", "delegate"}
_UNNAMED_KINDS = {"constructor", "indexer", "operator"}
_INVENTORY = "inventory"
_PIPELINE = "pipeline"


@dataclass
class BuildReport:
    status: str
    build_id: str
    nodes: int
    edges: int
    vectors: int
    duration_ms: int
    counters: dict[str, dict[str, int]]
    samples: dict[str, dict[str, list[str]]]
    health: list[str]
    error: str | None


@dataclass
class PreviousStats:
    nodes: int
    embedding_dimensions: int | None
    embedding_source: str | None
    vectors: dict[str, tuple[str, bytes]]  # node id -> (text_hash, vec); empty without [embedding]
    vector_count: int


def _read_previous(config: Config, force: bool) -> PreviousStats | None:
    db_path = config.storage.db_path
    if not db_path.exists():
        return None
    try:
        with open_reader(db_path) as conn:
            nodes = conn.execute("SELECT COUNT(*) FROM nodes").fetchone()[0]
            meta = read_meta(conn)
            rows = read_vector_rows(conn) if config.embedding else []
            vector_count = conn.execute("SELECT COUNT(*) FROM vectors").fetchone()[0]
        dims = meta.get("embedding_dimensions")
        dimensions = int(dims) if dims else None
    except (sqlite3.Error, ValueError) as exc:
        if force:
            return None
        raise BuildError(
            f"cannot read the live database {db_path}: {exc}; use force to replace it"
        ) from exc
    return PreviousStats(
        nodes=nodes,
        embedding_dimensions=dimensions,
        embedding_source=meta.get("embedding_source"),
        vectors={node_id: (text_hash, vec) for node_id, text_hash, vec in rows},
        vector_count=vector_count,
    )


def _check_dimensions(config: Config, previous: PreviousStats | None, force: bool) -> None:
    if force or config.embedding is None or previous is None or not previous.vectors:
        return
    old, new = previous.embedding_dimensions, config.embedding.dimensions
    if old is not None and old != new:
        raise BuildError(
            f"the live database has embedding dimensions {old} but the config says {new}; "
            "use force, with embedding enabled, to re-embed everything"
        )


def _preflight(config: EmbeddingConfig) -> Embedder:
    embedder = HttpEmbedder(config)
    try:
        asyncio.run(embedder.preflight())
    except EmbeddingError as exc:
        raise BuildError(
            f"{exc}. To build without the service use embed=False (--no-embed): "
            "vectors of unchanged nodes are kept"
        ) from exc
    return embedder


def _declared_names(export: RoslynExport | None) -> dict[str, str]:
    """Names each file declares: types, then methods, then the other members."""
    ranked: dict[str, set[tuple[int, int, str]]] = {}
    for s in export.symbols if export else ():
        if s.kind not in _UNNAMED_KINDS:
            rank = 0 if s.kind in _TYPE_KINDS else 1 if s.kind == "method" else 2
            ranked.setdefault(s.file, set()).add((rank, s.line, s.name))
    names: dict[str, str] = {}
    for file, found in ranked.items():
        text = " ".join(dict.fromkeys(name for _, _, name in sorted(found)))
        if len(text) > _NAMES_CHARS:
            text = text[: _NAMES_CHARS + 1].rpartition(" ")[0]
        names[file] = text
    return names


def _node_text(node: Node, names: str = "") -> str:
    parts = [node.name, node.path, node.module, str(node.type)]
    return "\n".join([*parts, *([names] if names else []), node.summary])


def _vector_rows(
    nodes: list[Node],
    config: EmbeddingConfig,
    previous: PreviousStats | None,
    embedder: Embedder | None,
    force: bool,
    result: ExtractionResult,
    names: dict[str, str],
) -> tuple[list[tuple[str, str, bytes]], str]:
    """Rows for the new database and the source to record; no embedder means carry-over only."""
    source = embedding_source(config)
    old = previous.vectors if previous else {}
    old_source = previous.embedding_source if previous else None
    # With an embedder, force and another source both mean that everything is embedded again.
    if embedder is not None and (force or old_source != source):
        old = {}

    rows: list[tuple[str, str, bytes]] = []
    pending: list[tuple[str, str, str]] = []  # (node id, text_hash, text)
    for node in nodes:
        text = _node_text(node, names.get(node.path, ""))
        text_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
        kept = old.get(node.id)
        if kept and kept[0] == text_hash and len(kept[1]) == config.dimensions * _FLOAT32_BYTES:
            rows.append((node.id, text_hash, kept[1]))
            result.bump("vectors_carried_over")
        else:
            pending.append((node.id, text_hash, text))
    # Rows carried without embedding stay labelled with the source that made them.
    if embedder is None and rows and old_source:
        source = old_source

    if embedder is None:
        for node_id, _, _ in pending:
            result.bump("vectors_skipped", node_id)
        return rows, source
    if not pending:
        return rows, source
    try:
        vectors = asyncio.run(embedder.embed([text for _, _, text in pending], "passage"))
    except EmbeddingError as exc:
        raise BuildError(str(exc)) from exc
    for (node_id, text_hash, _), vector in zip(pending, vectors, strict=True):
        if vector is None:
            result.bump("vectors_failed", node_id)
            continue
        wide = np.asarray(vector, dtype=np.float64)
        unit = (wide / np.linalg.norm(wide)).astype("<f4")
        rows.append((node_id, text_hash, unit.tobytes()))
        result.bump("vectors_embedded")
    return rows, source


def health_check(
    build: BuildDb,
    previous: PreviousStats | None,
    config: Config,
    embed: bool,
    force: bool,
    embed_error: str | None = None,
) -> list[str]:
    """Reasons the new build must not replace the live one; empty means healthy."""
    reasons: list[str] = []
    count = build.node_count()
    if count == 0:
        reasons.append("build produced zero nodes")
    if (
        previous is not None
        and not force
        and previous.nodes >= SHRINK_GUARD_MIN_NODES
        and count < previous.nodes * SHRINK_GUARD_RATIO
    ):
        reasons.append(
            f"node count dropped from {previous.nodes} to {count} "
            f"(below {int(SHRINK_GUARD_RATIO * 100)}%); use force to override"
        )
    if config.embedding is not None:
        sizes = build.vector_sizes()
        expected = config.embedding.dimensions * _FLOAT32_BYTES
        wrong = sum(size != expected for size in sizes)
        if wrong:
            reasons.append(f"{wrong} vector(s) are not {expected} bytes long")
        if embed and count and len(sizes) / count < MIN_VECTOR_COVERAGE:
            cause = f"; last embedding error: {embed_error}" if embed_error else ""
            reasons.append(
                f"vector coverage {len(sizes)} of {count} nodes is below "
                f"{int(MIN_VECTOR_COVERAGE * 100)}%{cause}"
            )
    return reasons


def _enabled_in_order(config: Config) -> list[str]:
    enabled = config.extractors.enabled
    for name in enabled:
        if name not in REGISTRY:
            raise ConfigError(f"Extractor '{name}' is enabled but not implemented")
    return [name for name in REGISTRY if name in enabled]


def run_build(
    config: Config,
    embed: bool = True,
    force: bool = False,
    cancelled: threading.Event | None = None,
) -> BuildReport:
    started = time.monotonic()
    names = _enabled_in_order(config)
    db_path = config.storage.db_path
    db_path.parent.mkdir(parents=True, exist_ok=True)
    build_id = uuid.uuid4().hex

    with build_lock(db_path):
        # Everything that can refuse the build cheaply runs before extraction.
        previous = _read_previous(config, force)
        _check_dimensions(config, previous, force)
        embedder = _preflight(config.embedding) if embed and config.embedding else None
        build = BuildDb(db_path)
        try:
            inventory = ExtractionResult()
            walked = walk(config, inventory)
            files = assign_modules(walked, discover_owners(walked))
            ctx = BuildContext(config, files, cancelled)
            ctx.counters[_INVENTORY] = dict(inventory.counters)
            ctx.samples[_INVENTORY] = inventory.samples
            for name in names:
                try:
                    result = REGISTRY[name](ctx)
                except Exception as exc:
                    raise BuildError(f"extractor '{name}' failed: {exc}") from exc
                ctx.add_result(name, result)

            pipeline = ExtractionResult()
            edges = []
            for edge in ctx.edges:
                if ctx.has_node(edge.source_id) and ctx.has_node(edge.target_id):
                    edges.append(edge)
                else:
                    pipeline.bump("edges_dangling", f"{edge.source_id} -> {edge.target_id}")
            ctx.counters[_PIPELINE] = pipeline.counters
            ctx.samples[_PIPELINE] = pipeline.samples

            build.write_nodes(ctx.nodes.values())
            build.write_edges(edges)
            build.write_files(files)
            if ctx.roslyn is not None:
                build.write_roslyn(ctx.roslyn)
                build.set_meta("roslyn", json.dumps(roslyn.summary(ctx)))
            vector_rows: list[tuple[str, str, bytes]] = []
            if config.embedding is not None:
                vector_rows, source = _vector_rows(
                    list(ctx.nodes.values()), config.embedding, previous, embedder, force, pipeline,
                    _declared_names(ctx.roslyn),
                )
                build.write_vectors(vector_rows)
                build.set_meta("embedding_dimensions", str(config.embedding.dimensions))
                build.set_meta("embedding_source", source)
            elif previous is not None and previous.vector_count:
                pipeline.counters["vectors_dropped"] = previous.vector_count
            for name, counters in ctx.counters.items():
                build.write_counters(name, counters, ctx.samples.get(name, {}))
            build.set_meta("config_hash", config.config_hash)
            build.set_meta("build_id", build_id)
            build.set_meta("built_at", datetime.now(UTC).isoformat())
            build.set_meta("project_name", config.project.name)
            build.set_meta("extractors", json.dumps(names))
            # Extraction and write time only; BuildReport.duration_ms also covers health check and swap.
            build.set_meta("duration_ms", str(int((time.monotonic() - started) * 1000)))

            embed_error = embedder.last_error if embedder else None
            health = health_check(build, previous, config, embed, force, embed_error)
            nodes = build.node_count()
            edge_count = len({e.key for e in edges})
            if health:
                build.discard()
                status, error = "failed", "; ".join(health)
            else:
                swap(build.finalize(), db_path)
                status, error = "ok", None
        except BaseException:
            build.discard()
            raise

    return BuildReport(
        status=status,
        build_id=build_id,
        nodes=nodes,
        edges=edge_count,
        vectors=len(vector_rows),
        duration_ms=int((time.monotonic() - started) * 1000),
        counters=ctx.counters,
        samples=ctx.samples,
        health=health,
        error=error,
    )


def check_staleness(config: Config) -> dict[str, Any]:
    """Compare the live DB with the current tree by stat only; never reads file contents."""
    db_path = config.storage.db_path
    report: dict[str, Any] = {
        "is_stale": True,
        "reason": "",
        "added": [],
        "removed": [],
        "changed": [],
        "config_changed": False,
        "built_at": None,
    }
    if not db_path.exists():
        report["reason"] = "no graph has been built yet; run graph_build"
        return report
    with open_reader(db_path) as conn:
        meta = read_meta(conn)
        report["built_at"] = meta.get("built_at")
        if meta.get("schema_version") != str(SCHEMA_VERSION):
            report["reason"] = (
                f"graph schema version {meta.get('schema_version')} differs from "
                f"{SCHEMA_VERSION}; rebuild the graph"
            )
            return report
        stored = read_files(conn)

    current = {e.path: (e.size, e.mtime_ns) for e in walk(config, ExtractionResult())}
    report["added"] = sorted(current.keys() - stored.keys())
    report["removed"] = sorted(stored.keys() - current.keys())
    report["changed"] = sorted(p for p in current.keys() & stored.keys() if current[p] != stored[p])
    report["config_changed"] = meta.get("config_hash") != config.config_hash

    parts = []
    if report["config_changed"]:
        parts.append("configuration changed")
    for key in ("added", "removed", "changed"):
        if report[key]:
            count = len(report[key])
            parts.append(f"{count} file{'' if count == 1 else 's'} {key}")
    report["is_stale"] = bool(parts)
    report["reason"] = "; ".join(parts) if parts else "graph is up to date"
    return report
