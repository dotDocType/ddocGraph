"""Container for extractor output."""

from __future__ import annotations

from dataclasses import dataclass, field

from ddocgraph.models import Edge, Node

SAMPLE_CAP = 5


@dataclass
class ExtractionResult:
    nodes: list[Node] = field(default_factory=list)
    edges: list[Edge] = field(default_factory=list)
    counters: dict[str, int] = field(default_factory=dict)
    samples: dict[str, list[str]] = field(default_factory=dict)
    # Lets an edge-phase extractor tag a node it does not own.
    node_roles: dict[str, set[str]] = field(default_factory=dict)
    node_metadata: dict[str, dict] = field(default_factory=dict)

    def add_node(self, node: Node) -> None:
        self.nodes.append(node)

    def add_edge(self, edge: Edge) -> None:
        self.edges.append(edge)

    def bump(self, key: str, sample: str | None = None) -> None:
        self.counters[key] = self.counters.get(key, 0) + 1
        if sample is not None:
            bucket = self.samples.setdefault(key, [])
            if len(bucket) < SAMPLE_CAP:
                bucket.append(sample)
