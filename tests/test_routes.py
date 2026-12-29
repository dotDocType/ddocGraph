import threading

from conftest import make_config, serve_graph
from ddocgraph.context import BuildContext
from ddocgraph.csharp_text import sanitize
from ddocgraph.extractors.base import ExtractionResult
from ddocgraph.extractors.routes import extract, parse_controller
from ddocgraph.inventory import assign_modules, walk
from ddocgraph.models import Constraint, EdgeType, Node, NodeType, SourceKind
from ddocgraph.tools.anomalies import graph_anomalies
from ddocgraph.tools.query import graph_query

MESSAGING = {
    "dispatch_methods": ["SendCommandAsync"],
    "message_suffixes": ["Command"],
    "handler_methods": ["Handle"],
    "handler_interfaces": ["IAsyncHandler"],
}
ROUTES = {"controller_globs": ["**/*Controller.cs"], "auth_attributes": ["AuthorizationFilter", "Authorize"]}


def _parse(source: str, auth=("AuthorizationFilter", "Authorize")):
    no_comments, code_only = sanitize(source)
    return parse_controller(no_comments, code_only, list(auth))


def _controller(attrs: str, body: str = "{ }", cls_attrs: str = "", name: str = "ItemsController", base=": ControllerBase"):
    return f"{cls_attrs}\npublic class {name} {base} {{\n{attrs}\n  public IActionResult Get(int id) {body}\n}}\n"


def _one(source: str):
    (endpoint,) = _parse(source)
    return endpoint


def _build(tmp_path, files, routes=ROUTES, enabled=("files", "messaging", "routes")):
    root = tmp_path / "repo"
    for rel, content in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    config = make_config(
        tmp_path, root, routes=routes, messaging=MESSAGING, extractors={"enabled": list(enabled)}
    )
    return BuildContext(config, assign_modules(walk(config, ExtractionResult()), {}))


def test_combined_attribute_list():
    e = _one(_controller('[HttpGet, Route("api/x/{id}")]'))
    assert (e.verb, e.route, e.method) == ("GET", "/api/x/{id}", "Get")


def test_verb_template_with_extra_attribute():
    e = _one(_controller('[HttpPost("items"), ShowInDocs]'))
    assert (e.verb, e.route) == ("POST", "/items")


def test_verb_and_route_on_separate_lines():
    e = _one(_controller('[HttpDelete]\n  [Route("api/x/{id}")]'))
    assert (e.verb, e.route) == ("DELETE", "/api/x/{id}")


def test_bare_verb_uses_class_route():
    e = _one(_controller("[HttpGet]", cls_attrs='[Route("api/items")]'))
    assert e.route == "/api/items"


def test_class_prefix_joined_and_absolute_template_overrides():
    cls = '[RoutePrefix("api/items")]'
    assert _one(_controller('[HttpGet("{id}")]', cls_attrs=cls)).route == "/api/items/{id}"
    assert _one(_controller('[HttpGet("/other")]', cls_attrs=cls)).route == "/other"
    assert _one(_controller('[HttpGet("~/other")]', cls_attrs=cls)).route == "/other"


def test_controller_token_substitution():
    e = _one(_controller('[HttpGet("[action]/x")]', cls_attrs='[Route("api/[controller]")]'))
    assert e.route == "/api/Items/Get/x"


def test_constraint_stripped():
    e = _one(_controller('[HttpGet("a/{id:guid}/b/{n:int:min(1)}")]'))
    assert e.route == "/a/{id}/b/{n}"


def test_default_optional_and_catch_all_normalised():
    e = _one(_controller('[HttpGet("a/{page=1}/{slug?}/{*path}/{**rest}/")]'))
    assert e.route == "/a/{page}/{slug}/{path}/{rest}"


