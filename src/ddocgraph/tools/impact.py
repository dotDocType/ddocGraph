"""graph_impact tool: what a set of changed files affects."""

from __future__ import annotations

import asyncio
import json

import networkx as nx

from ddocgraph import engine
from ddocgraph.budget import DEFAULT_MAX_TOKENS, estimate_tokens, offset_error, page, paging_budget, truncate_list
from ddocgraph.config import Config
from ddocgraph.errors import EmbeddingError
from ddocgraph.models import NodeType
from ddocgraph.sanitize import clean
from ddocgraph.tools.search import DEFAULT_THRESHOLD, embed_queries, index_error, rank, source_warning

PROJECT_NOTE = (
    "project nodes are not linked to file nodes: impact from a file stays among files, "
    "and a project's dependents come from the project graph (graph_query on its project node)"
)
_RANK = {"MUST_UPDATE": 0, "SHOULD_CHECK": 1, "MAY_AFFECT": 2}
_TAG = {"MUST_UPDATE": "MUST", "SHOULD_CHECK": "SHOULD", "MAY_AFFECT": "MAY"}
_MATCHES_PER_FILE = 5
SEMANTIC_NOTE = (
    "semantic_matches are guesses for files that are not in the graph, not the changed files; "
    "hits reached only through them are marked as semantic guesses and never MUST_UPDATE"
)


def _minimal_line(item: dict) -> str:
    node = item["node"]
    guess = ", semantic guess" if item.get("semantic") else ""
    return (
        f"[{_TAG[item['impact']]}] {node['path'] or node['name']} "
        f"({node['type']}, d={item['distance']}{guess})"
    )


def _full_item(item: dict) -> dict:
    node = item["node"]
    return {
        "name": node["name"],
        "path": node["path"],
        "type": node["type"],
        "module": node["module"],
        "impact": item["impact"],
        "distance": item["distance"],
        "path_trace": item["path"],
        "via_edges": [
            {
                "type": e["type"],
                "source_kind": e["source_kind"],
                "tier": e["tier"],
                "constraint": e["constraint"],
                "label": e["label"],
                **({"metadata": e["metadata"]} if e["metadata"] else {}),
            }
            for e in item["via_edges"]
        ],
        **({"semantic_guess": True} if item.get("semantic") else {}),
    }


def _has_project_nodes(g: nx.DiGraph) -> bool:
    return any(d["type"] == str(NodeType.PROJECT) for _, d in g.nodes(data=True))


def _semantic_matches(
    config: Config, snapshot: engine.Snapshot, unresolved: list[str]
) -> tuple[dict[str, list[dict]], str | None]:
    """The nodes closest to each unresolved path, or why they could not be looked up."""
    if (err := index_error(config, snapshot)) is not None:
        return {}, err
    try:
        vectors = asyncio.run(embed_queries(config.embedding, unresolved))
    except EmbeddingError as exc:
        return {}, str(exc)
    g = snapshot.graph
    matches: dict[str, list[dict]] = {}
    for path, vector in zip(unresolved, vectors, strict=True):
        hits = rank(snapshot, vector, DEFAULT_THRESHOLD)[:_MATCHES_PER_FILE]
        if hits:
            matches[path] = [
                {"id": nid, "name": g.nodes[nid]["name"], "path": g.nodes[nid]["path"], "score": score}
                for nid, score in hits
            ]
    return matches, None


def _affected(g: nx.DiGraph, start_ids: list[str], guessed_ids: list[str], depth: int) -> list[dict]:
    """Hits of the real start nodes, then those only the guessed ones reach; strongest first."""
    affected = engine.get_impact(g, start_ids, depth=depth)
    seen = {item["node"]["id"] for item in affected} | set(start_ids)
    for item in engine.get_impact(g, guessed_ids, depth=depth):
        if item["node"]["id"] in seen:
            continue
        impact = "SHOULD_CHECK" if item["impact"] == "MUST_UPDATE" else item["impact"]
        affected.append({**item, "impact": impact, "semantic": True})
    return sorted(
        affected,
        key=lambda x: (_RANK[x["impact"]], x.get("semantic", False), x["distance"], x["node"]["id"]),
    )


