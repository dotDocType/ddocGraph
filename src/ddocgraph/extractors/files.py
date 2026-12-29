"""One node per inventoried file."""

from __future__ import annotations

from pathlib import PurePosixPath
from typing import TYPE_CHECKING

from ddocgraph.extractors.base import ExtractionResult
from ddocgraph.models import Node, NodeType, file_id

if TYPE_CHECKING:
    from ddocgraph.context import BuildContext

_SUMMARY_CHARS = 400

# Suffix to node type is a property of file formats, not of a project.
_TYPE_BY_SUFFIX = {
    ".md": NodeType.DOC_FILE,
    ".mdx": NodeType.DOC_FILE,
    ".txt": NodeType.DOC_FILE,
    ".json": NodeType.CONFIG_FILE,
    ".yml": NodeType.CONFIG_FILE,
    ".yaml": NodeType.CONFIG_FILE,
    ".toml": NodeType.CONFIG_FILE,
    ".xml": NodeType.CONFIG_FILE,
    ".config": NodeType.CONFIG_FILE,
    ".props": NodeType.CONFIG_FILE,
}


def extract(ctx: BuildContext) -> ExtractionResult:
    result = ExtractionResult()
    for entry in ctx.files:
        pure = PurePosixPath(entry.path)
        suffix_type = _TYPE_BY_SUFFIX.get(pure.suffix.lower(), NodeType.CODE_FILE)
        node_type = NodeType.TEST_FILE if entry.is_test else suffix_type
        # Config formats often hold secrets: never store (or later embed) their content.
        if suffix_type == NodeType.CONFIG_FILE:
            summary = ""
        else:
            summary = " ".join(ctx.text(entry.path).split())[:_SUMMARY_CHARS]
        result.add_node(
            Node(
                id=file_id(entry.path),
                type=node_type,
                path=entry.path,
                name=pure.stem,
                module=entry.module,
                summary=summary,
                metadata={"ext": pure.suffix},
            )
        )
    return result