def test_qualified_and_suffixed_attribute_names():
    assert _one(_controller('[Microsoft.AspNetCore.Mvc.HttpGet("a")]')).route == "/a"
    assert _one(_controller('[HttpGetAttribute("b")]')).route == "/b"
    auth = _one(_controller('[HttpGet("c")]', cls_attrs="[Microsoft.AspNetCore.Authorization.AuthorizeAttribute]")).auth
    assert auth == "Authorize"


def test_unsupported_route_attributes_are_counted(tmp_path):
    files = {
        "A/XController.cs": (
            "class XController : ControllerBase {\n"
            '  [HttpGet, ActionName("y")] public void A() {}\n'
            '  [HttpGet("[area]/z")] public void B() {}\n'
            '  [AcceptVerbs("GET")] public void C() {}\n}\n'
        )
    }
    result = extract(_build(tmp_path, files))
    assert result.counters["route_attribute_unsupported"] == 3
    assert result.samples["route_attribute_unsupported"][0] == "A/XController.cs:2"


def test_route_name_argument_ignored():
    e = _one(_controller('[HttpDelete, Route("api/x/{id}", Name = "DeleteX")]'))
    assert e.route == "/api/x/{id}"


def test_multiline_auth_attribute_block_between_verb_and_method():
    attrs = (
        '[HttpGet("opcoes/{ids}")]\n'
        "  [AuthorizationFilter(\n"
        "      new[] {\n"
        '          "a",\n'
        '          "b"\n'
        "      },\n"
        "      Mode = 1,\n"
        "      Strict = true\n"
        "  )]"
    )
    e = _one(_controller(attrs))
    assert (e.route, e.auth, e.method) == ("/opcoes/{ids}", "AuthorizationFilter", "Get")


def test_endpoint_recorded_without_any_dispatch(tmp_path):
    files = {"A/XController.cs": _controller('[HttpGet("a")]', name="XController")}
    result = extract(_build(tmp_path, files))
    assert result.node_metadata["file:A/XController.cs"]["endpoints"] == [
        {"verb": "GET", "route": "/a", "method": "Get", "line": 3, "auth": None}
    ]
    assert result.node_roles["file:A/XController.cs"] == {"controller"}
    assert result.counters["controllers_total"] == 1 and result.counters["endpoints_total"] == 1
    assert "endpoints_with_dispatch" not in result.counters and result.edges == []


def test_route_dispatch_edge_carries_route_metadata(tmp_path):
    files = {
        "H/AddHandler.cs": "class AddHandler : IAsyncHandler<AddCommand> { }\n",
        "A/XController.cs": (
            "class XController : ControllerBase {\n"
            '  [HttpPost("add"), Authorize]\n'
            "  public async Task Add() {\n"
            "    await _bus.SendCommandAsync(new AddCommand());\n"
            "  }\n}\n"
        ),
    }
    result = extract(_build(tmp_path, files))
    (edge,) = result.edges
    assert (edge.source_id, edge.target_id) == ("file:A/XController.cs", "file:H/AddHandler.cs")
    assert edge.type == EdgeType.DEPENDS_ON and edge.source_kind == SourceKind.ROUTE_DISPATCH
    assert edge.confidence == 0.85 and edge.constraint == Constraint.MUST
    assert edge.metadata["routes"] == [
        {"verb": "POST", "route": "/add", "message": "AddCommand", "auth": "Authorize", "method": "Add", "line": 4}
    ]
    assert result.counters["endpoints_with_dispatch"] == 1


def test_commented_out_action_ignored():
    src = _controller('// [HttpGet("a")]\n  /* [HttpPost("b")] */')
    assert _parse(src) == []


def test_no_path_prefix_filter(tmp_path):
    files = {"backend/App.Web/Controllers/XController.cs": _controller('[HttpGet("a")]', name="XController")}
    assert extract(_build(tmp_path, files)).counters["endpoints_total"] == 1


