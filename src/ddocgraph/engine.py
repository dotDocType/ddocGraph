"""Graph loading (cached per DB generation) and structural queries over networkx."""

from __future__ import annotations

import hashlib
import json
from collections import Counter, deque
from pathlib import Path
from typing import Any, NamedTuple

import networkx as nx
import numpy as np
from networkx.algorithms.community import louvain_communities

from ddocgraph.config import Config
from ddocgraph.errors import BuildError
from ddocgraph.models import Constraint, Edge, EdgeType, Node, NodeType, SourceKind, Tier
from ddocgraph.store import (
    SCHEMA_VERSION,
    generation,
    open_reader,
    read_counters,
    read_edges,
    read_meta,
    read_nodes,
    read_vectors,
)

_TIER_RANK = {Tier.EXTRACTED: 0, Tier.INFERRED: 1, Tier.AMBIGUOUS: 2}
_CONSTRAINT_RANK = {Constraint.MUST: 0, Constraint.SHOULD: 1, Constraint.MAY: 2}

ALL_TIERS = tuple(str(t) for t in Tier)
_IMPACT_RANK = {"MUST_UPDATE": 0, "SHOULD_CHECK": 1, "MAY_AFFECT": 2}

_cache: dict[Path, tuple[tuple[int, int], nx.DiGraph]] = {}
_vector_cache: dict[Path, tuple[tuple[int, int], list[str], np.ndarray]] = {}


_EXAMINED_PER_CYCLE = 100  # cycles examined per cycle reported, bounds scoped searches


def _edge_attrs(edge: Edge) -> dict[str, Any]:
    return {
        "type": str(edge.type),
        "source_kind": str(edge.source_kind),
        "confidence": edge.confidence,
        "tier": str(edge.tier),
        "constraint": str(edge.constraint),
        "label": edge.label,
        "metadata": edge.metadata,
    }


def _strength(edge: Edge) -> tuple[int, int, float]:
    return (_TIER_RANK[edge.tier], _CONSTRAINT_RANK[edge.constraint], -edge.confidence)


def load_from_rows(nodes: list[Node], edges: list[Edge]) -> nx.DiGraph:
    """Build a DiGraph; parallel edges of a pair collapse to the strongest, keeping all."""
    g = nx.DiGraph()
    for node in nodes:
        g.add_node(
            node.id,
            id=node.id,
            type=str(node.type),
            path=node.path,
            name=node.name,
            module=node.module,
            summary=node.summary,
            metadata=node.metadata,
        )
    by_pair: dict[tuple[str, str], list[Edge]] = {}
    for edge in edges:
        if edge.source_id in g and edge.target_id in g:
            by_pair.setdefault((edge.source_id, edge.target_id), []).append(edge)
    for (source, target), group in by_pair.items():
        group.sort(key=_strength)
        g.add_edge(source, target, **_edge_attrs(group[0]), all=[_edge_attrs(e) for e in group])
    return g


Counters = dict[str, dict[str, tuple[int, list[str]]]]


class Snapshot(NamedTuple):
    """Everything one answer needs from a single DB generation."""

    graph: nx.DiGraph
    meta: dict[str, str]
    counters: Counters
    vector_ids: list[str]
    matrix: np.ndarray


def check_schema(meta: dict[str, str]) -> None:
    """Reject a graph that another schema version wrote."""
    version = meta.get("schema_version")
    if version != str(SCHEMA_VERSION):
        raise BuildError(
            f"graph schema version {version} differs from {SCHEMA_VERSION}; "
            "rebuild the graph with graph_build"
        )


def _load_generation(
    config: Config, with_vectors: bool = False
) -> tuple[nx.DiGraph, dict[str, str], Counters, list[str], np.ndarray | None]:
    """Graph, meta, counters and, on request, vectors of one DB generation, under a single reader.

    The graph and the vectors come from their cache when the generation is current.
    """
    db_path = config.storage.db_path
    ids: list[str] = []
    matrix: np.ndarray | None = None
    with open_reader(db_path) as conn:
        loaded_gen = generation(db_path)
        meta = read_meta(conn)
        check_schema(meta)
        counters = read_counters(conn)
        if with_vectors:
            vectors = _vector_cache.get(db_path)
            if loaded_gen is None or vectors is None or vectors[0] != loaded_gen:
                vectors = _vector_cache[db_path] = (loaded_gen, *read_vectors(conn))
            _, ids, matrix = vectors
        cached = _cache.get(db_path)
        if loaded_gen is not None and cached is not None and cached[0] == loaded_gen:
            return cached[1], meta, counters, ids, matrix
        graph = load_from_rows(read_nodes(conn), read_edges(conn))
    _cache[db_path] = (loaded_gen, graph)
    return graph, meta, counters, ids, matrix


