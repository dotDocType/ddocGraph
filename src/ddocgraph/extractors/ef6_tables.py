"""EF6 fluent configuration to `db_table` nodes.

A configuration class is a type whose base list names a `db.ef6.config_base_types` entry with one
generic argument (the entity). Base lists are not followed transitively, so every intermediate
generic base must be listed in the config. A configuration is identified by (namespace, enclosing
types, name, generic arity); every `partial` declaration with that identity is part of it even
without a base list, and declarations that are not `partial` are never merged (each non-partial
configuration of one identity is processed alone and counted in `ef6_config_name_collision`). A part
whose base-list declaration is in a test file is not a configuration body: its calls are
`outside_config`. A `ToTable` call belongs to the innermost type around it, so a configuration
nested in another one owns its own calls. A `ToTable` name or schema is a string literal,
`nameof(X)`, a `const string` identifier, or `Type.CONST`. A bare identifier is read from the
enclosing type (all its partial parts), then each outer type; there is no file-wide fallback
(`const_not_found`). `Type.CONST` reads the const from the top-level `Type` (or `Outer.Type`) of a
namespace the reference can see, found through the type index. A schema may also be
`typeof(X).GetCustomAttribute<A>().Member`: the first argument of `[A(...)]` on `X`, where `A` is a
`db.ef6.schema_attributes` entry. A configuration without a main `ToTable` (one outside
`.Map(...)`), and a `DbSet<T>` field or property whose entity file has no configuration, take the
entity class name when `db.ef6.pluralize` is false.

Counters. Every `ToTable(` call in a `.cs` file bumps exactly one name counter:
- main call of a configuration: `ef6_totable_literal`, `ef6_totable_nameof`, `ef6_totable_const`;
- inside `.Map(...)`: `ef6_totable_split` (a `.Map` outside any `HasX(..).WithY(..)` chain),
  `ef6_totable_join` (`HasMany(..).WithMany(..)`: many-to-many join table), `ef6_totable_association`
  (any other `HasX(..).WithY(..)` chain: a table with no entity link) or `ef6_totable_derived`
  (`Map<D>`: the table belongs to `D`);
- `ef6_totable_unresolved` wins over all of the above when the name or schema cannot be read;
- outside every configuration body: `ef6_totable_outside_config`; in a test file: `ef6_totable_test_skipped`.
The schema source of a resolved call is counted apart: `ef6_schema_literal`, `ef6_schema_const`,
`ef6_schema_attribute`, `ef6_schema_nameof`.
Configurations: `ef6_configs_found`, `ef6_config_by_convention` (no main `ToTable`),
`ef6_config_generic_param` (the entity is a generic parameter: skipped),
`ef6_config_base_not_single_generic`, `ef6_config_name_collision` (non-partial configurations of one
identity), `ef6_test_file_skipped` (a configuration or `DbSet` declaration in a test file).
`DbSet<T>`: `ef6_dbset_without_config` (convention table), `ef6_dbset_generic_param`.
Entities and tables: `ef6_entity_ambiguous`, `ef6_entity_not_imported`, `ef6_entity_not_found`,
`ef6_join_entity_unresolved`, `ef6_table_duplicate`, `ef6_convention_pluralized_unsupported`.
`ef6_join_by_convention`: a `HasMany(..).WithMany(..)` chain in a non-test file with no `.Map(..)`.
No node: EF6 derives the table name from the order of the two association ends, which the text does
not show. The relationship may be mapped by name from its other side.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, NamedTuple

from ddocgraph.csharp_text import (
    DECLARATION,
    NOT_TYPE_NAMES,
    CallSite,
    call_sites,
    enclosing_type_open,
    innermost_type_open,
    line_of,
    namespace_at,
    read_string_literal,
    split_top_level_args,
    split_type_name,
)
from ddocgraph.extractors.base import ExtractionResult
from ddocgraph.extractors.csharp_refs import file_scope, scan_header, skip_balanced, skip_space, split_top_level
from ddocgraph.models import Constraint, Edge, EdgeType, Node, NodeType, SourceKind, file_id, table_id

if TYPE_CHECKING:
    from ddocgraph.context import BuildContext

_IDENT = r"[A-Za-z_]\w*"
_MAP = re.compile(r"(?<![\w])Map\s*(?:<\s*(?P<derived>[^;(){}]+?)\s*>\s*)?\(")
_HAS_RELATION = re.compile(r"(?<![\w])Has(?P<end>Many|Required|Optional)\s*(?:<[^;(){}]*>\s*)?\(")
_WITH_RELATION = re.compile(
    r"\s*\.\s*With(?P<end>Many|Required|Optional)(?:Principal|Dependent)?\s*(?:<[^;(){}]*>\s*)?\("
)
_CHAINED_MAP = re.compile(r"\s*\.\s*Map\s*[(<]")
_CHAINED_CALL = re.compile(rf"\s*\.\s*{_IDENT}\s*\(")
_DBSET = re.compile(rf"\b(?:I?DbSet)\s*<\s*([^<>;(){{}}]+?)\s*>\s+{_IDENT}\s*(?:\{{|;|=)")
_NAMEOF = re.compile(rf"nameof\s*\(\s*(?:{_IDENT}\s*\.\s*)*({_IDENT})\s*\)")
_IDENT_ONLY = re.compile(_IDENT)
_QUALIFIED = re.compile(rf"((?:{_IDENT}\s*\.\s*)*{_IDENT})\s*\.\s*({_IDENT})")  # `Type.CONST`
_NAMED_ARG = re.compile(rf"({_IDENT})\s*:(?!:)\s*")
_ATTRIBUTE_SCHEMA = re.compile(
    rf"typeof\s*\(\s*([^()]+?)\s*\)\s*\.\s*GetCustomAttribute\s*<\s*([^<>()]+?)\s*>\s*\(\s*\)"
    rf"(?:\s*[?!]*\s*\.\s*{_IDENT})+"
)
_LAMBDA_MEMBER = re.compile(rf"=>\s*{_IDENT}\s*\.\s*({_IDENT})$")
_ATTRIBUTE_ITEM = re.compile(rf"({_IDENT}(?:\s*\.\s*{_IDENT})*)\s*(\()?")
_NAMED_ATTRIBUTE_ARG = re.compile(rf"{_IDENT}\s*(?:=(?!=)|:(?!:))")
_DIRECTIVES = re.compile(r"(?:\s|#[^\n]*)*")
_TO_TABLE_PARAMS = ("tableName", "schemaName")
_MAX_CONST_DEPTH = 5


class _Value(NamedTuple):
    """A resolved string (`kind`: literal, nameof, const or attribute) or the reason it is not."""

    text: str | None
    kind: str = ""
    reason: str = ""


def _non_empty(value: _Value, what: str) -> _Value:
    return _Value(None, reason=f"empty {what}") if value.text is not None and not value.text.strip() else value


class _Map(NamedTuple):
    start: int  # just after the `(` of `Map(`
    end: int  # offset of the matching `)`
    kind: str  # "derived", "join", "association" or "split"
    detail: str | None  # derived: the entity type text; join: the navigation property


class _Identity(NamedTuple):
    """What names a type: two declarations are the same type only when all four fields agree."""

    namespace: str
    enclosing: tuple[str, ...]  # names of the enclosing types, outermost first
    name: str
    arity: int  # generic type parameters


class _Declaration(NamedTuple):
    path: str
    start: int  # offset of the `class` / `struct` / ... keyword
    name_end: int
    body_open: int


class _Config(NamedTuple):
    path: str  # file whose declaration carries the base list
    entity_text: str
    identity: _Identity
    partial: bool
    body_open: int


def _display(identity: _Identity) -> str:
    return ".".join((*identity.enclosing, identity.name))


def _brace_end(code_only: str, open_pos: int) -> int:
    depth = 0
    for i in range(open_pos, len(code_only)):
        if code_only[i] == "{":
            depth += 1
        elif code_only[i] == "}":
            depth -= 1
            if depth == 0:
                return i
    return len(code_only)


def _body_open(code_only: str, decl_end: int) -> int:
    """Offset of the `{` opening the body of the declaration whose name ends at `decl_end`, -1 when it has none."""
    body_open = code_only.find("{", decl_end)
    return -1 if body_open < 0 or ";" in code_only[decl_end:body_open] else body_open


def _entity_argument(item: str) -> str | None:
    """The single generic argument of a base-list entry, None when it has none or several."""
    opener = re.match(r"\s*[A-Za-z_][\w.:]*\s*<", item)
    if opener is None:
        return None
    inner = item[opener.end() : skip_balanced(item, opener.end() - 1) - 1]
    parts = split_top_level(inner)
    return parts[0] if len(parts) == 1 else None


def _attribute_key(name: str) -> str:
    """`Foo` and `FooAttribute` name the same attribute."""
    return name.removesuffix("Attribute") or name


def _split_dotted(name: str) -> list[str]:
    """Parts of a dotted name; a dot inside `[...]` does not split."""
    parts, depth, start = [], 0, 0
    for i, char in enumerate(name):
        if char == "[":
            depth += 1
        elif char == "]":
            depth = max(depth - 1, 0)
        elif char == "." and depth == 0:
            parts.append(name[start:i])
            start = i + 1
    parts.append(name[start:])
    return parts


def _unbracket(part: str) -> str:
    part = part.strip()
    return part[1:-1].strip() if len(part) >= 2 and part[0] == "[" and part[-1] == "]" else part


def _skip_chained_calls(code_only: str, pos: int) -> int:
    """Offset after the `.Name(...)` calls that follow `pos`, up to the first `.Map(` or `.Map<`."""
    while not _CHAINED_MAP.match(code_only, pos) and (call := _CHAINED_CALL.match(code_only, pos)):
        pos = skip_balanced(code_only, call.end() - 1)
    return pos


def _relationship_chain(code_only: str, floor: int, map_start: int) -> tuple[str | None, str | None]:
    """The relationship chain the `Map` at `map_start` is called on: `(kind, navigation property)`.

    `kind` is "join" for `HasMany(x => x.P)...WithMany(...)`, "association" for any other
    `HasX(...).WithY(...)` chain, None when the `Map` is not called on a chain. Only further chained
    calls may sit between `WithY(...)` and the `Map` call, so a chain that ended at a `;` does not count.
    """
    statement = code_only[floor + 1 : map_start]
    for has in reversed(list(_HAS_RELATION.finditer(statement))):
        args_end = skip_balanced(statement, has.end() - 1)
        with_ = _WITH_RELATION.match(statement, args_end)
        if with_ is None:
            continue
        chained = _skip_chained_calls(statement, skip_balanced(statement, with_.end() - 1))
        if re.fullmatch(r"\s*\.?\s*", statement[chained:]) is None:
            continue
        if has.group("end") != "Many" or with_.group("end") != "Many":
            return "association", None
        member = _LAMBDA_MEMBER.search(statement[has.end() : args_end - 1].strip())
        return "join", member.group(1) if member else None
    return None, None


def _joins_by_convention(code_only: str) -> list[int]:
    """Offsets of the `HasMany(..).WithMany(..)` chains that no `.Map(..)` call follows."""
    found = []
    for has in _HAS_RELATION.finditer(code_only):
        if has.group("end") != "Many":
            continue
        with_ = _WITH_RELATION.match(code_only, skip_balanced(code_only, has.end() - 1))
        if with_ is None or with_.group("end") != "Many":
            continue
        chained = _skip_chained_calls(code_only, skip_balanced(code_only, with_.end() - 1))
        if not _CHAINED_MAP.match(code_only, chained):
            found.append(has.start())
    return found


def _classify_maps(code_only: str, body_open: int, body_end: int) -> list[_Map]:
    maps = []
    for m in _MAP.finditer(code_only, body_open, body_end):
        close = skip_balanced(code_only, m.end() - 1)
        if m.group("derived"):
            maps.append(_Map(m.end(), close, "derived", m.group("derived")))
            continue
        kind, prop = _relationship_chain(code_only, body_open, m.start())
        maps.append(_Map(m.end(), close, kind or "split", prop))
    return maps


def _declares_member(code_only: str, pos: int) -> bool:
    """True when `pos` sits directly in a type body (a field or property), not inside a member body."""
    open_pos = innermost_type_open(code_only, pos)
    return open_pos >= 0 and code_only.count("{", open_pos + 1, pos) == code_only.count("}", open_pos + 1, pos)


def _body_declaration(code_only: str, open_pos: int) -> re.Match[str] | None:
    """The `DECLARATION` match of the type body opened at `open_pos`."""
    boundary = max(code_only.rfind(c, 0, open_pos) for c in ";{}")
    return DECLARATION.search(code_only, boundary + 1, open_pos + 1)


def _arity(code_only: str, name_end: int) -> int:
    """Number of generic type parameters of the declaration whose name ends at `name_end`."""
    i = skip_space(code_only, name_end)
    if code_only[i : i + 1] != "<":
        return 0
    return len(split_top_level(code_only[i + 1 : skip_balanced(code_only, i) - 1]))


def _type_chain(code_only: str, open_pos: int) -> tuple[str, ...]:
    """Names of the type body opened at `open_pos` and of the types enclosing it, outermost first."""
    names = []
    while open_pos >= 0:
        decl = _body_declaration(code_only, open_pos)
        names.append(decl.group(1) if decl else "")
        open_pos = enclosing_type_open(code_only, open_pos)
    return tuple(reversed(names))


def _identity(code_only: str, name: str, start: int, name_end: int) -> _Identity:
    enclosing = _type_chain(code_only, innermost_type_open(code_only, start))
    return _Identity(namespace_at(code_only, start), enclosing, name, _arity(code_only, name_end))


def _is_partial(code_only: str, start: int) -> bool:
    """True when the declaration whose keyword sits at `start` carries the `partial` modifier."""
    boundary = max(code_only.rfind(c, 0, start) for c in ";{}")
    return re.search(r"\bpartial\b", code_only[boundary + 1 : start]) is not None


def _generic_params(code_only: str, pos: int) -> set[str]:
    """Generic parameter names of the type bodies enclosing `pos`, innermost to outermost."""
    params: set[str] = set()
    open_pos = innermost_type_open(code_only, pos)
    while open_pos >= 0:
        decl = _body_declaration(code_only, open_pos)
        if decl:
            i = skip_space(code_only, decl.end(1))
            if code_only[i : i + 1] == "<":
                inner = code_only[i + 1 : skip_balanced(code_only, i) - 1]
                params.update(part.split()[-1] for part in split_top_level(inner))
        open_pos = enclosing_type_open(code_only, open_pos)
    return params


def _is_type(identity: _Identity, namespaces: set[str], enclosing: tuple[str, ...]) -> bool:
    """A non-generic type declared in one of `namespaces`, directly in the `enclosing` type chain."""
    return identity.arity == 0 and identity.namespace in namespaces and identity.enclosing == enclosing


def _type_bodies(code_only: str, name: str, namespaces: set[str], enclosing: tuple[str, ...]) -> list[int]:
    """Body offsets (`{`) of every declaration of the type `name` there, one per partial part in one text."""
    bodies = []
    for decl in DECLARATION.finditer(code_only):
        if decl.group(1) != name or (body_open := _body_open(code_only, decl.end())) < 0:
            continue
        if _is_type(_identity(code_only, name, decl.start(), decl.end(1)), namespaces, enclosing):
            bodies.append(body_open)
    return bodies


def _in_several_namespaces(code_only: str, bodies: list[int]) -> bool:
    """True when the declarations opened at `bodies` sit in more than one namespace (one file, two types)."""
    return len({namespace_at(code_only, body_open) for body_open in bodies}) > 1


def _declaration_attributes(
    no_comments: str, code_only: str, name: str, namespaces: set[str]
) -> list[tuple[str, str | None, int]]:
    """`(attribute name, first positional argument text, body offset)` of each attribute on top-level type `name`."""
    found: list[tuple[str, str | None, int]] = []
    for decl in DECLARATION.finditer(code_only):
        if decl.group(1) != name:
            continue
        if not _is_type(_identity(code_only, name, decl.start(), decl.end(1)), namespaces, ()):
            continue
        body_open = _body_open(code_only, decl.end())
        i = max(code_only.rfind(c, 0, decl.start()) for c in ";{}") + 1
        while True:
            i = _DIRECTIVES.match(code_only, i).end()
            if i >= decl.start() or code_only[i] != "[":
                break
            end = skip_balanced(code_only, i)
            for a, b in split_top_level_args(code_only, (i + 1, end - 1), no_comments):
                item = _ATTRIBUTE_ITEM.match(no_comments, a, b)
                if item is None:
                    continue
                first = None
                if item.group(2):
                    close = skip_balanced(code_only, item.end() - 1)
                    args = split_top_level_args(code_only, (item.end(), close - 1), no_comments)
                    if args and not _NAMED_ATTRIBUTE_ARG.match(no_comments, *args[0]):
                        first = no_comments[args[0][0] : args[0][1]]
                found.append((split_type_name(item.group(1))[1] or "", first, body_open))
            i = end
    return found


def _to_table_calls(code_only: str) -> list[CallSite]:
    """Every `ToTable(` call of a file, with a receiver (inside `.Map(...)`) or without one."""
    return list(call_sites(code_only, ["ToTable"], include_bare=True))


def extract(ctx: BuildContext) -> ExtractionResult:
    result = ExtractionResult()
    config = ctx.config.db
    ef6 = config.ef6
    index = ctx.cs_index()
    cs_files = ctx.files_with_suffix(".cs")
    paths = {file_id(e.path): e.path for e in cs_files}
    test_paths = {e.path for e in cs_files if e.is_test}
    schema_attributes = {_attribute_key(name) for name in ef6.schema_attributes}
    nodes: dict[str, Node] = {}
    owners: dict[str, set[str]] = {}  # table id -> configuration identities that map it
    edges: dict[tuple[str, str, str, str], Edge] = {}
    configured: set[str] = set()  # file node ids of entities that have a configuration class
    resolved: dict[tuple[str, str], list[str]] = {}
    declarations: dict[str, list[_Declaration]] = {}  # type name -> every declaration of it
    identities: dict[tuple[str, int], _Identity] = {}

    def identity_of(decl: _Declaration, name: str) -> _Identity:
        key = (decl.path, decl.start)
        if key not in identities:
            identities[key] = _identity(ctx.cs_views(decl.path)[1], name, decl.start, decl.name_end)
        return identities[key]

    def add_edge(source: str, target: str, type_: EdgeType, kind: SourceKind, confidence: float,
                 constraint: Constraint = Constraint.SHOULD) -> None:
        edge = Edge(source, target, type_, kind, confidence=confidence, constraint=constraint)
        edges.setdefault(edge.key, edge)

    def add_table(schema: str, name: str, entity: str, config_file: str | None, owner: str,
                  flag: str | None = None) -> str:
        key = table_id(schema, name)
        if key not in nodes:
            metadata = {"schema": schema, "origin": "ef6", "entity": entity, "config_file": config_file}
            if flag:
                metadata[flag] = True
            nodes[key] = Node(key, NodeType.DB_TABLE, f"{schema}.{name}", name, "database", metadata=metadata)
            owners[key] = {owner}
        elif owner not in owners[key]:
            owners[key].add(owner)
            result.bump("ef6_table_duplicate", key)
        return key

    def entity_files(entity_text: str, path: str) -> list[str]:
        """File node ids declaring the entity; a miss is counted once per file and entity text."""
        if (path, entity_text) not in resolved:
            imported, aliases = file_scope(ctx, path)
            targets, reason = index.resolve(entity_text, file_id(path), imported, aliases)
            name = split_type_name(entity_text)[1]
            if reason == "type_ambiguous":
                result.bump("ef6_entity_ambiguous", f"{path}: {name}")
            elif reason == "type_not_imported":
                result.bump("ef6_entity_not_imported", f"{path}: {name}")
            elif not targets:
                result.bump("ef6_entity_not_found", f"{path}: {name}")
            resolved[(path, entity_text)] = targets
        return resolved[(path, entity_text)]

    def link_entity(targets: list[str], table: str, kind: SourceKind, confidence: float) -> None:
        for target in targets:
            result.node_roles.setdefault(target, set()).add("entity")
            add_edge(target, table, EdgeType.MAPS_TO, kind, confidence,
                     Constraint.MUST if kind == SourceKind.EF6_CONFIG else Constraint.SHOULD)

    def convention(entity: str, path: str, owner: str, config_file: str | None, targets: list[str],
                   counter: str | None) -> str | None:
        if ef6.pluralize:
            result.bump("ef6_convention_pluralized_unsupported", f"{path}: {entity}")
            return None
        if counter:
            result.bump(counter, f"{path}: {entity}")
        table = add_table(config.default_schema, entity, entity, config_file, owner)
        link_entity(targets, table, SourceKind.EF6_CONVENTION, 0.8)
        return table

    def const_member(path: str, name: str, within: int) -> tuple[str, int, str] | None:
        """`(initializer, body offset, path)` of `const string name` declared directly in the type body at `within`."""
        no_comments, code_only = ctx.cs_views(path)
        pattern = rf"\bconst\s+(?:System\s*\.\s*)?(?:string|String)\s+{name}\s*=\s*"
        for found in re.finditer(pattern, no_comments):
            owner_open = innermost_type_open(code_only, found.start())
            if owner_open != within:
                continue
            end = code_only.find(";", found.end())  # string literals are blank here: a `;` inside one is not seen
            return no_comments[found.end() : end if end >= 0 else len(no_comments)], owner_open, path
        return None

    def type_parts(path: str, body_open: int) -> list[tuple[str, int]]:
        """`(path, body offset)` of the type body opened at `body_open` and of its other partial parts."""
        code_only = ctx.cs_views(path)[1]
        decl = _body_declaration(code_only, body_open)
        own = [(path, body_open)]
        if decl is None or not _is_partial(code_only, decl.start()):
            return own
        name = decl.group(1)
        identity = _identity(code_only, name, decl.start(), decl.end(1))
        parts = [
            (d.path, d.body_open)
            for d in declarations.get(name, ())
            if identity_of(d, name) == identity and _is_partial(ctx.cs_views(d.path)[1], d.start)
        ]
        return parts or own

    def bare_const(path: str, scope: int, name: str) -> tuple[str, int, str] | None:
        """A bare identifier: the const of the type at `scope` and its partial parts, then of the enclosing types."""
        open_pos = scope
        while open_pos >= 0:
            for part_path, part_open in type_parts(path, open_pos):
                if found := const_member(part_path, name, part_open):
                    return found
            open_pos = enclosing_type_open(ctx.cs_views(path)[1], open_pos)
        return None

    def type_const(type_text: str, name: str, path: str) -> tuple[tuple[str, int, str] | None, str]:
        """`const string name` of the type `type_text` as seen from file `path`, or the reason it is not found.

        The type is the one the reference names: declared in a namespace the reference can see, top-level,
        or (`Outer.K.NAME`) nested directly in `Outer`.
        """
        type_text = re.sub(r"\s+", "", type_text)
        imported, aliases = file_scope(ctx, path)
        attempts = [(type_text, split_type_name(type_text)[1], ())]
        if "." in type_text:
            outer, _, nested = type_text.rpartition(".")
            attempts.append((outer, nested, (split_type_name(outer)[1],)))
        reason, resolved_any = "", False
        for text, type_name, enclosing in attempts:
            targets, why = index.resolve(text, file_id(path), imported, aliases)
            reason, resolved_any = reason or why or "", resolved_any or bool(targets)
            for target in targets:
                namespaces = index.visible_namespaces(text, target, imported, aliases)
                code_only = ctx.cs_views(paths[target])[1]
                bodies = _type_bodies(code_only, type_name, namespaces, enclosing)
                if _in_several_namespaces(code_only, bodies):
                    return None, f"type_ambiguous: {type_text} is declared in several visible namespaces"
                for body_open in bodies:
                    if found := const_member(paths[target], name, body_open):
                        return found, ""
        if resolved_any:
            return None, f"no const string {name} in {type_text}"
        return None, reason or f"type {type_text} is not in the index"

    def evaluate(arg: str, path: str, scope: int, depth: int = 0) -> _Value:
        """Value of a string expression written in file `path`, inside the type body opened at `scope` (-1: none)."""
        arg = arg.strip()
        lit = read_string_literal(arg, 0)
        if lit is not None and lit.end == len(arg):
            return _Value(lit.value, "literal") if not lit.holes else _Value(None, reason="interpolated string")
        if nameof := _NAMEOF.fullmatch(arg):
            return _Value(nameof.group(1), "nameof")
        if depth >= _MAX_CONST_DEPTH:
            return _Value(None, reason="const chain too deep")
        if _IDENT_ONLY.fullmatch(arg):
            found = bare_const(path, scope, arg)
            if found is None:
                return _Value(None, reason=f"const_not_found: no const string {arg} in the type or its enclosing types")
        elif qualified := _QUALIFIED.fullmatch(arg):
            found, why = type_const(qualified.group(1), qualified.group(2), path)
            if found is None:
                return _Value(None, reason=why)
        else:
            return _Value(None, reason="not a literal, nameof or const")
        value = evaluate(found[0], found[2], found[1], depth + 1)
        return _Value(value.text, "const") if value.text is not None else value

    def schema_from_attribute(type_text: str, attribute_text: str, path: str) -> _Value:
        attribute = split_type_name(attribute_text)[1] or attribute_text
        key = _attribute_key(attribute)
        if key not in schema_attributes:
            return _Value(None, reason=f"{attribute} is not in db.ef6.schema_attributes")
        imported, aliases = file_scope(ctx, path)
        targets, reason = index.resolve(type_text, file_id(path), imported, aliases)
        if not targets:
            return _Value(None, reason=reason or f"type {type_text} is not in the index")
        name = split_type_name(type_text)[1]
        for target in targets:
            no_comments, code_only = ctx.cs_views(paths[target])
            namespaces = index.visible_namespaces(type_text, target, imported, aliases)
            if _in_several_namespaces(code_only, _type_bodies(code_only, name, namespaces, ())):
                return _Value(None, reason=f"type_ambiguous: {type_text} is declared in several visible namespaces")
            for found, first, body_open in _declaration_attributes(no_comments, code_only, name, namespaces):
                if _attribute_key(found) != key:
                    continue
                if first is None:
                    return _Value(None, reason=f"[{found}] on {name} has no positional argument")
                value = evaluate(first, paths[target], body_open)
                return _Value(value.text, "attribute") if value.text is not None else value
        return _Value(None, reason=f"no [{attribute}(...)] on {name}")

    def totable_arguments(call: CallSite, code_only: str, no_comments: str) -> dict[str, str] | None:
        """Argument texts of a `ToTable` call by parameter name, positional or named; None for any other shape."""
        named: dict[str, str] = {}
        positional: list[str] = []
        for a, b in split_top_level_args(code_only, call.args_span, no_comments):
            text = no_comments[a:b]
            flag = _NAMED_ARG.match(text)
            if flag:
                named[flag.group(1)] = text[flag.end() :]
            else:
                positional.append(text)
        free = [param for param in _TO_TABLE_PARAMS if param not in named]
        if set(named) - set(_TO_TABLE_PARAMS) or len(positional) > len(free):
            return None
        return {**named, **dict(zip(free, positional))}

    def evaluate_schema(arg: str, path: str, scope: int) -> _Value:
        shape = _ATTRIBUTE_SCHEMA.fullmatch(arg.strip())
        return schema_from_attribute(shape.group(1), shape.group(2), path) if shape else evaluate(arg, path, scope)

    def navigation_element(files: list[str], prop: str) -> tuple[str, str] | None:
        """`(element type text, declaring file path)` of navigation property `prop`, e.g. `List<X>` gives `X`."""
        pattern = re.compile(
            rf"(?<![\w.])([A-Za-z_][\w.]*\s*<[^;{{}}()=]*>)\s*\??\s+{re.escape(prop)}\s*(?:\{{|=>|;|=)"
        )
        for target in files:
            found = pattern.search(ctx.cs_views(paths[target])[1])
            element = _entity_argument(found.group(1)) if found else None
            if element:
                return element, paths[target]
        return None

    def link_join(table: str, entity_targets: list[str], prop: str | None, where: str) -> None:
        link_entity(entity_targets, table, SourceKind.EF6_JOIN, 0.8)
        why = "navigation property is not a simple member" if prop is None else f"{prop} has no collection type"
        element = navigation_element(entity_targets, prop) if prop else None
        if element is not None:
            text, declared_in = element
            imported, aliases = file_scope(ctx, declared_in)
            targets, reason = index.resolve(text, file_id(declared_in), imported, aliases)
            if targets:
                link_entity(targets, table, SourceKind.EF6_JOIN, 0.8)
                return
            why = f"{text} ({reason or 'not in the index'})"
        result.bump("ef6_join_entity_unresolved", f"{where}: {prop or '?'}: {why}")

    # Pass 1: configuration classes (the declaration that carries the base list) and every declaration by name.
    groups: dict[_Identity, list[_Config]] = {}
    for entry in cs_files:
        code_only = ctx.cs_views(entry.path)[1]
        for decl in DECLARATION.finditer(code_only):
            name = decl.group(1)
            body_open = _body_open(code_only, decl.end())
            if name not in NOT_TYPE_NAMES and body_open >= 0:
                declarations.setdefault(name, []).append(_Declaration(entry.path, decl.start(), decl.end(1), body_open))
            _, base = scan_header(code_only, decl.end())
            entity_text = None
            is_config = False
            for item in split_top_level(base or ""):
                if split_type_name(item)[1] in ef6.config_base_types:
                    is_config = True
                    entity_text = _entity_argument(item)
                    break
            if not is_config:
                continue
            if entry.is_test:
                result.bump("ef6_test_file_skipped", f"{entry.path}: {name}")
                continue
            if entity_text is None:
                result.bump("ef6_config_base_not_single_generic", f"{entry.path}: {name}")
                continue
            entity = split_type_name(entity_text)
            if body_open < 0 or entity[1] is None:
                continue
            if entity[0] is None and entity[1] in _generic_params(code_only, body_open + 1):
                result.bump("ef6_config_generic_param", f"{entry.path}: {name}")
                continue
            identity = _identity(code_only, name, decl.start(), decl.end(1))
            partial = _is_partial(code_only, decl.start())
            siblings = groups.setdefault(identity, [])
            if partial and any(c.partial for c in siblings):  # another part of the same partial type
                continue
            siblings.append(_Config(entry.path, entity_text, identity, partial, body_open))
    configs = [cfg for siblings in groups.values() for cfg in siblings]
    for siblings in groups.values():
        if len(siblings) > 1:  # several non-partial types of one name: each is processed alone
            for cfg in siblings:
                result.bump("ef6_config_name_collision", f"{cfg.path}: {_display(cfg.identity)}")

    # Pass 2: the `ToTable` calls of each configuration, over all its partial parts.
    handled: set[tuple[str, int]] = set()  # (path, offset) of the calls that belong to a configuration
    for cfg in configs:
        entity = split_type_name(cfg.entity_text)[1]
        owner = f"{cfg.path}:{_display(cfg.identity)}"
        result.bump("ef6_configs_found")
        targets = entity_files(cfg.entity_text, cfg.path)
        configured.update(targets)
        main_calls = 0
        if cfg.partial:
            parts = [
                (d.path, d.body_open)
                for d in declarations[cfg.identity.name]
                if d.path not in test_paths
                and identity_of(d, cfg.identity.name) == cfg.identity
                and _is_partial(ctx.cs_views(d.path)[1], d.start)
            ]
        else:
            parts = [(cfg.path, cfg.body_open)]
        for path, body_open in parts:
            no_comments, code_only = ctx.cs_views(path)
            source = file_id(path)
            result.node_roles.setdefault(source, set()).add("ef_config")
            body_end = _brace_end(code_only, body_open)
            maps = _classify_maps(code_only, body_open, body_end)
            for derived in maps:  # `D` has a configuration whatever the table name is, even when there is none
                if derived.kind == "derived" and innermost_type_open(code_only, derived.start) == body_open:
                    if split_type_name(derived.detail)[1] is not None:
                        configured.update(entity_files(derived.detail, path))
            for call in _to_table_calls(code_only):
                if not body_open <= call.pos < body_end or (path, call.pos) in handled:
                    continue
                if innermost_type_open(code_only, call.pos) != body_open:
                    continue  # a call in a nested type belongs to that type's own configuration, if it has one
                handled.add((path, call.pos))
                inside = next((m for m in maps if m.start <= call.pos < m.end), None)
                main_calls += inside is None
                where = f"{path}:{line_of(no_comments, call.pos)}"
                scope = innermost_type_open(code_only, call.pos)
                entities, entity_name = targets, entity
                if inside and inside.kind == "derived":  # `D` has a configuration whatever the table name is
                    entity_name = split_type_name(inside.detail)[1]
                    if entity_name is None:
                        result.bump("ef6_totable_unresolved", f"{where}: Map<{inside.detail}>: not a type name")
                        continue
                    entities = entity_files(inside.detail, path)
                given = totable_arguments(call, code_only, no_comments)
                if given is None:
                    result.bump("ef6_totable_unresolved", f"{where}: unexpected ToTable arguments")
                    continue
                name = (
                    _non_empty(evaluate(given["tableName"], path, scope), "table name")
                    if "tableName" in given
                    else _Value(None, reason="no table name argument")
                )
                schema = (
                    _non_empty(evaluate_schema(given["schemaName"], path, scope), "schema name")
                    if "schemaName" in given
                    else None
                )
                checked = (("tableName", name), ("schemaName", schema))
                failure = next(((param, v) for param, v in checked if v is not None and v.text is None), None)
                if failure:
                    param, value = failure
                    shown = given.get(param, "").strip()[:60]
                    result.bump("ef6_totable_unresolved", f"{where}: {param} {shown!r}: {value.reason}")
                    continue
                table_name, schema_name = name.text.strip(), config.default_schema
                if schema is not None:
                    schema_name = schema.text.strip()
                else:  # `ToTable("schema.table")`; a dot inside brackets belongs to the name
                    name_parts = _split_dotted(table_name)
                    if len(name_parts) > 2:
                        result.bump("ef6_totable_unresolved", f"{where}: tableName {table_name[:60]!r}: three_part_name")
                        continue
                    if len(name_parts) == 2:
                        schema_name, table_name = (_unbracket(part) for part in name_parts)
                        if not schema_name or not table_name:
                            result.bump("ef6_totable_unresolved", f"{where}: tableName {name.text!r}: empty part")
                            continue
                if schema is not None:
                    result.bump(f"ef6_schema_{schema.kind}")
                result.bump(f"ef6_totable_{inside.kind if inside else name.kind}")
                flag = inside.kind if inside and inside.kind in ("split", "join", "association") else None
                key = add_table(schema_name, table_name, entity_name, path, owner, flag)
                if inside and inside.kind == "join":
                    link_join(key, entities, inside.detail, where)
                elif not inside or inside.kind != "association":
                    link_entity(entities, key, SourceKind.EF6_CONFIG, 1.0)
                add_edge(source, key, EdgeType.CONFIGURES, SourceKind.EF6_CONFIG, 1.0, Constraint.MUST)
        if not main_calls:
            key = convention(entity, cfg.path, owner, cfg.path, targets, "ef6_config_by_convention")
            if key:
                add_edge(file_id(cfg.path), key, EdgeType.CONFIGURES, SourceKind.EF6_CONFIG, 1.0, Constraint.MUST)

    # Every other `ToTable(` call is counted too, so that each call lands in exactly one counter.
    for entry in cs_files:
        no_comments, code_only = ctx.cs_views(entry.path)
        for call in _to_table_calls(code_only):
            if (entry.path, call.pos) not in handled:
                counter = "ef6_totable_test_skipped" if entry.is_test else "ef6_totable_outside_config"
                result.bump(counter, f"{entry.path}:{line_of(no_comments, call.pos)}")

    for entry in cs_files:
        if entry.is_test:
            continue
        no_comments, code_only = ctx.cs_views(entry.path)
        for pos in _joins_by_convention(code_only):
            result.bump("ef6_join_by_convention", f"{entry.path}:{line_of(no_comments, pos)}")

    seen_sets: set[tuple[str, ...]] = set()
    for entry in cs_files:
        code_only = ctx.cs_views(entry.path)[1]
        for m in _DBSET.finditer(code_only):
            if not _declares_member(code_only, m.start()):
                continue
            qualifier, entity = split_type_name(m.group(1))
            if entry.is_test:
                result.bump("ef6_test_file_skipped", f"{entry.path}: DbSet<{m.group(1)}>")
                continue
            if entity is None:
                continue
            if qualifier is None and entity in _generic_params(code_only, m.start()):
                result.bump("ef6_dbset_generic_param", f"{entry.path}: DbSet<{entity}>")
                continue
            targets = entity_files(m.group(1), entry.path)
            if not targets or configured.intersection(targets) or tuple(sorted(targets)) in seen_sets:
                continue
            seen_sets.add(tuple(sorted(targets)))
            result.bump("ef6_dbset_without_config", f"{entry.path}: {entity}")
            convention(entity, entry.path, f"{entry.path}:DbSet<{entity}>", None, targets, None)

    result.nodes.extend(nodes.values())
    result.edges.extend(edges.values())
    return result
