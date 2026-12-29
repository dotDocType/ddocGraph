import time

from conftest import make_config
from ddocgraph.context import BuildContext
from ddocgraph.extractors.base import ExtractionResult
from ddocgraph.extractors.csharp_refs import extract, file_scope
from ddocgraph.inventory import assign_modules, walk
from ddocgraph.models import Constraint, EdgeType, SourceKind
from ddocgraph.roslyn_export import RoslynExport, Unresolved


def _build(tmp_path, files: dict[str, str | bytes], prefixes=("App",)):
    root = tmp_path / "repo"
    for rel, content in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content, encoding="utf-8")
    config = make_config(
        tmp_path,
        root,
        scan={
            "include": ["**/*.cs"],
            "exclude": ["**/bin/**"],
            "test_globs": ["tests/**"],
            "respect_gitignore": False,
        },
        dotnet={"solutions": [], "namespace_prefixes": list(prefixes)},
        extractors={"enabled": ["files", "csharp_refs"]},
    )
    return BuildContext(config, assign_modules(walk(config, ExtractionResult()), {}))


def _edges(result, kind):
    return {(e.source_id, e.target_id): e for e in result.edges if e.source_kind == kind}


def _f(path):
    return f"file:{path}"


def test_using_links_only_files_whose_types_are_used(tmp_path):
    ctx = _build(
        tmp_path,
        {
            "Models/Customer.cs": "namespace App.Models;\npublic class Customer {}\n",
            "Models/Order.cs": "namespace App.Models;\npublic class Order {}\n",
            "Web/Page.cs": "using App.Models;\nnamespace App.Web;\nclass Page { Customer c; }\n",
        },
    )
    result = extract(ctx)
    edges = _edges(result, SourceKind.CS_USING)
    assert set(edges) == {(_f("Web/Page.cs"), _f("Models/Customer.cs"))}
    edge = edges[(_f("Web/Page.cs"), _f("Models/Customer.cs"))]
    assert edge.type == EdgeType.DEPENDS_ON
    assert edge.confidence == 0.9
    assert edge.constraint == Constraint.MUST
    assert edge.label == "using App.Models"
    assert result.counters == {}


def test_using_without_matched_type_is_counted(tmp_path):
    ctx = _build(
        tmp_path,
        {
            "Models/Customer.cs": "namespace App.Models;\npublic class Customer {}\n",
            "Web/Page.cs": "using App.Models;\nusing System;\nnamespace App.Web;\nclass Page {}\n",
        },
    )
    result = extract(ctx)
    assert result.edges == []
    assert result.counters == {"using_no_type_matched": 1}
    assert result.samples["using_no_type_matched"] == ["Web/Page.cs: using App.Models"]


def test_same_and_parent_namespace_types_link_without_using(tmp_path):
    ctx = _build(
        tmp_path,
        {
            "A/Sibling.cs": "namespace App.Web.Pages;\nclass Sibling {}\n",
            "A/Parent.cs": "namespace App.Web;\nclass Parent {}\n",
            "A/Other.cs": "namespace App.Data;\nclass Unrelated {}\n",
            "A/Page.cs": "namespace App.Web.Pages;\nclass Page { Sibling s; Parent p; Unrelated u; }\n",
        },
    )
    result = extract(ctx)
    edges = _edges(result, SourceKind.CS_USING)
    assert set(edges) == {
        (_f("A/Page.cs"), _f("A/Sibling.cs")),
        (_f("A/Page.cs"), _f("A/Parent.cs")),
    }
    assert edges[(_f("A/Page.cs"), _f("A/Parent.cs"))].label == "using App.Web"
    assert result.counters == {}


def test_file_scoped_and_block_namespaces_indexed(tmp_path):
    ctx = _build(
        tmp_path,
        {
            "A.cs": "namespace App.One;\npublic class Alpha {}\n",
            "B.cs": "namespace App.Two\n{\n    public record struct Beta(int X);\n    enum Gamma { A }\n}\n",
        },
    )
    index = ctx.cs_index()
    assert index.namespaces == {"App.One": [_f("A.cs")], "App.Two": [_f("B.cs")]}
    assert index.file_namespace == {_f("A.cs"): "App.One", _f("B.cs"): "App.Two"}
    assert index.types == {
        "Alpha": [_f("A.cs")],
        "Beta": [_f("B.cs")],
        "Gamma": [_f("B.cs")],
    }
    assert ctx.cs_index() is index