def get_graph(config: Config) -> nx.DiGraph:
    """Return the live graph, reloading only when the DB file generation changed."""
    db_path = config.storage.db_path
    gen = generation(db_path)
    cached = _cache.get(db_path)
    if gen is not None and cached is not None and cached[0] == gen:
        return cached[1]
    return _load_generation(config)[0]


def get_graph_and_meta(config: Config) -> tuple[nx.DiGraph, dict[str, str]]:
    """The live graph with the meta of the same generation, both read under one reader."""
    graph, meta = _load_generation(config)[:2]
    return graph, meta


def get_generation(config: Config) -> tuple[nx.DiGraph, dict[str, str], Counters]:
    """The live graph with the meta and counters of the same generation, under one reader."""
    return _load_generation(config)[:3]


def get_snapshot(config: Config) -> Snapshot:
    """The live graph, meta, counters and vectors, all of the same generation."""
    return Snapshot(*_load_generation(config, with_vectors=True))


def get_vector_index(config: Config) -> tuple[list[str], np.ndarray]:
    """Node ids and their unit vectors, reloaded only when the DB file generation changed."""
    snapshot = get_snapshot(config)
    return snapshot.vector_ids, snapshot.matrix


def find_nodes(
    g: nx.DiGraph,
    path: str | None = None,
    type: str | None = None,
    module: str | None = None,
    role: str | None = None,
    name: str | None = None,
    route: str | None = None,
) -> list[str]:
    """Node ids matching every given filter; path, name and route are case-insensitive substrings."""
    path_l = path.lower() if path else None
    name_l = name.lower() if name else None
    route_l = route.lower() if route else None
    found = []
    for node_id, data in g.nodes(data=True):
        if path_l and path_l not in data["path"].lower():
            continue
        if type and data["type"] != type:
            continue
        if module and data["module"] != module:
            continue
        if role and role not in data["metadata"].get("roles", []):
            continue
        if name_l and name_l not in data["name"].lower():
            continue
        if route_l and not any(
            route_l in e["route"].lower() for e in data["metadata"].get("endpoints", [])
        ):
            continue
        found.append(node_id)
    return sorted(found)


def _with_share(counts: dict) -> dict:
    """`counts` plus the share of resolved references, None when nothing was counted."""
    total = counts["resolved"] + counts["unresolved"]
    return {**counts, "share": round(counts["resolved"] / total, 4) if total else None}


def get_stats(
    g: nx.DiGraph, counters: Counters, meta: dict[str, str], vector_count: int
) -> dict[str, Any]:
    """Coverage is vectors per node, None for a graph built without an embedder.

    The `roslyn` meta value, when there is one, is returned under its own key with the shares.
    """
    meta = dict(meta)  # the caller's is cached
    roslyn = meta.pop("roslyn", None)
    embedded = "embedding_dimensions" in meta and g.number_of_nodes() > 0
    all_edges = [e for _, _, data in g.edges(data=True) for e in data["all"]]
    stats = {
        "total_nodes": g.number_of_nodes(),
        "total_edges": len(all_edges),
        "nodes_by_type": dict(sorted(Counter(d["type"] for _, d in g.nodes(data=True)).items())),
        "nodes_by_module": dict(sorted(Counter(d["module"] for _, d in g.nodes(data=True)).items())),
        "edges_by_type": dict(sorted(Counter(e["type"] for e in all_edges).items())),
        "edges_by_source_kind": dict(sorted(Counter(e["source_kind"] for e in all_edges).items())),
        "edges_by_tier": dict(sorted(Counter(e["tier"] for e in all_edges).items())),
        "counters": {
            extractor: {key: {"count": count, "samples": samples} for key, (count, samples) in keys.items()}
            for extractor, keys in counters.items()
        },
        "vectors": {
            "count": vector_count,
            "coverage": vector_count / g.number_of_nodes() if embedded else None,
        },
        "meta": meta,
    }
    if roslyn is not None:
        summary = json.loads(roslyn)
        summary["worst"] = [_with_share(project) for project in summary["worst"]]
        stats["roslyn"] = _with_share(summary)
    return stats


