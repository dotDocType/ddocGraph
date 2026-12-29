"""Shared token-budget helper."""

from __future__ import annotations


# Default output budget for tools whose result grows with the graph; 0 means unbounded.
DEFAULT_MAX_TOKENS = 4000


def estimate_tokens(text: str) -> int:
    """Rough GPT-style estimate: ~4 chars per token."""
    return max(1, len(text) // 4)


def truncate_list(
    items: list[dict],
    formatter,
    max_tokens: int,
) -> tuple[list[dict], int, int]:
    """Truncate list so the formatted payload fits under max_tokens.

    Already-sorted input is preserved; truncation drops from the tail (lowest impact).
    Returns (kept_items, token_count, dropped_count).
    """
    kept: list[dict] = []
    used = 0
    for item in items:
        cost = estimate_tokens(formatter(item))
        if used + cost > max_tokens:
            break
        kept.append(item)
        used += cost
    return kept, used, len(items) - len(kept)


def offset_error(offset: int) -> str | None:
    return f"offset must be >= 0, got {offset}" if offset < 0 else None


def page(
    items: list,
    offset: int,
    formatter,
    max_tokens: int,
) -> tuple[list, dict, int]:
    """One page of an already totally ordered list, starting at `offset`.

    Returns (kept, meta, estimated_tokens); meta carries offset, returned, has_more and next_offset.
    Raises ValueError for a negative offset, or when max_tokens > 0 and the item at `offset`
    alone exceeds it (an empty page would not advance the walk).
    """
    if (err := offset_error(offset)) is not None:
        raise ValueError(err)
    rest = items[offset:]
    if max_tokens > 0:
        kept, used, _ = truncate_list(rest, formatter, max_tokens)
        if rest and not kept:
            cost = estimate_tokens(formatter(rest[0]))
            raise ValueError(
                f"the item at offset {offset} alone needs ~{cost} tokens, over max_tokens={max_tokens}; "
                "raise max_tokens"
            )
    else:
        kept, used = rest, sum(estimate_tokens(formatter(i)) for i in rest)
    has_more = offset + len(kept) < len(items)
    meta = {
        "offset": offset,
        "returned": len(kept),
        "has_more": has_more,
        "next_offset": offset + len(kept) if has_more else None,
    }
    return kept, meta, used


def page_lists(
    lists: dict[str, list],
    offset: int,
    formatter,
    max_tokens: int,
) -> tuple[dict[str, list], dict, int]:
    """Page several lists as one stream (their dict order); items stay under their own keys."""
    stream = [(key, item) for key, items in lists.items() for item in items]
    kept, meta, used = page(stream, offset, lambda pair: formatter(pair[1]), max_tokens)
    out: dict[str, list] = {key: [] for key in lists}
    for key, item in kept:
        out[key].append(item)
    return out, meta, used


def paging_budget(max_tokens: int, used: int, total: int, meta: dict, hint: str) -> dict | None:
    """The `budget` note of a page that stopped before the end of the stream."""
    if not meta["has_more"]:
        return None
    return {
        "max_tokens": max_tokens,
        "estimated_tokens": used,
        "dropped": total - meta["next_offset"],
        "hint": hint,
    }