def test_inheritance_edge_interface_and_class(tmp_path):
    ctx = _build(
        tmp_path,
        {
            "BaseController.cs": "namespace App;\nclass BaseController {}\n",
            "IService.cs": "namespace App;\ninterface IService {}\n",
            "Impl.cs": (
                "namespace App;\n"
                "class Impl<T> : BaseController, IService, System.IDisposable where T : class\n{\n}\n"
            ),
        },
    )
    edges = _edges(extract(ctx), SourceKind.CS_INHERIT)
    assert set(edges) == {
        (_f("Impl.cs"), _f("BaseController.cs")),
        (_f("Impl.cs"), _f("IService.cs")),
    }
    assert edges[(_f("Impl.cs"), _f("BaseController.cs"))].label == "inherits BaseController"
    assert edges[(_f("Impl.cs"), _f("IService.cs"))].label == "implements IService"
    assert edges[(_f("Impl.cs"), _f("IService.cs"))].confidence == 0.9
    assert edges[(_f("Impl.cs"), _f("IService.cs"))].constraint == Constraint.MUST


def test_primary_constructor_injection_edge(tmp_path):
    ctx = _build(
        tmp_path,
        {
            "Repo.cs": "namespace App;\nclass Repo {}\n",
            "Mailer.cs": "namespace App;\nclass Mailer {}\n",
            "Svc.cs": (
                "namespace App;\n"
                "class Svc(Repo repo, ILogger<Svc> log, int n = 3) {}\n"
                "class Other\n{\n    public Other([FromServices] Mailer? mailer, string s) {}\n}\n"
            ),
        },
    )
    edges = _edges(extract(ctx), SourceKind.CS_DI)
    assert set(edges) == {(_f("Svc.cs"), _f("Repo.cs")), (_f("Svc.cs"), _f("Mailer.cs"))}
    edge = edges[(_f("Svc.cs"), _f("Repo.cs"))]
    assert edge.confidence == 0.85
    assert edge.constraint == Constraint.SHOULD
    assert edge.type == EdgeType.DEPENDS_ON


def _two_accounts(extra_using=""):
    return {
        "A/Account.cs": "namespace App.A;\nclass Account {}\n",
        "B/Account.cs": "namespace App.B;\nclass Account {}\n",
        "C/Repo.cs": f"{extra_using}namespace App.C;\nclass Repo(Account u) {{}}\n",
    }


def test_ambiguous_type_name_is_counted_not_guessed(tmp_path):
    result = extract(_build(tmp_path, _two_accounts()))
    assert _edges(result, SourceKind.CS_DI) == {}
    assert result.counters == {"type_ambiguous": 1}
    assert result.samples["type_ambiguous"] == ["C/Repo.cs: Account"]


def test_ambiguity_resolved_by_imported_namespace(tmp_path):
    result = extract(_build(tmp_path, _two_accounts("using App.B;\n")))
    assert set(_edges(result, SourceKind.CS_DI)) == {(_f("C/Repo.cs"), _f("B/Account.cs"))}
    assert "type_ambiguous" not in result.counters


def test_bom_first_using_is_seen(tmp_path):
    ctx = _build(
        tmp_path,
        {
            "Models/Customer.cs": "namespace App.Models;\nclass Customer {}\n",
            "Page.cs": b"\xef\xbb\xbfusing App.Models;\nclass Page { Customer c; }\n",
        },
    )
    assert set(_edges(extract(ctx), SourceKind.CS_USING)) == {
        (_f("Page.cs"), _f("Models/Customer.cs"))
    }


def test_commented_out_using_ignored(tmp_path):
    ctx = _build(
        tmp_path,
        {
            "Models/Customer.cs": "namespace App.Models;\nclass Customer {}\n",
            "Page.cs": "// using App.Models;\n/*\nusing App.Models;\n*/\nclass Page { /* Customer */ }\n",
        },
    )
    result = extract(ctx)
    assert result.edges == []
    assert result.counters == {}