def find_node_ids_by_path(g: nx.DiGraph, path: str) -> list[str]:
    """Node ids for a path argument.

    An argument that is a node id (`file:...`, `project:...`) is used as is. An exact path
    returns every node sharing it (a csproj is both a file and a project node); otherwise the
    first node whose path ends with `/path`.
    """
    if path in g:
        return [path]
    suffix = "/" + path.lstrip("/")
    exact = sorted(nid for nid, data in g.nodes(data=True) if data["path"] == path)
    if exact:
        return exact
    partial = sorted(nid for nid, data in g.nodes(data=True) if ("/" + data["path"]).endswith(suffix))
    return partial[:1]


def suffix_matches(g: nx.DiGraph, path: str) -> list[str]:
    """Every node path ending with `/path` when `path` is neither a node id nor an exact path.

    More than one entry means find_node_ids_by_path picked the first of several candidates.
    """
    if path in g or any(data["path"] == path for _, data in g.nodes(data=True)):
        return []
    suffix = "/" + path.lstrip("/")
    return sorted({data["path"] for _, data in g.nodes(data=True) if ("/" + data["path"]).endswith(suffix)})


def in_scope(data: dict[str, Any], scope: str) -> bool:
    """A node is in scope when its module equals `scope` or its path is under the `scope` folder."""
    prefix = scope.rstrip("/")
    return data["module"] == scope or data["path"] == prefix or data["path"].startswith(prefix + "/")


def find_node_by_path(g: nx.DiGraph, path: str) -> str | None:
    """One node id for a path, preferring the project node when a file and a project share it."""
    ids = find_node_ids_by_path(g, path)
    if not ids:
        return None
    projects = [i for i in ids if g.nodes[i]["type"] == str(NodeType.PROJECT)]
    return (projects or ids)[0]


def parse_tiers(tiers: str) -> set[str]:
    """Tier names from a comma-separated string; empty gives the default, 'all' every tier."""
    raw = [t.strip().upper() for t in (tiers or "").split(",") if t.strip()]
    if not raw:
        return {str(Tier.EXTRACTED), str(Tier.INFERRED)}
    if any(t in ("ALL", "*") for t in raw):
        return set(ALL_TIERS)
    unknown = [t for t in raw if t not in ALL_TIERS]
    if unknown:
        raise ValueError(f"unknown tier(s) {unknown}; use {list(ALL_TIERS)} or 'all'")
    return set(raw)


def dependency_edges(data: dict[str, Any], tiers: set[str]) -> list[dict[str, Any]]:
    """Parallel edges of a pair that a directed walk may follow.

    Co-change edges are left out in every tier: their direction is only alphabetical order.
    """
    co_change = str(EdgeType.CO_CHANGES_WITH)
    return [e for e in data["all"] if e["tier"] in tiers and e["type"] != co_change]


def _tier_view(g: nx.DiGraph, tiers: set[str]) -> nx.DiGraph:
    """Same nodes, only the pairs that have a dependency edge in one of the tiers."""
    view = nx.DiGraph()
    view.add_nodes_from(g.nodes)
    view.add_edges_from((u, v) for u, v, data in g.edges(data=True) if dependency_edges(data, tiers))
    return view


def _node_view(g: nx.DiGraph, node_id: str) -> dict[str, Any]:
    return dict(g.nodes[node_id])