def _impact(
    config: Config, changed_files: list[str], depth: int, minimal: bool, max_tokens: int, offset: int
) -> dict:
    if (err := offset_error(offset)) is not None:
        return {"error": err}
    if not changed_files:
        return {"error": "Provide changed_files: a list of repo-relative paths."}
    snapshot = engine.get_snapshot(config) if config.embedding else None
    g = snapshot.graph if snapshot else engine.get_graph(config)
    depth = max(1, min(depth, 3))
    max_tokens = max(0, max_tokens)

    start_ids: list[str] = []
    unresolved: list[str] = []
    ambiguous: dict[str, list[str]] = {}
    for path in changed_files:
        node_ids = engine.find_node_ids_by_path(g, path)
        if not node_ids:
            unresolved.append(path)
        candidates = engine.suffix_matches(g, path)
        if len(candidates) > 1:
            ambiguous[path] = candidates
        start_ids.extend(nid for nid in node_ids if nid not in start_ids)
    matches: dict[str, list[dict]] = {}
    semantic_error = warning = None
    if snapshot and unresolved:
        matches, semantic_error = _semantic_matches(config, snapshot, unresolved)
        if semantic_error is None:
            warning = source_warning(config, snapshot)
        elif offset:
            semantic_error += ". If an earlier page had no semantic_error, start again at offset 0"
    guessed_ids = list(
        dict.fromkeys(m["id"] for found in matches.values() for m in found if m["id"] not in start_ids)
    )
    if not start_ids and not guessed_ids:
        if snapshot is None:
            reason = "No semantic fallback without an embedder."
        elif semantic_error:
            reason = f"Semantic fallback failed: {semantic_error}"
        else:
            reason = "The semantic fallback found no node above the threshold."
        return {
            "affected": [],
            "total_affected": 0,
            "unresolved": unresolved,
            "message": f"Not in the graph: {unresolved}. {reason}",
            **({"semantic_error": semantic_error} if semantic_error else {}),
            **({"embedding_warning": warning} if warning else {}),
        }

    affected = _affected(g, start_ids, guessed_ids, depth)
    total = len(affected)
    formatter = _minimal_line if minimal else _full_item
    lines = [formatter(item) for item in affected]
    # The matches grow with the unresolved files: they are on the first page only, in at most half
    # of the budget, and give way to a first item that needs more than the rest.
    shown, shown_tokens = list(matches.items()) if offset == 0 else [], 0
    if max_tokens and shown:
        shown, shown_tokens, _ = truncate_list(shown, json.dumps, max_tokens // 2)
        if lines and shown_tokens + estimate_tokens(_cost_text(lines[0])) > max_tokens:
            shown, shown_tokens = [], 0
    try:
        items, meta, used = page(lines, offset, _cost_text, max_tokens - shown_tokens)
    except ValueError as exc:
        return {"error": str(exc)}
    result: dict = {
        "start_nodes": [
            {"id": sid, "name": g.nodes[sid]["name"], "path": g.nodes[sid]["path"]} for sid in start_ids
        ],
        "affected": items,
        "total_affected": total,
        **meta,
        "depth": depth,
        "format": "minimal" if minimal else "full",
    }
    if unresolved:
        result["unresolved"] = unresolved
    if matches and offset == 0:
        result["semantic_matches"] = dict(shown)
        result["semantic_note"] = SEMANTIC_NOTE
        if omitted := len(matches) - len(shown):
            result["semantic_matches_omitted"] = omitted  # files; their guesses still count above
    if warning:
        result["embedding_warning"] = warning
    if semantic_error:
        result["semantic_error"] = semantic_error
    if ambiguous:
        result["ambiguous"] = ambiguous
        result["ambiguous_hint"] = "a short path matched several files; the first was used, pass the full path"
    if _has_project_nodes(g) and any(g.nodes[s]["type"] != str(NodeType.PROJECT) for s in start_ids + guessed_ids):
        result["note"] = PROJECT_NOTE
    if budget := paging_budget(
        max_tokens, used + shown_tokens, total, meta, "lower depth, pass fewer files, follow next_offset or raise max_tokens"
    ):
        result["budget"] = {**budget, "truncated_count": budget["dropped"], "total_before_truncation": total}
    return result


def _cost_text(item: str | dict) -> str:
    return item if isinstance(item, str) else json.dumps(item)


async def graph_impact(
    config: Config,
    changed_files: list[str],
    depth: int = 2,
    minimal: bool = False,
    max_tokens: int = DEFAULT_MAX_TOKENS,
    offset: int = 0,
) -> dict:
    """Files and projects affected by changing the given files, classed MUST/SHOULD/MAY.

    With an embedder, a file that is not a node is matched semantically by its path; those guesses
    are listed in `semantic_matches` (first page only) and marked in `affected`.
    total_affected counts every hit; `affected` is paged strongest first within max_tokens
    (0 means unbounded); `offset` indexes it and `next_offset` continues it.
    """
    return clean(await asyncio.to_thread(_impact, config, changed_files, depth, minimal, max_tokens, offset))
