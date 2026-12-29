import shutil
from pathlib import Path

import pytest

from conftest import fnode, make_config, serve_graph
from ddocgraph import engine
from ddocgraph.context import BuildContext
from ddocgraph.extractors import ef6_tables, files, raw_sql
from ddocgraph.extractors.base import ExtractionResult
from ddocgraph.inventory import assign_modules, walk
from ddocgraph.models import Constraint, EdgeType, SourceKind, Tier
from ddocgraph.pipeline import run_build
from ddocgraph.sqltext import TableRef, table_refs
from ddocgraph.tools.anomalies import graph_anomalies

FIXTURES = Path(__file__).parent / "fixtures"
CALL_METHODS = ["QueryAsync", "QuerySingleAsync", "ExecuteAsync"]


def _config(tmp_path, cases=(), placed: dict[str, str] | None = None, ef6: bool = False):
    """A repo holding the named sql_cases (at its root, or where `placed` puts them)."""
    root = tmp_path / "repo"
    root.mkdir()
    if ef6:
        shutil.copytree(FIXTURES / "ef6_small", root, dirs_exist_ok=True)
    for rel, case in {**{f"{c}.cs": c for c in cases}, **(placed or {})}.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(FIXTURES / "sql_cases" / f"{case}.cs", root / rel)
    db = {
        "dialect": "tsql",
        "default_schema": "dbo",
        "raw_sql": {"call_methods": CALL_METHODS, "exclude": ["**/Migrations/**"]},
    }
    enabled = ["files", "raw_sql"]
    if ef6:
        db["ef6"] = {"config_base_types": ["EntityTypeConfiguration"], "pluralize": False, "schema_attributes": []}
        enabled.append("ef6_tables")
    return make_config(tmp_path, root, extractors={"enabled": enabled}, db=db)


def _extract(tmp_path, *cases, placed=None, ef6=False):
    config = _config(tmp_path, cases, placed, ef6)
    ctx = BuildContext(config, assign_modules(walk(config, ExtractionResult()), {}))
    ctx.add_result("files", files.extract(ctx))
    if ef6:
        ctx.add_result("ef6_tables", ef6_tables.extract(ctx))
    return raw_sql.extract(ctx)


def _refs(result) -> set[tuple[str, str]]:
    return {(str(e.type), e.target_id.removeprefix("table:")) for e in result.edges}


def test_select_join_reads_both_tables(tmp_path):
    result = _extract(tmp_path, "SelectJoin")
    assert _refs(result) == {("reads", "dbo.pedido"), ("reads", "dbo.item")}
    edge = result.edges[0]
    assert (edge.source_id, edge.source_kind, edge.confidence, edge.constraint, edge.tier) == (
        "file:SelectJoin.cs", SourceKind.RAW_SQL, 0.85, Constraint.MUST, Tier.INFERRED,
    )  # fmt: skip
    assert "value_interpolation" not in edge.metadata
    assert result.counters["sql_sites_total"] == result.counters["sql_resolved_inline"] == 1


def test_cte_name_is_not_a_table(tmp_path):
    result = _extract(tmp_path, "CteSelect")
    assert _refs(result) == {("reads", "dbo.pedido"), ("reads", "dbo.item")}


def test_delete_simple_writes(tmp_path):
    assert _refs(_extract(tmp_path, "DeleteSimple")) == {("writes", "dbo.archivedorder")}


def test_delete_alias_target_writes_target_and_reads_join(tmp_path):
    result = _extract(tmp_path, "DeleteAliasTarget")
    assert _refs(result) == {("writes", "dbo.messageread"), ("reads", "dbo.message")}


def test_update_from_join(tmp_path):
    result = _extract(tmp_path, "UpdateFromJoin")
    assert _refs(result) == {("writes", "dbo.batch"), ("reads", "dbo.src")}


def test_insert_select_writes_and_reads(tmp_path):
    result = _extract(tmp_path, "InsertSelect")
    assert _refs(result) == {("writes", "dbo.destino"), ("reads", "dbo.origem")}


def test_merge_writes_target_reads_source(tmp_path):
    result = _extract(tmp_path, "MergeInto")
    assert _refs(result) == {("writes", "dbo.tgt"), ("reads", "dbo.src")}


def test_omitted_schema_three_part_name(tmp_path):
    result = _extract(tmp_path, "OmittedSchema")
    assert _refs(result) == {("reads", "dbo.cliente")}
    assert result.counters["sql_cross_database"] == 1
    assert result.counters["sql_temp_table"] == 1
    assert result.samples["sql_cross_database"] == ["OmittedSchema.cs:7"]


def test_alias_resolved_after_derived_table(tmp_path):
    result = _extract(tmp_path, "DerivedFirst")
    assert _refs(result) == {("writes", "dbo.a"), ("writes", "dbo.b"), ("reads", "dbo.z")}


