import random

import networkx as nx

from ddocgraph.view.order import order_groups


def graph(*edges):  # (source, target, weight)
    h = nx.DiGraph()
    h.add_weighted_edges_from(edges)
    return h


def against(h, order):
    at = {n: i for i, n in enumerate(order.ids)}
    return {(u, v) for u, v in h.edges if at[u] > at[v]}


def test_layers_count_from_the_bottom():
    order = order_groups(graph(("web", "app", 1), ("app", "core", 1), ("web", "core", 1)))
    assert order.ids == ["web", "app", "core"]
    assert order.layer == {"web": 2, "app": 1, "core": 0}
    assert order.cycle == {} and order.cycles == []


def test_the_light_link_of_a_cycle_goes_against_the_order():
    h = graph(("web", "app", 5), ("app", "core", 9), ("core", "app", 1))
    order = order_groups(h)
    assert against(h, order) == {("core", "app")}
    assert order.cycle == {"app": 0, "core": 0} and order.cycles == [2]


def test_only_links_inside_a_cycle_go_against_the_order():
    rng = random.Random(7)
    for _ in range(50):
        names = [f"n{i}" for i in range(20)]
        h = graph(*((*rng.sample(names, 2), rng.randint(1, 9)) for _ in range(45)))
        order = order_groups(h)
        assert sorted(order.ids) == sorted(h)
        assert all(order.cycle.get(u, -1) == order.cycle.get(v, -2) for u, v in against(h, order))


def test_the_order_does_not_depend_on_insertion_order():
    edges = [("a", "b", 1), ("b", "c", 1), ("c", "a", 1), ("x", "y", 1), ("y", "x", 1)]
    assert order_groups(graph(*edges)) == order_groups(graph(*reversed(edges)))


def test_no_groups_give_an_empty_order():
    assert order_groups(nx.DiGraph()) == ([], {}, {}, [])
