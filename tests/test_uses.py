"""graph_uses: who uses a member, and on which line."""

from __future__ import annotations

import json
import sqlite3

import pytest

from conftest import make_config
from ddocgraph.errors import BuildError
from ddocgraph.roslyn_export import Contract, Registration, RoslynExport, Symbol, Unresolved, Use
from ddocgraph.store import BuildDb, swap
from ddocgraph.tools.uses import graph_uses

APP = "src/App/App.csproj"
WEB = "src/Web/Web.csproj"
SERVICE = "src/App/OrderService.cs"
CONTROLLER = "src/Web/OrdersController.cs"
JOB = "src/Jobs/ImportJob.cs"
SAVE = "App.Orders.OrderService.Save(Order)"
ISAVE = "App.Orders.IOrderService.Save(Order)"
VIA_WORD = "contract"
COMPILED_WORD = "not compiled"


def _sym(
    id_: str,
    qualified: str,
    display: str | None = None,
    kind: str = "method",
    file: str = SERVICE,
    line: int = 1,
    project: str = APP,
) -> Symbol:
    name = ".ctor" if qualified.endswith("..ctor") else qualified.rsplit(".", 1)[-1]
    return Symbol(id_, project, name, qualified, display or qualified, kind, file, line)


def _use(
    symbol: Symbol, file: str, line: int, by: str | None = None, form: str = "ref"
) -> Use:
    return Use(symbol.id, symbol.project, file, line, by, form)


def _contract(member: Symbol, base: Symbol) -> Contract:
    return Contract(member.id, member.project, base.id, base.project)


def _graph(tmp_path, export: RoslynExport, files_not_compiled: int = 0, roslyn: bool = True):
    config = make_config(tmp_path, tmp_path)
    db = BuildDb(config.storage.db_path)
    db.write_roslyn(export)
    if roslyn:
        db.set_meta("roslyn", json.dumps({"files_not_compiled": files_not_compiled}))
    swap(db.finalize(), config.storage.db_path)
    return config


_SERVICE_TYPE = _sym(
    "T:App.Orders.OrderService", "App.Orders.OrderService", kind="class", line=5
)
_SAVE = _sym("M:App.Orders.OrderService.Save(App.Order)", "App.Orders.OrderService.Save", SAVE, line=41)
_ISAVE = _sym(
    "M:App.Orders.IOrderService.Save(App.Order)",
    "App.Orders.IOrderService.Save",
    ISAVE,
    file="src/App/IOrderService.cs",
    line=7,
)


def _orders(tmp_path, **kwargs):
    return _graph(
        tmp_path,
        RoslynExport(
            symbols=[_SERVICE_TYPE, _SAVE, _ISAVE],
            contracts=[_contract(_SAVE, _ISAVE)],
            uses=[
                _use(_ISAVE, CONTROLLER, 88, "OrdersController.Post"),
                _use(_SAVE, JOB, 30, "ImportJob.Run"),
            ],
            unresolved=[Unresolved("Save", "src/Web/Legacy.cs", 12), Unresolved("save", JOB, 3)],
        ),
        **kwargs,
    )


@pytest.mark.parametrize(
    "symbol",
    ["OrderService.Save", "Orders.OrderService.Save", "App.Orders.OrderService.Save", _SAVE.id],
)
async def test_answer_for_a_suffix_a_qualified_name_and_an_id(tmp_path, symbol):
    result = await graph_uses(_orders(tmp_path), symbol)

    assert result == {
        "symbol": "App.Orders.OrderService.Save",
        "kind": "method",
        "counts": {
            "declarations": 1, "implementations": 0, "registrations": 0, "uses": 2, "possible_uses": 1,
        },
        "declarations": [{"display": SAVE, "file": SERVICE, "line": 41}],
        "implementations": [],
        "registrations": [],
        "uses": [
            {"file": JOB, "at": [{"line": 30, "in": "ImportJob.Run"}]},
            {"file": CONTROLLER, "at": [{"line": 88, "in": "OrdersController.Post", "via": ISAVE}]},
        ],
        "possible_uses": [{"file": "src/Web/Legacy.cs", "at": [{"line": 12}]}],
        "notes": [result["notes"][0]],
        "offset": 0,
        "returned": 4,
        "has_more": False,
        "next_offset": None,
    }
    assert VIA_WORD in result["notes"][0]


