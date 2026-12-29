"""Raw SQL at the configured call sites to file-to-table `reads` and `writes` edges.

Every call of a `db.raw_sql.call_methods` name, with or without a receiver, in a non-test `.cs` file
outside `db.raw_sql.exclude` is one site. A table node that already exists (EF6) is reused
untouched; an unknown table gets a node with `origin: raw_sql`.

Counters, each with `path:line` samples.
- Per site, `sql_sites_total` and exactly one of `sql_resolved_<origin>`, `sql_unresolved_<reason>`,
  `sql_lambda_wrapper` or `sql_lambda_wrapper_no_inner_site` (no other site starts inside the
  wrapper's arguments: the signal for a gap in `call_methods`).
- Per site: `sql_parse_failed`, `sql_unsupported_statement`, `sql_no_tables` (parsed, with no table
  reference of any kind and no unsupported statement), `sql_value_interpolation_sites`.
- Per table reference: `sql_dynamic_table`, `sql_temp_table`, `sql_table_variable`, `sql_ddl_ref`,
  `sql_cross_database`.
- Per table: `sql_table_unmatched`.

`value_interpolation` (edge) and `sql_value_interpolation_sites` cover any hole outside table
position. The narrower value-position findings of the `sql_value_interpolation` anomaly rule are
stored on the file node as `sql_value_findings`.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from ddocgraph.csharp_text import call_sites, line_of, member_name, member_span
from ddocgraph.extractors.base import ExtractionResult
from ddocgraph.inventory import match_glob
from ddocgraph.models import Constraint, Edge, EdgeType, Node, NodeType, SourceKind, file_id, table_id
from ddocgraph.sqltext import (
    HOLE_MARK,
    ParseFailure,
    TableRef,
    Unresolved,
    hole_position,
    resolve_sql_argument,
    table_refs,
    with_placeholders,
)

if TYPE_CHECKING:
    from ddocgraph.context import BuildContext

_SAMPLE_SQL_CHARS = 120
_EDGE_TYPES = {"read": EdgeType.READS, "write": EdgeType.WRITES}


def extract(ctx: BuildContext) -> ExtractionResult:
    result = ExtractionResult()
    config = ctx.config.db
    raw_sql = config.raw_sql
    nodes: dict[str, Node] = {}
    edges: dict[tuple[str, str, str, str], Edge] = {}

    def table_node(ref: TableRef, where: str) -> str:
        schema = ref.schema or config.default_schema
        key = table_id(schema, ref.name)
        if not ctx.has_node(key) and key not in nodes:
            metadata = {"schema": schema, "origin": "raw_sql"}
            nodes[key] = Node(key, NodeType.DB_TABLE, f"{schema}.{ref.name}", ref.name, "database", metadata=metadata)
            result.bump("sql_table_unmatched", f"{where}: {key}")
        return key

    def tables_of(sql: str, where: str) -> list[tuple[EdgeType, str]]:
        """`(edge type, table id)` of one parsed site, the refs that are no table counted."""
        refs = table_refs(sql, config.dialect)
        if isinstance(refs, ParseFailure):
            result.bump("sql_parse_failed", f"{where}: {sql[:_SAMPLE_SQL_CHARS]}")
            return []
        if not refs:
            result.bump("sql_no_tables", where)
        if any(ref.op == "unsupported" for ref in refs):
            result.bump("sql_unsupported_statement", f"{where}: {sql[:_SAMPLE_SQL_CHARS]}")
        found: dict[tuple[EdgeType, str], None] = {}
        for ref in refs:
            if ref.op == "unsupported":
                continue
            if ref.op == "ddl":
                result.bump("sql_ddl_ref", where)
            elif ref.op.startswith("temp_"):
                result.bump("sql_temp_table", where)
            elif ref.op.startswith("var_"):
                dynamic = HOLE_MARK in f"{ref.catalog}.{ref.schema}.{ref.name}"
                result.bump("sql_dynamic_table" if dynamic else "sql_table_variable", where)
            else:
                if ref.catalog:
                    result.bump("sql_cross_database", where)
                found[_EDGE_TYPES[ref.op], table_node(ref, where)] = None
        return list(found)

    for entry in ctx.files_with_suffix(".cs", include_tests=False):
        if any(match_glob(entry.path, pattern) for pattern in raw_sql.exclude):
            continue
        no_comments, code_only = ctx.cs_views(entry.path)
        source = file_id(entry.path)
        findings: list[dict] = []
        sites = list(call_sites(code_only, raw_sql.call_methods, include_bare=True))
        for site in sites:
            line = line_of(no_comments, site.pos)
            where = f"{entry.path}:{line}"
            result.bump("sql_sites_total", where)
            sql = resolve_sql_argument(no_comments, code_only, site)
            if isinstance(sql, Unresolved):
                if sql.reason == "lambda_wrapper":
                    start, end = site.args_span
                    inner = any(start <= other.pos < end for other in sites)
                    result.bump("sql_lambda_wrapper" if inner else "sql_lambda_wrapper_no_inner_site", where)
                else:
                    result.bump(f"sql_unresolved_{sql.reason}", where)
                continue
            result.bump(f"sql_resolved_{sql.origin}", where)
            text = with_placeholders(sql)
            method = member_name(code_only, member_span(code_only, site.pos))
            interpolated = False
            for number, hole in enumerate(sql.holes):
                position = hole_position(text[: text.index(f"{HOLE_MARK}{number}")], hole.quoted)
                interpolated = interpolated or position != "table"
                if position == "value":
                    findings.append({"method": method, "line": line, "api": site.name, "hole": hole.expr})
            if interpolated:
                result.bump("sql_value_interpolation_sites", where)
            for type_, table in tables_of(text, where):
                edge = Edge(
                    source, table, type_, SourceKind.RAW_SQL,
                    confidence=0.85, constraint=Constraint.MUST, metadata={"sites": []},
                )  # fmt: skip
                edge = edges.setdefault(edge.key, edge)
                edge.metadata["sites"].append(
                    {"method": method, "line": line, "api": site.name, "origin": sql.origin}
                )
                if interpolated:
                    edge.metadata["value_interpolation"] = True
        if findings:
            result.node_metadata[source] = {"sql_value_findings": findings}

    result.nodes.extend(nodes.values())
    result.edges.extend(edges.values())
    return result