def test_scales_linearly(tmp_path):
    files = {}
    for i in range(2000):
        usings = "".join(f"using App.N{(i + k) % 100};\n" for k in range(10))
        files[f"f{i}.cs"] = f"{usings}namespace App.N{i % 100};\nclass T{i} {{ T{(i + 3) % 2000} x; }}\n"
    ctx = _build(tmp_path, files)
    start = time.perf_counter()
    result = extract(ctx)
    assert time.perf_counter() - start < 10
    assert result.edges


def test_ambiguity_with_both_namespaces_imported_is_counted(tmp_path):
    files = {
        "A/Account.cs": "namespace App.A;\nclass Account {}\n",
        "B/Account.cs": "namespace App.B;\nclass Account {}\n",
        "C/Repo.cs": (
            "using App.A;\nusing App.B;\nnamespace App.C;\n"
            "class Repo(Account u) : Account\n{\n    public Repo(Account a, Account b) : this(a) {}\n}\n"
        ),
    }
    result = extract(_build(tmp_path, files))
    assert _edges(result, SourceKind.CS_DI) == {}
    assert _edges(result, SourceKind.CS_INHERIT) == {}
    # Bumped once per (file, name), however often the name is used.
    assert result.counters["type_ambiguous"] == 1
    assert result.samples["type_ambiguous"] == ["C/Repo.cs: Account"]


def test_partial_type_in_one_namespace_is_not_ambiguous(tmp_path):
    files = {
        "A/Svc.cs": "namespace App.A;\npublic partial class Svc {}\n",
        "A/Svc.Generated.cs": "namespace App.A;\npublic partial class Svc {}\n",
        "A/Repo.cs": "namespace App.A;\nclass Repo {}\nclass Repo<T> {}\n",
        "A/RepoOfT.cs": "namespace App.A;\nclass Repo<T> {}\n",
        "C/Ctl.cs": "using App.A;\nnamespace App.C;\nclass Ctl(Svc s, Repo<int> r) : Svc {}\n",
    }
    result = extract(_build(tmp_path, files))
    assert set(_edges(result, SourceKind.CS_INHERIT)) == {
        (_f("C/Ctl.cs"), _f("A/Svc.cs")),
        (_f("C/Ctl.cs"), _f("A/Svc.Generated.cs")),
    }
    assert set(_edges(result, SourceKind.CS_DI)) == {
        (_f("C/Ctl.cs"), _f("A/Svc.cs")),
        (_f("C/Ctl.cs"), _f("A/Svc.Generated.cs")),
        (_f("C/Ctl.cs"), _f("A/Repo.cs")),
        (_f("C/Ctl.cs"), _f("A/RepoOfT.cs")),
    }
    assert "type_ambiguous" not in result.counters


def test_single_candidate_in_unimported_namespace_is_counted_not_linked(tmp_path):
    files = {
        "Log/ILogger.cs": "namespace App.Logging;\npublic interface ILogger {}\n",
        "Web/Ctl.cs": (
            "using Microsoft.Extensions.Logging;\nnamespace App.Web;\n"
            "class Ctl(ILogger log) : ILogger {}\n"
        ),
    }
    result = extract(_build(tmp_path, files))
    assert _edges(result, SourceKind.CS_DI) == {}
    assert _edges(result, SourceKind.CS_INHERIT) == {}
    assert result.counters == {"type_not_imported": 1}
    assert result.samples["type_not_imported"] == ["Web/Ctl.cs: ILogger"]


def test_fully_qualified_reference_links_without_using(tmp_path):
    files = {
        "Log/ILogger.cs": "namespace App.Logging;\npublic interface ILogger {}\n",
        "Web/Ctl.cs": (
            "namespace App.Web;\n"
            "class Ctl(global::App.Logging.ILogger log) : Logging.ILogger {}\n"
        ),
    }
    result = extract(_build(tmp_path, files))
    assert set(_edges(result, SourceKind.CS_DI)) == {(_f("Web/Ctl.cs"), _f("Log/ILogger.cs"))}
    assert set(_edges(result, SourceKind.CS_INHERIT)) == {(_f("Web/Ctl.cs"), _f("Log/ILogger.cs"))}
    assert result.counters == {}