async def test_interface_member_lists_its_implementations(tmp_path):
    result = await graph_uses(_orders(tmp_path), "IOrderService.Save")

    assert result["implementations"] == [{"display": SAVE, "file": SERVICE, "line": 41}]
    assert result["counts"]["implementations"] == 1
    # The call on the class does not name the interface member.
    assert result["uses"] == [
        {"file": CONTROLLER, "at": [{"line": 88, "in": "OrdersController.Post"}]}
    ]
    assert result["notes"] == []


PROGRAM = "src/Web/Program.cs"
_ISERVICE_TYPE = _sym(
    "T:App.Orders.IOrderService", "App.Orders.IOrderService", kind="interface", file="src/App/IOrderService.cs"
)


def _registration(
    service: Symbol, implementation: Symbol | None, line: int, lifetime: str = "scoped", key: str | None = None
) -> Registration:
    made = (implementation.display, implementation.id, implementation.project) if implementation else (None,) * 3
    return Registration(service.display, service.id, service.project, *made, lifetime, key, PROGRAM, line)


def _registered(tmp_path, *registrations: Registration):
    return _graph(
        tmp_path,
        RoslynExport(
            symbols=[_SERVICE_TYPE, _ISERVICE_TYPE, _SAVE, _ISAVE],
            contracts=[_contract(_SAVE, _ISAVE)],
            registrations=list(registrations),
        ),
    )


@pytest.mark.parametrize("symbol", [_ISERVICE_TYPE.id, _SERVICE_TYPE.id, _ISAVE.id, _SAVE.id])
async def test_registrations_of_a_type_and_of_its_members(tmp_path, symbol):
    other = _sym("T:App.Other", "App.Other", kind="class")
    config = _graph(
        tmp_path,
        RoslynExport(
            symbols=[_SERVICE_TYPE, _ISERVICE_TYPE, _SAVE, _ISAVE, other],
            contracts=[_contract(_SAVE, _ISAVE)],
            registrations=[
                _registration(_ISERVICE_TYPE, _SERVICE_TYPE, 31),
                _registration(other, other, 32),
            ],
        ),
    )

    result = await graph_uses(config, symbol)

    assert result["registrations"] == [
        {
            "service": "App.Orders.IOrderService",
            "implementation": "App.Orders.OrderService",
            "lifetime": "scoped",
            "file": PROGRAM,
            "line": 31,
        }
    ]
    assert result["counts"]["registrations"] == 1
    [note] = result["notes"]
    assert "conditions" in note and "implementation" not in note


async def test_registration_without_an_implementation_and_with_a_key(tmp_path):
    config = _registered(
        tmp_path,
        _registration(_ISERVICE_TYPE, None, 40, "singleton"),
        _registration(_ISERVICE_TYPE, _SERVICE_TYPE, 12, key='"fast"'),
    )

    result = await graph_uses(config, "IOrderService")

    keyed, opaque = result["registrations"]
    assert (keyed["key"], keyed["line"]) == ('"fast"', 12)
    assert opaque == {
        "service": "App.Orders.IOrderService", "lifetime": "singleton", "file": PROGRAM, "line": 40,
    }  # fmt: skip
    assert any("without `implementation`" in note for note in result["notes"])


async def test_self_registration_is_listed_once(tmp_path):
    config = _registered(tmp_path, _registration(_SERVICE_TYPE, _SERVICE_TYPE, 9))

    assert (await graph_uses(config, "OrderService"))["counts"]["registrations"] == 1


async def test_registrations_of_the_type_with_the_same_id_in_another_project_stay_apart(tmp_path):
    here = _sym("M:App.S.Run", "App.S.Run", file="src/a/S.cs", project="a.csproj")
    type_here = _sym("T:App.S", "App.S", kind="class", file="src/a/S.cs", project="a.csproj")
    type_there = type_here._replace(project="b.csproj", file="src/b/S.cs")
    config = _graph(
        tmp_path,
        RoslynExport(
            symbols=[here, type_here, type_there],
            registrations=[_registration(type_here, None, 1), _registration(type_there, None, 2)],
        ),
    )

    assert [r["line"] for r in (await graph_uses(config, "S.Run"))["registrations"]] == [1]