def test_missing_template_counted_and_unindexed_base_adds_no_prefix_count(tmp_path):
    files = {"A/XController.cs": _controller("[HttpGet]", name="XController", base=": BaseApiController")}
    result = extract(_build(tmp_path, files))
    assert result.counters["endpoints_without_template"] == 1
    assert "endpoints_inherited_prefix_unknown" not in result.counters


def _routed(namespace: str, name: str, base: str, usings: str = "", attrs: str = "", action: bool = True) -> str:
    body = f'  [HttpGet("x")] public IActionResult Get() {{ }}\n' if action else ""
    return f"{usings}namespace {namespace} {{\n{attrs}public class {name} : {base} {{\n{body}}}\n}}\n"


def test_inherited_prefix_counted_only_for_in_repo_base_with_route(tmp_path):
    files = {
        # framework base: not in the index
        "Web/FrameworkController.cs": _routed("App.Web", "FrameworkController", "ControllerBase"),
        # in-repo base without a Route of its own, itself on a framework base
        "Core/PlainBase.cs": _routed("Core.Web", "PlainBase", "ControllerBase", action=False),
        "Web/PlainController.cs": _routed(
            "App.Web", "PlainController", "PlainBase", usings="using Core.Web;\n"
        ),
        # in-repo base with a Route, reached through a using directive
        "Core/RoutedBase.cs": _routed(
            "Core.Web", "RoutedBase", "ControllerBase", attrs='[Route("api/base")]\n', action=False
        ),
        "Web/DirectController.cs": _routed(
            "App.Web", "DirectController", "RoutedBase", usings="using Core.Web;\n"
        ),
        # the same base reached through a parent namespace, with no using directive
        "Core/Admin/ParentController.cs": _routed("Core.Web.Admin", "ParentController", "RoutedBase"),
        # two-level chain: the Route sits two bases up; each hop needs its own file's imports
        "Core/MiddleBase.cs": _routed(
            "Core.Mid", "MiddleBase", "RoutedBase", usings="using Core.Web;\n", action=False
        ),
        "Web/ChainController.cs": _routed(
            "App.Web", "ChainController", "MiddleBase", usings="using Core.Mid;\n"
        ),
        # a base named through a using alias
        "Web/AliasController.cs": _routed(
            "App.Web", "AliasController", "Routed", usings="using Routed = Core.Web.RoutedBase;\n"
        ),
        # an own prefix means the prefix is known, whatever the base declares
        "Web/OwnController.cs": _routed(
            "App.Web", "OwnController", "RoutedBase", usings="using Core.Web;\n", attrs='[Route("own")]\n'
        ),
    }
    result = extract(_build(tmp_path, files))
    assert result.counters["endpoints_total"] == 7
    assert result.counters["endpoints_inherited_prefix_unknown"] == 4
    assert sorted(s.rsplit(":", 1)[0] for s in result.samples["endpoints_inherited_prefix_unknown"]) == [
        "Core/Admin/ParentController.cs",
        "Web/AliasController.cs",
        "Web/ChainController.cs",
        "Web/DirectController.cs",
    ]


def test_extra_route_template_and_non_literal_template_counted(tmp_path):
    files = {
        "A/XController.cs": (
            "[Route(Routes.Prefix)]\n"
            "class XController : ControllerBase {\n"
            '  [HttpGet("a"), Route("b"), Route("c")] public void A() {}\n'
            "  [HttpGet(Routes.X)] public void B() {}\n"
            "  [HttpPost, Route(Routes.Y)] public void C() {}\n"
            '  [HttpGet(Name = "Named")] public void D() {}\n'
            '  [HttpGet("e"), Route("f")] public void E() {}\n}\n'
        )
    }
    result = extract(_build(tmp_path, files))
    assert result.counters["route_extra_template_ignored"] == 3
    assert result.samples["route_extra_template_ignored"] == [
        "A/XController.cs:3",
        "A/XController.cs:3",
        "A/XController.cs:7",
    ]
    assert result.counters["route_template_non_literal"] == 3
    assert result.samples["route_template_non_literal"] == [
        "A/XController.cs:1",
        "A/XController.cs:4",
        "A/XController.cs:5",
    ]
    assert result.counters["endpoints_total"] == 5


