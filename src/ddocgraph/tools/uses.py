"""graph_uses tool: who uses a member, and on which line, from the compiler-resolved tables."""

from __future__ import annotations

import asyncio
import json
import re
import sqlite3
from collections.abc import Iterable
from typing import NamedTuple

from ddocgraph.budget import DEFAULT_MAX_TOKENS, offset_error, page, page_lists, paging_budget
from ddocgraph.config import Config
from ddocgraph.engine import check_schema
from ddocgraph.extractors.roslyn import shown_name
from ddocgraph.sanitize import clean
from ddocgraph.store import open_reader, read_meta

VIA_NOTE = "a use through a contract (`via`) may reach another implementation"
REGISTRATIONS_NOTE = (
    "registrations are what the code can register: conditions, order and assembly scanning are not evaluated"
)
NO_IMPLEMENTATION_NOTE = (
    "a registration without `implementation` uses a factory or an instance whose type the compiler does not tell"
)
NOT_ENABLED = (
    'the roslyn extractor is not enabled for this graph: add "roslyn" to extractors.enabled '
    "and run graph_build"
)
_DOCUMENTATION_ID = re.compile(r"[TMPFE]:")
_METHOD_ARITY = re.compile(r"``\d+$")

_DECLARED = """
SELECT s.key, s.id, s.project, s.name, s.qualified, s.display, s.kind, f.path, d.line
FROM symbols s JOIN declarations d ON d.symbol = s.key JOIN source_files f ON f.key = d.file
WHERE s.name = ?
"""
_DECLARATIONS = """
SELECT f.path, d.line, s.display
FROM symbols s JOIN declarations d ON d.symbol = s.key JOIN source_files f ON f.key = d.file
WHERE s.key = ?
"""
_BASES = "SELECT base FROM contracts WHERE member = ?"
_IMPLEMENTATIONS = "SELECT member FROM contracts WHERE base = ?"
_USES = """
SELECT f.path, u.line, u.owner, u.form
FROM uses u JOIN source_files f ON f.key = u.file WHERE u.symbol = ?
"""
_UNRESOLVED = """
SELECT f.path, u.line FROM unresolved u JOIN source_files f ON f.key = u.file WHERE u.name = ?
"""


_REGISTRATIONS = """
SELECT f.path, r.line, r.service_name, r.implementation_name, r.lifetime, r.service_key
FROM registrations r JOIN source_files f ON f.key = r.file WHERE r.service = :type OR r.implementation = :type
"""


class _Row(NamedTuple):
    """One declaration of a symbol."""

    key: int
    id: str
    project: str
    name: str
    qualified: str
    display: str
    kind: str
    file: str
    line: int


def _order(row: _Row) -> tuple[str, str, str, int]:
    return row.qualified, row.id, row.file, row.line


def _name(conn: sqlite3.Connection, symbol: str) -> str | None:
    """The simple name `symbol` asks for; None for a documentation id that nothing has."""
    if _DOCUMENTATION_ID.match(symbol):
        found = conn.execute("SELECT name FROM symbols WHERE id = ?", (symbol,)).fetchone()
        return found[0] if found else None
    # Only a display has parentheses and angle brackets: a parameter list, whose types may have dots,
    # and type parameters, which are plain names.
    head = symbol.split("(", 1)[0]
    for constructor in (".ctor", ".cctor"):
        if head.endswith(constructor):
            return constructor
    return head.rsplit(".", 1)[-1].split("<", 1)[0]


def _members(rows: Iterable[_Row]) -> list[list[_Row]]:
    """Rows that are one member: the same id but for parameters and method arity (overloads),
    linked by a shared project or declaring file."""
    stems: dict[str, list[tuple[set[tuple[str, str]], list[_Row]]]] = {}
    for row in rows:
        stem = _METHOD_ARITY.sub("", row.id.split("(", 1)[0])
        marks = {("project", row.project), ("file", row.file)}
        members = [row]
        apart = []
        for other_marks, others in stems.get(stem, []):
            if marks & other_marks:
                marks |= other_marks
                members += others
            else:
                apart.append((other_marks, others))
        stems[stem] = [*apart, (marks, members)]
    return [sorted(members, key=_order) for parts in stems.values() for _, members in parts]