async def test_simple_name_and_exact_match_over_suffix(tmp_path):
    exact = _sym("M:Orders.Save", "Orders.Save", file="src/A.cs")
    longer = _sym("M:App.Orders.Save", "App.Orders.Save", file="src/B.cs")
    only = _sym("M:App.Orders.Load", "App.Orders.Load", file="src/B.cs")
    config = _graph(tmp_path, RoslynExport(symbols=[exact, longer, only]))

    assert (await graph_uses(config, "Load"))["symbol"] == "App.Orders.Load"
    assert (await graph_uses(config, "Orders.Save"))["symbol"] == "Orders.Save"


async def test_matching_is_case_sensitive(tmp_path):
    result = await graph_uses(_orders(tmp_path), "orderservice.Save")

    assert "found under the type that declares them" in result["error"]
    for form in ("simple name", "dotted suffix", "`display`", "documentation id"):
        assert form in result["error"]


async def test_ambiguity_lists_candidates_and_no_uses(tmp_path):
    result = await graph_uses(_orders(tmp_path), "Save")

    assert result["error"]
    assert "uses" not in result
    assert result["candidates"] == [
        {
            "id": _ISAVE.id,
            "display": ISAVE,
            "kind": "method",
            "file": "src/App/IOrderService.cs",
            "line": 7,
        },
        {"id": _SAVE.id, "display": SAVE, "kind": "method", "file": SERVICE, "line": 41},
    ]
    assert (result["returned"], result["has_more"]) == (2, False)


async def test_path_resolves_an_ambiguity(tmp_path):
    result = await graph_uses(_orders(tmp_path), "Save", path=SERVICE)

    assert result["declarations"] == [{"display": SAVE, "file": SERVICE, "line": 41}]
    assert "error" in await graph_uses(_orders(tmp_path), "Save", path="src/App/Other.cs")


async def test_overloads_are_one_member_listed_separately(tmp_path):
    one = _sym("M:App.S.Add(System.Int32)", "App.S.Add", "App.S.Add(int)", line=3)
    two = _sym("M:App.S.Add``1(``0)", "App.S.Add", "App.S.Add<T>(T)", line=9)
    config = _graph(
        tmp_path,
        RoslynExport(symbols=[one, two], uses=[_use(one, JOB, 4), _use(two, JOB, 4)]),
    )

    result = await graph_uses(config, "Add")

    assert [d["display"] for d in result["declarations"]] == ["App.S.Add(int)", "App.S.Add<T>(T)"]
    assert result["uses"] == [
        {
            "file": JOB,
            "at": [
                {"line": 4, "overload": "App.S.Add(int)"},
                {"line": 4, "overload": "App.S.Add<T>(T)"},
            ],
        }
    ]


def _overloads_in_two_files(tmp_path):
    one = _sym("M:App.S.Add(System.Int32)", "App.S.Add", "App.S.Add(int)", file="src/S.A.cs")
    two = _sym("M:App.S.Add(System.String)", "App.S.Add", "App.S.Add(string)", file="src/S.B.cs")
    uses = [_use(one, JOB, 4), _use(two, JOB, 8)]
    return _graph(tmp_path, RoslynExport(symbols=[one, two], uses=uses))


@pytest.mark.parametrize(
    ("symbol", "path"),
    [("M:App.S.Add(System.Int32)", None), ("S.Add", "src/S.A.cs")],
    ids=["id", "path"],
)
async def test_an_id_or_a_path_selects_one_overload(tmp_path, symbol, path):
    result = await graph_uses(_overloads_in_two_files(tmp_path), symbol, path=path)

    assert result["declarations"] == [{"display": "App.S.Add(int)", "file": "src/S.A.cs", "line": 1}]
    assert result["uses"] == [{"file": JOB, "at": [{"line": 4}]}]


