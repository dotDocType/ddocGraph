from conftest import make_config, serve_graph
from ddocgraph.context import BuildContext
from ddocgraph.extractors.base import ExtractionResult
from ddocgraph.extractors.messaging import build_handler_map, extract
from ddocgraph.inventory import assign_modules, walk
from ddocgraph.models import Constraint, EdgeType, Node, NodeType, SourceKind
from ddocgraph.tools.anomalies import graph_anomalies

MESSAGING = {
    "dispatch_methods": ["SendCommandAsync", "SendCommandWithResultAsync", "RaiseEvent"],
    "message_suffixes": ["Command", "Event"],
    "handler_methods": ["Handle", "HandleAsync"],
    "handler_interfaces": ["IAsyncHandler", "IAsyncResultHandler"],
}


def _build(tmp_path, files: dict[str, str], messaging=None):
    root = tmp_path / "repo"
    for rel, content in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    config = make_config(
        tmp_path,
        root,
        messaging=messaging or MESSAGING,
        extractors={"enabled": ["files", "messaging"]},
    )
    return BuildContext(config, assign_modules(walk(config, ExtractionResult()), {}))


def _f(path):
    return f"file:{path}"


def _handler(name: str, message: str) -> dict[str, str]:
    return {
        f"Handlers/{name}.cs": f"class {name} : IAsyncHandler<{message}> {{ }}\n",
    }


def _caller(body: str, header: str = "", extra: str = "") -> dict[str, str]:
    return {
        "Web/Caller.cs": f"class Caller {{\n{extra}\n  {header} async Task Run() {{\n{body}\n  }}\n}}\n",
    }


def _only_dispatch(result):
    (edge,) = result.edges
    (record,) = edge.metadata["dispatches"]
    return edge, record


def _ladder(tmp_path, body, header="", extra=""):
    files = {**_handler("XHandler", "XCommand"), **_caller(body, header, extra)}
    return extract(_build(tmp_path, files))


def test_generic_rung(tmp_path):
    files = {**_handler("AddHandler", "AddForecastCommand"), **_caller(
        "await _bus.SendCommandWithResultAsync<AddForecastCommand, ResultDto>(new AddForecastCommand(id));"
    )}
    result = extract(_build(tmp_path, files))
    edge, record = _only_dispatch(result)
    assert record["how"] == "generic" and record["message"] == "AddForecastCommand"
    assert (edge.source_id, edge.target_id) == (_f("Web/Caller.cs"), _f("Handlers/AddHandler.cs"))
    assert edge.type == EdgeType.DEPENDS_ON and edge.source_kind == SourceKind.MESSAGE_DISPATCH
    assert edge.confidence == 0.85 and edge.constraint == Constraint.MUST
    assert record["method"] == "Run" and record["line"] == 4
    assert result.counters["dispatch_resolved_generic"] == 1


def test_inline_new_rung(tmp_path):
    files = {**_handler("OrdersHandler", "ProcessOrdersCommand"), **_caller(
        "await _bus.SendCommandWithResultAsync(new ProcessOrdersCommand(a, b));"
    )}
    _, record = _only_dispatch(extract(_build(tmp_path, files)))
    assert record["how"] == "inline_new" and record["message"] == "ProcessOrdersCommand"


def test_local_var_rung(tmp_path):
    result = _ladder(tmp_path, "var command = new XCommand();\n    Prep();\n    await _bus.SendCommandAsync(command);")
    assert _only_dispatch(result)[1]["how"] == "local_var"


def test_local_var_rung_from_typed_declaration(tmp_path):
    result = _ladder(tmp_path, "XCommand command = Build();\n    await _bus.SendCommandAsync(command);")
    assert _only_dispatch(result)[1]["how"] == "local_var"


def test_param_rung(tmp_path):
    files = {**_handler("XHandler", "XCommand"), "Web/Caller.cs": (
        "class Caller {\n  public async Task Run(int id, XCommand command, CancellationToken ct = default) {\n"
        "    await _bus.SendCommandAsync(command);\n  }\n}\n"
    )}
    assert _only_dispatch(extract(_build(tmp_path, files)))[1]["how"] == "param"


def test_field_rung_and_this_qualifier(tmp_path):
    extra = "  private readonly XCommand _cmd;"
    result = _ladder(tmp_path, "await _bus.SendCommandAsync(_cmd);", extra=extra)
    assert _only_dispatch(result)[1]["how"] == "field"
    result = _ladder(tmp_path, "await _bus.SendCommandAsync(this._cmd);", extra=extra)
    assert _only_dispatch(result)[1]["how"] == "field"