def _matching(conn: sqlite3.Connection, symbol: str, path: str | None) -> list[list[_Row]]:
    """The members `symbol` names, formed from the matching symbols only.

    `path` applies first; then a match by id, display or qualified name beats one by name or
    suffix.
    """
    name = _name(conn, symbol)
    if name is None:
        return []
    declared = [_Row(*row) for row in conn.execute(_DECLARED, (name,))]
    if path is not None:
        # A symbol declared there keeps all its declarations.
        there = {r.key for r in declared if r.file == path}
        declared = [r for r in declared if r.key in there]
    exact = [r for r in declared if symbol in (r.id, r.display, r.qualified)]
    matched = exact or [
        r for r in declared if symbol == r.name or r.qualified.endswith(f".{symbol}")
    ]
    return _members(matched)


def _walk(conn: sqlite3.Connection, step: str, start: Iterable[int]) -> list[int]:
    """Every symbol reached from `start` over contracts, without those of `start`; ends on cycles."""
    queue = list(start)
    seen = set(queue)
    found = []
    while queue:
        for (key,) in conn.execute(step, (queue.pop(),)):
            if key not in seen:
                seen.add(key)
                found.append(key)
                queue.append(key)
    return found


def _declaration_items(found: Iterable[tuple[str, int, str]]) -> list[dict]:
    """Distinct `(file, line, display)`, in that order."""
    return [{"display": display, "file": file, "line": line} for file, line, display in sorted(set(found))]


def _registration_items(conn: sqlite3.Connection, member: list[_Row]) -> list[dict]:
    """The registrations of the type, or of the type that declares the member, as service or implementation."""
    types = set()
    for row in member:
        kind, name = row.id.split(":", 1)
        type_id = row.id if kind == "T" else "T:" + name.split("(", 1)[0].rpartition(".")[0]
        types.add((type_id, row.project))
    found = set()
    for type_ in types:
        for (key,) in conn.execute("SELECT key FROM symbols WHERE id = ? AND project = ?", type_):
            found.update(tuple(row) for row in conn.execute(_REGISTRATIONS, {"type": key}))
    items = []
    for file, line, service, implementation, lifetime, key in sorted(
        found, key=lambda row: tuple(value or "" for value in row)
    ):
        optional = {"implementation": implementation, "lifetime": lifetime, "key": key}
        items.append(
            {
                "service": service,
                **{k: v for k, v in optional.items() if v is not None},
                "file": file,
                "line": line,
            }
        )
    return items


def _use_items(conn: sqlite3.Connection, member: list[_Row]) -> list[dict]:
    """Uses of the member and of everything it implements or overrides."""
    several = len({r.id for r in member}) > 1
    overloads: dict[str, set[int]] = {}
    for row in member:
        overloads.setdefault(row.display if several else "", set()).add(row.key)
    found: set[tuple[str, int, str, str, str, str]] = set()
    for overload, keys in overloads.items():
        named = [(key, "") for key in keys]
        for key in _walk(conn, _BASES, keys):
            display = conn.execute("SELECT display FROM symbols WHERE key = ?", (key,)).fetchone()[0]
            named.append((key, display))
        for key, via in named:
            for file, line, owner, form in conn.execute(_USES, (key,)):
                found.add((file, line, owner, "" if form == "ref" else form, via, overload))
    items = []
    for file, line, owner, form, via, overload in sorted(found):
        optional = {"in": owner, "via": via, "overload": overload, "form": form}
        items.append({"file": file, "line": line, **{k: v for k, v in optional.items() if v}})
    return items


def _possible_items(conn: sqlite3.Connection, member: list[_Row]) -> list[dict]:
    """Lines with a name the compiler did not bind that is written like the member."""
    names = set()
    for row in member:
        name = shown_name(row)
        names.add(name)
        if row.kind in ("class", "constructor") and name.endswith("Attribute"):
            names.add(name.removesuffix("Attribute"))
    found = {tuple(row) for name in names for row in conn.execute(_UNRESOLVED, (name,))}
    return [{"file": file, "line": line} for file, line in sorted(found)]


def _by_file(items: list[dict]) -> list[dict]:
    files: dict[str, list[dict]] = {}
    for item in items:
        files.setdefault(item["file"], []).append({k: v for k, v in item.items() if k != "file"})
    return [{"file": file, "at": at} for file, at in files.items()]


def _undeclared(not_compiled: int) -> list[str]:
    """What to say, when files were not compiled, in an answer about which declarations match."""
    if not_compiled <= 0:
        return []
    return [f"{not_compiled} .cs files were not compiled; what they declare is not known here"]


