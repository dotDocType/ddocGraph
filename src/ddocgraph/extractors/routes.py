"""HTTP endpoints of ASP.NET controllers and the messages each action dispatches.

An action is a member whose attribute block holds an `Http<Verb>` attribute. The template comes
from that attribute, else from a `Route(...)` in the same block, and composes with the class
prefix the ASP.NET Core way. Not interpreted in v1 (counted as `route_attribute_unsupported`):
the `[area]` token, `AcceptVerbs(...)` and `ActionName(...)`. Also counted, never dropped silently:
a literal `Route(...)` that no endpoint of its block used (`route_extra_template_ignored`), a verb
or `Route` template that is not a single string literal (`route_template_non_literal`), a verb
attribute outside a top-level class (`route_verb_outside_controller`) and a base that the type
index finds ambiguous or not imported (`endpoints_base_unresolved`).

A prefix inherited from a base class is not applied. The class's first base type is resolved
through the C# type index and followed through in-repo bases (visited set); when a base in that
chain declares `Route` or `RoutePrefix` itself, the endpoint is counted as
`endpoints_inherited_prefix_unknown`. A base that is not in the index (framework or third-party)
adds nothing and counts nothing, so no type name is hardcoded here.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from ddocgraph.csharp_text import (
    DECLARATION,
    NOT_TYPE_NAMES,
    call_sites,
    enclosing_type_open,
    innermost_type_open,
    line_of,
    member_name,
    member_span,
    split_top_level_args,
    split_type_name,
)
from ddocgraph.extractors.base import ExtractionResult
from ddocgraph.extractors.csharp_refs import (
    file_scope,
    scan_header,
    skip_balanced,
    skip_space,
    split_top_level,
)
from ddocgraph.extractors.messaging import build_handler_map, resolve_dispatch
from ddocgraph.inventory import match_glob
from ddocgraph.models import Constraint, Edge, EdgeType, SourceKind, file_id

if TYPE_CHECKING:
    from ddocgraph.context import BuildContext

_VERB = re.compile(r"^Http(Get|Post|Put|Delete|Patch)$")
_ATTRIBUTE_NAME = re.compile(r"([A-Za-z_][\w.]*)\s*(\()?")
_STRING_ARG = re.compile(r'^@?"(.*)"$', re.DOTALL)
_PROPERTY_ARG = re.compile(r"^[A-Za-z_]\w*\s*=(?!=)")  # `Name = "x"`: a property, not the template
_NAMED_ARG = re.compile(r"^([A-Za-z_]\w*)\s*:(?!:)")  # `template: "x"` or another named parameter
_MODIFIERS_ONLY = re.compile(r"^[\w\s]*$")
_UNSUPPORTED_ATTRIBUTES = frozenset({"AcceptVerbs", "ActionName"})


@dataclass(frozen=True)
class Endpoint:
    verb: str
    route: str
    method: str
    line: int  # first line of the action's attribute block
    auth: str | None
    span: tuple[int, int]  # the action member in the sanitized text
    base_type: str | None = None  # first base-list entry; None when the class has its own Route


@dataclass(frozen=True)
class _Attribute:
    name: str  # namespace qualifier and `Attribute` suffix removed
    arg: str | None  # first argument when it is a plain string literal
    non_literal: bool = False  # a first positional argument that is not a plain string literal


@dataclass(frozen=True)
class _Block:
    start: int
    end: int
    attributes: list[_Attribute]


@dataclass
class _Class:
    name: str  # without the `Controller` suffix, for the `[controller]` token
    prefix: str | None
    auth: str | None
    type_name: str  # as declared
    first_base: str | None  # first base-list entry, written as in the source
    has_route: bool  # `Route` or `RoutePrefix` is present, whatever its argument


def _attribute_name(written: str) -> str:
    name = written.rsplit(".", 1)[-1]
    return name.removesuffix("Attribute") if name != "Attribute" else name


def _template_argument(no_comments: str, code_only: str, span: tuple[int, int]) -> tuple[str | None, bool]:
    """`(literal template, non_literal)` of an attribute argument list.

    The template is the first positional argument, else the one named `template:`. It is a literal
    only when its `code_only` view is a single blanked string, so `"a" + "b"` and `"api/" + P`
    are non-literal. Property arguments (`Name = "x"`) and other named parameters are not templates.
    """
    for a, b in split_top_level_args(code_only, span, no_comments):
        text, code = no_comments[a:b], code_only[a:b]
        named = _NAMED_ARG.match(code)
        if _PROPERTY_ARG.match(code) or (named and named.group(1) != "template"):
            continue
        if named:  # `template: "x"`
            offset = named.end()
            text, code = text[offset:].strip(), code[offset:].strip()
        literal = _STRING_ARG.match(text)
        if literal and not code.strip():
            return literal.group(1), False
        return None, True
    return None, False


def _attributes(no_comments: str, code_only: str, span: tuple[int, int]) -> list[_Attribute]:
    found = []
    for a, b in split_top_level_args(code_only, span):
        m = _ATTRIBUTE_NAME.match(code_only, a, b)
        if m is None:
            continue
        arg, non_literal = None, False
        if m.group(2):
            close = skip_balanced(code_only, m.end() - 1)
            arg, non_literal = _template_argument(no_comments, code_only, (m.end(), close - 1))
        found.append(_Attribute(_attribute_name(m.group(1)), arg, non_literal))
    return found


def _starts_member(code_only: str, i: int) -> bool:
    """True when the `[` at `i` can begin an attribute list of a member."""
    j = i - 1
    while j >= 0 and code_only[j].isspace():
        j -= 1
    if j < 0 or code_only[j] in ";{}":
        return True
    line_start = code_only.rfind("\n", 0, j) + 1
    return code_only[line_start : j + 1].lstrip().startswith("#")  # `#region`, `#if`


def _blocks(no_comments: str, code_only: str) -> list[_Block]:
    """Contiguous attribute lists that start a member, merged into one block each."""
    blocks = []
    i = 0
    while (i := code_only.find("[", i)) >= 0:
        if not _starts_member(code_only, i):
            i += 1
            continue
        start, attributes = i, []
        while i < len(code_only) and code_only[i] == "[":
            close = skip_balanced(code_only, i)
            attributes += _attributes(no_comments, code_only, (i + 1, close - 1))
            end = close
            i = skip_space(code_only, close)
        blocks.append(_Block(start, end, attributes))
        i = end
    return blocks


def _first_auth(attributes: list[_Attribute], auth_names: set[str]) -> str | None:
    return next((a.name for a in attributes if a.name in auth_names), None)


def _classes(code_only: str, blocks: list[_Block], auth_names: set[str]) -> dict[int, _Class]:
    """Controller candidates keyed by the offset of their body `{`."""
    classes: dict[int, _Class] = {}
    for decl in DECLARATION.finditer(code_only):
        if not decl.group().startswith("class") or decl.group(1) in NOT_TYPE_NAMES:
            continue
        opener = code_only.find("{", decl.end())
        if opener < 0 or ";" in code_only[decl.end() : opener]:
            continue
        block = next(
            (
                b
                for b in reversed(blocks)
                if b.end <= decl.start() and _MODIFIERS_ONLY.match(code_only[b.end : decl.start()])
            ),
            None,
        )
        attributes = block.attributes if block else []
        prefix = next((a.arg for a in attributes if a.name in ("Route", "RoutePrefix") and a.arg is not None), None)
        _, base = scan_header(code_only, decl.end())
        bases = split_top_level(base or "")
        classes[opener] = _Class(
            decl.group(1).removesuffix("Controller"),
            prefix,
            _first_auth(attributes, auth_names),
            decl.group(1),
            bases[0] if bases else None,
            any(a.name in ("Route", "RoutePrefix") for a in attributes),
        )
    return classes


def _normalise_parameters(route: str) -> str:
    """`{id:int:min(1)}`, `{page=1}`, `{slug?}`, `{*path}` and `{**path}` all become `{name}`."""
    out = []
    i = 0
    while i < len(route):
        if route[i] != "{":
            out.append(route[i])
            i += 1
            continue
        depth = 0
        close = len(route)
        for j in range(i, len(route)):
            depth += {"{": 1, "}": -1}.get(route[j], 0)
            if depth == 0:
                close = j + 1
                break
        name = re.match(r"[*\s]*([A-Za-z_]\w*)", route[i + 1 : close - 1])
        out.append("{" + name.group(1) + "}" if name else route[i:close])
        i = close
    return "".join(out)


def _compose(prefix: str | None, template: str, controller: str, action: str) -> str:
    if template.startswith(("/", "~/")):
        route = template
    else:
        route = "/".join(part for part in (prefix, template) if part)
    route = route.replace("[controller]", controller).replace("[action]", action)
    route = _normalise_parameters(route.strip())
    segments = [s for s in re.split(r"/+", re.sub(r"^~", "", route)) if s]
    return "/" + "/".join(segments)


def _parse(
    no_comments: str, code_only: str, auth_attributes: Sequence[str]
) -> tuple[list[Endpoint], dict[str, list[int]]]:
    """`(endpoints, first line of each block that a counter reports, by counter name)`."""
    auth_names = {_attribute_name(name) for name in auth_attributes}
    blocks = _blocks(no_comments, code_only)
    classes = _classes(code_only, blocks, auth_names)
    endpoints: list[Endpoint] = []
    noted: dict[str, list[int]] = {
        "route_attribute_unsupported": [],
        "route_extra_template_ignored": [],
        "route_template_non_literal": [],
        "route_verb_outside_controller": [],
    }
    for block in blocks:
        line = line_of(code_only, block.start)
        if any(
            a.name in _UNSUPPORTED_ATTRIBUTES
            or (a.arg and "[area]" in a.arg and (a.name in ("Route", "RoutePrefix") or _VERB.match(a.name)))
            for a in block.attributes
        ):
            noted["route_attribute_unsupported"].append(line)
        noted["route_template_non_literal"] += [
            line
            for a in block.attributes
            if a.non_literal and (a.name in ("Route", "RoutePrefix") or _VERB.match(a.name))
        ]
        verbs = [a for a in block.attributes if _VERB.match(a.name)]
        if not verbs:
            continue
        type_open = innermost_type_open(code_only, block.end)
        cls = classes.get(type_open)
        if cls is None or enclosing_type_open(code_only, type_open) >= 0:
            noted["route_verb_outside_controller"].append(line)
            continue
        literal_routes = [a.arg for a in block.attributes if a.name == "Route" and a.arg is not None]
        route_template = literal_routes[0] if literal_routes else ""
        # Each literal `Route` is its own route in ASP.NET Core; only the first can serve a bare verb.
        used = 1 if literal_routes and any(v.arg is None for v in verbs) else 0
        noted["route_extra_template_ignored"] += [line for _ in literal_routes[used:]]
        span = member_span(code_only, block.end)
        action = member_name(code_only, span)
        auth = _first_auth(block.attributes, auth_names) or cls.auth
        for verb in verbs:
            template = verb.arg if verb.arg is not None else route_template
            endpoints.append(
                Endpoint(
                    verb=_VERB.match(verb.name).group(1).upper(),
                    route=_compose(cls.prefix, template, cls.name, action),
                    method=action,
                    line=line,
                    auth=auth,
                    span=span,
                    base_type=None if cls.has_route else cls.first_base,
                )
            )
    return endpoints, noted


def parse_controller(no_comments: str, code_only: str, auth_attributes: Sequence[str]) -> list[Endpoint]:
    """Endpoints of one controller file; both texts come from `sanitize`."""
    return _parse(no_comments, code_only, auth_attributes)[0]


class _BaseChain:
    """Does the base chain of a controller declare `Route` or `RoutePrefix`? Resolved by the type index."""

    def __init__(self, ctx: BuildContext) -> None:
        self._ctx = ctx
        self._index = ctx.cs_index()
        self._paths = {file_id(e.path): e.path for e in ctx.files_with_suffix(".cs")}
        self._classes: dict[str, list[_Class]] = {}
        self._scopes: dict[str, tuple[set[str], dict[str, str]]] = {}

    def _declared(self, node_id: str) -> list[_Class]:
        if node_id not in self._classes:
            no_comments, code_only = self._ctx.cs_views(self._paths[node_id])
            self._classes[node_id] = list(_classes(code_only, _blocks(no_comments, code_only), set()).values())
        return self._classes[node_id]

    def _scope(self, node_id: str) -> tuple[set[str], dict[str, str]]:
        """Namespaces visible to a file (plain usings, own namespaces and their parents) and its aliases."""
        if node_id not in self._scopes:
            self._scopes[node_id] = file_scope(self._ctx, self._paths[node_id])
        return self._scopes[node_id]

    def declares_route(self, node_id: str, base_type: str) -> tuple[bool, tuple[str, str] | None]:
        """`(a base declares Route/RoutePrefix, (name, reason) of the first base the index cannot place)`.

        Follows the first base type written in `node_id` through in-repo bases. A base that is
        ambiguous or not imported ends the walk with its reason; a base absent from the index
        ends it with no reason, so no framework type name is counted.
        """
        visited: set[tuple[str, str]] = set()
        current: str | None = node_id
        text: str | None = base_type
        while current is not None and text:
            qualifier, name = split_type_name(text)
            imported, aliases = self._scope(current)
            if qualifier is None and name in aliases:  # `using B = Core.Web.Base;` then `class X : B`
                name = split_type_name(aliases[name])[1]
            targets, reason = self._index.resolve(text, current, imported, aliases)
            if reason:
                return False, (name, reason)
            found = [
                (target, cls)
                for target in targets
                for cls in self._declared(target)
                if cls.type_name == name and (target, name) not in visited
            ]
            if not found:
                return False, None
            visited.update((target, name) for target, _ in found)
            if any(cls.has_route for _, cls in found):
                return True, None
            current, text = next(((t, c.first_base) for t, c in found if c.first_base), (None, None))
        return False, None


def extract(ctx: BuildContext) -> ExtractionResult:
    result = ExtractionResult()
    routes = ctx.config.routes
    messaging = ctx.config.messaging if "messaging" in ctx.config.extractors.enabled else None
    handlers = build_handler_map(ctx) if messaging else {}  # cached on the context by messaging
    edges: dict[tuple[str, str], Edge] = {}
    chains = _BaseChain(ctx)

    for entry in ctx.files_with_suffix(".cs", include_tests=False):
        if not any(match_glob(entry.path, glob) for glob in routes.controller_globs):
            continue
        source = file_id(entry.path)
        no_comments, code_only = ctx.cs_views(entry.path)
        endpoints, noted = _parse(no_comments, code_only, routes.auth_attributes)
        for counter, lines in noted.items():
            for line in lines:
                result.bump(counter, f"{entry.path}:{line}")
        result.bump("controllers_total")
        result.node_roles.setdefault(source, set()).add("controller")
        result.node_metadata.setdefault(source, {})["endpoints"] = [
            {"verb": e.verb, "route": e.route, "method": e.method, "line": e.line, "auth": e.auth}
            for e in endpoints
        ]
        sites = list(call_sites(code_only, messaging.dispatch_methods)) if messaging else []
        for endpoint in endpoints:
            result.bump("endpoints_total")
            if endpoint.route == "/":  # no template and no class prefix
                result.bump("endpoints_without_template", f"{entry.path}:{endpoint.line}")
            if endpoint.base_type:
                declares, unresolved = chains.declares_route(source, endpoint.base_type)
                if declares:
                    result.bump("endpoints_inherited_prefix_unknown", f"{entry.path}:{endpoint.line}")
                if unresolved:
                    name, reason = unresolved
                    result.bump("endpoints_base_unresolved", f"{entry.path}:{endpoint.line}: {name} ({reason})")
            dispatched = False
            for site in sites:
                if not endpoint.span[0] <= site.pos < endpoint.span[1]:
                    continue
                message, _ = resolve_dispatch(code_only, no_comments, site, messaging.message_suffixes)
                if message is None:
                    continue
                dispatched = True
                record = {
                    "verb": endpoint.verb,
                    "route": endpoint.route,
                    "message": message,
                    "auth": endpoint.auth,
                    "method": endpoint.method,
                    "line": line_of(code_only, site.pos),
                }
                for target in handlers.get(message, []):
                    if target == source:
                        continue
                    edge = edges.get((source, target))
                    if edge is None:
                        edge = edges[(source, target)] = Edge(
                            source,
                            target,
                            EdgeType.DEPENDS_ON,
                            SourceKind.ROUTE_DISPATCH,
                            confidence=0.85,
                            constraint=Constraint.MUST,
                            metadata={"routes": []},
                        )
                    edge.metadata["routes"].append(record)
            if dispatched:
                result.bump("endpoints_with_dispatch")
    for edge in edges.values():
        names = sorted({r["message"] for r in edge.metadata["routes"]})
        edge.label = "routes dispatch " + ", ".join(names)
    result.edges.extend(edges.values())
    return result