def get_impact(g: nx.DiGraph, start_ids: list[str], depth: int = 2) -> list[dict[str, Any]]:
    """Breadth-first walk over successors and predecessors of the start nodes.

    Each hit carries its distance, the edge ids walked, every parallel edge of the last hop
    (`via_edges`) and its impact class, sorted MUST_UPDATE, SHOULD_CHECK, MAY_AFFECT.
    """
    starts = [sid for sid in start_ids if sid in g]
    visited: set[str] = set(start_ids)
    affected: list[dict[str, Any]] = []
    queue: deque[tuple[str, int, list[str], list[dict[str, Any]]]] = deque()

    def expand(node_id: str, dist: int, trail: list[str]) -> None:
        for succ in g.successors(node_id):
            if succ not in visited:
                queue.append((succ, dist, trail + [f"{node_id}->{succ}"], g.edges[node_id, succ]["all"]))
        for pred in g.predecessors(node_id):
            if pred not in visited:
                queue.append((pred, dist, trail + [f"{pred}->{node_id}"], g.edges[pred, node_id]["all"]))

    for sid in starts:
        expand(sid, 1, [])

    while queue:
        node_id, dist, trail, via = queue.popleft()
        if node_id in visited or dist > depth:
            continue
        visited.add(node_id)
        affected.append(
            {
                "node": _node_view(g, node_id),
                "impact": classify_impact(g, starts, node_id, dist),
                "distance": dist,
                "path": trail,
                "via_edges": via,
            }
        )
        if dist < depth:
            expand(node_id, dist + 1, trail)

    affected.sort(key=lambda x: (_IMPACT_RANK[x["impact"]], x["distance"]))
    return affected


def classify_impact(g: nx.DiGraph, start_ids: list[str], target_id: str, distance: int) -> str:
    """MUST_UPDATE only for an EXTRACTED MUST edge touching a start node.

    INFERRED and AMBIGUOUS edges never assert MUST_UPDATE; they stay SHOULD_CHECK at most.
    A `roslyn_inherit` MUST edge asserts it only when the start node is the edge's target: a
    changed interface must update its implementer, not the other way round.
    Without a direct edge the distance decides: 1 is SHOULD_CHECK, beyond is MAY_AFFECT.
    """
    best: str | None = None
    for sid in start_ids:
        for u, v in ((sid, target_id), (target_id, sid)):
            if not g.has_edge(u, v):
                continue
            for edge in g.edges[u, v]["all"]:
                if edge["constraint"] == str(Constraint.MUST):
                    upstream = edge["source_kind"] == str(SourceKind.ROSLYN_INHERIT) and v != sid
                    must = edge["tier"] == str(Tier.EXTRACTED) and not upstream
                    level = "MUST_UPDATE" if must else "SHOULD_CHECK"
                elif edge["constraint"] == str(Constraint.SHOULD):
                    level = "SHOULD_CHECK"
                else:
                    continue
                if best is None or _IMPACT_RANK[level] < _IMPACT_RANK[best]:
                    best = level
    if best is not None:
        return best
    return "SHOULD_CHECK" if distance == 1 else "MAY_AFFECT"


def implements_edges(g: nx.DiGraph, implementer_id: str, interface_id: str, tiers: set[str] | None = None):
    """Parallel `cs_inherit` or `roslyn_inherit` edges labelled `implements <Name>` from implementer to interface."""
    if not g.has_edge(implementer_id, interface_id):
        return []
    return [
        e
        for e in g.edges[implementer_id, interface_id]["all"]
        if e["source_kind"] in (str(SourceKind.CS_INHERIT), str(SourceKind.ROSLYN_INHERIT))
        and e["label"].startswith("implements ")
        and (tiers is None or e["tier"] in tiers)
    ]


def implementers(g: nx.DiGraph, node_id: str) -> list[str]:
    """Files with a `cs_inherit` or `roslyn_inherit` edge labelled `implements <Name>` into `node_id`, sorted."""
    if node_id not in g:
        return []
    return sorted(u for u in g.predecessors(node_id) if implements_edges(g, u, node_id))


def shortest_path(
    g: nx.DiGraph,
    source_id: str,
    target_id: str,
    tiers: set[str],
    via_implementations: bool = False,
) -> list[str] | None:
    """Directed shortest path using only pairs with a parallel edge in `tiers`, or None.

    With `via_implementations` a step from an interface file to each of its implementers
    (the reverse of an `implements` edge) is also allowed.
    """
    view = _tier_view(g, tiers)
    if via_implementations:
        view.add_edges_from(
            (v, u) for u, v in g.edges if implements_edges(g, u, v, tiers)
        )
    try:
        return nx.shortest_path(view, source_id, target_id)
    except (nx.NodeNotFound, nx.NetworkXNoPath):
        return None


