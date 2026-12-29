import re

import pytest
from conftest import make_config
from ddocgraph.context import BuildContext
from ddocgraph.extractors.base import ExtractionResult
from ddocgraph.extractors.ef6_tables import extract
from ddocgraph.inventory import assign_modules, walk
from ddocgraph.models import Constraint, EdgeType, NodeType, SourceKind, Tier

EXTRACTORS = {"enabled": ["files", "ef6_tables"]}


def _build(tmp_path, files: dict[str, str], pluralize: bool = False, schema_attributes=("SchemaAttribute",)):
    root = tmp_path / "repo"
    for rel, content in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    config = make_config(
        tmp_path,
        root,
        extractors=EXTRACTORS,
        db={
            "dialect": "tsql",
            "default_schema": "dbo",
            "ef6": {
                "config_base_types": ["EntityTypeConfiguration"],
                "pluralize": pluralize,
                "schema_attributes": list(schema_attributes),
            },
        },
    )
    return BuildContext(config, assign_modules(walk(config, ExtractionResult()), {}))


def _config(body: str, entity: str = "Foo", extra: str = "") -> dict[str, str]:
    return {
        "Maps/FooMap.cs": f"{extra}\nclass FooMap : EntityTypeConfiguration<{entity}>\n"
        f"{{\n  public FooMap()\n  {{\n{body}\n  }}\n}}\n",
        "Entities/Foo.cs": f"class {entity} {{ }}\n",
    }


def _more(entity: str, body: str, entity_source: str | None = None, header: str = "") -> dict[str, str]:
    """A further configuration class (with its entity file) to merge into a fixture tree."""
    return {
        f"Maps/{entity}Map.cs": f"{header}\nclass {entity}Map : EntityTypeConfiguration<{entity}>\n"
        f"{{\n  public {entity}Map()\n  {{\n{body}\n  }}\n}}\n",
        f"Entities/{entity}.cs": entity_source or f"class {entity} {{ }}\n",
    }


def _tables(result):
    return {n.id: n for n in result.nodes}


def _maps_to(result, target: str) -> dict[str, object]:
    return {e.source_id: e for e in result.edges if e.type == EdgeType.MAPS_TO and e.target_id == target}


def test_totable_literal(tmp_path):
    result = extract(_build(tmp_path, _config('    ToTable("Product");')))
    table = _tables(result)["table:dbo.product"]
    assert (table.type, table.name, table.module) == (NodeType.DB_TABLE, "Product", "database")
    assert table.metadata == {
        "schema": "dbo", "origin": "ef6", "entity": "Foo", "config_file": "Maps/FooMap.cs",
    }
    assert result.counters["ef6_totable_literal"] == 1


def test_totable_with_schema(tmp_path):
    result = extract(_build(tmp_path, _config('    this.ToTable("Product", "plan");')))
    table = _tables(result)["table:plan.product"]
    assert table.metadata["schema"] == "plan"


def test_totable_nameof(tmp_path):
    result = extract(_build(tmp_path, _config("    ToTable(nameof(Container));")))
    assert "table:dbo.container" in _tables(result)
    assert result.counters["ef6_totable_nameof"] == 1


def test_totable_same_file_const(tmp_path):
    files = _config("    ToTable(TableName);", extra='class K { }\n')
    files["Maps/FooMap.cs"] = files["Maps/FooMap.cs"].replace(
        "public FooMap()", 'private const string TableName = "Role";\n  public FooMap()'
    )
    result = extract(_build(tmp_path, files))
    assert "table:dbo.role" in _tables(result)
    assert result.counters["ef6_totable_const"] == 1


def test_totable_unresolvable_identifier_counted(tmp_path):
    result = extract(_build(tmp_path, _config("    ToTable(Names.Foo);\n    ToTable(other);")))
    assert not result.nodes
    assert result.counters["ef6_totable_unresolved"] == 2
    assert "ef6_config_by_convention" not in result.counters
    assert all(
        re.fullmatch(r"Maps/FooMap\.cs:\d+: .+", sample) for sample in result.samples["ef6_totable_unresolved"]
    )


def test_map_totable_adds_split_table(tmp_path):
    body = '    ToTable("Main");\n    Map(m => { m.ToTable("Part2"); });'
    result = extract(_build(tmp_path, _config(body)))
    tables = _tables(result)
    assert "split" not in tables["table:dbo.main"].metadata
    assert tables["table:dbo.part2"].metadata["split"] is True
    assert tables["table:dbo.part2"].metadata["entity"] == "Foo"
    assert result.counters["ef6_totable_split"] == 1 and result.counters["ef6_totable_literal"] == 1


def test_convention_name_when_pluralize_false(tmp_path):
    result = extract(_build(tmp_path, _config("    HasKey(x => x.Id);")))
    assert "table:dbo.foo" in _tables(result)
    assert result.counters["ef6_config_by_convention"] == 1
    kinds = {(e.type, e.source_kind) for e in result.edges}
    assert (EdgeType.MAPS_TO, SourceKind.EF6_CONVENTION) in kinds


def test_convention_unsupported_when_pluralize_true(tmp_path):
    result = extract(_build(tmp_path, _config("    HasKey(x => x.Id);"), pluralize=True))
    assert not result.nodes and not result.edges
    assert result.counters["ef6_convention_pluralized_unsupported"] == 1


def test_entity_maps_to_and_config_configures_edges(tmp_path):
    result = extract(_build(tmp_path, _config('    ToTable("Product");')))
    by_type = {e.type: e for e in result.edges}
    maps, configures = by_type[EdgeType.MAPS_TO], by_type[EdgeType.CONFIGURES]
    assert (maps.source_id, maps.target_id) == ("file:Entities/Foo.cs", "table:dbo.product")
    assert (maps.source_kind, maps.confidence, maps.constraint, maps.tier) == (
        SourceKind.EF6_CONFIG, 1.0, Constraint.MUST, Tier.EXTRACTED,
    )
    assert (configures.source_id, configures.target_id) == ("file:Maps/FooMap.cs", "table:dbo.product")
    assert (configures.source_kind, configures.confidence) == (SourceKind.EF6_CONFIG, 1.0)
    assert result.node_roles == {
        "file:Maps/FooMap.cs": {"ef_config"}, "file:Entities/Foo.cs": {"entity"},
    }


def test_convention_edge_is_inferred(tmp_path):
    result = extract(_build(tmp_path, _config("")))
    (maps,) = [e for e in result.edges if e.type == EdgeType.MAPS_TO]
    assert (maps.source_kind, maps.confidence, maps.tier) == (SourceKind.EF6_CONVENTION, 0.8, Tier.INFERRED)


def test_entity_ambiguous_counted(tmp_path):
    files = _config('    ToTable("Product");')
    files["Entities/Foo.cs"] = "namespace A { class Foo { } }\n"
    files["Other/Foo.cs"] = "namespace B { class Foo { } }\n"
    result = extract(_build(tmp_path, files))
    assert result.counters["ef6_entity_ambiguous"] == 1
    assert [e.type for e in result.edges] == [EdgeType.CONFIGURES]
    assert "table:dbo.product" in _tables(result)


def test_entity_not_imported_and_not_found_counted(tmp_path):
    files = _config('    ToTable("Product");')
    files["Entities/Foo.cs"] = "namespace A { class Foo { } }\n"
    result = extract(_build(tmp_path, files))
    assert result.counters["ef6_entity_not_imported"] == 1
    result = extract(_build(tmp_path / "x", {"Maps/FooMap.cs": _config('ToTable("P");', "Gone")["Maps/FooMap.cs"]}))
    assert result.counters["ef6_entity_not_found"] == 1