def test_alias_and_static_using_link_the_type_file(tmp_path):
    files = {
        "H/Thing.cs": "namespace App.H;\npublic class Thing {}\n",
        "H/Helper.cs": "namespace App.H;\npublic static class Helper {}\n",
        "M/Customer.cs": "namespace App.M;\npublic class Customer {}\n",
        "W/Page.cs": (
            "using T = App.H.Thing;\nusing static App.H.Helper;\nusing Models = App.M;\n"
            "using Gone = App.H.Missing;\nnamespace App.W;\n"
            "class Page(T t) { Models.Customer c; }\n"
        ),
    }
    result = extract(_build(tmp_path, files))
    using = _edges(result, SourceKind.CS_USING)
    assert set(using) == {
        (_f("W/Page.cs"), _f("H/Thing.cs")),
        (_f("W/Page.cs"), _f("H/Helper.cs")),
        (_f("W/Page.cs"), _f("M/Customer.cs")),
    }
    assert using[(_f("W/Page.cs"), _f("H/Thing.cs"))].label == "using T = App.H.Thing"
    assert using[(_f("W/Page.cs"), _f("H/Helper.cs"))].label == "using static App.H.Helper"
    assert set(_edges(result, SourceKind.CS_DI)) == {(_f("W/Page.cs"), _f("H/Thing.cs"))}
    assert result.counters == {"using_alias_unresolved": 1}
    assert result.samples["using_alias_unresolved"] == ["W/Page.cs: using Gone = App.H.Missing"]


def test_attribute_short_name_links(tmp_path):
    files = {
        "F/AuthAttribute.cs": "namespace App.Filters;\npublic class AuthAttribute {}\n",
        "W/Ctl.cs": "using App.Filters;\nnamespace App.W;\n[Auth]\nclass Ctl {}\n",
    }
    result = extract(_build(tmp_path, files))
    assert set(_edges(result, SourceKind.CS_USING)) == {(_f("W/Ctl.cs"), _f("F/AuthAttribute.cs"))}
    assert result.counters == {}


def test_using_of_unindexed_namespace_is_counted_separately(tmp_path):
    files = {
        "M/Customer.cs": "namespace App.M;\npublic class Customer {}\n",
        "W/Page.cs": "using App.M;\nusing App.Elsewhere;\nnamespace App.W;\nclass Page {}\n",
    }
    result = extract(_build(tmp_path, files))
    assert result.counters == {"using_no_type_matched": 1, "using_namespace_not_indexed": 1}
    assert result.samples["using_namespace_not_indexed"] == ["W/Page.cs: using App.Elsewhere"]


def test_nested_block_namespaces_indexed_by_full_name(tmp_path):
    files = {
        "N.cs": (
            'namespace App.Outer\n{\n    class A { string s = "{"; }\n'
            "    namespace Inner\n    {\n        class B {}\n    }\n}\n"
        ),
        "W/Page.cs": "using App.Outer.Inner;\nnamespace App.W;\nclass Page { B b; }\n",
    }
    ctx = _build(tmp_path, files)
    assert ctx.cs_index().namespaces == {
        "App.Outer": [_f("N.cs")],
        "App.Outer.Inner": [_f("N.cs")],
        "App.W": [_f("W/Page.cs")],
    }
    assert set(_edges(extract(ctx), SourceKind.CS_USING)) == {(_f("W/Page.cs"), _f("N.cs"))}


def test_plain_using_still_imports_a_namespace_that_also_has_an_alias(tmp_path):
    files = {
        "M/Customer.cs": "namespace App.M;\npublic class Customer {}\n",
        "W/Page.cs": "using App.M;\nusing Models = App.M;\nnamespace App.W;\nclass Page(Customer c) {}\n",
    }
    result = extract(_build(tmp_path, files))
    assert set(_edges(result, SourceKind.CS_DI)) == {(_f("W/Page.cs"), _f("M/Customer.cs"))}
    assert "type_not_imported" not in result.counters


