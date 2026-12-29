"""Layers, cycles and the computed order of the groups."""

from __future__ import annotations

from typing import NamedTuple

import networkx as nx


class Order(NamedTuple):
    ids: list[str]
    layer: dict[str, int]  # longest way down to a group that uses nothing; 0 is the bottom
    cycle: dict[str, int]  # index in `cycles`, only for members of a cycle
    cycles: list[int]  # sizes, largest first


def _arrange(h: nx.DiGraph) -> list[str]:
    """Order of one cycle with little weight against it (heuristic of Eades, Lin and Smyth)."""
    h, head, tail = h.copy(), [], []
    while h:
        changed = True
        while changed:
            changed = False
            for n in sorted(h):
                if h.out_degree(n) == 0:
                    tail.append(n)
                elif h.in_degree(n) == 0:
                    head.append(n)
                else:
                    continue
                h.remove_node(n)
                changed = True
        if h:
            n = max(sorted(h), key=lambda n: h.out_degree(n, "weight") - h.in_degree(n, "weight"))
            head.append(n)
            h.remove_node(n)
    return head + tail[::-1]


def order_groups(h: nx.DiGraph) -> Order:
    """Users before what they use. Every edge of `h` has a `weight`; only edges inside a cycle go against it."""
    dag = nx.condensation(h)
    depth: dict[int, int] = {}
    for c in reversed(list(nx.topological_sort(dag))):
        depth[c] = max((depth[s] + 1 for s in dag.successors(c)), default=0)
    members = {c: sorted(dag.nodes[c]["members"]) for c in dag}

    ids: list[str] = []
    for c in sorted(dag, key=lambda c: (-depth[c], members[c][0])):
        ids += _arrange(h.subgraph(members[c]))
    loops = sorted((m for m in members.values() if len(m) > 1), key=lambda m: (-len(m), m[0]))
    return Order(
        ids=ids,
        layer={n: depth[c] for c in dag for n in members[c]},
        cycle={n: i for i, loop in enumerate(loops) for n in loop},
        cycles=[len(loop) for loop in loops],
    )