@pytest.mark.parametrize(
    "sql",
    ["UPDATE a SET x = 1 FROM (SELECT * FROM Z) a", "DELETE a FROM (SELECT * FROM Z) a"],
)
def test_alias_of_derived_table_is_no_table(sql):
    assert table_refs(sql, "tsql") == [TableRef(None, "Z", "read")]


@pytest.mark.parametrize(
    "sql",
    ["UPDATE a SET x = 1 FROM (A a JOIN B b ON 1 = 1)", "DELETE a FROM (A a JOIN B b ON 1 = 1)"],
)
def test_alias_resolved_inside_parenthesised_join(sql):
    assert {(r.name, r.op) for r in table_refs(sql, "tsql")} == {("A", "write"), ("B", "read")}


def test_dbo_brackets_case_converge_on_ef6_node(tmp_path):
    config = _config(tmp_path, ["ColorQueries"], ef6=True)
    report = run_build(config)
    assert report.status == "ok"
    g = engine.get_graph(config)
    assert [n for n in g.nodes if n.endswith(".color")] == ["table:dbo.color"]
    meta = g.nodes["table:dbo.color"]["metadata"]
    assert (meta["origin"], meta["entity"], meta["config_file"]) == ("ef6", "Color", "Maps/ColorMap.cs")
    edge = g.edges["file:ColorQueries.cs", "table:dbo.color"]
    assert [s["method"] for s in edge["metadata"]["sites"]] == ["Upper", "Bracketed"]
    join = g.nodes["table:dbo.accountrole"]["metadata"]
    assert join == {"schema": "dbo", "origin": "ef6", "entity": "Account", "config_file": "Maps/AccountMap.cs", "join": True}
    assert g.edges["file:ColorQueries.cs", "table:dbo.accountrole"]["type"] == "reads"
    assert "sql_table_unmatched" not in report.counters["raw_sql"]
    assert "nodes_duplicate_id" not in report.counters["raw_sql"]


def test_unknown_table_gets_raw_sql_origin_node(tmp_path):
    result = _extract(tmp_path, "UnknownTable")
    nodes = {n.id: n for n in result.nodes}
    assert set(nodes) == {"table:vendas.resumoview", "table:dbo.cliente"}
    view = nodes["table:vendas.resumoview"]
    assert (view.path, view.name, view.module) == ("Vendas.ResumoView", "ResumoView", "database")
    assert view.metadata == {"schema": "Vendas", "origin": "raw_sql"}
    assert result.counters["sql_table_unmatched"] == 2
    assert result.counters["sql_cross_database"] == 1


def test_dynamic_table_hole_counted_no_edge(tmp_path):
    result = _extract(tmp_path, "DynamicTable")
    assert not result.edges and not result.nodes and not result.node_metadata
    assert result.counters["sql_dynamic_table"] == 1
    assert result.samples["sql_dynamic_table"] == ["DynamicTable.cs:7"]
    assert "sql_no_tables" not in result.counters  # the site gave a reference
    assert "sql_value_interpolation_sites" not in result.counters


def test_temp_table_and_table_variable_counted(tmp_path):
    result = _extract(tmp_path, "TempAndVariable")
    assert _refs(result) == {("reads", "dbo.pedido")}
    # #tmp written and read, ##geral read; @tv written and read
    assert result.counters["sql_temp_table"] == 3
    assert result.counters["sql_table_variable"] == 2
    assert result.counters["sql_ddl_ref"] == 1  # DROP TABLE #tmp
    assert result.samples["sql_temp_table"] == ["TempAndVariable.cs:7"] * 3
    assert result.samples["sql_table_variable"] == ["TempAndVariable.cs:7"] * 2
    assert result.samples["sql_ddl_ref"] == ["TempAndVariable.cs:7"]


def test_parse_failure_counted_with_sample(tmp_path):
    result = _extract(tmp_path, "ParseFailure")
    assert not result.edges
    assert result.counters["sql_parse_failed"] == result.counters["sql_resolved_inline"] == 1
    (sample,) = result.samples["sql_parse_failed"]
    where, _, sql = sample.partition(": ")
    assert where == "ParseFailure.cs:7"
    assert sql.startswith("DELETE FROM dbo.Fila OUTPUT") and len(sql) == 120
    assert "sql_no_tables" not in result.counters


def test_reads_and_writes_on_same_pair_are_two_edges(tmp_path):
    result = _extract(tmp_path, "ReadAndWrite")
    assert _refs(result) == {("writes", "dbo.contador"), ("reads", "dbo.contador")}
    assert len(result.edges) == 2 and len(result.nodes) == 1


def test_sites_metadata_has_method_line_api(tmp_path):
    (edge,) = _extract(tmp_path, "TwoSites").edges
    assert edge.type == EdgeType.READS
    assert edge.metadata["sites"] == [
        {"method": "First", "line": 7, "api": "QueryAsync", "origin": "inline"},
        {"method": "Second", "line": 12, "api": "QuerySingleAsync", "origin": "inline"},
    ]


