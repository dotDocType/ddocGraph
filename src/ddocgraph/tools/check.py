"""graph_check tool."""

from __future__ import annotations

import asyncio
import json

from ddocgraph.budget import DEFAULT_MAX_TOKENS, offset_error, page_lists, paging_budget
from ddocgraph.config import Config
from ddocgraph.pipeline import check_staleness
from ddocgraph.sanitize import clean

_LISTS = ("added", "removed", "changed")


def _check(config: Config, max_tokens: int, offset: int) -> dict:
    if (err := offset_error(offset)) is not None:
        return {"error": err}
    report = check_staleness(config)
    report["counts"] = {key: len(report[key]) for key in _LISTS}
    total = sum(report["counts"].values())
    try:
        lists, meta, used = page_lists(
            {key: report[key] for key in _LISTS}, offset, json.dumps, max(0, max_tokens)
        )
    except ValueError as exc:
        return {"error": str(exc)}
    report.update(lists)
    report.update(meta)
    if budget := paging_budget(
        max_tokens, used, total, meta, "counts are complete; follow next_offset or raise max_tokens"
    ):
        report["budget"] = budget
    return report


async def graph_check(
    config: Config, max_tokens: int = DEFAULT_MAX_TOKENS, offset: int = 0
) -> dict:
    """Report whether the live graph is stale relative to the files and the config.

    The added, removed and changed path lists are paged as one stream in that order: `offset`
    indexes it, `next_offset` continues it; `counts` is always complete (0 max_tokens means unbounded).
    """
    return clean(await asyncio.to_thread(_check, config, max_tokens, offset))