def test_partial_entity_parts_are_all_linked(tmp_path):
    files = _config('    ToTable("Product");')
    files["Entities/Foo.cs"] = "partial class Foo { }\n"
    files["Entities/Foo.Extra.cs"] = "partial class Foo { }\n"
    result = extract(_build(tmp_path, files))
    maps = {e.source_id for e in result.edges if e.type == EdgeType.MAPS_TO}
    assert maps == {"file:Entities/Foo.cs", "file:Entities/Foo.Extra.cs"}


def test_dbset_entity_without_config_uses_convention_and_is_counted(tmp_path):
    files = _config('    ToTable("Product");')
    files["Ctx.cs"] = "class Ctx { public DbSet<Foo> Foos { get; set; }\n public DbSet<Bar> Bars { get; set; } }\n"
    files["Entities/Bar.cs"] = "class Bar { }\n"
    result = extract(_build(tmp_path, files))
    assert result.counters["ef6_dbset_without_config"] == 1
    assert "ef6_config_by_convention" not in result.counters  # DbSet convention tables count once, as above
    bar = _tables(result)["table:dbo.bar"]
    assert bar.metadata["entity"] == "Bar" and bar.metadata["config_file"] is None
    (edge,) = [e for e in result.edges if e.target_id == "table:dbo.bar"]
    assert (edge.source_id, edge.source_kind) == ("file:Entities/Bar.cs", SourceKind.EF6_CONVENTION)


def test_table_key_case_and_bracket_insensitive(tmp_path):
    files = _config('    ToTable("[Color]");')
    files["Maps/BarMap.cs"] = (
        'class BarMap : EntityTypeConfiguration<Bar> { public BarMap() { ToTable("COLOR"); } }\n'
    )
    files["Entities/Bar.cs"] = "class Bar { }\n"
    result = extract(_build(tmp_path, files))
    assert [n.id for n in result.nodes] == ["table:dbo.color"]
    assert result.counters["ef6_table_duplicate"] == 1
    assert len([e for e in result.edges if e.type == EdgeType.CONFIGURES]) == 2


def test_commented_totable_ignored(tmp_path):
    body = '    // ToTable("Old");\n    /* ToTable("Older"); */\n    ToTable("Live");'
    result = extract(_build(tmp_path, _config(body)))
    assert [n.id for n in result.nodes] == ["table:dbo.live"]


def test_totable_named_arguments(tmp_path):
    files = _config('    ToTable(schemaName: "plan", tableName: "Product");')
    files.update(_more("Bar", '    ToTable(tableName: "Barra");'))
    files.update(_more("Baz", '    ToTable("Baz1", schemaName: "x");'))
    files.update(_more("Qux", "    ToTable(tableName: nameof(Qux), schemaName: \"y\");"))
    result = extract(_build(tmp_path, files))
    assert set(_tables(result)) == {"table:plan.product", "table:dbo.barra", "table:x.baz1", "table:y.qux"}
    assert result.counters["ef6_totable_literal"] == 3 and result.counters["ef6_totable_nameof"] == 1
    assert result.counters["ef6_schema_literal"] == 3
    assert "ef6_totable_unresolved" not in result.counters


def test_totable_cross_file_type_const(tmp_path):
    files = _config("    ToTable(Names.TABLE, Names.SCHEMA);", extra="using Ext;")
    files["Ext/Names.cs"] = (
        'namespace Ext { public class Names { public const string TABLE = "T1"; '
        'public const string SCHEMA = "external"; } }\n'
    )
    result = extract(_build(tmp_path, files))
    assert set(_tables(result)) == {"table:external.t1"}
    assert result.counters["ef6_totable_const"] == 1 and result.counters["ef6_schema_const"] == 1
    assert "ef6_totable_unresolved" not in result.counters


def test_cross_file_const_type_not_visible_is_unresolved(tmp_path):
    files = _config("    ToTable(Names.TABLE);")  # no `using Ext;`
    files["Ext/Names.cs"] = 'namespace Ext { public class Names { public const string TABLE = "T1"; } }\n'
    result = extract(_build(tmp_path, files))
    assert not result.nodes
    assert result.counters["ef6_totable_unresolved"] == 1
    assert "type_not_imported" in result.samples["ef6_totable_unresolved"][0]


def test_same_file_const_initialised_by_nameof(tmp_path):
    files = _config("    ToTable(TABLE_NAME);")
    files["Maps/FooMap.cs"] = files["Maps/FooMap.cs"].replace(
        "public FooMap()", "private const string TABLE_NAME = nameof(ActualOutput);\n  public FooMap()"
    )
    result = extract(_build(tmp_path, files))
    assert set(_tables(result)) == {"table:dbo.actualoutput"}
    assert result.counters["ef6_totable_const"] == 1
    assert "ef6_totable_nameof" not in result.counters


_ATTRIBUTE_SCHEMA = 'ToTable("ExternalOrder", typeof(Foo).GetCustomAttribute<{a}>().SchemaName);'


@pytest.mark.parametrize(
    ("declared", "generic", "configured"),
    [
        ("Schema", "SchemaAttribute", "SchemaAttribute"),
        ("SchemaAttribute", "Schema", "Schema"),
        ("Schema", "Schema", "SchemaAttribute"),
    ],
)
def test_schema_from_attribute_literal(tmp_path, declared, generic, configured):
    files = _config("    " + _ATTRIBUTE_SCHEMA.format(a=generic))
    files["Entities/Foo.cs"] = f'[{declared}("external")]\npublic class Foo {{ }}\n'
    result = extract(_build(tmp_path, files, schema_attributes=(configured,)))
    table = _tables(result)["table:external.externalorder"]
    assert table.metadata["schema"] == "external"
    assert result.counters["ef6_schema_attribute"] == 1 and result.counters["ef6_totable_literal"] == 1
    assert "ef6_totable_unresolved" not in result.counters


def test_schema_from_attribute_const(tmp_path):
    files = _config("    " + _ATTRIBUTE_SCHEMA.format(a="SchemaAttribute"))
    files["Entities/Foo.cs"] = (
        '[Schema(SCHEMA)]\npublic class Foo : Base<Guid> { public const string SCHEMA = "external"; }\n'
    )
    result = extract(_build(tmp_path, files))
    assert set(_tables(result)) == {"table:external.externalorder"}
    assert result.counters["ef6_schema_attribute"] == 1
    assert "ef6_schema_const" not in result.counters


def test_schema_attribute_on_other_type_resolved_through_index(tmp_path):
    body = '    ToTable("T", typeof(Other).GetCustomAttribute<SchemaAttribute>().SchemaName);'
    files = _config(body, extra="using Ns;")
    files["Entities/Foo.cs"] = '[Schema("foo_schema")] class Foo { }\n'
    files["Ns/Other.cs"] = 'namespace Ns { [Schema("other_schema")] class Other { } }\n'
    result = extract(_build(tmp_path, files))
    assert set(_tables(result)) == {"table:other_schema.t"}  # never the configuration's entity Foo
    files["Maps/FooMap.cs"] = files["Maps/FooMap.cs"].replace("using Ns;", "")
    result = extract(_build(tmp_path / "x", files))
    assert not result.nodes and result.counters["ef6_totable_unresolved"] == 1