def test_site_counters_add_up(tmp_path):
    result = _extract(tmp_path, "Unresolved")
    counters = result.counters
    assert counters["sql_sites_total"] == 5  # the wrapper and its inner call are two sites
    assert counters["sql_resolved_inline"] == 2
    assert counters["sql_unresolved_helper_method"] == counters["sql_unresolved_cross_member"] == 1
    assert counters["sql_lambda_wrapper"] == 1 and "sql_unresolved_lambda_wrapper" not in counters
    assert counters["sql_no_tables"] == 1  # the bare call
    assert result.samples["sql_unresolved_helper_method"] == ["Unresolved.cs:7"]


def test_migrations_excluded_by_config(tmp_path):
    result = _extract(tmp_path, placed={"Migrations/SelectJoin.cs": "SelectJoin"})
    assert not result.edges and not result.counters


def test_test_files_excluded(tmp_path):
    result = _extract(tmp_path, placed={"tests/SelectJoin.cs": "SelectJoin"})
    assert not result.edges and not result.counters


def test_value_interpolation_flag_and_anomaly(tmp_path):
    result = _extract(tmp_path, "Interpolation")
    flagged = {e.target_id for e in result.edges if e.metadata.get("value_interpolation")}
    assert flagged == {"table:dbo.batchitem", "table:dbo.item"}
    assert result.counters["sql_value_interpolation_sites"] == 5
    assert result.counters["sql_dynamic_table"] == 1
    found = result.node_metadata["file:Interpolation.cs"]["sql_value_findings"]
    assert [(f["method"], f["hole"]) for f in found] == [
        ("Rename", "batchItemId"),
        ("Filter", "ids"),
        ("Since", "minimo"),
        ("NoTable", "codigo"),
        ("DynamicTarget", "id"),
    ]


def test_join_expression_hole_is_value_interpolation(tmp_path):
    result = _extract(tmp_path, "JoinExpression")
    (edge,) = result.edges
    assert edge.metadata["value_interpolation"] is True
    assert result.counters["sql_value_interpolation_sites"] == 1
    # not quoted, not compared, not in IN (...): outside the anomaly rule
    assert not result.node_metadata


async def test_sql_value_interpolation_rule_end_to_end(tmp_path):
    config = _config(tmp_path, ["Interpolation", "JoinExpression"], ef6=True)
    assert run_build(config).status == "ok"
    out = await graph_anomalies(config)
    findings = out["rules"]["sql_value_interpolation"]["findings"]
    assert {f["path"] for f in findings} == {"Interpolation.cs"}
    assert [(f["method"], f["line"], f["api"], f["hole"]) for f in findings] == [
        ("Rename", 7, "ExecuteAsync", "batchItemId"),
        ("Filter", 12, "QueryAsync", "ids"),
        ("Since", 17, "QueryAsync", "minimo"),
        ("NoTable", 22, "QueryAsync", "codigo"),  # no table, so no edge: the finding is still listed
        ("DynamicTarget", 27, "ExecuteAsync", "id"),
    ]


async def test_sql_rule_left_out_without_raw_sql(monkeypatch, tmp_path):
    config = serve_graph(monkeypatch, tmp_path, [fnode("A")], [])
    assert "sql_value_interpolation" not in (await graph_anomalies(config))["rules"]


def test_every_counter_has_a_sample_at_the_site(tmp_path):
    result = _extract(tmp_path, "Gaps", "Unresolved", "UnknownTable", "Interpolation")
    assert set(result.samples) == set(result.counters)
    assert result.samples["sql_table_unmatched"][0].startswith("Gaps.cs:7: table:")


def test_tuple_returning_member_is_named_in_the_site(tmp_path):
    result = _extract(tmp_path, "Gaps")
    (edge,) = result.edges
    assert edge.metadata["sites"][0]["method"] == "Read"


def test_lambda_wrapper_without_inner_site_is_counted_apart(tmp_path):
    result = _extract(tmp_path, "Gaps")
    assert result.counters["sql_lambda_wrapper_no_inner_site"] == 1
    assert result.samples["sql_lambda_wrapper_no_inner_site"] == ["Gaps.cs:12"]
    assert result.counters["sql_lambda_wrapper"] == 1
    assert result.samples["sql_lambda_wrapper"] == ["Gaps.cs:17"]
    assert result.counters["sql_sites_total"] == 5
    outcomes = ("sql_resolved_", "sql_unresolved_", "sql_lambda_wrapper")
    assert sum(n for k, n in result.counters.items() if k.startswith(outcomes)) == 5


def test_unsupported_statement_counted_per_site(tmp_path):
    result = _extract(tmp_path, "Gaps")
    assert result.counters["sql_unsupported_statement"] == 1
    assert result.samples["sql_unsupported_statement"] == ["Gaps.cs:22: IF @p = 1 DELETE FROM dbo.Fila; IF @p = 2 DELETE FROM dbo.Fila"]
    assert "sql_no_tables" not in result.counters
    assert _refs(result) == {("reads", "dbo.pedido")}
