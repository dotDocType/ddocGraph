"""SQL text of a call site and the tables it reads and writes.

Resolution is textual and stays inside the calling file: a literal, a `+` concatenation, a local
assigned once in the member, or a `const string` / `static readonly string` field of the calling type
or of a type around it in the same file. Every site has exactly one outcome, a `SqlText` or an
`Unresolved` reason.

`table_refs` parses the resolved text (holes replaced by `@__hN`) with sqlglot. Write targets come
from the DML nodes, `DROP` operands are `ddl`; every other table node is a read.

A text is reported as `unsupported` when sqlglot falls back on `exp.Command`, when it drops a
statement (mostly DML right after an `IF`/`WHILE` condition, or first in an `ELSE BEGIN`), which shows
as more statement keywords than statement nodes, and for `EXEC('...')`. The target of a dropped
`DELETE` is never a read.

Known misses: `INSERT ... EXEC`, `DELETE ... OUTPUT`, `UPDATE TOP (n)` and some other statements
right after an `IF` condition do not parse; the tables inside an unsupported statement are not listed;
a dropped statement of another kind (`ELSE BEGIN DROP TABLE t; END`) is not reported;
a write through a CTE target (`WITH c AS (...) DELETE FROM c`) is not reported as a write.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError
from sqlglot.tokens import TokenType

from ddocgraph.csharp_text import (
    CallSite,
    enclosing_type_open,
    innermost_type_open,
    member_span,
    read_string_literal,
    split_top_level_args,
)

_IDENT = r"[A-Za-z_]\w*"
_IDENT_ONLY = re.compile(rf"@?{_IDENT}")
_NOT_IDENTIFIERS = frozenset({"null", "true", "false", "this", "default"})
_NAMED_ARG = re.compile(rf"{_IDENT}\s*:(?!:)\s*")
_LAMBDA = re.compile(rf"(?:static\s+)?(?:async\s+)?(?:\((?:[^()]|\([^()]*\))*\)|@?{_IDENT})\s*=>")
_METHOD_CALL = re.compile(
    rf"(?:await\s+)?(?:{_IDENT}\s*[?!]?\s*\.\s*)*{_IDENT}\s*(?:<[^()]*>)?\s*\([\s\S]*\)"
)
_DOTTED_MEMBER = re.compile(rf"(?:global::)?{_IDENT}(?:\s*[?!]?\s*\.\s*{_IDENT})+")
_BODY_START = re.compile(r"\{|=>")
_TO_STRING = re.compile(rf"({_IDENT})\s*\.\s*ToString\s*\(\s*\)")
_NEW_BUILDER = r"new\s+(?:System\s*\.\s*Text\s*\.\s*)?StringBuilder\b"
_MAX_DEPTH = 3
# A hole (`with_placeholders`) that is, or is part of, a table, schema or database name.
HOLE_MARK = "@__h"
_TABLE_POSITION = re.compile(
    r"\b(?:FROM|JOIN|INTO|INSERT|UPDATE|TABLE|MERGE|USING|DELETE)\s+"
    r"(?:[\w\[\]@#$]+\s*\.\s*)*[\w\[\]#$]*$",
    re.I,
)
_TABLE_NAME = r"(?:\[[^\]]*\]|\"[^\"]*\"|[\w@#$.])+"
_TABLE_ALIAS_AND_HINT = r"(?:\s+(?:AS\s+)?[\w\[\]]+)?(?:\s*(?:WITH\s*)?\((?:[^()]|\([^()]*\))*\))?"
# A further entry of a comma-separated `FROM` list.
_FROM_LIST = re.compile(
    rf"\bFROM\s+(?:{_TABLE_NAME}{_TABLE_ALIAS_AND_HINT}\s*,\s*)+(?:[\w\[\]@#$]+\s*\.\s*)*[\w\[\]#$]*$",
    re.I,
)
# The right side of a comparison.
_AFTER_COMPARISON = re.compile(r"(?:=|<|>|\bLIKE\b)\s*$", re.I)
_SQL_STRING = re.compile(r"'[^']*'")
# Strings, comments and quoted names, so that an apostrophe in the last two opens nothing; group 1 is
# an unclosed quote.
_STRING_OR_COMMENT = re.compile(r"'[^']*'|--[^\n]*|/\*[\s\S]*?\*/|\[[^\]]*\]|\"[^\"]*\"|(')")
_FALLBACK_WARNING = "Falling back to parsing as a 'Command'"
_STATEMENTS = {
    TokenType.SELECT: exp.Select,
    TokenType.INSERT: exp.Insert,
    TokenType.UPDATE: exp.Update,
    TokenType.DELETE: exp.Delete,
    TokenType.MERGE: exp.Merge,
    TokenType.TRUNCATE: exp.TruncateTable,
}
# Words (and the comma) after which a statement keyword starts no statement: `WHEN MATCHED THEN UPDATE`,
# `AFTER INSERT, UPDATE`, `GRANT SELECT`, `ON CONFLICT DO UPDATE`, `ON DUPLICATE KEY UPDATE`.
_NOT_A_STATEMENT_AFTER = frozenset({"THEN", "FOR", "OF", "AFTER", "GRANT", "REVOKE", "DENY", "DO", "KEY", ","})
# `ON DELETE CASCADE` is a foreign-key action, `SET NOCOUNT ON DELETE FROM t` is a statement.
_FOREIGN_KEY_ACTIONS = frozenset({"CASCADE", "SET", "NO", "RESTRICT"})

# `table_refs` reports each statement it cannot model, so sqlglot's own warning adds nothing.
logging.getLogger("sqlglot").addFilter(lambda record: _FALLBACK_WARNING not in record.getMessage())


@dataclass
class Hole:
    start: int  # offsets into `SqlText.text`
    end: int
    expr: str
    quoted: bool = False  # set by `with_placeholders`


@dataclass
class SqlText:
    text: str  # decoded; each hole stays in it as written
    holes: list[Hole]
    origin: str  # inline, concat, local_var, file_const


@dataclass
class Unresolved:
    reason: str  # lambda_wrapper, helper_method, cross_member, reassigned, not_a_string


def resolve_sql_argument(no_comments: str, code_only: str, site: CallSite) -> SqlText | Unresolved:
    """The first argument of `site` that yields a string, else why the first argument yields none.

    A positional first argument that yields a string is the SQL. Otherwise the arguments whose names
    start with `sql` are tried, `sql` itself first; when none yields a string, the outcome is theirs if
    one is named `sql` or the first argument is named too. No other named later argument is the SQL.
    Later positional arguments are tried only when the first one cannot be a string (`not_a_string`).
    An unresolved first argument is the SQL, so a later literal is another parameter (Dapper
    `splitOn: "Id"`); only a dotted first argument, which may be an enum member, yields to a string in
    the next positional argument.
    `no_comments` and `code_only` are the two views from `csharp_text.sanitize`.
    """
    args = split_top_level_args(code_only, site.args_span, no_comments)
    if not args:
        return Unresolved("not_a_string")
    member = member_span(code_only, site.pos)
    values: list[tuple[bool, int, int]] = []  # (is named, value start, value end)
    named_sql: list[tuple[int, int]] = []
    sql_is_named = False  # an argument named exactly `sql`
    for a, b in args:
        named = _NAMED_ARG.match(no_comments, a, b)  # in code_only `\s*` would eat a blanked literal
        if named and named.group().lower().startswith("sql"):
            exact = named.group().rstrip(": \t\r\n").lower() == "sql"
            sql_is_named = sql_is_named or exact
            named_sql.insert(0 if exact else len(named_sql), (named.end(), b))
        values.append((named is not None, named.end() if named else a, b))
    first_is_named, a, b = values[0]
    is_lambda = _LAMBDA.match(code_only, a, b) is not None
    first = Unresolved("lambda_wrapper") if is_lambda else _resolve(no_comments, code_only, a, b, member, 0)
    if named_sql and (first_is_named or isinstance(first, Unresolved)):
        candidates = [_resolve(no_comments, code_only, start, end, member, 0) for start, end in named_sql]
        text = next((found for found in candidates if isinstance(found, SqlText)), None)
        if text or sql_is_named or first_is_named:
            return text or candidates[0]
    if isinstance(first, SqlText) or is_lambda:
        return first
    later = values[1:]
    if first.reason != "not_a_string":
        dotted = _DOTTED_MEMBER.fullmatch(code_only, a, b)
        later = later[:1] if dotted else []
    for named, a, b in later:
        if named:
            continue
        found = _resolve(no_comments, code_only, a, b, member, 0)
        if isinstance(found, SqlText):
            return found
    return first


def with_placeholders(sql: SqlText) -> str:
    """`sql.text` with hole N replaced by `@__hN`; marks each hole that sits directly inside `'...'`."""
    out: list[str] = []
    done = 0
    for number, hole in enumerate(sql.holes):
        hole.quoted = sql.text[: hole.start].endswith("'") and sql.text.startswith("'", hole.end)
        out += [sql.text[done : hole.start], f"@__h{number}"]
        done = hole.end
    return "".join(out) + sql.text[done:]


def hole_position(before: str, quoted: bool) -> str:
    """Where a hole stands, from the SQL text before it: `table`, `value` or `other`.

    `value` is a hole inside a string literal, one on the right of a comparison, or one inside
    `IN (...)`.
    """
    if any(token.group(1) for token in _STRING_OR_COMMENT.finditer(before)):
        return "value"
    if _TABLE_POSITION.search(before) or _FROM_LIST.search(before):
        return "table"
    if quoted or _AFTER_COMPARISON.search(before) or _inside_in_list(before):
        return "value"
    return "other"


def _inside_in_list(before: str) -> bool:
    masked = _SQL_STRING.sub(lambda m: " " * len(m.group()), before)
    stack: list[bool] = []  # per open parenthesis: does it follow IN
    for i, char in enumerate(masked):
        if char == "(":
            stack.append(re.search(r"\bIN\s*$", masked[:i], re.I) is not None)
        elif char == ")" and stack:
            stack.pop()
    return any(stack)


@dataclass(frozen=True)
class TableRef:
    schema: str | None
    name: str  # `#t`, `##t`, `@t` and hole placeholders keep their prefix
    op: str  # read, write, ddl, unsupported (no table); `temp_` or `var_` before read/write
    catalog: str | None = None  # database of a three-part name, `server.database` of a four-part one


@dataclass(frozen=True)
class ParseFailure:
    error: str


def table_refs(sql: str, dialect: str) -> list[TableRef] | ParseFailure:
    """The tables of every statement in `sql`, one ref per table node.

    A text with a statement that is not modelled adds one `TableRef(None, "", "unsupported")`.
    """
    try:
        trees = [tree for tree in sqlglot.parse(sql, read=dialect) if tree is not None]
        unsupported = _drops_a_statement(sql, dialect, trees)
    except SqlglotError as exc:
        return ParseFailure(str(exc))
    refs = [TableRef(None, "", "unsupported")] if unsupported else []
    return refs + [ref for tree in trees for ref in _statement_refs(tree, sql)]


def _drops_a_statement(sql: str, dialect: str, trees: list[exp.Expression]) -> bool:
    """True when the text holds a statement that `trees` does not model."""
    if any(tree.find(exp.Command) for tree in trees):
        return True
    written = dict.fromkeys(_STATEMENTS, 0)
    tokens = sqlglot.tokenize(sql, read=dialect)
    for before, token, after in zip([None, *tokens], tokens, [*tokens[1:], None], strict=False):
        if token.token_type is TokenType.EXECUTE and after and after.token_type is TokenType.L_PAREN:
            return True
        if token.token_type not in written or (before and before.text.upper() in _NOT_A_STATEMENT_AFTER):
            continue
        if token.token_type is TokenType.MERGE and after and after.token_type in (TokenType.JOIN, TokenType.UNION):
            continue  # a join hint
        if before and before.text.upper() == "ON" and after and after.text.upper() in _FOREIGN_KEY_ACTIONS:
            continue
        written[token.token_type] += 1
    for kind, count in written.items():
        nodes = (node for tree in trees for node in tree.find_all(_STATEMENTS[kind]))
        if count > sum(not isinstance(node.parent, exp.When) for node in nodes):
            return True
    return False


def _statement_refs(tree: exp.Expression, sql: str) -> list[TableRef]:
    writes, placeholders = _write_targets(tree)
    write_ids = {id(table) for table in writes}
    cte_names = {cte.alias_or_name.lower() for cte in tree.find_all(exp.CTE)}
    refs = []
    skipped = placeholders | {id(table) for table in _swallowed_targets(tree)}
    for table in tree.find_all(exp.Table):
        if id(table) in skipped:
            continue
        op = "write" if id(table) in write_ids else "read"
        if op == "read" and table.find_ancestor(exp.Execute, exp.ExecuteSql, exp.Use, exp.Grant, exp.Revoke):
            continue
        if isinstance(table.parent, exp.Drop) and table.parent.args.get("kind") not in ("TABLE", "VIEW"):
            continue  # an index, constraint or procedure
        identifier, schema, catalog = table.this, _qualifier(table, "db"), _qualifier(table, "catalog")
        if isinstance(identifier, exp.Dot):  # four-part: `server.database.schema.table`
            catalog = f"{catalog}.{schema or ''}"
            schema = _name(identifier.this)
            identifier = identifier.expression
        if not isinstance(identifier, (exp.Identifier, exp.Parameter)):  # table-valued function
            continue
        if not schema and not catalog and table.name.lower() in cte_names:
            continue
        if isinstance(identifier, exp.Parameter):
            name = f"@{identifier.this.name}"
        elif identifier.args.get("temporary"):
            name = f"#{table.name}"
        elif re.search(rf"##{re.escape(table.name)}\b", sql, re.I):  # sqlglot drops `##` and its flag
            name = f"##{table.name}"
        else:
            name = table.name
        if table.find_ancestor(exp.Create, exp.Alter, exp.Drop):
            op = "ddl"
        elif name.startswith("#"):
            op = f"temp_{op}"
        elif name.startswith("@") or HOLE_MARK in f"{catalog}.{schema}.{name}":
            op = f"var_{op}"
        refs.append(TableRef(schema, name, op, catalog))
    return refs


def _swallowed_targets(tree: exp.Expression) -> list[exp.Expression]:
    """The targets of a `DELETE` that sqlglot took for an alias, which look like reads.

    `SELECT 1 DELETE FROM B` parses as `SELECT 1 AS DELETE FROM B`, and `IF x DELETE FROM B` as the
    condition `x AS DELETE` followed by `SELECT * FROM B`.
    """
    targets = []
    for alias in tree.find_all(exp.Alias):
        name = alias.args.get("alias")
        if alias.alias.upper() != "DELETE" or not isinstance(name, exp.Identifier) or name.args.get("quoted"):
            continue
        select = alias.parent
        if isinstance(select, (exp.IfBlock, exp.WhileBlock)):
            block = select.args.get("true") or select.args.get("body")
            select = block.expressions[0] if block and block.expressions else None
        source = select.args.get("from_") if isinstance(select, exp.Select) else None
        if source:
            targets.append(source.this)
    return targets


def _qualifier(table: exp.Table, key: str) -> str | None:
    return _name(table.args.get(key))


def _name(node: exp.Expression | str | None) -> str | None:
    if isinstance(node, exp.Parameter):
        return f"@{node.this.name}"
    # an omitted schema (`db..t`) is stored as an empty string, not a node
    return node.name or None if isinstance(node, exp.Expression) else None


def _write_targets(tree: exp.Expression) -> tuple[list[exp.Table], set[int]]:
    """The table nodes written by any DML node of `tree`, and the ids of the alias placeholders."""
    writes: list[exp.Expression] = []
    placeholders: set[int] = set()
    for node in tree.find_all(exp.Expression):
        if isinstance(node, exp.Delete):
            listed = node.args.get("tables") or []
            if not isinstance(node.this, exp.Expression):  # `DELETE t WHERE ...`: the list holds the table
                writes += listed
                continue
            joined = _with_joins(node.this)
            hits = []
            for entry in listed:
                placeholders.add(id(entry))
                hits += [t for t in joined if t.alias_or_name.lower() == entry.name.lower()][:1]
            writes += hits or [node.this]
        elif isinstance(node, exp.Update) and isinstance(node.this, exp.Table):
            target = node.this
            source = node.args.get("from_")
            aliased = [
                t
                for t in _with_joins(source.this if source else None)
                if not target.db and t.alias_or_name.lower() == target.name.lower()
            ]
            if aliased:
                placeholders.add(id(target))
            writes.append(aliased[0] if aliased else target)
        elif isinstance(node, exp.Insert):
            writes.append(node.this.this if isinstance(node.this, exp.Schema) else node.this)
        elif isinstance(node, exp.Merge):
            writes.append(node.this)
        elif isinstance(node, exp.Select) and node.args.get("into") is not None:
            writes.append(node.args["into"].this)
        elif isinstance(node, exp.TruncateTable):
            writes += node.find_all(exp.Table)
    return [w for w in writes if isinstance(w, exp.Table)], placeholders


def _with_joins(source: exp.Expression | None) -> list[exp.Expression]:
    """The FROM source and its joined entries, derived tables included so their aliases resolve."""
    if source is None:
        return []
    if isinstance(source, exp.Subquery) and isinstance(source.this, exp.Table):  # `FROM (a JOIN b ...)`
        sources = _with_joins(source.this)
    else:
        sources = [source]
    return sources + [join.this for join in source.args.get("joins") or []]


def _resolve(
    no_comments: str, code_only: str, a: int, b: int, member: tuple[int, int], depth: int
) -> SqlText | Unresolved:
    """Resolve the expression at `[a, b)`; `member` is the span where its identifiers are assigned."""
    while a < b and no_comments[a].isspace():
        a += 1
    while b > a and no_comments[b - 1].isspace():
        b -= 1
    if a >= b or _LAMBDA.match(code_only, a, b):
        return Unresolved("not_a_string")
    parts = _plus_operands(code_only, a, b)
    if len(parts) > 1:
        return _concatenation(no_comments, code_only, parts, member, depth)
    if code_only[a] == "(" and _end_of_expression(code_only, a + 1, b) == b - 1 and code_only[b - 1] == ")":
        return _resolve(no_comments, code_only, a + 1, b - 1, member, depth)
    literal = read_string_literal(no_comments, a)
    if literal is not None and literal.end == b:
        return SqlText(literal.value, [Hole(*hole) for hole in literal.holes], "inline")
    if _IDENT_ONLY.fullmatch(code_only, a, b):
        name = code_only[a:b].lstrip("@")
        if name in _NOT_IDENTIFIERS:
            return Unresolved("not_a_string")
        return _identifier(no_comments, code_only, name, member, depth)
    if _DOTTED_MEMBER.fullmatch(code_only, a, b):
        return Unresolved("cross_member")
    if _METHOD_CALL.fullmatch(code_only, a, b):
        builder = _TO_STRING.fullmatch(code_only, a, b)
        if builder and _is_string_builder(code_only, builder.group(1), member):
            return Unresolved("reassigned")
        return Unresolved("helper_method")
    return Unresolved("not_a_string")


def _concatenation(
    no_comments: str, code_only: str, parts: list[tuple[int, int]], member: tuple[int, int], depth: int
) -> SqlText | Unresolved:
    """Join the operands of a `+` chain; an operand that is not a string becomes a hole."""
    text = ""
    holes: list[Hole] = []
    literal_seen = False
    for a, b in parts:
        piece = _resolve(no_comments, code_only, a, b, member, depth + 1)
        if isinstance(piece, SqlText):
            holes += [Hole(len(text) + h.start, len(text) + h.end, h.expr) for h in piece.holes]
            text += piece.text
            literal_seen = literal_seen or bool(piece.text.strip())
        else:
            expr = no_comments[a:b].strip()
            holes.append(Hole(len(text), len(text) + len(expr), expr))
            text += expr
    return SqlText(text, holes, "concat") if literal_seen else Unresolved("not_a_string")


def _identifier(
    no_comments: str, code_only: str, name: str, member: tuple[int, int], depth: int
) -> SqlText | Unresolved:
    if depth > _MAX_DEPTH:
        return Unresolved("not_a_string")
    if _is_string_builder(code_only, name, member):
        return Unresolved("reassigned")
    assignment = re.compile(rf"(?<![\w.]){name}\s*(\+=|\?\?=|=(?![=>]))")
    if _is_parameter(code_only, name, member):
        body = _BODY_START.search(code_only, *member)
        assigned = body is not None and assignment.search(code_only, body.end(), member[1])
        return Unresolved("reassigned" if assigned else "cross_member")
    hits = list(assignment.finditer(code_only, *member))
    if hits:
        if len(hits) > 1 or hits[0].group(1) != "=":
            return Unresolved("reassigned")
        start = hits[0].end()
        end = _initialiser_end(no_comments, code_only, start, member[1])
        found = _resolve(no_comments, code_only, start, end, member, depth + 1)
        origin = "local_var"
    else:
        const = _const_field(code_only, name, member[0])
        if const is None:
            return Unresolved("cross_member")
        end = _initialiser_end(no_comments, code_only, const.end(), len(code_only))
        scope = member_span(code_only, const.start())
        found = _resolve(no_comments, code_only, const.end(), end, scope, depth + 1)
        origin = "file_const"
    return SqlText(found.text, found.holes, origin) if isinstance(found, SqlText) else found


def _const_field(code_only: str, name: str, pos: int) -> re.Match[str] | None:
    """The `name` constant declared directly in the type body around `pos`, else in an enclosing one."""
    declaration = rf"\b(?:const|static\s+readonly)\s+string\s+{name}\s*=(?![=>])"
    found = list(re.finditer(declaration, code_only))
    type_open = innermost_type_open(code_only, pos)
    while type_open >= 0:
        for const in found:
            body = code_only[type_open + 1 : const.start()]
            # equal braces: a member of the body, not a local of one of its methods
            if innermost_type_open(code_only, const.start()) == type_open and body.count("{") == body.count("}"):
                return const
        type_open = enclosing_type_open(code_only, type_open)
    return None


def _is_parameter(code_only: str, name: str, member: tuple[int, int]) -> bool:
    """True when `name` is declared in the parameter list of the member header."""
    header = _BODY_START.split(code_only[member[0] : member[1]], maxsplit=1)[0]
    return re.search(rf"[\w>\])?]\s+@?{name}\s*(?:[,)]|=(?![=>]))", header) is not None


def _is_string_builder(code_only: str, name: str, member: tuple[int, int]) -> bool:
    declared = re.compile(rf"\bStringBuilder\s+{name}\b|(?<![\w.]){name}\s*=\s*{_NEW_BUILDER}")
    return declared.search(code_only, *member) is not None


def _initialiser_end(no_comments: str, code_only: str, start: int, limit: int) -> int:
    """End of the initialiser at `start`: a top-level comma begins the next declarator."""
    end = _end_of_expression(code_only, start, limit)
    pieces = split_top_level_args(code_only, (start, end), no_comments)
    return pieces[0][1] if pieces else end


def _end_of_expression(code_only: str, start: int, limit: int) -> int:
    """Offset of the `;` or unmatched closing bracket that ends the expression at `start`."""
    depth = 0
    for i in range(start, limit):
        char = code_only[i]
        if char in "([{":
            depth += 1
        elif char in ")]}":
            depth -= 1
            if depth < 0:
                return i
        elif char == ";" and depth == 0:
            return i
    return limit


def _plus_operands(code_only: str, a: int, b: int) -> list[tuple[int, int]]:
    """Spans of the operands of the top-level binary `+` chain in `[a, b)`."""
    parts: list[tuple[int, int]] = []
    depth, start = 0, a
    for i in range(a, b):
        char = code_only[i]
        if char in "([{":
            depth += 1
        elif char in ")]}":
            depth -= 1
        elif char == "+" and depth == 0 and code_only[i - 1] != "+" and code_only[i + 1] not in "+=":
            parts.append((start, i))
            start = i + 1
    parts.append((start, b))
    return parts
