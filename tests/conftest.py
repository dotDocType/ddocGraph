import json
from pathlib import Path

from ddocgraph.config import Config, load_config


def _scalar(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return json.dumps(value)


def _emit(table: dict, prefix: str, out: list[str]) -> None:
    scalars = {k: v for k, v in table.items() if not isinstance(v, dict)}
    subs = {k: v for k, v in table.items() if isinstance(v, dict)}
    if prefix:
        out.append(f"[{prefix}]")
    for key, value in scalars.items():
        out.append(f"{key} = {_scalar(value)}")
    out.append("")
    for key, value in subs.items():
        _emit(value, f"{prefix}.{key}" if prefix else key, out)


def write_toml(path: Path, data: dict) -> Path:
    out: list[str] = []
    _emit(data, "", out)
    path.write_text("\n".join(out), encoding="utf-8", newline="\n")
    return path


def write_config(tmp_path: Path, root: Path, **section_overrides) -> Path:
    """Write a minimal valid config; an override replaces a whole section, None removes it."""
    data: dict = {
        "project": {"name": "demo", "root": str(root)},
        "storage": {"db_path": str(tmp_path / "demo.db")},
        "scan": {
            "include": ["**/*.cs"],
            "exclude": ["**/bin/**"],
            "test_globs": ["tests/**"],
            "respect_gitignore": False,
        },
        "extractors": {"enabled": ["files"]},
    }
    for name, value in section_overrides.items():
        if value is None:
            data.pop(name, None)
        else:
            data[name] = value
    return write_toml(tmp_path / "ddocgraph.toml", data)


def make_config(tmp_path: Path, root: Path, **section_overrides) -> Config:
    path = write_config(tmp_path, root, **section_overrides)
    return load_config(path, {})


def fnode(name: str, module: str = "m", type_=None):
    """A code-file node whose id is `file:<name>` and whose path is `<name>`."""
    from ddocgraph.models import Node, NodeType

    return Node(
        id=f"file:{name}", type=type_ or NodeType.CODE_FILE, path=name, name=name, module=module
    )


def fedge(source: str, target: str, kind=None, confidence: float = 1.0, constraint=None, type_=None):
    from ddocgraph.models import Constraint, Edge, EdgeType, SourceKind

    return Edge(
        f"file:{source}",
        f"file:{target}",
        type_ or EdgeType.DEPENDS_ON,
        kind or SourceKind.CS_USING,
        confidence=confidence,
        constraint=constraint or Constraint.SHOULD,
    )


def serve_graph(monkeypatch, tmp_path, nodes, edges) -> Config:
    """A config whose tools see a graph built from rows; no DB is read."""
    from ddocgraph import engine

    graph = engine.load_from_rows(nodes, edges)
    monkeypatch.setattr(engine, "get_graph", lambda config: graph)
    return make_config(tmp_path, tmp_path)