def test_file_scope_is_visible_namespaces_and_aliases(tmp_path):
    ctx = _build(
        tmp_path,
        {
            "W/Page.cs": (
                "using System;\nusing App.M;\nusing static App.H.Helper;\n"
                "using Models = App.M.Sub;\nusing T = App.H.Thing;\n"
                "// using Old.Gone;\nnamespace App.W.Deep;\nclass Page {}\n"
            ),
        },
    )
    imported, aliases = file_scope(ctx, "W/Page.cs")
    assert imported == {"System", "App.M", "App.W.Deep", "App.W", "App"}
    assert aliases == {"Models": "App.M.Sub", "T": "App.H.Thing"}


FALLBACK_SOURCES = {
    "Models/Customer.cs": "namespace App.Models;\npublic class Customer {}\n",
    "Models/Order.cs": "namespace App.Models;\npublic class Order {}\n",
    "Models/AuthAttribute.cs": "namespace App.Models;\npublic class AuthAttribute {}\n",
    "Web/Page.cs": (
        "using App.Models;\nnamespace App.Web;\n"
        "[Auth] class Page : Customer { public Page(Order o) {} }\n"
    ),
}
PAGE_EDGES = {
    (SourceKind.CS_USING, "Models/Customer.cs"),
    (SourceKind.CS_USING, "Models/Order.cs"),
    (SourceKind.CS_USING, "Models/AuthAttribute.cs"),
    (SourceKind.CS_INHERIT, "Models/Customer.cs"),
    (SourceKind.CS_DI, "Models/Order.cs"),
}


def _page_edges(result):
    assert {e.source_id for e in result.edges} <= {_f("Web/Page.cs")}
    return {(e.source_kind, e.target_id.removeprefix("file:")) for e in result.edges}


def _compiled(ctx, *unresolved: str):
    """An export in which every source is compiled; `unresolved` names are in Web/Page.cs."""
    ctx.roslyn = RoslynExport(
        files=set(FALLBACK_SOURCES),
        unresolved=[Unresolved(name, "Web/Page.cs", 3) for name in unresolved],
    )


def test_without_roslyn_nothing_changes(tmp_path):
    ctx = _build(tmp_path, FALLBACK_SOURCES)
    assert ctx.roslyn is None
    result = extract(ctx)
    assert _page_edges(result) == PAGE_EDGES
    assert result.counters == {}  # neither text_edges_dropped nor text_edges_kept


def test_uncompiled_file_keeps_its_text_edges(tmp_path):
    ctx = _build(tmp_path, FALLBACK_SOURCES)
    ctx.roslyn = RoslynExport(files={p for p in FALLBACK_SOURCES if p != "Web/Page.cs"})
    result = extract(ctx)
    assert _page_edges(result) == PAGE_EDGES
    assert "text_edges_dropped" not in result.counters
    assert result.counters["text_edges_kept"] == 5
    assert "Web/Page.cs -> Models/Order.cs" in result.samples["text_edges_kept"]


def test_compiled_file_drops_its_text_edges(tmp_path):
    ctx = _build(tmp_path, FALLBACK_SOURCES)
    _compiled(ctx)
    result = extract(ctx)
    assert result.edges == []
    assert result.counters == {"text_edges_dropped": 5}
    assert "Web/Page.cs -> Models/Order.cs" in result.samples["text_edges_dropped"]


def test_compiled_file_keeps_edges_for_unresolved_names(tmp_path):
    ctx = _build(tmp_path, FALLBACK_SOURCES)
    _compiled(ctx, "Customer")
    result = extract(ctx)
    assert _page_edges(result) == {
        (SourceKind.CS_USING, "Models/Customer.cs"),
        (SourceKind.CS_INHERIT, "Models/Customer.cs"),
    }
    assert result.counters == {"text_edges_kept": 2, "text_edges_dropped": 3}

    _compiled(ctx, "Auth")
    result = extract(ctx)
    assert _page_edges(result) == {(SourceKind.CS_USING, "Models/AuthAttribute.cs")}
    assert result.counters == {"text_edges_kept": 1, "text_edges_dropped": 4}


def test_unresolved_name_of_another_file_keeps_nothing(tmp_path):
    ctx = _build(tmp_path, FALLBACK_SOURCES)
    ctx.roslyn = RoslynExport(
        files=set(FALLBACK_SOURCES),
        unresolved=[Unresolved("Customer", "Models/Order.cs", 1)],
    )
    result = extract(ctx)
    assert result.edges == []
    assert result.counters == {"text_edges_dropped": 5}