def test_endpoint_line_is_first_line_of_attribute_block():
    src = '[Route("api/items")]\nclass XController : ControllerBase {\n  [HttpGet]\n  [Route("a")]\n  public void A() {}\n}\n'
    assert _one(src).line == 3


def _graph(tmp_path, files):
    result = extract(_build(tmp_path, files))
    nodes = [Node(f"file:{p}", NodeType.CODE_FILE, p, p, "m") for p in files]
    for node in nodes:
        node.metadata.update(result.node_metadata.get(node.id, {}))
        node.metadata["roles"] = sorted(result.node_roles.get(node.id, set()))
    return nodes, result.edges


_FILES = {
    "A/OpenController.cs": _controller('[HttpGet("open/x")]', name="OpenController"),
    "A/SafeController.cs": _controller('[HttpGet("safe/x"), Authorize]', name="SafeController"),
}


async def test_endpoint_without_auth_rule_respects_config(monkeypatch, tmp_path):
    nodes, edges = _graph(tmp_path, _FILES)
    config = serve_graph(monkeypatch, tmp_path, nodes, edges)
    config = make_config(tmp_path, tmp_path, routes=ROUTES)
    out = await graph_anomalies(config, rules="endpoint_without_auth")
    (finding,) = out["rules"]["endpoint_without_auth"]["findings"]
    assert (finding["path"], finding["route"]) == ("A/OpenController.cs", "/open/x")

    unconfigured = make_config(
        tmp_path, tmp_path, routes={"controller_globs": ["**/*Controller.cs"], "auth_attributes": []}
    )
    out = await graph_anomalies(unconfigured, rules="endpoint_without_auth")
    assert out["rules"]["endpoint_without_auth"]["total"] == 0
    assert "endpoint_without_auth" not in (await graph_anomalies(unconfigured))["rules"]


async def test_query_by_route(monkeypatch, tmp_path):
    nodes, edges = _graph(tmp_path, _FILES)
    config = serve_graph(monkeypatch, tmp_path, nodes, edges)
    out = await graph_query(config, route="SAFE/")
    assert [n["path"] for n in out["nodes"]] == ["A/SafeController.cs"]


def _extract_guarded(ctx, seconds=10):
    """Run `extract` on a daemon thread so a missing visited set fails the test instead of hanging."""
    box = {}
    worker = threading.Thread(target=lambda: box.update(result=extract(ctx)), daemon=True)
    worker.start()
    worker.join(seconds)
    assert not worker.is_alive(), "extract did not terminate (base chain without a visited set?)"
    return box["result"]


def test_base_chain_cycle_terminates(tmp_path):
    files = {
        "Core/CycleA.cs": _routed("Core.Cycle", "CycleA", "CycleB", action=False),
        "Core/CycleB.cs": _routed("Core.Cycle", "CycleB", "CycleA", action=False),
        "Web/CycleController.cs": _routed("App.Web", "CycleController", "CycleA", usings="using Core.Cycle;\n"),
    }
    result = _extract_guarded(_build(tmp_path, files))
    assert "endpoints_inherited_prefix_unknown" not in result.counters


def test_concatenated_templates_are_non_literal_not_garbage_routes(tmp_path):
    files = {
        "A/XController.cs": (
            'const string P = "p";\n'
            'class XController : ControllerBase {\n'
            '  [HttpGet("a" + "b")] public void A() {}\n'
            '  [Route("api/" + P), HttpPost] public void B() {}\n}\n'
        )
    }
    result = extract(_build(tmp_path, files))
    assert result.counters["route_template_non_literal"] == 2
    assert result.node_metadata["file:A/XController.cs"]["endpoints"][0]["route"] == "/"