_DISPLAYS = [
    _sym("T:App.Repo`1", "App.Repo", "App.Repo<T>", kind="class"),
    _sym("M:App.Repo`1.#ctor", "App.Repo..ctor", "App.Repo<T>..ctor()", kind="constructor"),
    _sym(
        "M:App.Repo`1.#ctor(System.Collections.Generic.List{App.Outer.Inner})",
        "App.Repo..ctor",
        "App.Repo<T>..ctor(List<Outer.Inner>)",
        kind="constructor",
    ),
    _sym("M:App.Repo`1.#cctor", "App.Repo..cctor", "App.Repo<T>..cctor()", kind="constructor")
    ._replace(name=".cctor"),
    _sym("P:App.Repo`1.Last", "App.Repo.Last", "App.Repo<T>.Last", kind="property"),
    _sym("M:App.Repo`1.Get``2(``0,``1)", "App.Repo.Get", "App.Repo<T>.Get<K, V>(K, V)"),
    _sym("M:App.Repo`1.Get(App.Outer.Inner)", "App.Repo.Get", "App.Repo<T>.Get(Outer.Inner)"),
    _sym(
        "P:App.Repo`1.Item(System.String)", "App.Repo.this[]", "App.Repo<T>.this[](string)",
        kind="indexer",
    ),
    _sym(
        "P:App.Repo`1.Item(System.ValueTuple{System.Int32,App.Outer.Inner}[])",
        "App.Repo.this[]",
        "App.Repo<T>.this[]((int, Outer.Inner)[])",
        kind="indexer",
    ),
    _sym(
        "M:App.Id.op_Implicit(System.Int32)~App.Id", "App.Id.op_Implicit", "App.Id.op_Implicit(int)",
        kind="operator",
    ),
    _sym(
        "M:App.Id.op_Implicit(App.Outer.Inner)~App.Id",
        "App.Id.op_Implicit",
        "App.Id.op_Implicit(Outer.Inner)",
        kind="operator",
    ),
]  # fmt: skip


@pytest.mark.parametrize("symbol", _DISPLAYS, ids=lambda s: s.display)
async def test_a_display_selects_its_symbol(tmp_path, symbol):
    uses = [_use(s, JOB, line) for line, s in enumerate(_DISPLAYS, 1)]
    config = _graph(tmp_path, RoslynExport(symbols=_DISPLAYS, uses=uses))

    result = await graph_uses(config, symbol.display)

    assert [d["display"] for d in result["declarations"]] == [symbol.display]
    assert result["uses"] == [{"file": JOB, "at": [{"line": _DISPLAYS.index(symbol) + 1}]}]


async def test_a_printed_via_is_accepted(tmp_path):
    config = _orders(tmp_path)
    [at] = (await graph_uses(config, "OrderService.Save"))["uses"][1]["at"]

    assert (await graph_uses(config, at["via"]))["symbol"] == "App.Orders.IOrderService.Save"
    assert "error" in await graph_uses(config, ISAVE, path=SERVICE)


async def test_a_display_that_symbols_share_follows_the_rules_for_overloads_and_members(tmp_path):
    to_int = _sym("M:App.Id.op_Implicit(App.Id)~System.Int32", "App.Id.op_Implicit", "App.Id.op_Implicit(Id)", line=3)
    to_text = to_int._replace(id="M:App.Id.op_Implicit(App.Id)~System.String", line=4)
    implicit = _sym("M:App.S.Save", "App.S.Save", "App.S.Save()", line=3)
    explicit = implicit._replace(id="M:App.S.App#IStore#Save", line=9)
    config = _graph(tmp_path, RoslynExport(symbols=[to_int, to_text, implicit, explicit]))

    overloads = await graph_uses(config, to_int.display)
    members = await graph_uses(config, implicit.display)

    assert [d["line"] for d in overloads["declarations"]] == [3, 4]
    assert [c["id"] for c in members["candidates"]] == [explicit.id, implicit.id]


async def test_an_id_gives_its_overload_in_every_project_that_shares_it(tmp_path):
    here = _sym("M:S.Add(System.Int32)", "S.Add", "S.Add(int)", file="src/Shared/S.cs")
    other = _sym("M:S.Add(System.String)", "S.Add", "S.Add(string)", file="src/Shared/S.cs", line=2)
    there = here._replace(project=WEB)
    config = _graph(
        tmp_path,
        RoslynExport(
            symbols=[here, other, there], uses=[_use(here, JOB, 4), _use(there, CONTROLLER, 5)]
        ),
    )

    result = await graph_uses(config, here.id)

    assert result["counts"]["declarations"] == 1
    assert [group["file"] for group in result["uses"]] == [JOB, CONTROLLER]


