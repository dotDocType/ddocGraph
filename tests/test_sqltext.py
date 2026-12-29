import logging

import pytest

from ddocgraph.csharp_text import call_sites, sanitize
from ddocgraph.sqltext import (
    SqlText,
    TableRef,
    Unresolved,
    hole_position,
    resolve_sql_argument,
    table_refs,
    with_placeholders,
)


def _resolve(source: str) -> SqlText | Unresolved:
    """Resolve the SQL argument of the first `.Run(` site of `source`."""
    no_comments, code_only = sanitize(source)
    site = next(call_sites(code_only, ["Run"]))
    return resolve_sql_argument(no_comments, code_only, site)


def _method(body: str, members: str = "") -> str:
    return "class A {\n" + members + "\n  void M(int id) {\n" + body + "\n  }\n}\n"


def test_inline_literal():
    sql = _resolve(_method('_db.Run("SELECT * FROM dbo.T", new { id });'))
    assert sql == SqlText("SELECT * FROM dbo.T", [], "inline")


def test_verbatim_multiline():
    sql = _resolve(_method('_db.Run(@"SELECT ""a""\n  FROM dbo.T // kept");'))
    assert sql == SqlText('SELECT "a"\n  FROM dbo.T // kept', [], "inline")


def test_interpolated_holes_become_placeholders():
    sql = _resolve(_method('_db.Run($"DELETE FROM DBO.{table} WHERE Id = {id:D3}");'))
    assert [(h.expr, sql.text[h.start : h.end]) for h in sql.holes] == [("table", "{table}"), ("id", "{id:D3}")]
    assert with_placeholders(sql) == "DELETE FROM DBO.@__h0 WHERE Id = @__h1"
    assert [h.quoted for h in sql.holes] == [False, False]


def test_quoted_hole_flagged():
    sql = _resolve(_method("_db.Run($\"UPDATE T SET A = 1 WHERE Id = '{batchItemId}'\");"))
    assert with_placeholders(sql) == "UPDATE T SET A = 1 WHERE Id = '@__h0'"
    assert [(h.expr, h.quoted) for h in sql.holes] == [("batchItemId", True)]


def test_concatenated_literals_joined():
    sql = _resolve(_method('_db.Run("SELECT * " +\n  "FROM T WHERE Id = " + id + $" AND B = \'{b}\'");'))
    assert sql.origin == "concat"
    assert [(h.expr, sql.text[h.start : h.end]) for h in sql.holes] == [("id", "id"), ("b", "{b}")]
    assert with_placeholders(sql) == "SELECT * FROM T WHERE Id = @__h0 AND B = '@__h1'"


def test_local_var_single_assignment():
    sql = _resolve(_method('var sql = "SELECT * FROM T";\nif (sql == null) { }\n_db.Run(sql);'))
    assert sql == SqlText("SELECT * FROM T", [], "local_var")


def test_same_file_const():
    members = '  private const string Head = "SELECT * ";\n  private static readonly string Sql = Head + "FROM T";'
    assert _resolve(_method("_db.Run(Sql);", members)) == SqlText("SELECT * FROM T", [], "file_const")


def test_lambda_wrapper_classified():
    for argument in ('async () => await _c.Other("x")', "x => x.Go()", "(a, b) => a"):
        assert _resolve(_method(f"_retry.Run({argument});")) == Unresolved("lambda_wrapper")


def test_helper_method_unresolved():
    assert _resolve(_method("_db.Run(BuildQuery(id));")) == Unresolved("helper_method")
    assert _resolve(_method("var q = this.Build<int>(id);\n_db.Run(q);")) == Unresolved("helper_method")
    assert _resolve(_method("_db.Run(query.ToString());")) == Unresolved("helper_method")


def test_reassigned_variable_unresolved():
    for body in (
        'var sql = "A";\nsql = "B";\n_db.Run(sql);',
        'var sql = "A";\nsql += " B";\n_db.Run(sql);',
        'var sql = new StringBuilder();\nsql.Append("A");\n_db.Run(sql.ToString());',
        "StringBuilder sql = new();\n_db.Run(sql);",
    ):
        assert _resolve(_method(body)) == Unresolved("reassigned"), body


def test_cross_member_unresolved():
    members = '  private readonly string _sql = "A";\n  void N() { var other = "B"; }'
    assert _resolve(_method("_db.Run(_sql);", members)) == Unresolved("cross_member")
    assert _resolve(_method("_db.Run(other);", members)) == Unresolved("cross_member")


