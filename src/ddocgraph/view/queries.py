"""The answers of the map screen, computed from a loaded graph."""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator
from typing import Any, NamedTuple

import networkx as nx

from ddocgraph.engine import ALL_TIERS, find_nodes, get_impact
from ddocgraph.models import SourceKind
from ddocgraph.view.groups import group_nodes
from ddocgraph.view.order import order_groups

PAGE = 200
_MAX_FOUND = 50
_IMPACT_DEPTH = 2
_IMPACT_COUNT = {"MUST_UPDATE": "must", "SHOULD_CHECK": "should", "MAY_AFFECT": "may"}

# Edge kinds on the map. Left out: project references, whose nodes are not files, and co-change,
# whose direction is only alphabetical.
FAMILIES: dict[str, str] = {
    str(kind): family
    for family, kinds in {
        "references": (SourceKind.CS_USING, SourceKind.ROSLYN_REF, SourceKind.JS_IMPORT),
        "inheritance": (SourceKind.CS_INHERIT, SourceKind.ROSLYN_INHERIT),
        "injection": (SourceKind.CS_DI, SourceKind.ROSLYN_DI),
        "messages": (SourceKind.MESSAGE_DISPATCH,),
        "routes": (SourceKind.ROUTE_DISPATCH,),
        "tables": (SourceKind.EF6_CONFIG, SourceKind.EF6_CONVENTION, SourceKind.EF6_JOIN, SourceKind.RAW_SQL),
    }.items()
    for kind in kinds
}


class View(NamedTuple):
    """What the screen shows; without a grain, module when there are several, else folder."""

    grain: str | None
    tests: bool
    within: str | None
    scope: tuple[str, ...]


class NotFound(LookupError):
    """A group or a path that is not in the graph."""


def _is_table(group_id: str) -> bool:
    return group_id.startswith("db:")


def _has_modules(g: nx.DiGraph, tests: bool) -> bool:
    return len({m for m in group_nodes(g, "module", tests=tests).values() if not _is_table(m)}) > 1


def _groups(g: nx.DiGraph, view: View) -> tuple[str, dict[str, str]]:
    """The grain in use and the group id per node id."""
    grain = view.grain or ("module" if _has_modules(g, view.tests) else "folder")
    return grain, group_nodes(g, grain, tests=view.tests, within=view.within, scope=view.scope)


def _edges(g: nx.DiGraph, sources: list[str], shown: dict[str, str]) -> Iterator[tuple[str, str, dict[str, Any]]]:
    """Map edges from `sources` to nodes that are shown, parallel ones included."""
    for source in sources:
        for target in g.successors(source):
            if target in shown:
                for edge in g.edges[source, target]["all"]:
                    if edge["source_kind"] in FAMILIES:
                        yield source, target, edge


def _need_group(groups: dict[str, str], group_id: str) -> list[str]:
    members = [node for node, group in groups.items() if group == group_id]
    if not members:
        raise NotFound(f"'{group_id}' is not on the map")
    return members


def map_data(g: nx.DiGraph, view: View) -> dict[str, Any]:
    grain, groups = _groups(g, view)
    counts: defaultdict[tuple[str, str], Counter[tuple[str, str]]] = defaultdict(Counter)
    for source, target, edge in _edges(g, list(groups), groups):
        pair = groups[source], groups[target]
        if pair[0] != pair[1]:
            counts[pair][FAMILIES[edge["source_kind"]], edge["tier"]] += 1

    h = nx.DiGraph()
    h.add_nodes_from(sorted(set(groups.values())))
    for (source, target), edges in counts.items():
        h.add_edge(source, target, weight=edges.total())
    order = order_groups(h)
    at = {group: i for i, group in enumerate(order.ids)}
    files = Counter(groups.values())
    links = sorted((at[source], at[target], edges) for (source, target), edges in counts.items())
    several = _has_modules(g, view.tests)
    return {
        "grain": grain,
        "grains": ["module", "folder"] if several else ["folder"],
        "single_module": not several,
        "groups": [
            {
                "id": group,
                "kind": "tables" if _is_table(group) else "code",
                "files": files[group],
                "layer": order.layer[group],
                "cycle": order.cycle.get(group),
            }
            for group in order.ids
        ],
        "links": [
            {
                "source": source,
                "target": target,
                "against": source > target,
                "edges": [
                    {"family": family, "tier": tier, "count": count}
                    for (family, tier), count in sorted(edges.items())
                ],
            }
            for source, target, edges in links
        ],
        "cycles": order.cycles,
        "layers": len(set(order.layer.values())),
        "hidden": dict(sorted(Counter(d["type"] for n, d in g.nodes(data=True) if n not in groups).items())),
    }