def test_local_shadows_field(tmp_path):
    files = {
        **_handler("XHandler", "XCommand"),
        **_handler("YHandler", "YCommand"),
        **_caller(
            "var _cmd = new YCommand();\n    await _bus.SendCommandAsync(_cmd);",
            extra="  private readonly XCommand _cmd;",
        ),
    }
    _, record = _only_dispatch(extract(_build(tmp_path, files)))
    assert (record["message"], record["how"]) == ("YCommand", "local_var")


def test_static_factory_rung(tmp_path):
    files = {**_handler("LogHandler", "LogEvent"), **_caller("_bus.RaiseEvent(LogEvent.Error(\"x\", ex));")}
    edge, record = _only_dispatch(extract(_build(tmp_path, files)))
    assert (record["message"], record["how"]) == ("LogEvent", "static_factory")
    assert edge.confidence == 0.7


def test_unresolved_is_counted_with_location(tmp_path):
    result = _ladder(tmp_path, "await _bus.SendCommandAsync(factory.Make());")
    assert result.edges == []
    assert result.counters["dispatch_sites_total"] == 1
    assert result.counters["dispatch_unresolved_type"] == 1
    assert result.samples["dispatch_unresolved_type"] == ["Web/Caller.cs:4"]


def test_handler_from_interface_generic_first_argument(tmp_path):
    ctx = _build(
        tmp_path,
        {"H.cs": "class H : BaseHandler, IAsyncResultHandler<GetThingCommand, ThingResult> { }\n"},
    )
    assert build_handler_map(ctx) == {"GetThingCommand": [_f("H.cs")]}


def test_handler_from_handle_signature_with_verbatim_param(tmp_path):
    ctx = _build(
        tmp_path,
        {
            "A.cs": "class A { public void Handle(PingEvent @event) { } }\n",
            "B.cs": "class B { public Task HandleAsync(PingCommand cmd, CancellationToken ct) => null; }\n",
            "C.cs": "class C { public void Handle(string text) { } }\n",
        },
    )
    result = ExtractionResult()
    assert build_handler_map(ctx, result) == {"PingEvent": [_f("A.cs")], "PingCommand": [_f("B.cs")]}
    assert result.node_roles == {_f("A.cs"): {"handler"}, _f("B.cs"): {"handler"}}
    assert result.node_metadata[_f("A.cs")]["handles"] == ["PingEvent"]
    assert result.counters["handler_non_message_param"] == 1


def test_nsubstitute_received_calls_in_test_files_are_skipped_and_counted(tmp_path):
    files = {
        **_handler("XHandler", "XCommand"),
        "tests/CallerTests.cs": (
            "class CallerTests { void T() {\n  bus.Received().SendCommandAsync(new XCommand());\n"
            "  bus.Received(1).SendCommandAsync(new XCommand()); } }\n"
        ),
    }
    result = extract(_build(tmp_path, files))
    assert result.edges == []
    assert result.counters["dispatch_sites_in_tests"] == 2
    assert "dispatch_sites_total" not in result.counters


def test_event_fans_out_to_all_handlers(tmp_path):
    files = {
        **_handler("OneHandler", "PingEvent"),
        **_handler("TwoHandler", "PingEvent"),
        **_caller("_bus.RaiseEvent(new PingEvent());"),
    }
    result = extract(_build(tmp_path, files))
    assert {e.target_id for e in result.edges} == {_f("Handlers/OneHandler.cs"), _f("Handlers/TwoHandler.cs")}
    assert result.counters["handlers_total"] == 2


def test_dispatch_without_handler_is_counted(tmp_path):
    result = extract(_build(tmp_path, _caller("_bus.RaiseEvent(new LonelyEvent());")))
    assert result.counters["dispatch_no_handler"] == 1
    assert result.samples["dispatch_no_handler"] == ["LonelyEvent"]


def test_method_names_come_only_from_config(tmp_path):
    files = {**_handler("PingHandler", "PingEvent"), **_caller("_bus.Publish(new PingEvent());")}
    result = extract(_build(tmp_path, files))
    assert result.edges == [] and "dispatch_sites_total" not in result.counters