async def test_path_applies_before_the_preference_for_exact_matches(tmp_path):
    bare = _sym("T:Program", "Program", kind="class", file="src/A/Program.cs")
    web = _sym("T:Web.Program", "Web.Program", kind="class", file="src/B/Program.cs", project=WEB)
    config = _graph(tmp_path, RoslynExport(symbols=[bare, web]))

    result = await graph_uses(config, "Program", path="src/B/Program.cs")

    assert result["symbol"] == "Web.Program"
    assert (await graph_uses(config, "Program"))["symbol"] == "Program"


@pytest.mark.parametrize("path", [None, "src/Part.B.cs"])
async def test_a_partial_type_lists_every_file(tmp_path, path):
    part = _sym("T:App.Order", "App.Order", kind="class", file="src/Part.A.cs", line=2)
    other = part._replace(file="src/Part.B.cs", line=7)
    config = _graph(tmp_path, RoslynExport(symbols=[part, other], uses=[_use(part, JOB, 4)]))

    result = await graph_uses(config, "Order", path=path)

    assert [(d["file"], d["line"]) for d in result["declarations"]] == [
        ("src/Part.A.cs", 2),
        ("src/Part.B.cs", 7),
    ]
    assert result["counts"]["uses"] == 1


async def test_an_explicit_interface_implementation_is_its_own_member(tmp_path):
    implicit = _sym("M:App.S.Save", "App.S.Save", "App.S.Save()", line=3)
    explicit = _sym("M:App.S.App#IStore#Save", "App.S.Save", "App.S.Save()", line=9)
    contract = _sym("M:App.IStore.Save", "App.IStore.Save", "App.IStore.Save()", line=20)
    config = _graph(
        tmp_path,
        RoslynExport(
            symbols=[implicit, explicit, contract],
            contracts=[_contract(explicit, contract)],
            uses=[_use(contract, JOB, 5)],
        ),
    )

    both = await graph_uses(config, "S.Save")
    one = await graph_uses(config, explicit.id)

    assert [c["id"] for c in both["candidates"]] == [explicit.id, implicit.id]
    assert one["uses"] == [{"file": JOB, "at": [{"line": 5, "via": "App.IStore.Save()"}]}]


@pytest.mark.parametrize("symbol", ["this[]", "Grid.this[]", "P:App.Grid.Item(System.Int32)"])
async def test_an_indexer(tmp_path, symbol):
    indexer = _sym(
        "P:App.Grid.Item(System.Int32)", "App.Grid.this[]", "App.Grid.this[](int)", kind="indexer"
    )
    config = _graph(tmp_path, RoslynExport(symbols=[indexer], uses=[_use(indexer, JOB, 4)]))

    result = await graph_uses(config, symbol)

    assert (result["symbol"], result["counts"]["uses"]) == ("App.Grid.this[]", 1)


@pytest.mark.parametrize("symbol", ["Inner", "Outer.Inner", "T:App.Outer.Inner"])
async def test_a_nested_type(tmp_path, symbol):
    outer = _sym("T:App.Outer", "App.Outer", kind="class")
    inner = _sym("T:App.Outer.Inner", "App.Outer.Inner", kind="class", line=4)
    config = _graph(tmp_path, RoslynExport(symbols=[outer, inner], uses=[_use(inner, JOB, 4)]))

    result = await graph_uses(config, symbol)

    assert (result["symbol"], result["counts"]["uses"]) == ("App.Outer.Inner", 1)


async def test_type_arity_keeps_types_apart(tmp_path):
    plain = _sym("T:App.Repo", "App.Repo", kind="class")
    generic = _sym("T:App.Repo`1", "App.Repo", "App.Repo<T>", kind="class", line=9)
    config = _graph(tmp_path, RoslynExport(symbols=[plain, generic]))

    result = await graph_uses(config, "Repo")

    assert [c["id"] for c in result["candidates"]] == [plain.id, generic.id]
    assert (await graph_uses(config, generic.id))["declarations"][0]["display"] == "App.Repo<T>"


async def test_one_id_in_two_projects_with_different_files_is_two_members(tmp_path):
    here = _sym("T:App.Program", "App.Program", kind="class", file="src/App/Program.cs")
    there = here._replace(project=WEB, file="src/Web/Program.cs")
    config = _graph(tmp_path, RoslynExport(symbols=[here, there]))

    result = await graph_uses(config, here.id)

    assert [c["file"] for c in result["candidates"]] == ["src/App/Program.cs", "src/Web/Program.cs"]
    one = await graph_uses(config, here.id, path="src/Web/Program.cs")
    assert [d["file"] for d in one["declarations"]] == ["src/Web/Program.cs"]


