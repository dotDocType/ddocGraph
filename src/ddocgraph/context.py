"""Shared state handed to every extractor during one build."""

from __future__ import annotations

import threading
from dataclasses import dataclass, field

from ddocgraph.config import Config
from ddocgraph.csharp_text import (
    declared_namespaces,
    declared_type_names,
    sanitize,
    split_type_name,
)
from ddocgraph.extractors.base import ExtractionResult
from ddocgraph.models import Edge, FileEntry, Node, file_id
from ddocgraph.roslyn_export import RoslynExport


@dataclass
class CsIndex:
    types: dict[str, list[str]] = field(default_factory=dict)  # simple name -> file node ids
    namespaces: dict[str, list[str]] = field(default_factory=dict)  # namespace -> file node ids
    file_namespace: dict[str, str] = field(default_factory=dict)  # file node id -> first namespace
    file_types: dict[str, list[str]] = field(default_factory=dict)  # file node id -> type names
    file_namespaces: dict[str, set[str]] = field(default_factory=dict)  # file node id -> namespaces

    @staticmethod
    def _expand_alias(type_text: str, aliases: dict[str, str]) -> tuple[str | None, str | None]:
        """`(qualifier, name)` of a type reference, a using-alias in either position replaced by its target."""
        qualifier, name = split_type_name(type_text)
        if name is None:
            return None, None
        if qualifier is None and name in aliases:
            return split_type_name(aliases[name])
        if qualifier is not None:
            first, _, rest = qualifier.partition(".")
            if first in aliases:
                qualifier = f"{aliases[first]}.{rest}" if rest else aliases[first]
        return qualifier, name

    @staticmethod
    def _scopes(qualifier: str | None, imported: set[str]) -> set[str]:
        """Namespaces in which a type written with `qualifier` can be declared, seen from `imported`."""
        if qualifier is None:
            return imported | {""}
        return {qualifier} | {f"{n}.{qualifier}" for n in imported}

    def visible_namespaces(
        self, type_text: str, target: str, imported: set[str], aliases: dict[str, str] | None = None
    ) -> set[str]:
        """Namespaces of file node `target` that the reference `type_text` can mean (see `resolve`)."""
        qualifier, name = self._expand_alias(type_text, aliases or {})
        if name is None:
            return set()
        return (self.file_namespaces.get(target) or {""}) & self._scopes(qualifier, imported)

    def resolve(
        self,
        type_text: str,
        source: str,
        imported: set[str],
        aliases: dict[str, str] | None = None,
    ) -> tuple[list[str], str | None]:
        """Files declaring the type that `type_text` names, as seen from file node `source`.

        `imported` holds the namespaces visible to `source` (using directives plus its own
        namespaces and their parents); `aliases` maps a using-alias name to its dotted target.
        A candidate is kept only when its namespace is visible, or equals the written qualifier
        (absolute, or relative to a visible namespace). Kept candidates that share one namespace
        are one logical type (partial parts, generic-arity siblings) and are all returned.
        Returns (targets, reason): reason is "type_ambiguous" when candidates in different
        namespaces remain or several unrelated ones are all invisible, "type_not_imported" when
        the only candidate is invisible, None otherwise (including types not declared in the repo).
        """
        qualifier, name = self._expand_alias(type_text, aliases or {})
        if name is None:
            return [], None
        candidates = self.types.get(name, [])
        if not candidates:
            return [], None
        if source in candidates:
            return [source], None
        scopes = self._scopes(qualifier, imported)
        hits = {c: (self.file_namespaces.get(c) or {""}) & scopes for c in candidates}
        kept = [c for c in candidates if hits[c]]
        if not kept:
            return [], "type_ambiguous" if len(candidates) > 1 else "type_not_imported"
        if len({frozenset(hits[c]) for c in kept}) > 1:
            return [], "type_ambiguous"
        return kept, None


class BuildContext:
    def __init__(
        self,
        config: Config,
        files: list[FileEntry],
        cancelled: threading.Event | None = None,
    ) -> None:
        self.cancelled = cancelled  # set when the caller gave up on the build
        self.config = config
        self.files = files
        self.nodes: dict[str, Node] = {}
        self.edges: list[Edge] = []
        self.counters: dict[str, dict[str, int]] = {}
        self.samples: dict[str, dict[str, list[str]]] = {}
        self._by_path = {f.path: f for f in files}
        self._texts: dict[str, str] = {}
        self._cs_index: CsIndex | None = None
        self._cs_views: dict[str, tuple[str, str]] = {}
        self.handler_map: dict[str, list[str]] | None = None  # set by messaging.build_handler_map
        self.roslyn: RoslynExport | None = None  # set by the roslyn extractor

    def text(self, path: str) -> str:
        """File content decoded as UTF-8 without BOM; undecodable bytes become U+FFFD."""
        cached = self._texts.get(path)
        if cached is None:
            data = self._by_path[path].abs_path.read_bytes()
            cached = data.decode("utf-8-sig", errors="replace")
            self._texts[path] = cached
        return cached

    def cs_views(self, path: str) -> tuple[str, str]:
        """`(no_comments, code_only)` of a C# file from `sanitize`, computed once per build."""
        cached = self._cs_views.get(path)
        if cached is None:
            cached = self._cs_views[path] = sanitize(self.text(path))
        return cached

    def cs_text(self, path: str) -> str:
        """File content with C# comments blanked (offsets and newlines preserved)."""
        return self.cs_views(path)[0]

    def cs_index(self) -> CsIndex:
        """Type and namespace declarations of every inventoried .cs file, built once."""
        if self._cs_index is None:
            index = CsIndex()
            for entry in self.files_with_suffix(".cs"):
                node_id = file_id(entry.path)
                stripped = self.cs_text(entry.path)
                names = declared_type_names(stripped)
                index.file_types[node_id] = names
                for name in names:
                    index.types.setdefault(name, []).append(node_id)
                for ns in declared_namespaces(self.cs_views(entry.path)[1]):
                    index.namespaces.setdefault(ns, []).append(node_id)
                    index.file_namespace.setdefault(node_id, ns)
                    index.file_namespaces.setdefault(node_id, set()).add(ns)
            self._cs_index = index
        return self._cs_index

    def files_with_suffix(self, *suffixes: str, include_tests: bool = True) -> list[FileEntry]:
        wanted = tuple(s.lower() for s in suffixes)
        return [
            f
            for f in self.files
            if f.path.lower().endswith(wanted) and (include_tests or not f.is_test)
        ]

    def has_file(self, path: str) -> bool:
        """True when `path` (repo-relative, `/`-separated) is in the inventory."""
        return path in self._by_path

    def has_node(self, node_id: str) -> bool:
        return node_id in self.nodes

    def add_result(self, name: str, result: ExtractionResult) -> None:
        """Merge one extractor's output; the first node with an id wins and duplicates are counted."""
        for node in result.nodes:
            if node.id in self.nodes:
                result.bump("nodes_duplicate_id", node.id)
            else:
                self.nodes[node.id] = node
        for node_id, roles in result.node_roles.items():
            node = self.nodes.get(node_id)
            if node is None:
                result.bump("node_tag_unknown_node", node_id)
                continue
            merged = set(node.metadata.get("roles", [])) | roles
            node.metadata["roles"] = sorted(merged)
        for node_id, extra in result.node_metadata.items():
            node = self.nodes.get(node_id)
            if node is None:
                result.bump("node_tag_unknown_node", node_id)
                continue
            node.metadata.update(extra)
        self.edges.extend(result.edges)
        self.counters[name] = dict(result.counters)
        self.samples[name] = {k: list(v) for k, v in result.samples.items()}