def test_sql_is_the_first_argument_that_yields_a_string():
    assert _resolve(_method('_db.Run(Behavior.NoTransaction, "DELETE FROM T");')).text == "DELETE FROM T"
    assert _resolve(_method('_db.Run(sql: "DELETE FROM T");')).text == "DELETE FROM T"


def test_later_argument_is_not_taken_when_the_first_is_an_unresolved_string():
    for first, reason in (("query.ToString()", "helper_method"), ("_sql", "cross_member")):
        assert _resolve(_method(f'_db.Run({first}, map, splitOn: "Id");')) == Unresolved(reason)


def test_other_expressions_are_not_a_string():
    for argument in ("", 'flag ? "A" : "B"', "null", "new { id }"):
        assert _resolve(_method(f"_db.Run({argument});")) == Unresolved("not_a_string"), argument


def test_const_local_of_another_method_is_not_visible():
    members = '  void N() { const string sql = "DELETE FROM X"; _db.Other(sql); }'
    source = "class A {\n" + members + "\n  void M(string sql) { _db.Run(sql); }\n}\n"
    assert _resolve(source) == Unresolved("cross_member")


def test_parameter_shadows_a_const():
    members = '  const string Sql = "SELECT 1";'
    for header in ("void M(string Sql)", "void M(int id, string Sql)"):
        source = f"class A {{\n{members}\n  {header} {{ _db.Run(Sql); }}\n}}\n"
        assert _resolve(source) == Unresolved("cross_member"), header


def test_const_is_looked_up_in_the_type_of_the_site():
    first = 'class A { const string Sql = "SELECT * FROM A"; }\n'
    second = 'class B { const string Sql = "DELETE FROM B"; void N() { _db.Run(Sql); } }'
    assert _resolve(first + second) == SqlText("DELETE FROM B", [], "file_const")
    assert _resolve(first + "class B { void N() { _db.Run(Sql); } }") == Unresolved("cross_member")


def test_nested_type_reads_the_outer_const():
    source = 'class A {\n  const string Sql = "SELECT 1";\n  class B { void N() { _db.Run(Sql); } }\n}\n'
    assert _resolve(source) == SqlText("SELECT 1", [], "file_const")


def test_const_initialiser_is_scoped_to_its_type():
    other = 'class A { const string Head = "DELETE "; }\n'
    source = 'class B { const string Sql = Head + "FROM B"; void N() { _db.Run(Sql); } }'
    sql = _resolve(other + source)
    assert [h.expr for h in sql.holes] == ["Head"]


def test_named_later_argument_is_taken_only_when_it_is_the_sql():
    assert _resolve(_method('_db.Run(null, splitOn: "Id");')) == Unresolved("not_a_string")
    assert _resolve(_method('_db.Run(param: p, sql: "SELECT 1");')).text == "SELECT 1"
    assert _resolve(_method('_db.Run(conn, SqlText: "SELECT 1");')).text == "SELECT 1"
    assert _resolve(_method('_db.Run(param: "x", sql: Build());')) == Unresolved("helper_method")


@pytest.mark.parametrize("extra", ["sqlParameters: new { a = 1 }", "sqlTimeout: 30", "sqlArgs: args", 'sqlName: "x"'])
def test_a_positional_string_wins_over_a_named_sql_argument(extra):
    assert _resolve(_method(f'_db.Run("SELECT 1", {extra});')).text == "SELECT 1"


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        ('r => Map(r), param: p, sql: "SELECT 1"', "SELECT 1"),
        ('p, sqlTimeout: 30, sql: "SELECT 1"', "SELECT 1"),
        ('param: p, sqlTimeout: 3, sql: "SELECT 1"', "SELECT 1"),
        ('p, sqlText: "SELECT 1"', "SELECT 1"),
        ('null, "tag", sql: Build()', "helper_method"),
        ('Behavior.None, "tag", sql: Build()', "helper_method"),
        ("p, sql: Build()", "helper_method"),
        ('param: "x", sqlText: Build()', "helper_method"),
        ("() => _db.Other(), sqlTimeout: 30", "lambda_wrapper"),
        ("p, sqlTimeout: 30", "cross_member"),
        ('Behavior.None, "SELECT 1", sqlTimeout: 30', "SELECT 1"),
    ],
)
def test_named_sql_argument_against_the_other_arguments(args, expected):
    found = _resolve(_method(f"_db.Run({args});"))
    assert (found.text if isinstance(found, SqlText) else found.reason) == expected


def test_dotted_member_is_cross_member():
    for body in (
        '_db.Run(Statements.SelectById);',
        '_db.Run(Statements.Get, map, splitOn: "Id");',
        '_db.Run(Statements.Get, splitOn: "Id");',
        'var sql = this.Sql;\n_db.Run(sql);',
    ):
        assert _resolve(_method(body)) == Unresolved("cross_member"), body