async def test_a_file_linked_into_two_projects_is_one_member(tmp_path):
    here = _sym("T:Shared.Clock", "Shared.Clock", kind="class", file="src/Shared/Clock.cs")
    there = here._replace(project=WEB)
    config = _graph(
        tmp_path,
        RoslynExport(
            symbols=[here, there],
            uses=[_use(here, "src/Shared/Timer.cs", 6, "Timer.Tick"),
                  _use(there, "src/Shared/Timer.cs", 6, "Timer.Tick")],
        ),
    )  # fmt: skip

    result = await graph_uses(config, "Clock")

    assert result["counts"] == {
        "declarations": 1,
        "implementations": 0,
        "registrations": 0,
        "uses": 1,
        "possible_uses": 0,
    }
    assert result["uses"] == [
        {"file": "src/Shared/Timer.cs", "at": [{"line": 6, "in": "Timer.Tick"}]}
    ]


async def test_contracts_are_walked_transitively_and_end_on_cycles(tmp_path):
    iface = _sym("M:App.IRun.Go", "App.IRun.Go", "App.IRun.Go()", line=1)
    base = _sym("M:App.Base.Go", "App.Base.Go", "App.Base.Go()", line=2)
    leaf = _sym("M:App.Leaf.Go", "App.Leaf.Go", "App.Leaf.Go()", line=3)
    config = _graph(
        tmp_path,
        RoslynExport(
            symbols=[iface, base, leaf],
            # The last one closes a cycle, which no compiler writes.
            contracts=[_contract(leaf, base), _contract(base, iface), _contract(iface, leaf)],
            uses=[_use(iface, JOB, 1), _use(base, JOB, 1), _use(leaf, JOB, 1, form="inject")],
        ),
    )

    result = await graph_uses(config, "Leaf.Go")

    assert result["uses"] == [
        {
            "file": JOB,
            "at": [
                {"line": 1, "via": "App.Base.Go()"},
                {"line": 1, "via": "App.IRun.Go()"},
                {"line": 1, "form": "inject"},
            ],
        }
    ]
    assert [i["display"] for i in result["implementations"]] == ["App.IRun.Go()", "App.Base.Go()"]
    assert VIA_WORD in result["notes"][0]


async def test_a_use_through_a_contract_names_the_overload_it_reaches(tmp_path):
    one = _sym("M:App.S.Add(System.Int32)", "App.S.Add", "App.S.Add(int)", line=3)
    two = _sym("M:App.S.Add(System.String)", "App.S.Add", "App.S.Add(string)", line=9)
    contract = _sym("M:App.IS.Add(System.Int32)", "App.IS.Add", "App.IS.Add(int)", line=20)
    config = _graph(
        tmp_path,
        RoslynExport(
            symbols=[one, two, contract],
            contracts=[_contract(one, contract)],
            uses=[_use(contract, JOB, 5)],
        ),
    )

    result = await graph_uses(config, "S.Add")

    assert result["uses"] == [
        {"file": JOB, "at": [{"line": 5, "via": "App.IS.Add(int)", "overload": "App.S.Add(int)"}]}
    ]


@pytest.mark.parametrize(
    ("symbol", "names"),
    [
        ("AuditAttribute", ["Audit", "AuditAttribute"]),
        ("AuditAttribute..ctor", ["Audit", "AuditAttribute"]),
        ("Order..ctor", ["Order"]),
        ("Order.Run", ["Run"]),
    ],
)
async def test_possible_uses_look_up_the_names_a_source_writes(tmp_path, symbol, names):
    symbols = [
        _sym("T:App.AuditAttribute", "App.AuditAttribute", kind="class"),
        _sym("M:App.AuditAttribute.#ctor", "App.AuditAttribute..ctor", kind="constructor"),
        _sym("M:App.Order.#ctor", "App.Order..ctor", "App.Order..ctor()", kind="constructor"),
        _sym("M:App.Order.Run", "App.Order.Run"),
    ]
    written = ["Audit", "AuditAttribute", "Order", "Run", ".ctor"]
    config = _graph(
        tmp_path,
        RoslynExport(
            symbols=symbols,
            unresolved=[Unresolved(name, f"src/{name}.cs", 2) for name in written],
        ),
    )

    result = await graph_uses(config, symbol)

    assert [group["file"] for group in result["possible_uses"]] == [f"src/{n}.cs" for n in names]
    assert result["counts"]["uses"] == 0