@pytest.mark.parametrize("configured", [(), ("OtherAttribute",)])
def test_schema_attribute_not_configured_is_unresolved(tmp_path, configured):
    files = _config("    " + _ATTRIBUTE_SCHEMA.format(a="SchemaAttribute"))
    files["Entities/Foo.cs"] = '[Schema("external")] class Foo { }\n'
    result = extract(_build(tmp_path, files, schema_attributes=configured))
    assert not result.nodes  # no fallback to db.default_schema
    assert result.counters["ef6_totable_unresolved"] == 1
    assert "ef6_schema_attribute" not in result.counters
    assert "ef6_config_by_convention" not in result.counters


def test_dotted_table_name_splits_schema(tmp_path):
    files = _config('    ToTable("sales.Orders");')
    files.update(_more("Bar", '    ToTable("a.b", "x");'))
    result = extract(_build(tmp_path, files))
    tables = _tables(result)
    assert set(tables) == {"table:sales.orders", "table:x.a.b"}  # only a single-argument name splits
    assert (tables["table:sales.orders"].metadata["schema"], tables["table:sales.orders"].name) == ("sales", "Orders")


def test_empty_table_name_unresolved(tmp_path):
    body = '    ToTable("");\n    ToTable("   ");\n    ToTable();\n    ToTable("sales.");\n    ToTable(".Orders");'
    result = extract(_build(tmp_path, _config(body)))
    assert not result.nodes
    assert result.counters["ef6_totable_unresolved"] == 5
    assert "ef6_config_by_convention" not in result.counters


_STOP_MAP = """class StopMap : EntityTypeConfiguration<Stop>
{
  public StopMap()
  {
    ToTable("Stops");
    HasMany(t => t.StopLines)
        .WithMany(x => x.PlannedStops)
        .Map(x => x.ToTable("PlannedStopsForLine"));
  }
}
"""
_RECIPE_MAP = """class RecipeMap : EntityTypeConfiguration<Recipe>
{
  public RecipeMap()
  {
    ToTable("Recipes");
    HasMany(x => x.Lines).WithMany().Map(x => x.ToTable("RecipeLine").MapLeftKey("RecipeId").MapRightKey("LineId"));
  }
}
"""
_STORE_MAP = """class StoreMap : EntityTypeConfiguration<Store>
{
  public StoreMap()
  {
    ToTable("Stores");
    HasMany(f => f.Reasons).WithMany(m => m.Stores).Map(config =>
    {
      config.ToTable("StoreReasonLink");
      config.MapLeftKey("StoreId");
      config.MapRightKey("ReasonId");
    });
  }
}
"""
_JOIN_FILES = {
    "Maps/StopMap.cs": _STOP_MAP,
    "Maps/RecipeMap.cs": _RECIPE_MAP,
    "Maps/StoreMap.cs": _STORE_MAP,
    "Entities/Stop.cs": (
        "class Stop { public virtual List<LineData> StopLines { get; set; } = new List<LineData>(); }\n"
    ),
    "Entities/Recipe.cs": "class Recipe { public ICollection<LineData> Lines { get; set; } }\n",
    "Entities/Store.cs": "class Store { public virtual IList<Reason> Reasons { get; set; } }\n",
    "Entities/LineData.cs": "class LineData { }\n",
    "Entities/Reason.cs": "class Reason { }\n",
}


def test_many_to_many_map_is_join_table_with_both_entities_inferred(tmp_path):
    result = extract(_build(tmp_path, dict(_JOIN_FILES)))
    tables = _tables(result)
    joins = {
        "table:dbo.plannedstopsforline": ("Stop", "LineData", "StopMap"),
        "table:dbo.recipeline": ("Recipe", "LineData", "RecipeMap"),
        "table:dbo.storereasonlink": ("Store", "Reason", "StoreMap"),
    }
    assert result.counters["ef6_totable_join"] == 3 and result.counters["ef6_totable_literal"] == 3
    assert "ef6_join_entity_unresolved" not in result.counters
    for key, (owner, other, config) in joins.items():
        assert tables[key].metadata["join"] is True
        incoming = _maps_to(result, key)
        assert set(incoming) == {f"file:Entities/{owner}.cs", f"file:Entities/{other}.cs"}
        for edge in incoming.values():
            assert (edge.source_kind, edge.confidence, edge.constraint, edge.tier) == (
                SourceKind.EF6_JOIN, 0.8, Constraint.SHOULD, Tier.INFERRED,
            )
        (configures,) = [e for e in result.edges if e.type == EdgeType.CONFIGURES and e.target_id == key]
        assert configures.source_id == f"file:Maps/{config}.cs"
    assert not [e for e in result.edges if e.target_id in joins and e.constraint == Constraint.MUST
                and e.type == EdgeType.MAPS_TO]
    main = _maps_to(result, "table:dbo.stops")["file:Entities/Stop.cs"]
    assert (main.source_kind, main.constraint, main.tier) == (SourceKind.EF6_CONFIG, Constraint.MUST, Tier.EXTRACTED)
    assert "join" not in tables["table:dbo.stops"].metadata


def test_join_other_entity_unresolved_counted(tmp_path):
    body = (
        '    ToTable("Foos");\n'
        '    HasMany(t => t.Missing).WithMany().Map(x => x.ToTable("J1"));\n'
        '    HasMany(t => t.Gones).WithMany().Map(x => x.ToTable("J2"));'
    )
    files = _config(body)
    files["Entities/Foo.cs"] = "class Foo { public List<Gone> Gones { get; set; } }\n"
    result = extract(_build(tmp_path, files))
    assert result.counters["ef6_join_entity_unresolved"] == 2
    assert len(result.samples["ef6_join_entity_unresolved"]) == 2
    for key in ("table:dbo.j1", "table:dbo.j2"):
        assert _tables(result)[key].metadata["join"] is True
        assert set(_maps_to(result, key)) == {"file:Entities/Foo.cs"}  # only T is linked


def test_join_element_type_resolved_in_the_entity_file_scope(tmp_path):
    files = _config('    ToTable("Foos");\n    HasMany(t => t.Bars).WithMany().Map(x => x.ToTable("FooBar"));')
    files["Entities/Foo.cs"] = "using Other;\nclass Foo { public List<Bar> Bars { get; set; } }\n"  # the map file imports nothing
    files["Other/Bar.cs"] = "namespace Other { class Bar { } }\n"
    result = extract(_build(tmp_path, files))
    assert "ef6_join_entity_unresolved" not in result.counters
    assert set(_maps_to(result, "table:dbo.foobar")) == {"file:Entities/Foo.cs", "file:Other/Bar.cs"}


def test_map_generic_is_derived_table(tmp_path):
    files = _config('    ToTable("Bases");\n    Map<Derived>(m => m.ToTable("Derivados"));')
    files["Entities/Derived.cs"] = "class Derived : Foo { }\n"
    result = extract(_build(tmp_path, files))
    table = _tables(result)["table:dbo.derivados"]
    assert table.metadata["entity"] == "Derived" and "split" not in table.metadata and "join" not in table.metadata
    assert result.counters["ef6_totable_derived"] == 1
    (edge,) = _maps_to(result, "table:dbo.derivados").values()
    assert (edge.source_id, edge.source_kind, edge.constraint) == (
        "file:Entities/Derived.cs", SourceKind.EF6_CONFIG, Constraint.MUST,
    )
    configures = [e for e in result.edges if e.type == EdgeType.CONFIGURES and e.target_id == table.id]
    assert [e.source_id for e in configures] == ["file:Maps/FooMap.cs"]


