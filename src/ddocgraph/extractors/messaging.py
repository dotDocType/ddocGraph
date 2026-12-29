"""Message dispatch edges: which file sends a command or event, and which files handle it.

Everything that names a method, suffix or interface comes from the `[messaging]` config.
`resolve_dispatch` is a ladder (generic, inline_new, local_var, param, field, static_factory);
the first rung that names a type wins, and the search order locals, parameters, fields follows
codebase-memory-mcp `internal/cbm/lsp/cs_lsp.c:11-19`. Only the `generic` and `static_factory`
rungs check the message suffix; the other rungs take the type the code names.

The handler map has two sources. A `handler_methods` signature `Handle(X name` is kept only when
`X` ends in a message suffix (others are counted as `handler_non_message_param`). The first generic
argument of a base-list entry named in `handler_interfaces` is kept whatever its name: the
configured type is the evidence. `handler_interfaces` therefore takes interface or base type names,
and base lists are not followed transitively, so every intermediate generic base must be listed.

Known limits (decided, no rung planned): an interface that declares `Handle(X x);` is read as a
handler of X; a local assigned from a method call (`var c = Make();`), an untyped lambda
parameter, a call argument that carries an explicit generic (`_mapper.Map<XCommand>(dto)`) and the
result of a fluent call stay unresolved and are counted as `dispatch_unresolved_type`.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import TYPE_CHECKING

from ddocgraph.csharp_text import (
    DECLARATION,
    CallSite,
    call_sites,
    innermost_type_open,
    line_of,
    member_name,
    member_span,
    split_top_level_args,
    split_type_name,
)
from ddocgraph.extractors.base import ExtractionResult
from ddocgraph.extractors.csharp_refs import scan_header, skip_balanced, split_top_level
from ddocgraph.models import Constraint, Edge, EdgeType, SourceKind, file_id

if TYPE_CHECKING:
    from ddocgraph.context import BuildContext

_IDENT = r"[A-Za-z_]\w*"
_TYPE = r"[A-Za-z_][\w.]*(?:<[^;(){}=]*>)?\??"
_NOT_A_TYPE = frozenset(
    {"return", "await", "new", "var", "else", "in", "is", "as", "out", "ref", "case", "throw",
     "yield", "using", "async", "static", "const", "readonly", "public", "private", "protected",
     "internal"}
)  # fmt: skip
_PARAM = re.compile(
    rf"^(?:\[[^\]]*\]\s*)*(?:(?:this|ref|in|out|params|readonly|scoped)\s+)*(.+?)\s+@?({_IDENT})\s*(?:=.*)?$",
    re.DOTALL,
)
_ARG_IDENT = re.compile(rf"^(?:(this)\s*\.\s*)?@?({_IDENT})$")
_ARG_NEW = re.compile(r"^new\s+([A-Za-z_][\w.]*)\s*[({]")
_ARG_STATIC = re.compile(rf"^((?:{_IDENT}\.)*)({_IDENT})\s*\.\s*{_IDENT}\s*(?:<[^()]*>)?\s*\(")
_LEADING_ATTRIBUTES = re.compile(r"\s*(?:\[[^\]]*\]\s*)*")


def _is_message(name: str | None, suffixes: Sequence[str]) -> bool:
    return bool(name) and name.endswith(tuple(suffixes))


def _declared_type(type_text: str) -> str | None:
    """Simple name of a declared type; `var` and keywords name no type."""
    name = split_type_name(type_text)[1]
    return None if name is None or name == "var" or name in _NOT_A_TYPE else name


def _split_member(code_only: str, span: tuple[int, int]) -> tuple[str, str]:
    """`(parameters, body)` text of a member; parameters are empty for a property."""
    start = _LEADING_ATTRIBUTES.match(code_only, span[0], span[1]).end()
    opener = re.search(r"[({=]", code_only[start : span[1]])
    if opener is None or opener.group() != "(":
        return "", code_only[start : span[1]]
    header_end = start + opener.start()
    close = skip_balanced(code_only, header_end)
    return code_only[header_end + 1 : close - 1], code_only[close : span[1]]


def _local_type(body_before: str, ident: str) -> str | None:
    """Type of the closest declaration or `= new X(` / `= new X {` assignment of local `ident`."""
    found: list[tuple[int, str]] = []
    for m in re.finditer(rf"\b{re.escape(ident)}\s*=(?!=)\s*new\s+([A-Za-z_][\w.]*)\s*[({{]", body_before):
        name = split_type_name(m.group(1))[1]
        if name:
            found.append((m.start(), name))
    for m in re.finditer(rf"\b({_TYPE})\s+@?{re.escape(ident)}\b(?=\s*(?:=(?!>)|;|,|\)|\bin\b))", body_before):
        name = _declared_type(m.group(1))
        if name:
            found.append((m.start(), name))
    return max(found)[1] if found else None


def _param_type(params: str, ident: str) -> str | None:
    for piece in split_top_level(params):
        m = _PARAM.match(piece)
        if m and m.group(2) == ident:
            return _declared_type(m.group(1))
    return None


def _field_type(code_only: str, pos: int, ident: str) -> str | None:
    """Type of a field or property `ident` declared directly in the type body around `pos`."""
    type_open = innermost_type_open(code_only, pos)
    if type_open < 0:
        return None
    braces = parens = 0
    for i in range(type_open + 1, len(code_only)):
        char = code_only[i]
        if char == "{":
            braces += 1
        elif char == "}":
            if braces == 0:
                break
            braces -= 1
        elif char == "(":
            parens += 1
        elif char == ")":
            parens -= 1
        elif braces == 0 and parens == 0 and code_only.startswith(ident, i) and i > type_open + 1:
            if code_only[i - 1].isalnum() or code_only[i - 1] in "_.":
                continue
            if re.match(rf"{re.escape(ident)}\b\s*(?:[;=]|\{{|=>)", code_only[i : i + len(ident) + 8]) is None:
                continue
            before = re.search(rf"({_TYPE})\s+@?$", code_only[max(type_open + 1, i - 200) : i])
            if before:
                name = _declared_type(before.group(1))
                if name:
                    return name
    return None


def resolve_dispatch(
    code_only: str, no_comments: str, site: CallSite, suffixes: Sequence[str]
) -> tuple[str | None, str]:
    """`(message type name, rung)` of a dispatch call site; `(None, "unresolved")` when no rung fits.

    `no_comments` is accepted for callers that hold both texts; the ladder reads `code_only` only.
    """
    for arg in site.generic_args:
        name = split_type_name(arg)[1]
        if _is_message(name, suffixes):
            return name, "generic"
    spans = split_top_level_args(code_only, site.args_span)
    if not spans:
        return None, "unresolved"
    arg = code_only[spans[0][0] : spans[0][1]]
    if m := _ARG_NEW.match(arg):
        name = split_type_name(m.group(1))[1]
        if name:
            return name, "inline_new"
    if m := _ARG_IDENT.match(arg):
        ident = m.group(2)
        span = member_span(code_only, site.pos)
        params, body = _split_member(code_only, span)
        if not m.group(1):  # `this.x` names a field, never a local or a parameter
            body_start = span[1] - len(body)
            name = _local_type(code_only[body_start : site.pos], ident)
            if name:
                return name, "local_var"
            name = _param_type(params, ident)
            if name:
                return name, "param"
        name = _field_type(code_only, site.pos, ident)
        if name:
            return name, "field"
    elif m := _ARG_STATIC.match(arg):
        if _is_message(m.group(2), suffixes):
            return m.group(2), "static_factory"
    return None, "unresolved"


def _type_parameters(code_only: str, pos: int) -> set[str]:
    """Names in the `<...>` list that starts at `pos` (after optional space); empty when absent."""
    i = pos
    while i < len(code_only) and code_only[i].isspace():
        i += 1
    if i >= len(code_only) or code_only[i] != "<":
        return set()
    inner = code_only[i + 1 : skip_balanced(code_only, i) - 1]
    names = set()
    for piece in split_top_level(inner):
        found = re.findall(_IDENT, re.sub(r"\[[^\]]*\]", "", piece))
        if found:
            names.add(found[-1])
    return names


def _first_generic_argument(item: str) -> str | None:
    """Simple name of the first generic argument of a base-list entry: `Base<A, B>(x)` gives `A`."""
    opener = re.match(r"\s*[A-Za-z_][\w.:]*\s*<", item)
    if opener is None:
        return None
    inner = item[opener.end() : skip_balanced(item, opener.end() - 1) - 1]
    first = split_top_level_args(inner, (0, len(inner)))
    return split_type_name(inner[first[0][0] : first[0][1]])[1] if first else None


def _handled_messages(code_only: str, config) -> tuple[set[str], set[str]]:
    """`(from signatures, from base lists)`: raw handled type names of one file.

    Generic type parameters of the declarations and of the handler methods are not message types.
    """
    signatures: set[str] = set()
    bases: set[str] = set()
    generics: set[str] = set()
    for decl in DECLARATION.finditer(code_only):
        generics |= _type_parameters(code_only, decl.end())
    methods = "|".join(re.escape(m) for m in config.handler_methods)
    if methods:
        for m in re.finditer(rf"\b(?:{methods})\s*(?=<)", code_only):
            generics |= _type_parameters(code_only, m.end())
        for m in re.finditer(
            rf"\b(?:{methods})\s*\(\s*(?:\[[^\]]*\]\s*)*({_TYPE})\s+@?{_IDENT}\s*[,)=]", code_only
        ):
            name = split_type_name(m.group(1))[1]
            if name:
                signatures.add(name)
    for decl in DECLARATION.finditer(code_only):
        _, base = scan_header(code_only, decl.end())
        for item in split_top_level(base or ""):
            if split_type_name(item)[1] in config.handler_interfaces:
                name = _first_generic_argument(item)
                if name:
                    bases.add(name)
    return signatures - generics, bases - generics


def build_handler_map(ctx: BuildContext, result: ExtractionResult | None = None) -> dict[str, list[str]]:
    """Message simple type name to handler file node ids.

    With a `result`, contributing files also get role `handler` and metadata `handles`, and
    signature-only handled types that are not messages bump `handler_non_message_param`. The map
    is cached on the context (`ctx.handler_map`) and served to later callers without a `result`.
    A type named by the first generic argument of a `handler_interfaces` base is kept without that check.
    """
    if result is None and ctx.handler_map is not None:
        return ctx.handler_map
    config = ctx.config.messaging
    handlers: dict[str, list[str]] = {}
    for entry in ctx.files_with_suffix(".cs", include_tests=False):
        node = file_id(entry.path)
        code_only = ctx.cs_views(entry.path)[1]
        handled = []
        signatures, bases = _handled_messages(code_only, config)
        for name in sorted(signatures | bases):
            if name in bases or _is_message(name, config.message_suffixes):
                handled.append(name)
                handlers.setdefault(name, []).append(node)
            elif result is not None:
                result.bump("handler_non_message_param", f"{entry.path}: {name}")
        if handled and result is not None:
            result.node_roles.setdefault(node, set()).add("handler")
            result.node_metadata.setdefault(node, {})["handles"] = handled
    ctx.handler_map = handlers
    return handlers


def extract(ctx: BuildContext) -> ExtractionResult:
    result = ExtractionResult()
    config = ctx.config.messaging
    handlers = build_handler_map(ctx, result)
    result.counters["handlers_total"] = len({n for nodes in handlers.values() for n in nodes})
    index = ctx.cs_index()
    edges: dict[tuple[str, str], Edge] = {}
    dispatched: dict[str, set[str]] = {}
    ambiguous: set[str] = set()

    for entry in ctx.files_with_suffix(".cs"):
        no_comments, code_only = ctx.cs_views(entry.path)
        sites = list(call_sites(code_only, config.dispatch_methods))
        if entry.is_test:
            if sites:
                result.counters["dispatch_sites_in_tests"] = (
                    result.counters.get("dispatch_sites_in_tests", 0) + len(sites)
                )
            continue
        source = file_id(entry.path)
        for site in sites:
            result.bump("dispatch_sites_total")
            line = line_of(code_only, site.pos)
            message, how = resolve_dispatch(code_only, no_comments, site, config.message_suffixes)
            if message is None:
                result.bump("dispatch_unresolved_type", f"{entry.path}:{line}")
                continue
            result.bump(f"dispatch_resolved_{how}")
            dispatched.setdefault(source, set()).add(message)
            if len(index.types.get(message, ())) > 1 and message not in ambiguous:
                ambiguous.add(message)
                result.bump("dispatch_ambiguous_message_name", message)
            targets = handlers.get(message, [])
            if not targets:
                result.bump("dispatch_no_handler", message)
            elif all(target == source for target in targets):
                result.bump("dispatch_self_handler", f"{entry.path}:{line}")
            method = member_name(code_only, member_span(code_only, site.pos))
            record = {"message": message, "method": method, "line": line, "how": how}
            for target in targets:
                if target == source:
                    continue
                edge = edges.get((source, target))
                if edge is None:
                    edge = edges[(source, target)] = Edge(
                        source,
                        target,
                        EdgeType.DEPENDS_ON,
                        SourceKind.MESSAGE_DISPATCH,
                        confidence=0.7,
                        constraint=Constraint.MUST,
                        metadata={"dispatches": []},
                    )
                if how != "static_factory":
                    edge.confidence = 0.85
                edge.metadata["dispatches"].append(record)
    for source, messages in dispatched.items():
        result.node_metadata.setdefault(source, {})["dispatched_messages"] = sorted(messages)
    for edge in edges.values():
        names = sorted({d["message"] for d in edge.metadata["dispatches"]})
        edge.label = "dispatches " + ", ".join(names)
    result.edges.extend(edges.values())
    return result