def _line(metadata: dict[str, Any]) -> int | None:
    if "line" in metadata:
        return metadata["line"]
    for key in ("sites", "dispatches", "routes"):
        if metadata.get(key):
            return metadata[key][0].get("line")
    return None


def link_data(
    g: nx.DiGraph, view: View, source: str, target: str, offset: int, off: Iterable[str] = ()
) -> dict[str, Any]:
    """The edges behind one link; `off` names the families and tiers to leave out."""
    unknown = sorted(set(off) - set(FAMILIES.values()) - set(ALL_TIERS))
    if unknown:
        raise ValueError(f"unknown filter: {', '.join(unknown)}")
    if offset < 0:
        raise ValueError("offset must be 0 or more")
    _, groups = _groups(g, view)
    sources = _need_group(groups, source)
    _need_group(groups, target)
    found = [
        {
            "source": g.nodes[u]["path"],
            "target": g.nodes[v]["path"],
            "family": FAMILIES[edge["source_kind"]],
            "kind": edge["source_kind"],
            "tier": edge["tier"],
            "confidence": edge["confidence"],
            "line": _line(edge["metadata"]),
            "label": edge["label"],
        }
        for u, v, edge in _edges(g, sources, groups)
        if groups[v] == target and FAMILIES[edge["source_kind"]] not in off and edge["tier"] not in off
    ]
    found.sort(key=lambda e: (ALL_TIERS.index(e["tier"]), e["source"], e["target"], e["kind"]))
    end = offset + PAGE
    return {
        "total": len(found),
        "next_offset": end if end < len(found) else None,
        "edges": found[offset:end],
    }


def group_data(g: nx.DiGraph, view: View, group_id: str) -> dict[str, Any]:
    members = _need_group(_groups(g, view)[1], group_id)
    # Uses are counted over every file, not only over the scope that is shown.
    shown = group_nodes(g, "module", tests=view.tests)
    uses: defaultdict[str, set[str]] = defaultdict(set)
    used_by: defaultdict[str, set[str]] = defaultdict(set)
    for source, target, _ in _edges(g, list(shown), shown):
        uses[source].add(target)
        used_by[target].add(source)
    files = [
        {
            "path": g.nodes[node]["path"],
            "type": g.nodes[node]["type"],
            "used_by": len(used_by[node]),
            "uses": len(uses[node]),
        }
        for node in members
    ]
    files.sort(key=lambda f: (-f["used_by"], f["path"]))
    return {"total": len(files), "files": files}


def impact_data(g: nx.DiGraph, view: View, path: str) -> dict[str, Any]:
    """`total` counts every affected file; `files` lists those to update or check."""
    _, groups = _groups(g, view)
    starts = [node for node, data in g.nodes(data=True) if data["path"] == path]
    if not starts:
        raise NotFound(f"'{path}' is not in the graph")
    hits = get_impact(g, starts, _IMPACT_DEPTH)
    counts: defaultdict[str, Counter[str]] = defaultdict(Counter)
    files = []
    for hit in hits:
        group = groups.get(hit["node"]["id"], "")
        counts[group][_IMPACT_COUNT[hit["impact"]]] += 1
        if hit["impact"] != "MAY_AFFECT":
            files.append(
                {
                    "path": hit["node"]["path"],
                    "group": group,
                    "impact": hit["impact"],
                    "distance": hit["distance"],
                }
            )
    ranked = sorted(counts.items(), key=lambda item: (-item[1]["must"], -item[1]["should"], -item[1]["may"], item[0]))
    return {
        "path": path,
        "depth": _IMPACT_DEPTH,
        "total": len(hits),
        "groups": [{"id": group, **{key: n[key] for key in _IMPACT_COUNT.values()}} for group, n in ranked],
        "files": files,
    }


def search_data(g: nx.DiGraph, view: View, text: str) -> dict[str, Any]:
    _, groups = _groups(g, view)
    text = text.strip()
    if not text:
        return {"total": 0, "files": []}
    by_name = set(find_nodes(g, name=text))
    found = sorted(
        (by_name | set(find_nodes(g, path=text))) & groups.keys(),
        key=lambda node: (node not in by_name, g.nodes[node]["path"]),
    )
    return {
        "total": len(found),
        "files": [
            {"path": g.nodes[n]["path"], "name": g.nodes[n]["name"], "group": groups[n]}
            for n in found[:_MAX_FOUND]
        ],
    }