def test_map_outside_many_to_many_stays_split(tmp_path):
    body = (
        '    ToTable("Main");\n'
        '    HasMany(x => x.Bars).WithMany();\n'
        '    Map(m => { m.ToTable("Part2"); });\n'
        '    Map(m => m.ToTable("Odd"));'
    )
    result = extract(_build(tmp_path, _config(body)))
    tables = _tables(result)
    for key in ("table:dbo.odd", "table:dbo.part2"):
        assert tables[key].metadata["split"] is True
        assert "join" not in tables[key].metadata and "association" not in tables[key].metadata
        edge = _maps_to(result, key)["file:Entities/Foo.cs"]
        assert (edge.source_kind, edge.constraint) == (SourceKind.EF6_CONFIG, Constraint.MUST)
    assert result.counters["ef6_totable_split"] == 2
    assert "ef6_totable_join" not in result.counters and "ef6_totable_association" not in result.counters


def test_association_map_table_has_no_entity_link(tmp_path):
    body = (
        '    ToTable("Main");\n'
        '    HasMany(x => x.Children).WithRequired(c => c.Parent).Map(m => m.MapKey("P").ToTable("ChildTbl"));\n'
        '    HasRequired(x => x.Owner).WithOptional().Map(m => { m.MapKey("O"); m.ToTable("OwnerTbl"); });\n'
        '    HasRequired(x => x.A).WithRequiredDependent().Map(m => m.MapKey("K").ToTable("DepTbl"));\n'
        '    HasOptional(x => x.B).WithRequiredPrincipal(b => b.Foo).Map(m => m.MapKey("L").ToTable("PrinTbl"));\n'
        '    HasOptional(x => x.C).WithOptionalDependent().Map(m => m.ToTable("OptDepTbl"));\n'
        '    HasRequired(x => x.D).WithOptionalPrincipal().Map(m => m.ToTable("OptPrinTbl"));\n'
        '    Map(m => { m.ToTable("Part2"); });'
    )
    result = extract(_build(tmp_path, _config(body)))
    tables = _tables(result)
    for key in (
        "table:dbo.childtbl", "table:dbo.ownertbl", "table:dbo.deptbl", "table:dbo.printbl",
        "table:dbo.optdeptbl", "table:dbo.optprintbl",
    ):
        assert tables[key].metadata["association"] is True and "split" not in tables[key].metadata
        assert not _maps_to(result, key)
        (configures,) = [e for e in result.edges if e.type == EdgeType.CONFIGURES and e.target_id == key]
        assert (configures.source_id, configures.constraint) == ("file:Maps/FooMap.cs", Constraint.MUST)
    assert result.counters["ef6_totable_association"] == 6 and result.counters["ef6_totable_split"] == 1
    assert "split" in tables["table:dbo.part2"].metadata and "association" not in tables["table:dbo.part2"].metadata
    assert set(_maps_to(result, "table:dbo.part2")) == {"file:Entities/Foo.cs"}


def test_configures_edge_is_must(tmp_path):
    files = dict(_JOIN_FILES)
    files.update(_more("Bar", "    HasKey(x => x.Id);"))  # convention table
    result = extract(_build(tmp_path, files))
    configures = [e for e in result.edges if e.type == EdgeType.CONFIGURES]
    assert len(configures) == 7  # three main, three join, one convention
    for edge in configures:
        assert (edge.source_kind, edge.confidence, edge.constraint, edge.tier) == (
            SourceKind.EF6_CONFIG, 1.0, Constraint.MUST, Tier.EXTRACTED,
        )


_NAME_COUNTERS = (
    "literal", "nameof", "const", "unresolved", "split", "join", "derived", "association", "outside_config",
    "test_skipped",
)


def test_counters_identity_per_totable_call(tmp_path):
    files = {
        "Maps/FooMap.cs": _config('    ToTable("Product");\n    Map(m => { m.ToTable("Part2"); });')["Maps/FooMap.cs"],
        "Entities/Foo.cs": "class Foo { }\n",
    }
    files.update(_more("Nome", "    ToTable(nameof(Nome));"))
    files.update(_more("Konst", "    ToTable(Name);"))
    files["Maps/KonstMap.cs"] = files["Maps/KonstMap.cs"].replace(
        "public KonstMap()", 'const string Name = "KK";\n  public KonstMap()'
    )
    files.update(_more("Lost", "    ToTable(Somewhere.Else);"))
    files.update(_more("Deriv", '    ToTable("D1");\n    Map<Child>(m => m.ToTable("D2"));'))
    files["Entities/Child.cs"] = "class Child : Deriv { }\n"
    # no main ToTable: the only call is a join table, so the entity takes its convention name
    files.update(_more(
        "OnlyJoin", '    HasMany(x => x.Items).WithMany().Map(x => x.ToTable("OnlyJoinItem"));',
        "class OnlyJoin { public List<Item> Items { get; set; } }\n",
    ))
    files["Entities/Item.cs"] = "class Item { }\n"
    files.update(_more("Plain", "    HasKey(x => x.Id);"))
    files.update(_more(
        "Assoc", '    ToTable("Assocs");\n    HasMany(x => x.Kids).WithRequired(k => k.Up).Map(m => m.ToTable("AssocKids"));',
    ))
    files["Svc/Builder.cs"] = 'class B { void M() { modelBuilder.Entity<Foo>().ToTable("FooX"); } }\n'
    files["tests/OldMap.cs"] = _more("Old", '    ToTable("T1");\n    Map(m => m.ToTable("T2"));')["Maps/OldMap.cs"]
    result = extract(_build(tmp_path, files))
    c = result.counters
    calls = sum(text.count("ToTable(") for text in files.values())
    assert calls == 13
    assert {k: v for k, v in c.items() if k.startswith("ef6_totable_")} == {
        "ef6_totable_literal": 3, "ef6_totable_nameof": 1, "ef6_totable_const": 1, "ef6_totable_unresolved": 1,
        "ef6_totable_split": 1, "ef6_totable_join": 1, "ef6_totable_derived": 1, "ef6_totable_association": 1,
        "ef6_totable_outside_config": 1, "ef6_totable_test_skipped": 2,
    }
    assert sum(c.get(f"ef6_totable_{n}", 0) for n in _NAME_COUNTERS) == calls
    with_main = 6  # Foo, Nome, Konst, Lost (unresolved), Deriv, Assoc
    assert c["ef6_configs_found"] == with_main + c["ef6_config_by_convention"] == 8
    assert c["ef6_config_by_convention"] == 2  # OnlyJoin and Plain
    assert {"table:dbo.onlyjoin", "table:dbo.plain", "table:dbo.onlyjoinitem"} <= set(_tables(result))


def test_entity_ambiguous_with_both_namespaces_imported(tmp_path):
    files = {
        "Maps/FooMap.cs": (
            "using A;\nusing B;\nclass FooMap : EntityTypeConfiguration<Foo>\n"
            '{ public FooMap() { ToTable("Product"); } }\n'
        ),
        "A/Foo.cs": "namespace A { class Foo { } }\n",
        "B/Foo.cs": "namespace B { class Foo { } }\n",
    }
    result = extract(_build(tmp_path, files))
    assert result.counters["ef6_entity_ambiguous"] == 1
    assert not [e for e in result.edges if e.type == EdgeType.MAPS_TO]
    assert "table:dbo.product" in _tables(result)


