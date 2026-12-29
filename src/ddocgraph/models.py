"""Node, edge and file-inventory models shared by every layer."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any


class NodeType(StrEnum):
    PROJECT = "project"
    CODE_FILE = "code_file"
    TEST_FILE = "test_file"
    DOC_FILE = "doc_file"
    CONFIG_FILE = "config_file"
    DB_TABLE = "db_table"


class EdgeType(StrEnum):
    DEPENDS_ON = "depends_on"
    MAPS_TO = "maps_to"
    CONFIGURES = "configures"
    READS = "reads"
    WRITES = "writes"
    CO_CHANGES_WITH = "co_changes_with"


class SourceKind(StrEnum):
    CSPROJ = "csproj"
    CS_USING = "cs_using"
    CS_INHERIT = "cs_inherit"
    CS_DI = "cs_di"
    ROUTE_DISPATCH = "route_dispatch"
    MESSAGE_DISPATCH = "message_dispatch"
    EF6_CONFIG = "ef6_config"
    EF6_CONVENTION = "ef6_convention"
    EF6_JOIN = "ef6_join"
    RAW_SQL = "raw_sql"
    JS_IMPORT = "js_import"
    GIT_COCHANGE = "git_cochange"
    ROSLYN_INHERIT = "roslyn_inherit"
    ROSLYN_DI = "roslyn_di"
    ROSLYN_REF = "roslyn_ref"


class Tier(StrEnum):
    EXTRACTED = "EXTRACTED"
    INFERRED = "INFERRED"
    AMBIGUOUS = "AMBIGUOUS"


class Constraint(StrEnum):
    MUST = "MUST"
    SHOULD = "SHOULD"
    MAY = "MAY"


_EXTRACTED_MIN_CONFIDENCE = 0.95
_EXTRACTED_KINDS = frozenset(
    {
        SourceKind.CSPROJ,
        SourceKind.EF6_CONFIG,
        SourceKind.ROSLYN_INHERIT,
        SourceKind.ROSLYN_DI,
        SourceKind.ROSLYN_REF,
    }
)


def file_id(path: str) -> str:
    return f"file:{path}"


def project_id(path: str) -> str:
    return f"project:{path}"


def table_id(schema: str, name: str) -> str:
    def clean(part: str) -> str:
        return part.strip().translate(str.maketrans("", "", "[]\"'`")).lower()

    return f"table:{clean(schema)}.{clean(name)}"


def derive_tier(source_kind: SourceKind, confidence: float) -> Tier:
    if source_kind == SourceKind.GIT_COCHANGE:
        return Tier.AMBIGUOUS
    if source_kind in _EXTRACTED_KINDS and confidence >= _EXTRACTED_MIN_CONFIDENCE:
        return Tier.EXTRACTED
    return Tier.INFERRED


@dataclass
class Node:
    id: str
    type: NodeType
    path: str
    name: str
    module: str
    summary: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class Edge:
    source_id: str
    target_id: str
    type: EdgeType
    source_kind: SourceKind
    confidence: float = 1.0
    constraint: Constraint = Constraint.SHOULD
    label: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)
    tier: Tier | None = None

    def __post_init__(self) -> None:
        if self.tier is None:
            self.tier = derive_tier(self.source_kind, self.confidence)

    @property
    def key(self) -> tuple[str, str, str, str]:
        return (self.source_id, self.target_id, str(self.type), str(self.source_kind))


@dataclass(frozen=True)
class FileEntry:
    path: str
    abs_path: Path
    size: int
    mtime_ns: int
    is_test: bool
    module: str