def test_enum_first_argument_yields_to_a_string_second_argument():
    sql = _resolve(_method('_db.Run(TransactionalBehavior.DoNotEnsureTransaction, "DELETE FROM T");'))
    assert sql.text == "DELETE FROM T"
    assert _resolve(_method('_db.Run(Behavior.None, map, "Id");')) == Unresolved("cross_member")


@pytest.mark.parametrize("default", ["", ' = "SELECT 1"', " = null"])
def test_parameter_is_cross_member_unless_the_body_assigns_it(default):
    header = f"class A {{\n  void M(string sql{default}) {{\n"
    assert _resolve(header + "_db.Run(sql);\n  }\n}\n") == Unresolved("cross_member")
    assigned = header + 'if (sql == null) sql = "SELECT 2";\n_db.Run(sql);\n  }\n}\n'
    assert _resolve(assigned) == Unresolved("reassigned")


def test_initialiser_ends_at_a_top_level_comma():
    assert _resolve(_method('string a = "SELECT 1", b = "x";\n_db.Run(a);')).text == "SELECT 1"
    members = '  const string A = "SELECT 2", B = "x";'
    assert _resolve(_method("_db.Run(A);", members)).text == "SELECT 2"
    generic = _resolve(_method('var sql = Build<int, string>("x");\n_db.Run(sql);'))
    assert generic == Unresolved("helper_method")


@pytest.mark.parametrize(
    ("before", "expected"),
    [
        ("SELECT * FROM T WHERE a LIKE '%update ", "value"),
        ("SELECT * FROM T WHERE d BETWEEN '2026 00:00' AND '", "value"),
        ("SELECT 'it''s from ", "value"),
        ("-- don't\nSELECT * FROM ", "table"),
        ("SELECT * FROM dbo.X x, ", "table"),
        ("SELECT * FROM dbo.X AS x WITH (NOLOCK), Y, dbo.", "table"),
        ("SELECT * FROM [it's] x, ", "table"),
        ('SELECT * FROM "it\'s" JOIN ', "table"),
        ("SELECT * FROM [My Table] m, ", "table"),
        ("SELECT * FROM X x WITH (NOLOCK, INDEX(1)), ", "table"),
        ("SELECT a, ", "other"),
        ("SELECT * FROM X ORDER BY a, ", "other"),
        ("INSERT INTO T (a, ", "other"),
    ],
)
def test_hole_position(before, expected):
    assert hole_position(before, False) == expected


def test_drop_operands_are_ddl_refs():
    assert table_refs("DROP TABLE dbo.A, #t", "tsql") == [TableRef("dbo", "A", "ddl"), TableRef(None, "#t", "ddl")]
    assert {r.op for r in table_refs("IF 1=1 DROP TABLE A", "tsql")} == {"ddl"}


@pytest.mark.parametrize(
    ("sql", "refs"),
    [
        ("ALTER TABLE A DROP CONSTRAINT c", {("A", "ddl")}),
        ("DROP INDEX IX ON dbo.A", {("A", "ddl")}),
        ("DROP PROCEDURE P", set()),
        ("DROP VIEW V", {("V", "ddl")}),
        ("USE Outra; DELETE FROM B", {("B", "write")}),
        ("GRANT SELECT ON A TO u", set()),
        ("REVOKE SELECT ON A FROM u", set()),
        ("EXEC dbo.P @a = 1", set()),
    ],
)
def test_names_that_are_no_table_give_no_ref(sql, refs):
    assert _ops(sql) == refs


@pytest.mark.parametrize("name", ["@__h0.db.sch.T", "srv.@__h0.sch.T", "srv.db.@__h0.T", "srv.db.sch.@__h0"])
def test_hole_in_a_four_part_name_is_dynamic(name):
    assert [r.op for r in table_refs(f"SELECT * FROM {name}", "tsql")] == ["var_read"]
    assert [r.op for r in table_refs(f"UPDATE {name} SET a = 1", "tsql")] == ["var_write"]


def test_four_part_name_keeps_schema_and_table():
    assert table_refs("SELECT * FROM srv.db.sch.T", "tsql") == [TableRef("sch", "T", "read", "srv.db")]
    assert table_refs("UPDATE srv.db..T SET a = 1", "tsql") == [TableRef(None, "T", "write", "srv.db")]


def _ops(sql: str) -> set[tuple[str, str]]:
    return {(r.name, r.op) for r in table_refs(sql, "tsql")}


