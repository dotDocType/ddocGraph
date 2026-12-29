"""Which nodes of the graph are on the map, and the group each one belongs to."""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable

import networkx as nx

from ddocgraph.engine import ALL_TIERS, dependency_edges
from ddocgraph.models import NodeType

MAX_GROUPS = 150
MAX_FILES = 1000


class TooManyFiles(ValueError):
    """A selection above `MAX_FILES`."""

    def __init__(self, files: int, limit: int) -> None:
        super().__init__(f"The selection has {files} files and the map shows at most {limit}.")
        self.files = files
        self.limit = limit


def _parent(path: str) -> str:
    return path.rpartition("/")[0]


def split_folders(paths: Iterable[str], limit: int = MAX_GROUPS) -> dict[str, str]:
    """Group id per path: the largest folder is split again and again while `limit` allows it.

    A folder that is split keeps a group `<folder>/*` for the files directly in it; `*` is the root.
    A folder with too many subfolders is split in part: the largest ones get a group each, and
    `<folder>/**` holds the rest.
    """
    paths = list(paths)
    direct = Counter(_parent(path) for path in paths)
    total: Counter[str] = Counter()
    children: defaultdict[str, set[str]] = defaultdict(set)
    for folder, count in direct.items():
        total[folder] += count
        while folder:
            parent = _parent(folder)
            children[parent].add(folder)
            total[parent] += count
            folder = parent

    leaves, own = {""}, set()  # current groups; split folders that keep a group for their direct files
    while True:
        for folder in sorted(leaves, key=lambda f: (-total[f], f)):
            if folder in own or not children[folder]:
                continue
            if len(leaves) - 1 + len(children[folder]) + bool(direct[folder]) > limit:
                continue
            leaves |= children[folder]
            if direct[folder]:
                own.add(folder)
            else:
                leaves.discard(folder)
            break
        else:
            break
    unsplit = [folder for folder in leaves if folder not in own and children[folder]]
    room = limit - len(leaves)
    rest = min(unsplit, key=lambda f: (-total[f], f)) if unsplit and room > 0 else None
    if rest is not None:
        leaves |= set(sorted(children[rest], key=lambda f: (-total[f], f))[:room])

    def group(path: str) -> str:
        folder = _parent(path)
        if folder in own:
            return f"{folder}/*" if folder else "*"
        while folder not in leaves:
            folder = _parent(folder)
        if folder == rest:
            return f"{folder}/**" if folder else "**"
        return folder or "*"

    return {path: group(path) for path in paths}


def _linked(g: nx.DiGraph, groups: dict[str, str]) -> set[str]:
    """Nodes with a dependency edge to a node of another group."""
    found: set[str] = set()
    for source in groups:
        for target in g.successors(source):
            if target in groups and groups[target] != groups[source]:
                if dependency_edges(g.edges[source, target], set(ALL_TIERS)):
                    found |= {source, target}
    return found


def group_nodes(
    g: nx.DiGraph, grain: str, *, tests: bool, within: str | None = None, scope: tuple[str, ...] = ()
) -> dict[str, str]:
    """Node id to group id, for the nodes that are on the map.

    `file` needs one or two groups of the `within` grain as `scope`; with two, only the files that
    link them are kept. Raises ValueError on a bad combination.
    """
    if grain == "file":
        if within not in ("module", "folder") or not 1 <= len(scope) <= 2:
            raise ValueError("grain 'file' needs within=module or within=folder, and one or two scope groups")
        outer = group_nodes(g, within, tests=tests)
        unknown = sorted(set(scope) - set(outer.values()))
        if unknown:
            raise ValueError(f"unknown scope: {', '.join(unknown)}")
        inside = {node: group for node, group in outer.items() if group in scope}
        if len(set(scope)) == 2:
            linked = _linked(g, inside)
            inside = {node: group for node, group in inside.items() if node in linked}
        if len(inside) > MAX_FILES:
            raise TooManyFiles(len(inside), MAX_FILES)
        table = str(NodeType.DB_TABLE)
        return {
            node: f"db:{g.nodes[node]['path']}" if g.nodes[node]["type"] == table else g.nodes[node]["path"]
            for node in inside
        }

    if grain not in ("module", "folder"):
        raise ValueError(f"unknown grain '{grain}'; use module, folder or file")
    if within is not None or scope:
        raise ValueError(f"within and scope belong to grain 'file', not to '{grain}'")
    code = {str(NodeType.CODE_FILE)} | ({str(NodeType.TEST_FILE)} if tests else set())
    files = {node: data for node, data in g.nodes(data=True) if data["type"] in code}
    if grain == "module":
        groups = {node: data["module"] for node, data in files.items()}
    else:
        folders = split_folders(data["path"] for data in files.values())
        groups = {node: folders[data["path"]] for node, data in files.items()}
    for node, data in g.nodes(data=True):
        if data["type"] == NodeType.DB_TABLE:
            groups[node] = f"db:{data['module']}"
    return groups