def test_ambiguous_message_name_counted(tmp_path):
    files = {
        "A/PingEvent.cs": "namespace A { class PingEvent { } }\n",
        "B/PingEvent.cs": "namespace B { class PingEvent { } }\n",
        "A/PingHandler.cs": "namespace A { class PingHandler : IAsyncHandler<PingEvent> { } }\n",
        "B/PingHandler.cs": "namespace B { class PingHandler : IAsyncHandler<PingEvent> { } }\n",
        **_caller("_bus.RaiseEvent(new PingEvent());\n    _bus.RaiseEvent(new PingEvent());"),
    }
    result = extract(_build(tmp_path, files))
    assert {e.target_id for e in result.edges} == {_f("A/PingHandler.cs"), _f("B/PingHandler.cs")}
    assert result.counters["dispatch_sites_total"] == 2
    assert result.counters["dispatch_ambiguous_message_name"] == 1
    assert result.samples["dispatch_ambiguous_message_name"] == ["PingEvent"]


async def test_handler_never_dispatched_rule(monkeypatch, tmp_path):
    files = {
        **_handler("UsedHandler", "UsedCommand"),
        **_handler("DeadHandler", "DeadCommand"),
        **_caller("await _bus.SendCommandAsync(new UsedCommand());"),
    }
    ctx = _build(tmp_path, files)
    result = extract(ctx)
    nodes = [
        Node(file_id_, NodeType.CODE_FILE, path, path, "m")
        for path in files
        for file_id_ in [_f(path)]
    ]
    for node in nodes:
        node.metadata.update(result.node_metadata.get(node.id, {}))
        node.metadata["roles"] = sorted(result.node_roles.get(node.id, set()))
    config = serve_graph(monkeypatch, tmp_path, nodes, result.edges)
    out = await graph_anomalies(config, rules="handler_never_dispatched")
    rule = out["rules"]["handler_never_dispatched"]
    assert [f["path"] for f in rule["findings"]] == ["Handlers/DeadHandler.cs"]
    assert rule["findings"][0]["handles"] == ["DeadCommand"]


async def test_generic_type_parameters_are_not_handled_messages(monkeypatch, tmp_path):
    files = {
        "Bus/IAsyncHandler.cs": "interface IAsyncHandler<TCommand> { Task HandleAsync(TCommand command, CancellationToken ct); }\n",
        "Bus/BaseHandler.cs": (
            "abstract class BaseHandler<TCommand> : IAsyncHandler<TCommand> {\n"
            "  public Task HandleAsync(TCommand command, CancellationToken ct) => Task.CompletedTask;\n}\n"
        ),
        **_handler("RealHandler", "RealCommand"),
        **_caller("await _bus.SendCommandAsync(new RealCommand());"),
    }
    ctx = _build(tmp_path, files)
    assert build_handler_map(ctx) == {"RealCommand": [_f("Handlers/RealHandler.cs")]}
    result = extract(ctx)
    assert result.counters["handlers_total"] == 1
    assert not any(
        "handler" in roles for node, roles in result.node_roles.items() if node != _f("Handlers/RealHandler.cs")
    )
    nodes = [Node(_f(path), NodeType.CODE_FILE, path, path, "m") for path in files]
    for node in nodes:
        node.metadata.update(result.node_metadata.get(node.id, {}))
        node.metadata["roles"] = sorted(result.node_roles.get(node.id, set()))
    config = serve_graph(monkeypatch, tmp_path, nodes, result.edges)
    out = await graph_anomalies(config, rules="handler_never_dispatched")
    assert out["rules"]["handler_never_dispatched"]["findings"] == []


_BASE_MESSAGING = {**MESSAGING, "handler_interfaces": [*MESSAGING["handler_interfaces"], "CommandHandlerBase"]}


