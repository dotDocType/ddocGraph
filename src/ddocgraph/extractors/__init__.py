"""Extractor registry; each slice adds its entries in execution order (node producers first)."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from ddocgraph.extractors import csharp_refs, dotnet_projects, ef6_tables, files, git_cochange, js_imports, messaging, raw_sql, roslyn, routes
from ddocgraph.extractors.base import ExtractionResult

if TYPE_CHECKING:
    from ddocgraph.context import BuildContext

REGISTRY: dict[str, Callable[[BuildContext], ExtractionResult]] = {
    "files": files.extract,
    "dotnet_projects": dotnet_projects.extract,
    "ef6_tables": ef6_tables.extract,
    "raw_sql": raw_sql.extract,
    "roslyn": roslyn.extract,
    "csharp_refs": csharp_refs.extract,
    "messaging": messaging.extract,
    "routes": routes.extract,
    "js_imports": js_imports.extract,
    "git_cochange": git_cochange.extract,
}