def test_entity_resolved_through_using(tmp_path):
    files = {
        "Maps/FooMap.cs": (
            "using Domain;\nnamespace Maps { class FooMap : EntityTypeConfiguration<Foo>\n"
            '{ public FooMap() { ToTable("Product"); } } }\n'
        ),
        "Domain/Foo.cs": "namespace Domain { class Foo { } }\n",
        "Other/Foo.cs": "namespace Other { class Foo { } }\n",
    }
    result = extract(_build(tmp_path, files))
    assert set(_maps_to(result, "table:dbo.product")) == {"file:Domain/Foo.cs"}
    assert not [k for k in result.counters if k.startswith("ef6_entity_")]


def test_test_files_skipped(tmp_path):
    files = {
        "tests/FooMapTests.cs": _config(
            '    ToTable("Product");\n    HasMany(x => x.Bars).WithMany(x => x.Foos);'
        )["Maps/FooMap.cs"],
        "tests/Ctx.cs": "class Ctx { public DbSet<Bar> Bars { get; set; } }\n",
        "Entities/Foo.cs": "class Foo { }\n",
        "Entities/Bar.cs": "class Bar { }\n",
    }
    result = extract(_build(tmp_path, files))
    assert not result.nodes and not result.edges
    assert result.counters == {"ef6_test_file_skipped": 2, "ef6_totable_test_skipped": 1}


def test_dbset_local_variable_ignored(tmp_path):
    files = {
        "Ctx.cs": (
            "class Ctx\n{\n  public DbSet<Bar> Bars { get; set; }\n  [Obsolete(\"x\")] protected IDbSet<Baz> Bazs;\n"
            "  void M() { DbSet<Qux> q = Db.Set<Qux>(); DbSet<Quux> r; }\n"
            "  class Inner { void N() { DbSet<Corge> c = null; } }\n}\n"
        ),
        **{f"Entities/{n}.cs": f"class {n} {{ }}\n" for n in ("Bar", "Baz", "Qux", "Quux", "Corge")},
    }
    result = extract(_build(tmp_path, files))
    assert result.counters["ef6_dbset_without_config"] == 2
    assert set(_tables(result)) == {"table:dbo.bar", "table:dbo.baz"}


def test_dbset_generic_param_skipped(tmp_path):
    files = {
        "Repo.cs": (
            "class Repo<T> where T : class\n{\n  protected DbSet<T> Set { get; set; }\n"
            "  class Inner { DbSet<T> Nested; }\n}\n"
            "class Pair<TKey, TValue> { DbSet<TValue> V; DbSet<Bar> B; }\n"
        ),
        "Entities/Bar.cs": "class Bar { }\n",
    }
    result = extract(_build(tmp_path, files))
    assert result.counters["ef6_dbset_generic_param"] == 3
    assert result.counters["ef6_dbset_without_config"] == 1
    assert "ef6_entity_not_found" not in result.counters
    assert set(_tables(result)) == {"table:dbo.bar"}


def test_dbset_other_namespace_same_name_uses_convention(tmp_path):
    files = {
        "Maps/FooMap.cs": (
            "using A;\nclass FooMap : EntityTypeConfiguration<Foo>\n"
            '{ public FooMap() { ToTable("Product"); } }\n'
        ),
        "A/Foo.cs": "namespace A { class Foo { } }\n",
        "B/Foo.cs": "namespace B { class Foo { } }\n",
        "Data/Ctx.cs": "using B;\nclass Ctx { public DbSet<Foo> Foos { get; set; } }\n",
    }
    result = extract(_build(tmp_path, files))
    assert result.counters["ef6_dbset_without_config"] == 1
    assert set(_tables(result)) == {"table:dbo.product", "table:dbo.foo"}
    (edge,) = _maps_to(result, "table:dbo.foo").values()
    assert (edge.source_id, edge.source_kind) == ("file:B/Foo.cs", SourceKind.EF6_CONVENTION)
    assert set(_maps_to(result, "table:dbo.product")) == {"file:A/Foo.cs"}


def test_real_world_shapes_with_namespaces_and_cross_file_schema(tmp_path):
    """Mapping shapes seen in real code: attribute schema, named schema, `Type.CONST` pair, own const."""

    def config(entity: str, usings: str, body: str, fields: str = "") -> str:
        return (
            f"{usings}namespace Data.Maps\n{{\n  public class {entity}Map : EntityTypeConfiguration<{entity}>\n"
            f"  {{\n    {fields}\n    public {entity}Map()\n    {{\n      {body}\n      HasKey(x => x.Id);\n"
            "    }\n  }\n}\n"
        )

    files = {
        "Maps/ImportedOrderDataMap.cs": config(
            "ImportedOrderData", "using System.Reflection;\nusing Domain.External;\n",
            'ToTable("ImportedOrder", '
            "typeof(ImportedOrderData).GetCustomAttribute<SchemaAttribute>().SchemaName);",
        ),
        "Maps/WebhookCallMap.cs": config(
            "WebhookCall", "using Domain.External;\n", 'ToTable("WebhookCall", schemaName: "external");'
        ),
        "Maps/SensorReadingDataMap.cs": config(
            "SensorReadingData", "using Domain.Sensors;\n",
            "ToTable(SensorReadingData.TABLE_NAME, SensorReadingData.SCHEMA);",
        ),
        "Maps/ActualOutputMap.cs": config(
            "ActualOutput", "using Domain.Plan;\n", "ToTable(TABLE_NAME);",
            fields="private const string TABLE_NAME = nameof(ActualOutput);",
        ),
        "Domain/External/ImportedOrderData.cs": (
            'namespace Domain.External\n{\n  [Schema("external")]\n  public class ImportedOrderData { }\n}\n'
        ),
        "Domain/External/WebhookCall.cs": "namespace Domain.External { public class WebhookCall { } }\n",
        "Domain/Sensors/SensorReadingData.cs": (
            "namespace Domain.Sensors\n{\n  [Schema(SCHEMA)]\n"
            "  public class SensorReadingData : AuditEntity<Guid>\n  {\n"
            '    public const string SCHEMA = "external";\n'
            '    public const string TABLE_NAME = "SensorReading";\n  }\n}\n'
        ),
        "Domain/Plan/ActualOutput.cs": "namespace Domain.Plan { public class ActualOutput { } }\n",
    }
    result = extract(_build(tmp_path, files))
    assert set(_tables(result)) == {
        "table:external.importedorder",
        "table:external.webhookcall",
        "table:external.sensorreading",
        "table:dbo.actualoutput",
    }
    assert {k: v for k, v in result.counters.items() if k.startswith(("ef6_totable_", "ef6_schema_"))} == {
        "ef6_totable_literal": 2, "ef6_totable_const": 2,
        "ef6_schema_attribute": 1, "ef6_schema_literal": 1, "ef6_schema_const": 1,
    }
    assert not [k for k in result.counters if k.startswith("ef6_entity_")]
    maps_to = [e for e in result.edges if e.type == EdgeType.MAPS_TO]
    assert len(maps_to) == 4 and {e.constraint for e in maps_to} == {Constraint.MUST}


def test_type_const_reads_the_named_type_not_first_in_file(tmp_path):
    shared = (
        'namespace C { class A { public const string S = "a"; } class B { public const string S = "b"; } }\n'
    )
    files = _config('    ToTable("Foo", B.S);', extra="using C;")
    files["C/S.cs"] = shared
    result = extract(_build(tmp_path, files))
    assert set(_tables(result)) == {"table:b.foo"}
    # a bare identifier inside a const initialiser looks in the same type body first
    nested = (
        'namespace C { class A { const string X = "ax"; public const string T = X; }\n'
        'class B { const string X = "bx"; public const string T = X; } }\n'
    )
    files = _config("    ToTable(B.T);", extra="using C;")
    files["C/S.cs"] = nested
    result = extract(_build(tmp_path / "nested", files))
    assert set(_tables(result)) == {"table:dbo.bx"}
    # `[A(CONST)]`: the const belongs to the decorated type's body first
    files = _config("    " + _ATTRIBUTE_SCHEMA.format(a="SchemaAttribute"))
    files["Entities/Foo.cs"] = (
        'class Other { public const string SCHEMA = "wrong"; }\n'
        '[Schema(SCHEMA)] class Foo { public const string SCHEMA = "external"; }\n'
    )
    result = extract(_build(tmp_path / "attribute", files))
    assert set(_tables(result)) == {"table:external.externalorder"}