@pytest.mark.parametrize("symbol", ["OrderService.Save", "OrderService"])
async def test_not_compiled_files_are_noted_also_without_uses(tmp_path, symbol):
    result = await graph_uses(_orders(tmp_path, files_not_compiled=12), symbol)

    notes = [note for note in result["notes"] if COMPILED_WORD in note]
    assert len(notes) == 1
    assert notes[0].startswith("12 .cs files")


@pytest.mark.parametrize("path", [None, SERVICE])
async def test_not_compiled_files_are_stated_when_nothing_matches(tmp_path, path):
    config = _orders(tmp_path, files_not_compiled=12)

    result = await graph_uses(config, "Gone", path=path)

    assert list(result) == ["error"]
    assert "12 .cs files were not compiled" in result["error"]
    assert "what they declare is not known here" in result["error"]
    assert COMPILED_WORD not in (await graph_uses(_orders(tmp_path), "Gone", path=path))["error"]


async def test_not_compiled_files_are_noted_with_candidates(tmp_path):
    result = await graph_uses(_orders(tmp_path, files_not_compiled=12), "Save")

    assert len(result["candidates"]) == 2
    [note] = result["notes"]
    assert note.startswith("12 .cs files were not compiled")
    assert "what they declare is not known here" in note
    assert (await graph_uses(_orders(tmp_path), "Save"))["notes"] == []


async def test_paging_walks_every_item_once(tmp_path):
    config = _orders(tmp_path)
    whole = await graph_uses(config, _ISAVE.id, max_tokens=0)
    expected = await graph_uses(config, "OrderService.Save", max_tokens=0)

    for symbol, full in ((_ISAVE.id, whole), ("OrderService.Save", expected)):
        keys = ("declarations", "implementations", "registrations", "uses", "possible_uses")
        seen: dict[str, list] = {key: [] for key in keys}
        offset, pages = 0, 0
        while offset is not None:
            page = await graph_uses(config, symbol, max_tokens=50, offset=offset)
            assert page["counts"] == full["counts"]
            if page["has_more"]:
                assert page["budget"]["dropped"] > 0
            for key in keys:
                seen[key].extend(page[key])
            offset, pages = page["next_offset"], pages + 1
        assert pages > 1
        assert seen == {key: full[key] for key in keys}


async def test_paging_splits_the_uses_of_one_file(tmp_path):
    save = _sym("M:App.S.Save", "App.S.Save")
    uses = [_use(save, JOB, line, "ImportJob.Run") for line in range(1, 7)]
    config = _graph(tmp_path, RoslynExport(symbols=[save], uses=uses))

    lines, offset, pages = [], 0, 0
    while offset is not None:
        page = await graph_uses(config, "Save", max_tokens=60, offset=offset)
        assert [group["file"] for group in page["uses"]] in ([], [JOB])
        lines += [at["line"] for group in page["uses"] for at in group["at"]]
        offset, pages = page["next_offset"], pages + 1

    assert pages > 1
    assert lines == [1, 2, 3, 4, 5, 6]


async def test_candidates_are_paged(tmp_path):
    config = _orders(tmp_path)

    first = await graph_uses(config, "Save", max_tokens=60)
    second = await graph_uses(config, "Save", max_tokens=60, offset=first["next_offset"])

    assert [c["id"] for c in first["candidates"] + second["candidates"]] == [_ISAVE.id, _SAVE.id]
    assert second["has_more"] is False


async def test_negative_offset(tmp_path):
    assert "offset" in (await graph_uses(_orders(tmp_path), "Save", offset=-1))["error"]


async def test_graph_without_roslyn(tmp_path):
    result = await graph_uses(_graph(tmp_path, RoslynExport(), roslyn=False), "Save")

    assert "roslyn extractor is not enabled" in result["error"]


async def test_other_schema_version(tmp_path):
    config = _orders(tmp_path)
    conn = sqlite3.connect(config.storage.db_path)
    conn.execute("UPDATE meta SET value = '1' WHERE key = 'schema_version'")
    conn.commit()
    conn.close()

    with pytest.raises(BuildError, match="schema version 1"):
        await graph_uses(config, "Save")
