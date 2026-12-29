"""File-to-file C# edges from using directives, base lists and constructor injection.

Type names are resolved through CsIndex.resolve, which other extractors reuse. Known limits:
the constructor scan covers constructors written with an access modifier only (static
constructors take no dependencies), and record primary-constructor parameters are labelled
`injects X` although they are data members.

When the `roslyn` extractor ran, these edges are only its fallback (see `_fallback_edges`).
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from ddocgraph.extractors.base import ExtractionResult
from ddocgraph.csharp_text import DECLARATION, split_type_name
from ddocgraph.models import Constraint, Edge, EdgeType, SourceKind, file_id

if TYPE_CHECKING:
    from ddocgraph.context import BuildContext, CsIndex

USING = re.compile(
    r"^[ \t]*(?:global[ \t]+)?using[ \t]+"
    r"(?:(?P<static>static)[ \t]+|(?P<alias>[A-Za-z_]\w*)[ \t]*=[ \t]*)?"
    r"(?:global::)?(?P<target>[\w.]+)(?:[ \t]*<[^;\n]*>)?[ \t]*;",
    re.MULTILINE,
)
_NAMESPACE_NAME = re.compile(r"\bnamespace\s+[\w.]+")
_IDENT = re.compile(r"[A-Za-z_]\w*")
_PARAM_MODIFIERS = frozenset({"this", "ref", "in", "out", "params", "readonly", "scoped"})
_CLOSERS = {"(": ")", "<": ">", "[": "]"}


def skip_balanced(text: str, start: int) -> int:
    """Index just after the bracket matching the one at `start` (end of text when unmatched)."""
    opener = text[start]
    closer = _CLOSERS[opener]
    depth = 0
    for i in range(start, len(text)):
        if text[i] == opener:
            depth += 1
        elif text[i] == closer:
            depth -= 1
            if depth == 0:
                return i + 1
    return len(text)


def skip_space(text: str, i: int) -> int:
    while i < len(text) and text[i].isspace():
        i += 1
    return i


def scan_header(text: str, pos: int) -> tuple[str | None, str | None]:
    """Primary-constructor parameters and base list of the type whose name ends at `pos`."""
    i = skip_space(text, pos)
    if i < len(text) and text[i] == "<":
        i = skip_space(text, skip_balanced(text, i))
    params = None
    if i < len(text) and text[i] == "(":
        end = skip_balanced(text, i)
        params = text[i + 1 : end - 1]
        i = skip_space(text, end)
    base = None
    if i < len(text) and text[i] == ":":
        start = i + 1
        i = start
        while i < len(text):
            ch = text[i]
            if ch in "{;":
                break
            if ch in _CLOSERS:
                i = skip_balanced(text, i)
                continue
            if text.startswith("where", i) and not text[i - 1].isalnum() and not text[
                i + 5 : i + 6
            ].isalnum():
                break
            i += 1
        base = text[start:i]
    return params, base


def split_top_level(text: str) -> list[str]:
    parts, depth, start = [], 0, 0
    for i, ch in enumerate(text):
        if ch in "(<[":
            depth += 1
        elif ch in ")>]":
            depth = max(0, depth - 1)
        elif ch == "," and depth == 0:
            parts.append(text[start:i])
            start = i + 1
    parts.append(text[start:])
    return [p.strip() for p in parts if p.strip()]


def _param_types(params: str) -> list[str]:
    """Type text of each parameter, qualifier kept: `[X] App.Repo<T>? r = null` -> `App.Repo<T>?`."""
    names = []
    for param in split_top_level(params):
        param = re.sub(r"^\s*(?:\[[^\]]*\]\s*)+", "", param)
        param = param.split("=", 1)[0].strip()
        words = param.rsplit(None, 1)
        if len(words) < 2:
            continue
        type_text = " ".join(w for w in words[0].split() if w not in _PARAM_MODIFIERS)
        if split_type_name(type_text)[1]:
            names.append(type_text)
    return names


def _prefix_match(namespace: str, prefixes: list[str]) -> bool:
    return any(namespace == p or namespace.startswith(p + ".") for p in prefixes)


def self_and_parents(namespace: str) -> list[str]:
    parts = namespace.split(".")
    return [".".join(parts[:i]) for i in range(len(parts), 0, -1)]


def file_scope(ctx: BuildContext, path: str) -> tuple[set[str], dict[str, str]]:
    """`(imported, aliases)` of a C# file, as `CsIndex.resolve` takes them.

    `imported` holds the namespaces visible to the file: plain using directives plus its own
    namespaces and their parents. `aliases` maps a using-alias name to its dotted target. Static
    usings name a type, not a namespace, so they are in neither.
    """
    imported: set[str] = set()
    aliases: dict[str, str] = {}
    for m in USING.finditer(ctx.cs_text(path)):
        if m.group("alias"):
            aliases[m.group("alias")] = m.group("target")
        elif not m.group("static"):
            imported.add(m.group("target"))
    for namespace in ctx.cs_index().file_namespaces.get(file_id(path), ()):
        imported.update(self_and_parents(namespace))
    return imported, aliases


def _fallback_edges(ctx: BuildContext, edges: list[Edge], result: ExtractionResult) -> list[Edge]:
    """The edges the compiler has no answer for; kept and dropped ones are counted.

    A source no project compiles keeps all of them. A compiled one keeps an edge only when the
    target declares a type, or attribute in short form, of a name unresolved in the source.
    """
    export = ctx.roslyn
    unresolved: dict[str, set[str]] = {}  # source file node id -> names
    for record in export.unresolved:
        names = unresolved.setdefault(file_id(record.file), set())
        names.update((record.name, record.name + "Attribute"))
    compiled = {file_id(path) for path in export.files}
    file_types = ctx.cs_index().file_types
    kept = []
    for edge in edges:
        sample = f"{edge.source_id.removeprefix('file:')} -> {edge.target_id.removeprefix('file:')}"
        if edge.source_id not in compiled or not unresolved.get(edge.source_id, set()).isdisjoint(
            file_types.get(edge.target_id, ())
        ):
            kept.append(edge)
            result.bump("text_edges_kept", sample)
        else:
            result.bump("text_edges_dropped", sample)
    return kept


def extract(ctx: BuildContext) -> ExtractionResult:
    result = ExtractionResult()
    index: CsIndex = ctx.cs_index()
    prefixes = ctx.config.dotnet.namespace_prefixes
    edges: dict[tuple[str, str, str, str], Edge] = {}

    def link(source: str, target: str, kind: SourceKind, confidence, constraint, label) -> None:
        if source == target:
            return
        edge = Edge(
            source_id=source,
            target_id=target,
            type=EdgeType.DEPENDS_ON,
            source_kind=kind,
            confidence=confidence,
            constraint=constraint,
            label=label,
        )
        edges.setdefault(edge.key, edge)

    for entry in ctx.files_with_suffix(".cs"):
        source = file_id(entry.path)
        stripped = ctx.cs_text(entry.path)
        imported, aliases = file_scope(ctx, entry.path)
        usings: list[str] = []
        type_directives: list[tuple[str, str]] = []  # (target, label) of alias-to-type and static
        for m in USING.finditer(stripped):
            target = m.group("target")
            if m.group("alias"):
                if target in index.namespaces:
                    usings.append(target)  # alias of a namespace: its types are named through it
                else:
                    type_directives.append((target, f"using {m.group('alias')} = {target}"))
            elif m.group("static"):
                type_directives.append((target, f"using static {target}"))
            else:
                usings.append(target)
        usings = list(dict.fromkeys(usings))
        implicit = list(
            dict.fromkeys(p for ns in index.file_namespaces.get(source, ()) for p in self_and_parents(ns))
        )
        counted = [n for n in usings if _prefix_match(n, prefixes)]
        linkable = list(dict.fromkeys(counted + implicit))

        # 1. using / same-namespace edges: a type of the namespace's files is named in the source,
        # directly or in its attribute short form (`[Foo]` names `FooAttribute`).
        body = _NAMESPACE_NAME.sub("namespace", USING.sub("", stripped))
        matched_namespaces: set[str] = set()
        if linkable:
            link_set = set(linkable)
            for token in set(_IDENT.findall(body)):
                for target in (*index.types.get(token, ()), *index.types.get(token + "Attribute", ())):
                    if target == source:
                        continue
                    hit = index.file_namespaces.get(target, set()) & link_set
                    if not hit:
                        continue
                    matched_namespaces |= hit
                    label = next(n for n in linkable if n in hit)
                    link(source, target, SourceKind.CS_USING, 0.9, Constraint.MUST, f"using {label}")
        for namespace in counted:
            if namespace in matched_namespaces:
                continue
            key = "using_namespace_not_indexed" if namespace not in index.namespaces else "using_no_type_matched"
            result.bump(key, f"{entry.path}: using {namespace}")
        for target_text, label in type_directives:
            if not _prefix_match(target_text, prefixes):
                continue
            targets, _ = index.resolve(target_text, source, imported)
            if not targets:
                result.bump("using_alias_unresolved", f"{entry.path}: {label}")
            for target in targets:
                link(source, target, SourceKind.CS_USING, 0.9, Constraint.MUST, label)

        reported: set[str] = set()

        def resolve(type_text: str, _source=source, _path=entry.path, _imported=imported,
                    _aliases=aliases, _reported=reported) -> list[str]:
            targets, reason = index.resolve(type_text, _source, _imported, _aliases)
            name = split_type_name(type_text)[1]
            if reason and name not in _reported:
                _reported.add(name)
                result.bump(reason, f"{_path}: {name}")
            return targets

        # 2. base lists and 3. constructor parameters of every declared type.
        for match in DECLARATION.finditer(stripped):
            name = match.group(1)
            if name not in index.file_types.get(source, ()):
                continue
            params, base = scan_header(stripped, match.end())
            for item in split_top_level(base or ""):
                base_name = split_type_name(item)[1]
                if not base_name:
                    continue
                interface = re.fullmatch(r"I[A-Z]\w*", base_name) is not None
                verb = "implements" if interface else "inherits"
                for target in resolve(item):
                    link(source, target, SourceKind.CS_INHERIT, 0.9, Constraint.MUST, f"{verb} {base_name}")
            ctor_params = [params] if params is not None else []
            # Constructors written with an access modifier only; static constructors inject nothing.
            for ctor in re.finditer(
                rf"\b(?:public|internal|protected|private)\s+{re.escape(name)}\s*\(", stripped
            ):
                end = skip_balanced(stripped, ctor.end() - 1)
                ctor_params.append(stripped[ctor.end() : end - 1])
            for param_text in ctor_params:
                for type_text in _param_types(param_text):
                    type_name = split_type_name(type_text)[1]
                    for target in resolve(type_text):
                        link(source, target, SourceKind.CS_DI, 0.85, Constraint.SHOULD, f"injects {type_name}")

    found = list(edges.values())
    result.edges.extend(found if ctx.roslyn is None else _fallback_edges(ctx, found, result))
    return result