def test_ambiguous_or_not_imported_base_is_counted_with_reason(tmp_path):
    files = {
        # `Hidden` is declared in a namespace that this controller does not import
        "Core/Hidden.cs": _routed("Core.Hidden", "HiddenBase", "ControllerBase", attrs='[Route("h")]\n', action=False),
        "Web/HiddenController.cs": _routed("App.Web", "HiddenController", "HiddenBase"),
        # two candidates in different namespaces, both visible
        "Core/One/Dup.cs": _routed("Core.One", "DupBase", "ControllerBase", action=False),
        "Core/Two/Dup.cs": _routed("Core.Two", "DupBase", "ControllerBase", action=False),
        "Web/DupController.cs": _routed(
            "App.Web", "DupController", "DupBase", usings="using Core.One;\nusing Core.Two;\n"
        ),
        # absent from the index: counts nothing
        "Web/FrameworkController.cs": _routed("App.Web", "FrameworkController", "ControllerBase"),
    }
    result = extract(_build(tmp_path, files))
    assert result.counters["endpoints_base_unresolved"] == 2
    assert sorted(result.samples["endpoints_base_unresolved"]) == [
        "Web/DupController.cs:5: DupBase (type_ambiguous)",
        "Web/HiddenController.cs:3: HiddenBase (type_not_imported)",
    ]


def test_verb_attribute_in_nested_type_is_counted_and_emits_no_endpoint(tmp_path):
    files = {
        "A/XController.cs": (
            "class XController : ControllerBase {\n"
            '  [HttpGet("outer")] public void A() {}\n'
            "  class Helper {\n"
            '    [HttpGet("inner")] public void B() {}\n'
            "  }\n}\n"
        )
    }
    result = extract(_build(tmp_path, files))
    assert result.counters["route_verb_outside_controller"] == 1
    assert result.samples["route_verb_outside_controller"] == ["A/XController.cs:4"]
    routes = [e["route"] for e in result.node_metadata["file:A/XController.cs"]["endpoints"]]
    assert routes == ["/outer"]


def test_named_template_argument_is_read():
    assert _one(_controller('[HttpGet(template: "n")]')).route == "/n"
    assert _one(_controller('[HttpGet(order: 1, template: "n")]')).route == "/n"
    assert _one(_controller('[Route(template: "m"), HttpGet]')).route == "/m"


def test_sanitize_runs_once_per_file_and_handler_map_is_shared(monkeypatch, tmp_path):
    from collections import Counter

    from ddocgraph import context
    from ddocgraph.extractors import messaging

    seen = Counter()
    real = context.sanitize
    monkeypatch.setattr(context, "sanitize", lambda text: seen.update([text]) or real(text))
    files = {
        "A/XController.cs": _routed("App.Web", "XController", "ControllerBase"),
        "A/Other.cs": "namespace A { class Other { } }\n",
    }
    ctx = _build(tmp_path, files)
    ctx.cs_index()
    messaging.extract(ctx)
    monkeypatch.setattr(messaging, "_handled_messages", lambda *a: (_ for _ in ()).throw(AssertionError("rebuilt")))
    extract(ctx)
    assert set(seen.values()) == {1}
    assert len(seen) == 2


def test_sanitize_runs_once_per_file_when_routes_run_before_messaging(monkeypatch, tmp_path):
    from collections import Counter

    from ddocgraph import context
    from ddocgraph.extractors import messaging

    seen = Counter()
    real = context.sanitize
    monkeypatch.setattr(context, "sanitize", lambda text: seen.update([text]) or real(text))
    files = {
        "A/XController.cs": _routed("App.Web", "XController", "ControllerBase"),
        "A/Other.cs": "namespace A { class Other { } }\n",
    }
    ctx = _build(tmp_path, files)
    extract(ctx)  # routes first: it builds and caches the handler map itself
    messaging.extract(ctx)
    assert set(seen.values()) == {1}
    assert len(seen) == 2