@pytest.mark.parametrize(
    ("sql", "refs"),
    [
        ("IF EXISTS (SELECT 1 FROM A) DELETE FROM B WHERE x = 1", {("A", "read")}),
        ("IF @x = 1 DELETE FROM B; SELECT * FROM C", {("C", "read")}),
        ("IF @x = 1 DELETE FROM B ELSE INSERT INTO C VALUES (1)", {("C", "write")}),
        ("WHILE @x = 1 DELETE FROM B", set()),
        ("IF @x = 1 TRUNCATE TABLE B", set()),
        ("BEGIN DELETE FROM B END", set()),
        ("IF 1=1 BEGIN DELETE FROM B; END ELSE BEGIN DELETE FROM C; END", {("B", "write")}),
        ("IF EXISTS (SELECT 1 FROM X) UPDATE B SET a=1 WHERE i=1; SELECT * FROM C", {("X", "read"), ("C", "read")}),
        ("IF @x = 1 UPDATE A SET a=1; ELSE UPDATE B SET a=1", {("B", "write")}),
        ("WHILE @x = 1 UPDATE B SET a = 1; SELECT 1", set()),
        ("IF @x = 1 MERGE B USING C ON B.i=C.i WHEN MATCHED THEN DELETE; SELECT 1", set()),
        ("IF @x = 1 SELECT * FROM A ELSE BEGIN SELECT * FROM B; END", {("A", "read")}),
        ("IF @x = 1 SELECT * FROM A ELSE IF @x = 2 UPDATE B SET a=1", {("A", "read")}),
        (
            "MERGE B USING C ON B.i=C.i WHEN MATCHED THEN UPDATE SET a=1; IF @x = 1 UPDATE D SET a=1; SELECT 1",
            {("B", "write"), ("C", "read")},
        ),
        (
            "IF NOT EXISTS (SELECT 1 FROM X) INSERT INTO B (a) VALUES (1) "
            "ELSE BEGIN SET NOCOUNT ON UPDATE C SET a=1; END",
            {("X", "read"), ("B", "write")},
        ),
        ("SELECT @x = 1 DELETE FROM B", set()),
        ("IF @x = 1 SELECT 1 DELETE FROM B", set()),
        ("EXEC('DELETE FROM A')", set()),
    ],
)
def test_unmodelled_statement_is_reported(sql, refs):
    assert _ops(sql) == refs | {("", "unsupported")}


@pytest.mark.parametrize(
    "sql",
    [
        "MERGE B USING C ON B.i=C.i WHEN MATCHED THEN UPDATE SET a=1 WHEN NOT MATCHED THEN INSERT (a) VALUES (1);",
        "MERGE B USING C ON B.i=C.i WHEN MATCHED THEN DELETE;",
        "MERGE B USING C ON B.i=C.i WHEN MATCHED AND EXISTS (SELECT C.a EXCEPT SELECT B.a) THEN UPDATE SET a=C.a;",
        "MERGE B USING C ON B.i=C.i WHEN MATCHED THEN UPDATE SET a=(SELECT MAX(x) FROM D);",
        "SELECT * FROM A INNER MERGE JOIN B ON A.i=B.i",
        "SELECT [delete], 'update B' FROM A -- delete from C",
        "CREATE TABLE A (b INT REFERENCES B(i) ON DELETE CASCADE ON UPDATE CASCADE)",
        "WITH c AS (SELECT * FROM A) SELECT * FROM c UNION ALL SELECT * FROM B",
        "INSERT INTO B (a) SELECT a FROM A; TRUNCATE TABLE C; DELETE FROM D WHERE i IN (SELECT i FROM E)",
        "EXEC dbo.P @a = 1",
    ],
)
def test_modelled_statement_is_not_reported(sql):
    assert "unsupported" not in {op for _, op in _ops(sql)}


@pytest.mark.parametrize(
    ("sql", "dialect"),
    [
        ("INSERT INTO t (a) VALUES (1) ON CONFLICT (a) DO UPDATE SET a = 2", "postgres"),
        ("INSERT INTO t (a) VALUES (1) ON DUPLICATE KEY UPDATE a = 2", "mysql"),
    ],
)
def test_upsert_of_another_dialect_is_not_reported(sql, dialect):
    assert table_refs(sql, dialect) == [TableRef(None, "t", "write")]


def test_quoted_delete_alias_hides_no_read():
    assert _ops("SELECT x AS [Delete] FROM A") == {("A", "read")}


def test_fallback_warning_is_silenced(caplog):
    with caplog.at_level(logging.WARNING, logger="sqlglot"):
        table_refs("SET IDENTITY_INSERT dbo.T ON", "tsql")
    assert not caplog.records