def _candidates(
    symbol: str, members: list[list[_Row]], not_compiled: int, offset: int, max_tokens: int
) -> dict:
    rows = sorted((r for member in members for r in member), key=_order)
    candidates = list(
        {
            (r.id, r.file, r.line, r.display): {
                "id": r.id,
                "display": r.display,
                "kind": r.kind,
                "file": r.file,
                "line": r.line,
            }
            for r in rows
        }.values()
    )
    try:
        kept, meta, used = page(candidates, offset, json.dumps, max_tokens)
    except ValueError as exc:
        return {"error": str(exc)}
    result = {
        "error": f"{len(members)} different members match {symbol!r}; repeat with a longer dotted "
        "name, one of the ids or `path`",
        "candidates": kept,
        "notes": _undeclared(not_compiled),
        **meta,
    }
    if budget := paging_budget(
        max_tokens, used, len(candidates), meta, "use a longer name or `path`, or follow next_offset"
    ):
        result["budget"] = budget
    return result


def _answer(
    conn: sqlite3.Connection, member: list[_Row], not_compiled: int, offset: int, max_tokens: int
) -> dict:
    keys = {r.key for r in member}
    lists = {
        "declarations": _declaration_items((r.file, r.line, r.display) for r in member),
        "implementations": _declaration_items(
            tuple(row)
            for key in _walk(conn, _IMPLEMENTATIONS, keys)
            for row in conn.execute(_DECLARATIONS, (key,))
        ),
        "registrations": _registration_items(conn, member),
        "uses": _use_items(conn, member),
        "possible_uses": _possible_items(conn, member),
    }
    counts = {name: len(items) for name, items in lists.items()}
    notes = [VIA_NOTE] if any("via" in item for item in lists["uses"]) else []
    if lists["registrations"]:
        notes.append(REGISTRATIONS_NOTE)
        if any("implementation" not in item for item in lists["registrations"]):
            notes.append(NO_IMPLEMENTATION_NOTE)
    if not_compiled > 0:
        notes.append(f"{not_compiled} .cs files were not compiled; uses in them are not listed")

    try:
        kept, meta, used = page_lists(lists, offset, json.dumps, max_tokens)
    except ValueError as exc:
        return {"error": str(exc)}
    result = {
        "symbol": member[0].qualified,
        "kind": member[0].kind,
        "counts": counts,
        **kept,
        "uses": _by_file(kept["uses"]),
        "possible_uses": _by_file(kept["possible_uses"]),
        "notes": notes,
        **meta,
    }
    if budget := paging_budget(
        max_tokens, used, sum(counts.values()), meta, "counts are complete, follow next_offset"
    ):
        result["budget"] = budget
    return result


def _uses(config: Config, symbol: str, path: str | None, max_tokens: int, offset: int) -> dict:
    if (err := offset_error(offset)) is not None:
        return {"error": err}
    max_tokens = max(0, max_tokens)
    with open_reader(config.storage.db_path) as conn:
        meta = read_meta(conn)
        check_schema(meta)
        if "roslyn" not in meta:
            return {"error": NOT_ENABLED}
        not_compiled = json.loads(meta["roslyn"])["files_not_compiled"]
        members = _matching(conn, symbol, path)
        if not members:
            where = f" declared in {path!r} (a repo-relative path)" if path is not None else ""
            error = (
                f"no declaration{where} matches {symbol!r}: give a simple name (Save), a dotted "
                "suffix (OrderService.Save), a whole `display` (App.OrderService.Save(Order)) or a "
                "documentation id (M:App.OrderService.Save(App.Order)), matched case-sensitively; "
                "inherited members are found under the type that declares them"
            )
            return {"error": "; ".join([error, *_undeclared(not_compiled)])}
        if len(members) > 1:
            return _candidates(symbol, members, not_compiled, offset, max_tokens)
        return _answer(conn, members[0], not_compiled, offset, max_tokens)


async def graph_uses(
    config: Config,
    symbol: str,
    path: str | None = None,
    max_tokens: int = DEFAULT_MAX_TOKENS,
    offset: int = 0,
) -> dict:
    """Who uses a C# type or member, and on which line.

    `symbol` is a simple name, a dotted suffix, or, for one overload, a whole `display` as printed
    here or a documentation id; `path`, a repo-relative path, keeps the symbols declared in that
    file. `registrations` says which implementation the type, or the type that declares the member,
    is registered with for dependency injection. Declarations, implementations, registrations, uses
    and possible uses are paged as one stream within max_tokens (0 means unbounded); `counts` is complete. Several matching members give
    `candidates` instead, paged the same way.
    """
    return clean(await asyncio.to_thread(_uses, config, symbol, path, max_tokens, offset))