def test_type_const_found_in_a_partial_part_of_the_type(tmp_path):
    files = _config("    ToTable(Names.TABLE);", extra="using Ext;")
    files["Ext/Names.A.cs"] = "namespace Ext { public partial class Names { } class Decoy { const string TABLE = \"x\"; } }\n"
    files["Ext/Names.Z.cs"] = 'namespace Ext { public partial class Names { public const string TABLE = "T9"; } }\n'
    result = extract(_build(tmp_path, files))
    assert set(_tables(result)) == {"table:dbo.t9"}


def test_const_reader_accepts_system_string_and_semicolons_in_literals(tmp_path):
    files = _config("    ToTable(A);\n    ToTable(Names.B);\n    ToTable(Names.C);", extra="using Ext;")
    files["Maps/FooMap.cs"] = files["Maps/FooMap.cs"].replace(
        "public FooMap()", 'private const String A = "a;b";\n  public FooMap()'
    )
    files["Ext/Names.cs"] = (
        'namespace Ext { public class Names { public const System.String B = "x;y"; '
        'public const string C = "p" + "q"; } }\n'
    )
    result = extract(_build(tmp_path, files))
    assert set(_tables(result)) == {"table:dbo.a;b", "table:dbo.x;y"}
    assert result.counters["ef6_totable_const"] == 2 and result.counters["ef6_totable_unresolved"] == 1


def test_totable_outside_config_counted(tmp_path):
    files = {
        "Svc/Builder.cs": (
            "class B\n{\n  void M(DbModelBuilder modelBuilder)\n  {\n"
            '    modelBuilder.Entity<Foo>().ToTable("FooX");\n  }\n}\n'
        ),
        "Entities/Foo.cs": "class Foo { }\n",
    }
    result = extract(_build(tmp_path, files))
    assert not result.nodes and not result.edges
    assert result.counters == {"ef6_totable_outside_config": 1}
    assert result.samples["ef6_totable_outside_config"] == ["Svc/Builder.cs:5"]


def test_partial_config_part_without_base_list_included(tmp_path):
    files = {
        "Maps/FooMap.cs": (
            "namespace Maps\n{\n  public partial class FooMap : EntityTypeConfiguration<Foo>\n"
            '  {\n    public FooMap() { ToTable("Main"); }\n  }\n}\n'
        ),
        "Maps/FooMap.Extra.cs": (
            "namespace Maps\n{\n  public partial class FooMap\n  {\n    private const string Second = \"Other\";\n"
            "    void Extra() { ToTable(Second); }\n  }\n}\n"
        ),
        # same simple name in another namespace: not a part of the configuration
        "Other/FooMap.cs": 'namespace Other { partial class FooMap { void M() { ToTable("Nope"); } } }\n',
        "Entities/Foo.cs": "class Foo { }\n",
    }
    result = extract(_build(tmp_path, files))
    assert set(_tables(result)) == {"table:dbo.main", "table:dbo.other"}
    assert result.counters["ef6_configs_found"] == 1
    assert result.counters["ef6_totable_literal"] == 1 and result.counters["ef6_totable_const"] == 1
    assert result.counters["ef6_totable_outside_config"] == 1
    assert "ef6_config_by_convention" not in result.counters
    assert result.node_roles["file:Maps/FooMap.Extra.cs"] == {"ef_config"}
    assert {(e.source_id, e.target_id) for e in result.edges if e.type == EdgeType.CONFIGURES} == {
        ("file:Maps/FooMap.cs", "table:dbo.main"), ("file:Maps/FooMap.Extra.cs", "table:dbo.other"),
    }
    assert set(_maps_to(result, "table:dbo.other")) == {"file:Entities/Foo.cs"}


def test_totable_in_test_file_counted_per_call(tmp_path):
    files = {
        "tests/FooMapTests.cs": _more("Foo", '    ToTable("A");\n    Map(m => m.ToTable("B"));\n    ToTable("C");')[
            "Maps/FooMap.cs"
        ],
        "tests/Helper.cs": 'class H { void M() { modelBuilder.Entity<Foo>().ToTable("D"); } }\n',
        "Entities/Foo.cs": "class Foo { }\n",
    }
    result = extract(_build(tmp_path, files))
    assert not result.nodes and not result.edges
    assert result.counters == {"ef6_test_file_skipped": 1, "ef6_totable_test_skipped": 4}
    assert len(result.samples["ef6_totable_test_skipped"]) == 4


def test_derived_entity_dbset_not_convention(tmp_path):
    files = _config('    ToTable("Bases");\n    Map<Derived>(m => m.ToTable("Derivados"));')
    files["Entities/Derived.cs"] = "class Derived : Foo { }\n"
    files["Ctx.cs"] = "class Ctx { public DbSet<Foo> Foos { get; set; }\n public DbSet<Derived> Ds { get; set; } }\n"
    result = extract(_build(tmp_path, files))
    assert "ef6_dbset_without_config" not in result.counters
    assert set(_tables(result)) == {"table:dbo.bases", "table:dbo.derivados"}
    # the derived table's name cannot be read: D still has a configuration, so no convention table either
    files = _config('    ToTable("Bases");\n    Map<Derived>(m => m.ToTable(Unknown));')
    files["Entities/Derived.cs"] = "class Derived : Foo { }\n"
    files["Ctx.cs"] = "class Ctx { public DbSet<Derived> Ds { get; set; } }\n"
    result = extract(_build(tmp_path / "unresolved", files))
    assert result.counters["ef6_totable_unresolved"] == 1
    assert "ef6_dbset_without_config" not in result.counters
    assert set(_tables(result)) == {"table:dbo.bases"}


def test_schema_counter_only_for_resolved_calls(tmp_path):
    files = _config('    ToTable(Nope, "plan");\n    ToTable("Ok", "plan");')
    result = extract(_build(tmp_path, files))
    assert result.counters["ef6_totable_unresolved"] == 1 and result.counters["ef6_totable_literal"] == 1
    assert result.counters["ef6_schema_literal"] == 1
    assert set(_tables(result)) == {"table:plan.ok"}


def test_schema_counter_names_the_source_of_a_nameof_schema(tmp_path):
    result = extract(_build(tmp_path, _config('    ToTable("N", nameof(Plan));')))
    assert set(_tables(result)) == {"table:plan.n"}
    assert result.counters["ef6_schema_nameof"] == 1


def test_bracketed_dotted_name_strips_brackets_and_rejects_three_parts(tmp_path):
    files = _config('    ToTable("[dbo].[Foo]");')
    files.update(_more("Bar", '    ToTable("[sales].Bars");'))
    files.update(_more("Baz", '    ToTable("[a.b]");'))  # a dot inside brackets is part of the name
    files.update(_more("Qux", '    ToTable("a.b.c");'))
    result = extract(_build(tmp_path, files))
    tables = _tables(result)
    assert set(tables) == {"table:dbo.foo", "table:sales.bars", "table:dbo.a.b"}
    assert (tables["table:dbo.foo"].metadata["schema"], tables["table:dbo.foo"].name) == ("dbo", "Foo")
    assert (tables["table:sales.bars"].metadata["schema"], tables["table:sales.bars"].name) == ("sales", "Bars")
    assert tables["table:dbo.a.b"].name == "[a.b]"
    assert result.counters["ef6_totable_unresolved"] == 1
    assert "three_part_name" in result.samples["ef6_totable_unresolved"][0]


