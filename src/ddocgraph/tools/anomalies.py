"""graph_anomalies tool: hints about coupling that structure does not explain."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable

import networkx as nx

from ddocgraph import engine
from ddocgraph.budget import DEFAULT_MAX_TOKENS, offset_error, page_lists, paging_budget
from ddocgraph.config import Config
from ddocgraph.sanitize import clean


def cross_module_ambiguous_coupling(g: nx.DiGraph, config: Config) -> list[dict]:
    """AMBIGUOUS edges across modules with no structural edge between the two nodes.

    The config is unused; every rule takes it so rules that need it share one signature.
    """
    found: list[tuple[tuple, dict]] = []
    for source, target, data in g.edges(data=True):
        if data["tier"] != "AMBIGUOUS":
            continue
        src, dst = g.nodes[source], g.nodes[target]
        if src["module"] == dst["module"]:
            continue
        reverse = g.get_edge_data(target, source)
        if reverse is not None and reverse["tier"] != "AMBIGUOUS":
            continue
        finding = {
            "source": src["path"] or src["name"],
            "target": dst["path"] or dst["name"],
            "source_module": src["module"],
            "target_module": dst["module"],
            "type": data["type"],
            "source_kind": data["source_kind"],
            "confidence": data["confidence"],
            "label": data["label"],
        }
        key = (-finding["confidence"], finding["source"], finding["target"], source, target)
        found.append((key, finding))
    return [finding for _, finding in sorted(found, key=lambda pair: pair[0])]


def handler_never_dispatched(g: nx.DiGraph, config: Config) -> list[dict]:
    """Handler files for which no dispatch of a handled message was resolved anywhere in the graph.

    A finding means "no dispatch of a handled message was resolved", not "never dispatched": a
    dispatch the resolution ladder could not type (`dispatch_unresolved_type`) is not seen here.
    Dispatched names are stored by the messaging extractor on the dispatching files, so no
    source is re-parsed. The config is unused.
    """
    dispatched: set[str] = set()
    for _, data in g.nodes(data=True):
        dispatched.update(data["metadata"].get("dispatched_messages", ()))
    found = []
    for node_id, data in g.nodes(data=True):
        meta = data["metadata"]
        if "handler" not in meta.get("roles", ()):
            continue
        handles = meta.get("handles", [])
        if dispatched.isdisjoint(handles):
            found.append((data["path"] or data["name"], node_id, {
                "path": data["path"] or data["name"],
                "module": data["module"],
                "handles": list(handles),
            }))  # fmt: skip
    return [finding for *_, finding in sorted(found, key=lambda item: item[:2])]


def _auth_configured(config: Config) -> bool:
    return bool(config.routes and config.routes.auth_attributes)


def endpoint_without_auth(g: nx.DiGraph, config: Config) -> list[dict]:
    """Endpoints with no configured auth attribute on the action or its own class.

    Global filters and base-class attributes are not seen, so a finding is a candidate, not proof
    of an open endpoint. Nothing is reported when `routes.auth_attributes` is empty.
    """
    if not _auth_configured(config):
        return []
    found = []
    for node_id, data in g.nodes(data=True):
        for endpoint in data["metadata"].get("endpoints", ()):
            if endpoint["auth"] is None:
                path = data["path"] or data["name"]
                found.append(((path, endpoint["line"], endpoint["verb"], endpoint["route"], node_id), {
                    "path": path,
                    "module": data["module"],
                    "verb": endpoint["verb"],
                    "route": endpoint["route"],
                    "method": endpoint["method"],
                    "line": endpoint["line"],
                }))  # fmt: skip
    return [finding for _, finding in sorted(found, key=lambda item: item[0])]


def _raw_sql_configured(config: Config) -> bool:
    return bool(config.db and config.db.raw_sql)


def sql_value_interpolation(g: nx.DiGraph, config: Config) -> list[dict]:
    """Raw-SQL holes in value position: SQL built from a value instead of a parameter.

    The raw_sql extractor stores them on the calling files, so no source is re-parsed; a site
    without a table edge is listed too. The config is unused.
    """
    found = []
    for node_id, data in g.nodes(data=True):
        path = data["path"] or data["name"]
        for site in data["metadata"].get("sql_value_findings", ()):
            found.append(((path, site["line"], node_id), {"path": path, "module": data["module"], **site}))
    return [finding for _, finding in sorted(found, key=lambda item: item[0])]


# A rule may declare `applies(config)`; a rule without it applies to every config. Rules that do not
# apply are left out of the default selection (an explicit `rules=` name still runs them).
endpoint_without_auth.applies = _auth_configured  # type: ignore[attr-defined]
sql_value_interpolation.applies = _raw_sql_configured  # type: ignore[attr-defined]


# What a finding of a rule means, shown once at the top level of the first page.
RULE_HINTS: dict[str, str] = {
    "handler_never_dispatched": (
        "no dispatch of a handled message was resolved; dispatches left unresolved by the ladder "
        "(dispatch_unresolved_type) or made through a method missing from messaging.dispatch_methods "
        "are not seen, so a finding is a lead, not proof of a dead handler"
    ),
    "endpoint_without_auth": (
        "no configured auth attribute on the action or its own class; "
        "global filters and base-class attributes are not seen"
    ),
}

RULES: dict[str, Callable[[nx.DiGraph, Config], list[dict]]] = {
    "cross_module_ambiguous_coupling": cross_module_ambiguous_coupling,
    "handler_never_dispatched": handler_never_dispatched,
    "endpoint_without_auth": endpoint_without_auth,
    "sql_value_interpolation": sql_value_interpolation,
}


def _anomalies(config: Config, rules: str, max_tokens: int, offset: int) -> dict:
    if (err := offset_error(offset)) is not None:
        return {"error": err}
    names = [r.strip() for r in (rules or "").split(",") if r.strip()] or [
        n for n, rule in RULES.items() if getattr(rule, "applies", lambda _config: True)(config)
    ]
    names = list(dict.fromkeys(names))
    unknown = [n for n in names if n not in RULES]
    if unknown:
        return {"error": f"unknown rules {unknown}; supported rules: {sorted(RULES)}"}
    g = engine.get_graph(config)
    found = {name: RULES[name](g, config) for name in names}
    try:
        lists, meta, used = page_lists(found, offset, json.dumps, max(0, max_tokens))
    except ValueError as exc:
        return {"error": str(exc)}
    result: dict = {
        "rules": {
            name: {
                "count": len(lists[name]),
                "total": len(found[name]),
                "findings": lists[name],
            }
            for name in names
        },
        **meta,
    }
    if offset == 0 and (hints := {n: RULE_HINTS[n] for n in names if n in RULE_HINTS}):
        result["hints"] = hints
    if budget := paging_budget(
        max_tokens,
        used,
        sum(len(items) for items in found.values()),
        meta,
        "rules are paged as one stream in order; totals are complete, follow next_offset or raise max_tokens",
    ):
        result["budget"] = budget
    return result


async def graph_anomalies(
    config: Config, rules: str = "", max_tokens: int = DEFAULT_MAX_TOKENS, offset: int = 0
) -> dict:
    """Run anomaly rules (comma-separated names, empty for all) and list their findings.

    Findings of all rules are paged as one stream in rule order; `offset` indexes it.
    """
    return clean(await asyncio.to_thread(_anomalies, config, rules, max_tokens, offset))