def find_cycles(
    g: nx.DiGraph,
    tiers: set[str],
    node_types: set[str] | None,
    max_cycles: int = 100,
    scope: str = "",
) -> tuple[list[list[str]], bool]:
    """Simple cycles over in-tier edges between nodes of `node_types` (None means any).

    `scope` keeps cycles with a node in scope (`in_scope`: module name or path folder).
    Stops after `max_cycles`; the flag says whether more cycles were left unreported.
    """
    view = _tier_view(g, tiers)
    if node_types:
        view = view.subgraph(n for n, d in g.nodes(data=True) if d["type"] in node_types)
    if scope:
        keep: set[str] = set()
        for comp in nx.strongly_connected_components(view):
            if (len(comp) > 1 or any(view.has_edge(n, n) for n in comp)) and any(
                in_scope(g.nodes[n], scope) for n in comp
            ):
                keep |= comp
        view = view.subgraph(keep)
    cycles: list[list[str]] = []
    examined = 0
    for cycle in nx.simple_cycles(view):
        examined += 1
        if not scope or any(in_scope(g.nodes[n], scope) for n in cycle):
            if len(cycles) >= max_cycles:
                return cycles, True
            cycles.append(cycle)
        if examined >= max_cycles * _EXAMINED_PER_CYCLE:
            return cycles, True
    return cycles, False


def _split_oversized(
    ug: nx.Graph, communities: list[set[str]], total_nodes: int, resolution: float
) -> list[set[str]]:
    """Re-run Louvain once, at double resolution, on any community above 25% of all nodes."""
    threshold = total_nodes * 0.25
    result: list[set[str]] = []
    for members in communities:
        if len(members) > threshold:
            result.extend(louvain_communities(ug.subgraph(members), seed=42, resolution=resolution * 2))
        else:
            result.append(members)
    return result


def detect_communities(g: nx.DiGraph, min_size: int = 3, resolution: float = 1.0) -> list[dict]:
    """Louvain communities of the undirected projection; `members` are node ids."""
    ug = g.to_undirected(as_view=False)
    raw = louvain_communities(ug, seed=42, resolution=resolution)
    results: list[dict[str, Any]] = []
    for members in _split_oversized(ug, raw, g.number_of_nodes(), resolution):
        if len(members) < min_size:
            continue
        ids = sorted(members)
        internal = boundary = 0
        for nid in members:
            for succ in g.successors(nid):
                if succ in members:
                    internal += 1
                else:
                    boundary += 1
            boundary += sum(1 for pred in g.predecessors(nid) if pred not in members)
        ranked = sorted(members, key=lambda n: (-g.degree(n), g.nodes[n]["name"]))
        modules = Counter(g.nodes[n]["module"] for n in members)
        results.append(
            {
                "community_id": hashlib.sha1("\n".join(ids).encode()).hexdigest()[:8],
                "size": len(members),
                "members": ids,
                "cohesion": round(internal / max(1, internal + boundary), 3),
                "label": " / ".join(g.nodes[n]["name"] for n in ranked[:2]),
                "dominant_module": sorted(modules.items(), key=lambda kv: (-kv[1], kv[0]))[0][0],
            }
        )
    results.sort(key=lambda c: (-c["size"], c["community_id"]))
    return results


def community_bridges(g: nx.DiGraph, communities: list[dict], top_n: int) -> list[dict]:
    """Nodes whose neighbours span several communities, most spanning first."""
    node_community = {m: c["community_id"] for c in communities for m in c["members"]}
    entries: list[dict[str, Any]] = []
    for nid, data in g.nodes(data=True):
        neighbours = set(g.successors(nid)) | set(g.predecessors(nid))
        spanned = {node_community[n] for n in neighbours if n in node_community}
        if len(spanned) < 2:
            continue
        entries.append(
            {
                "id": nid,
                "name": data["name"],
                "path": data["path"],
                "module": data["module"],
                "community_id": node_community.get(nid, ""),
                "neighbor_communities": len(spanned),
            }
        )
    entries.sort(key=lambda e: (-e["neighbor_communities"], e["path"], e["id"]))
    return entries[:top_n]