def test_handler_behind_configured_generic_base_class(tmp_path):
    files = {
        "H/AddHandler.cs": "class AddHandler : CommandHandlerBase<AddCommand, ResultDto> { }\n",
        "H/OrdersHandler.cs": (
            "class OrdersHandler(IRepo repo, ILog log) : CommandHandlerBase<OrdersCommand, ResultDto>(repo, log)\n"
            "{\n}\n"
        ),
        "W/Caller.cs": (
            "class Caller {\n  async Task Run() {\n"
            "    await _bus.SendCommandAsync(new AddCommand());\n"
            "    await _bus.SendCommandAsync(new OrdersCommand());\n  }\n}\n"
        ),
    }
    ctx = _build(tmp_path, files, messaging=_BASE_MESSAGING)
    result = extract(ctx)
    assert build_handler_map(ctx) == {
        "AddCommand": [_f("H/AddHandler.cs")],
        "OrdersCommand": [_f("H/OrdersHandler.cs")],
    }
    for path, message in (("H/AddHandler.cs", "AddCommand"), ("H/OrdersHandler.cs", "OrdersCommand")):
        assert result.node_roles[_f(path)] == {"handler"}
        assert result.node_metadata[_f(path)]["handles"] == [message]
    assert {(e.source_id, e.target_id) for e in result.edges} == {
        (_f("W/Caller.cs"), _f("H/AddHandler.cs")),
        (_f("W/Caller.cs"), _f("H/OrdersHandler.cs")),
    }
    assert result.counters["handlers_total"] == 2


def test_base_list_entry_not_in_config_is_not_a_handler(tmp_path):
    files = {"H/Other.cs": "class Other : CommandHandlerBase<AddCommand, ResultDto> { }\n"}
    assert build_handler_map(_build(tmp_path, files)) == {}


def test_interface_generic_argument_kept_without_suffix(tmp_path):
    files = {
        "H/PingHandler.cs": (
            "class PingHandler : IAsyncHandler<PingDto> {\n"
            "  public Task HandleAsync(PingDto ping) => Task.CompletedTask;\n}\n"
        ),
        "H/TextHandler.cs": "class TextHandler { public void Handle(string text) { } }\n",
    }
    ctx = _build(tmp_path, files)
    result = ExtractionResult()
    assert build_handler_map(ctx, result) == {"PingDto": [_f("H/PingHandler.cs")]}
    assert result.node_metadata[_f("H/PingHandler.cs")]["handles"] == ["PingDto"]
    assert result.counters == {"handler_non_message_param": 1}
    assert result.samples["handler_non_message_param"] == ["H/TextHandler.cs: string"]


def test_inline_new_object_initializer(tmp_path):
    result = _ladder(tmp_path, "await _bus.SendCommandAsync(new XCommand { Id = 1, Tags = { 2, 3 } });")
    assert _only_dispatch(result)[1]["how"] == "inline_new"


def test_local_var_object_initializer(tmp_path):
    body = "var command = new XCommand { Id = 1 };\n    await _bus.SendCommandAsync(command);"
    assert _only_dispatch(_ladder(tmp_path, body))[1]["how"] == "local_var"


def test_verbatim_identifier_argument(tmp_path):
    body = "var @command = new XCommand();\n    await _bus.SendCommandAsync(@command);"
    assert _only_dispatch(_ladder(tmp_path, body))[1]["how"] == "local_var"
    files = {**_handler("XHandler", "XCommand"), "Web/Caller.cs": (
        "class Caller {\n  public async Task Run(XCommand @command) {\n"
        "    await _bus.SendCommandAsync(@command);\n  }\n}\n"
    )}
    assert _only_dispatch(extract(_build(tmp_path, files)))[1]["how"] == "param"
    extra = "  private readonly XCommand @command;"
    assert _only_dispatch(_ladder(tmp_path, "await _bus.SendCommandAsync(@command);", extra=extra))[1]["how"] == "field"


def test_self_dispatch_counted(tmp_path):
    files = {
        "H/SelfHandler.cs": (
            "class SelfHandler : IAsyncHandler<XCommand> {\n"
            "  async Task Again() {\n    await _bus.SendCommandAsync(new XCommand());\n  }\n}\n"
        )
    }
    result = extract(_build(tmp_path, files))
    assert result.edges == []
    assert result.counters["dispatch_self_handler"] == 1
    assert result.samples["dispatch_self_handler"] == ["H/SelfHandler.cs:3"]
    assert result.counters["dispatch_resolved_inline_new"] == 1
    assert "dispatch_no_handler" not in result.counters


def test_self_among_several_handlers_is_not_counted(tmp_path):
    files = {
        **_handler("OtherHandler", "XCommand"),
        "H/SelfHandler.cs": (
            "class SelfHandler : IAsyncHandler<XCommand> {\n"
            "  async Task Again() {\n    await _bus.SendCommandAsync(new XCommand());\n  }\n}\n"
        ),
    }
    result = extract(_build(tmp_path, files))
    assert [e.target_id for e in result.edges] == [_f("Handlers/OtherHandler.cs")]
    assert "dispatch_self_handler" not in result.counters