def test_generic_config_base_is_skipped_and_counted(tmp_path):
    files = {
        "Maps/BaseMap.cs": (
            "class BaseMap<T> : EntityTypeConfiguration<T> where T : class\n"
            "{\n  public BaseMap() { HasKey(x => x.Id); }\n}\n"
        ),
        "Maps/OpenMap.cs": (
            "class OpenMap<TKey> : EntityTypeConfiguration<Foo>\n"
            '{\n  public OpenMap() { ToTable("Open"); }\n}\n'
        ),
        "Entities/Foo.cs": "class Foo { }\n",
    }
    result = extract(_build(tmp_path, files))
    assert result.counters["ef6_config_generic_param"] == 1
    assert result.samples["ef6_config_generic_param"] == ["Maps/BaseMap.cs: BaseMap"]
    assert set(_tables(result)) == {"table:dbo.open"}  # no `table:dbo.t`
    assert result.counters["ef6_configs_found"] == 1 and "ef6_config_by_convention" not in result.counters


def test_type_const_picks_the_type_of_the_resolved_namespace_and_nesting(tmp_path):
    files = _config('    ToTable("Foo", K.S);', extra="using B;")
    files["C/Consts.cs"] = (
        'namespace A { class K { public const string S = "a"; } }\n'
        'namespace B { class K { public const string S = "b"; } }\n'
    )
    result = extract(_build(tmp_path, files))
    assert set(_tables(result)) == {"table:b.foo"}
    nested = (
        'class Outer1 { public class K { public const string S = "a"; } }\n'
        'class K { public const string S = "b"; }\n'
    )
    for index, (reference, expected) in enumerate((("K.S", "table:b.foo"), ("Outer1.K.S", "table:a.foo"))):
        files = _config(f'    ToTable("Foo", {reference});')
        files["C/Consts.cs"] = nested
        result = extract(_build(tmp_path / f"nested{index}", files))
        assert set(_tables(result)) == {expected}


def test_schema_attribute_reads_the_type_of_the_resolved_namespace(tmp_path):
    files = _config("    " + _ATTRIBUTE_SCHEMA.format(a="SchemaAttribute").replace("Foo", "X"), extra="using B;")
    files["C/Types.cs"] = (
        'namespace A { [Schema("a")] class X { } }\nnamespace B { [Schema("b")] class X { } }\n'
    )
    result = extract(_build(tmp_path, files))
    assert set(_tables(result)) == {"table:b.externalorder"}


def test_same_file_type_in_two_visible_namespaces_is_ambiguous(tmp_path):
    # C# binds B.K here (enclosing namespace beats a using); taking the first body in file order would
    # emit a wrong MUST table, so a type found in more than one visible namespace is unresolved.
    def config(body: str) -> str:
        return (
            "using A;\nnamespace B {\nclass FooMap : EntityTypeConfiguration<Foo>\n"
            f"{{\n  public FooMap()\n  {{\n    {body}\n  }}\n}}\n}}\n"
        )

    cases = {
        "const": (
            config('ToTable("Foo", K.S);'),
            "C/Consts.cs",
            'namespace A { class K { public const string S = "a"; } }\n'
            'namespace B { class K { public const string S = "b"; } }\n',
        ),
        "attribute": (
            config('ToTable("P", typeof(X).GetCustomAttribute<SchemaAttribute>().SchemaName);'),
            "C/Types.cs",
            'namespace A { [Schema("a")] class X { } }\nnamespace B { [Schema("b")] class X { } }\n',
        ),
    }
    for name, (map_source, rel, source) in cases.items():
        files = {"Maps/FooMap.cs": map_source, "Entities/Foo.cs": "class Foo { }\n", rel: source}
        result = extract(_build(tmp_path / name, files))
        assert not result.nodes, name
        assert result.counters["ef6_totable_unresolved"] == 1, name
        assert any("type_ambiguous" in sample for sample in result.samples["ef6_totable_unresolved"]), name


def test_generic_nested_and_non_partial_same_name_are_not_parts_of_a_config(tmp_path):
    files = {
        "Maps/FooMap.cs": (
            "namespace M { partial class FooMap : EntityTypeConfiguration<Foo>\n"
            '{ public FooMap() { ToTable("Main"); } } }\n'
        ),
        "Maps/FooMap.Generic.cs": 'namespace M { partial class FooMap<T> { void G() { ToTable("Generic"); } } }\n',
        "Maps/FooMap.Nested.cs": (
            'namespace M { class Outer { partial class FooMap { void N() { ToTable("Nested"); } } } }\n'
        ),
        "Maps/FooMap.Plain.cs": 'namespace M { class FooMap { void P() { ToTable("Plain"); } } }\n',
        "Entities/Foo.cs": "class Foo { }\n",
    }
    result = extract(_build(tmp_path, files))
    assert set(_tables(result)) == {"table:dbo.main"}
    assert result.counters["ef6_totable_outside_config"] == 3 and result.counters["ef6_configs_found"] == 1
    assert set(_maps_to(result, "table:dbo.main")) == {"file:Entities/Foo.cs"}


def test_same_name_configs_in_different_enclosing_types_stay_distinct(tmp_path):
    files = {
        "Maps/Maps.cs": (
            "namespace M\n{\n"
            '  class OuterA { class Map : EntityTypeConfiguration<Foo> { public Map() { ToTable("FooT"); } } }\n'
            '  class OuterB { class Map : EntityTypeConfiguration<Bar> { public Map() { ToTable("BarT"); } } }\n}\n'
        ),
        "Entities/Foo.cs": "class Foo { }\n",
        "Entities/Bar.cs": "class Bar { }\n",
    }
    result = extract(_build(tmp_path, files))
    assert result.counters["ef6_configs_found"] == 2 and "ef6_config_name_collision" not in result.counters
    assert set(_maps_to(result, "table:dbo.foot")) == {"file:Entities/Foo.cs"}
    assert set(_maps_to(result, "table:dbo.bart")) == {"file:Entities/Bar.cs"}


def test_non_partial_configs_with_the_same_name_are_separate_and_counted(tmp_path):
    files = {
        "Maps/FooMap.cs": (
            'namespace M { class FooMap : EntityTypeConfiguration<Foo> { public FooMap() { ToTable("FooT"); } } }\n'
        ),
        "Maps/Other/FooMap.cs": (
            'namespace M { class FooMap : EntityTypeConfiguration<Bar> { public FooMap() { ToTable("BarT"); } } }\n'
        ),
        "Entities/Foo.cs": "class Foo { }\n",
        "Entities/Bar.cs": "class Bar { }\n",
    }
    result = extract(_build(tmp_path, files))
    assert result.counters["ef6_config_name_collision"] == 2 and result.counters["ef6_configs_found"] == 2
    assert sorted(result.samples["ef6_config_name_collision"]) == ["Maps/FooMap.cs: FooMap", "Maps/Other/FooMap.cs: FooMap"]
    assert set(_maps_to(result, "table:dbo.foot")) == {"file:Entities/Foo.cs"}
    assert set(_maps_to(result, "table:dbo.bart")) == {"file:Entities/Bar.cs"}


def test_derived_map_without_totable_marks_the_entity_configured(tmp_path):
    files = _config('    ToTable("Bases");\n    Map<Dd>(m => m.Requires("Kind").HasValue("d"));')
    files["Entities/Dd.cs"] = "class Dd : Foo { }\n"
    files["Ctx.cs"] = "class Ctx { public DbSet<Foo> Foos { get; set; }\n public DbSet<Dd> Dds { get; set; } }\n"
    result = extract(_build(tmp_path, files))
    assert "ef6_dbset_without_config" not in result.counters
    assert set(_tables(result)) == {"table:dbo.bases"}


def test_bare_const_does_not_fall_back_to_other_types_in_the_file(tmp_path):
    files = _config("    ToTable(T);", extra='class Other { const string T = "wrong"; }')
    result = extract(_build(tmp_path, files))
    assert not result.nodes
    assert result.counters["ef6_totable_unresolved"] == 1
    assert "const_not_found" in result.samples["ef6_totable_unresolved"][0]


def test_attribute_const_searches_the_partial_parts_of_the_decorated_type(tmp_path):
    attribute = "    " + _ATTRIBUTE_SCHEMA.format(a="SchemaAttribute")
    files = _config(attribute)
    files["Entities/Foo.cs"] = (
        '[Schema(S)] partial class Foo { }\npartial class Foo { const string S = "right"; }\n'
        'class Other { const string S = "wrong"; }\n'
    )
    result = extract(_build(tmp_path, files))
    assert set(_tables(result)) == {"table:right.externalorder"}
    files["Entities/Foo.cs"] = '[Schema(S)] partial class Foo { }\nclass Other { const string S = "wrong"; }\n'
    files["Entities/Foo.Part.cs"] = 'partial class Foo { const string S = "right"; }\n'
    result = extract(_build(tmp_path / "parts", files))
    assert set(_tables(result)) == {"table:right.externalorder"}


def test_bare_const_searches_partial_parts_then_enclosing_types(tmp_path):
    files = {
        "Maps/FooMap.cs": (
            "namespace M { partial class FooMap : EntityTypeConfiguration<Foo>\n"
            "{ public FooMap() { ToTable(Name); } } }\n"
        ),
        "Maps/FooMap.Consts.cs": 'namespace M { partial class FooMap { const string Name = "FromPart"; } }\n',
        "Entities/Foo.cs": "class Foo { }\n",
    }
    result = extract(_build(tmp_path, files))
    assert set(_tables(result)) == {"table:dbo.frompart"}
    files = {
        "Maps/Maps.cs": (
            'namespace M { class Outer { const string Name = "FromOuter";\n'
            "  class FooMap : EntityTypeConfiguration<Foo> { public FooMap() { ToTable(Name); } } } }\n"
        ),
        "Entities/Foo.cs": "class Foo { }\n",
    }
    result = extract(_build(tmp_path / "outer", files))
    assert set(_tables(result)) == {"table:dbo.fromouter"}


def test_nested_config_calls_belong_to_the_nested_config(tmp_path):
    files = {
        "Maps/Maps.cs": (
            "namespace M\n{\n  class FooMap : EntityTypeConfiguration<Foo>\n  {\n"
            '    public FooMap() { ToTable("FooT"); }\n'
            '    class BarMap : EntityTypeConfiguration<Bar> { public BarMap() { ToTable("BarT"); } }\n'
            '    class Helper { void H() { ToTable("Stray"); } }\n  }\n}\n'
        ),
        "Entities/Foo.cs": "class Foo { }\n",
        "Entities/Bar.cs": "class Bar { }\n",
    }
    result = extract(_build(tmp_path, files))
    assert set(_tables(result)) == {"table:dbo.foot", "table:dbo.bart"}
    assert set(_maps_to(result, "table:dbo.foot")) == {"file:Entities/Foo.cs"}
    assert set(_maps_to(result, "table:dbo.bart")) == {"file:Entities/Bar.cs"}
    assert result.counters["ef6_configs_found"] == 2 and "ef6_config_by_convention" not in result.counters
    assert result.counters["ef6_totable_outside_config"] == 1


def test_partial_parts_repeating_the_base_list_are_one_configuration(tmp_path):
    files = {
        "Maps/FooMap.cs": (
            "namespace M { partial class FooMap : EntityTypeConfiguration<Foo>\n"
            '{ public FooMap() { ToTable("First"); } } }\n'
        ),
        "Maps/FooMap.More.cs": (
            "namespace M { partial class FooMap : EntityTypeConfiguration<Foo>\n"
            '{ void More() { Map(m => m.ToTable("Second")); } } }\n'
        ),
        "Entities/Foo.cs": "class Foo { }\n",
    }
    result = extract(_build(tmp_path, files))
    assert result.counters["ef6_configs_found"] == 1 and "ef6_config_name_collision" not in result.counters
    assert set(_tables(result)) == {"table:dbo.first", "table:dbo.second"}


def test_derived_map_in_a_nested_non_config_type_does_not_configure_the_entity(tmp_path):
    files = {
        "Maps/FooMap.cs": (
            "class FooMap : EntityTypeConfiguration<Foo>\n{\n"
            '  public FooMap() { ToTable("Bases"); }\n'
            '  class Helper { void H() { Map<Dd>(m => m.Requires("K")); } }\n}\n'
        ),
        "Entities/Foo.cs": "class Foo { }\n",
        "Entities/Dd.cs": "class Dd : Foo { }\n",
        "Ctx.cs": "class Ctx { public DbSet<Dd> Dds { get; set; } }\n",
    }
    result = extract(_build(tmp_path, files))
    assert result.counters["ef6_dbset_without_config"] == 1
    assert set(_tables(result)) == {"table:dbo.bases", "table:dbo.dd"}


def test_derived_map_with_a_non_type_argument_resolves_no_entity(tmp_path):
    result = extract(_build(tmp_path, _config('    ToTable("Bases");\n    Map<123>(m => m.Requires("Kind"));')))
    assert set(_tables(result)) == {"table:dbo.bases"}
    assert "ef6_entity_not_found" not in result.counters


def test_type_const_ignores_a_generic_type_of_the_same_name(tmp_path):
    files = _config('    ToTable("Foo", K.S);')
    files["C/Consts.cs"] = (
        'class K<T> { public const string S = "generic"; }\nclass K { public const string S = "plain"; }\n'
    )
    result = extract(_build(tmp_path, files))
    assert set(_tables(result)) == {"table:plain.foo"}


def test_many_to_many_without_map_is_counted_and_emits_nothing(tmp_path):
    body = (
        '    ToTable("Foo");\n'
        "    HasMany(x => x.Bars).WithMany(x => x.Foos);\n"
        "    HasMany(x => x.Bazes).WithMany().Map(m => m.ToTable(\"FooBaz\"));\n"
        "    HasMany(x => x.Quxes).WithMany().MapToStoredProcedures().Map(m => m.ToTable(\"FooQux\"));\n"
        "    HasMany(x => x.Items).WithRequired();"
    )
    result = extract(_build(tmp_path, _config(body)))
    assert result.counters["ef6_join_by_convention"] == 1
    assert result.samples["ef6_join_by_convention"] == ["Maps/FooMap.cs:7"]
    assert set(_tables(result)) == {"table:dbo.foo", "table:dbo.foobaz", "table:dbo.fooqux"}
    assert result.counters["ef6_totable_join"] == 2
