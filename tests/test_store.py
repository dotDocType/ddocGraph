import json
import sqlite3
import sys
import threading
import time

import pytest

from ddocgraph.errors import BuildError
from ddocgraph.models import Edge, EdgeType, Node, NodeType, SourceKind
from ddocgraph.roslyn_export import Contract, Registration, RoslynExport, Symbol, Unresolved, Use
from ddocgraph.store import SCHEMA_VERSION, BuildDb, build_lock, generation, open_reader, read_nodes, swap


def _node(id_: str, type_: NodeType = NodeType.CODE_FILE) -> Node:
    return Node(id=id_, type=type_, path=id_, name=id_, module="m")


def test_schema_created_with_version(tmp_path):
    db = BuildDb(tmp_path / "g.db")
    path = db.finalize()
    conn = sqlite3.connect(path)
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    version = conn.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0]
    conn.close()
    assert {"meta", "nodes", "edges", "vectors", "files", "counters"} <= tables
    assert version == str(SCHEMA_VERSION)


def test_edges_with_same_pair_different_type_both_persist(tmp_path):
    db = BuildDb(tmp_path / "g.db")
    db.write_nodes([_node("file:a.cs"), _node("table:dbo.t", NodeType.DB_TABLE)])
    db.write_edges(
        [
            Edge("file:a.cs", "table:dbo.t", EdgeType.READS, SourceKind.RAW_SQL),
            Edge("file:a.cs", "table:dbo.t", EdgeType.WRITES, SourceKind.RAW_SQL),
        ]
    )
    conn = sqlite3.connect(db.finalize())
    types = {r[0] for r in conn.execute("SELECT type FROM edges")}
    conn.close()
    assert types == {"reads", "writes"}


def test_duplicate_edge_key_merges_metadata(tmp_path):
    db = BuildDb(tmp_path / "g.db")
    key = ("file:a.cs", "file:b.cs", EdgeType.DEPENDS_ON, SourceKind.CS_USING)
    db.write_edges([Edge(*key, confidence=0.6, metadata={"sites": [1]})])
    db.write_edges([Edge(*key, confidence=0.9, metadata={"sites": [2]})])
    conn = sqlite3.connect(db.finalize())
    rows = conn.execute("SELECT confidence, metadata FROM edges").fetchall()
    conn.close()
    assert len(rows) == 1
    assert rows[0][0] == 0.9
    assert json.loads(rows[0][1])["sites"] == [2, 1]


def test_finalize_leaves_no_sidecars(tmp_path):
    db = BuildDb(tmp_path / "g.db")
    db.write_nodes([_node("file:a.cs")])
    path = db.finalize()
    assert path.exists()
    assert not path.with_name(path.name + "-wal").exists()
    assert not path.with_name(path.name + "-shm").exists()


def test_second_build_lock_raises(tmp_path):
    db_path = tmp_path / "g.db"
    with build_lock(db_path):
        with pytest.raises(BuildError, match="another build is running"):
            with build_lock(db_path):
                pass
    with build_lock(db_path):
        pass


def test_stale_building_file_is_replaced(tmp_path):
    db_path = tmp_path / "g.db"
    stale = tmp_path / "g.db.building"
    stale.write_bytes(b"garbage")
    db = BuildDb(db_path)
    path = db.finalize()
    assert path == stale
    conn = sqlite3.connect(path)
    assert conn.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
    conn.close()


def _build(db_path, count, name="b"):
    db = BuildDb(db_path.with_name(name + ".db"))
    db.write_nodes([_node(f"file:{i}.cs") for i in range(count)])
    return db.finalize()


def test_open_reader_missing_db_message(tmp_path):
    db_path = tmp_path / "g.db"
    with pytest.raises(BuildError, match="no graph has been built at .*; run graph_build"):
        with open_reader(db_path):
            pass


def test_swap_replaces_and_changes_generation(tmp_path):
    db_path = tmp_path / "g.db"
    assert generation(db_path) is None
    swap(_build(db_path, 3), db_path)
    first = generation(db_path)
    assert first is not None
    swap(_build(db_path, 5), db_path)
    assert generation(db_path) != first
    with open_reader(db_path) as conn:
        assert len(read_nodes(conn)) == 5


def test_swap_removes_stale_sidecars(tmp_path):
    db_path = tmp_path / "g.db"
    wal = tmp_path / "g.db-wal"
    shm = tmp_path / "g.db-shm"
    wal.write_bytes(b"stale")
    shm.write_bytes(b"stale")
    swap(_build(db_path, 3), db_path)
    assert not wal.exists()
    assert not shm.exists()
    with open_reader(db_path) as conn:
        assert len(read_nodes(conn)) == 3


def test_reader_during_swap_sees_whole_generation(tmp_path):
    db_path = tmp_path / "g.db"
    swap(_build(db_path, 3, "seed"), db_path)
    errors = []
    counts = []

    def reader():
        try:
            for _ in range(200):
                with open_reader(db_path) as conn:
                    counts.append(len(read_nodes(conn)))
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    def swapper():
        try:
            for i in range(20):
                swap(_build(db_path, 5 if i % 2 == 0 else 3, "next"), db_path)
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=reader), threading.Thread(target=swapper)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert len(counts) == 200
    assert set(counts) <= {3, 5}


def test_swap_waits_for_open_reader(tmp_path):
    db_path = tmp_path / "g.db"
    swap(_build(db_path, 3, "seed"), db_path)
    build_path = _build(db_path, 5, "next")
    done = threading.Event()

    def do_swap():
        swap(build_path, db_path)
        done.set()

    with open_reader(db_path):
        t = threading.Thread(target=do_swap)
        t.start()
        time.sleep(0.3)
        assert not done.is_set()
    t.join(timeout=10)
    assert done.is_set()


def test_two_readers_hold_shared_lock_together(tmp_path):
    db_path = tmp_path / "g.db"
    swap(_build(db_path, 3), db_path)
    both_open = threading.Barrier(2, timeout=10)
    errors = []

    def reader():
        try:
            with open_reader(db_path):
                both_open.wait()
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=reader) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=15)
    assert errors == []


@pytest.mark.skipif(sys.platform != "win32", reason="Windows holds the target open exclusively")
def test_swap_target_held_open_raises_build_error(tmp_path):
    db_path = tmp_path / "g.db"
    swap(_build(db_path, 3, "seed"), db_path)
    build_path = _build(db_path, 5, "next")
    held = sqlite3.connect(db_path)
    held.execute("SELECT count(*) FROM nodes").fetchone()
    try:
        with pytest.raises(BuildError, match="another process"):
            swap(build_path, db_path)
    finally:
        held.close()
    assert build_path.exists()


def test_node_count(tmp_path):
    db = BuildDb(tmp_path / "g.db")
    assert db.node_count() == 0
    db.write_nodes([_node("a"), _node("b")])
    assert db.node_count() == 2
    db.discard()


def _symbol(id_: str, kind: str, file: str, line: int) -> Symbol:
    name = id_.rsplit(".", 1)[-1]
    return Symbol(id_, "src/App.csproj", name, id_[2:], id_[2:], kind, file, line)


def test_write_roslyn_roundtrip(tmp_path):
    order = _symbol("T:App.Order", "class", "src/Order.cs", 3)
    save = _symbol("M:App.Order.Save", "method", "src/Order.cs", 5)
    export = RoslynExport(
        symbols=[order, order._replace(file="src/Order.Part.cs", line=1), save],
        contracts=[Contract(save.id, save.project, order.id, order.project)],
        uses=[
            Use(order.id, order.project, "src/Caller.cs", 7, None, "inherit"),
            Use(save.id, save.project, "src/Caller.cs", 9, "Caller.Run", "ref"),
        ],
        unresolved=[Unresolved("Foo", "src/Caller.cs", 11)],
        registrations=[
            Registration(
                "App.IOrder", None, None, "App.Order", order.id, order.project, "scoped", '"a"', "src/Caller.cs", 13
            ),
            Registration("App.Order", order.id, order.project, None, None, None, "singleton", None, "src/Di.cs", 2),
        ],
    )
    # Equal records must not make the write fail.
    for rows in (export.symbols, export.contracts, export.uses, export.unresolved, export.registrations):
        rows.extend(list(rows))

    db = BuildDb(tmp_path / "g.db")
    db.write_roslyn(export)
    conn = sqlite3.connect(db.finalize())
    symbols = conn.execute(
        "SELECT id, project, name, qualified, display, kind FROM symbols ORDER BY id"
    ).fetchall()
    declarations = conn.execute(
        "SELECT s.id, f.path, d.line FROM declarations d JOIN symbols s ON s.key = d.symbol "
        "JOIN source_files f ON f.key = d.file ORDER BY s.id, f.path"
    ).fetchall()
    contracts = conn.execute(
        "SELECT m.id, b.id FROM contracts c JOIN symbols m ON m.key = c.member "
        "JOIN symbols b ON b.key = c.base"
    ).fetchall()
    uses = conn.execute(
        "SELECT s.id, f.path, u.line, u.owner, u.form FROM uses u JOIN symbols s ON s.key = u.symbol "
        "JOIN source_files f ON f.key = u.file ORDER BY u.line"
    ).fetchall()
    unresolved = conn.execute(
        "SELECT u.name, f.path, u.line FROM unresolved u JOIN source_files f ON f.key = u.file"
    ).fetchall()
    registrations = conn.execute(
        "SELECT r.service_name, s.id, r.implementation_name, i.id, r.lifetime, r.service_key, f.path, r.line "
        "FROM registrations r JOIN source_files f ON f.key = r.file "
        "LEFT JOIN symbols s ON s.key = r.service LEFT JOIN symbols i ON i.key = r.implementation ORDER BY r.line"
    ).fetchall()
    conn.close()

    assert symbols == [tuple(save[:6]), tuple(order[:6])]
    assert declarations == [
        (save.id, "src/Order.cs", 5),
        (order.id, "src/Order.Part.cs", 1),
        (order.id, "src/Order.cs", 3),
    ]
    assert contracts == [(save.id, order.id)]
    assert uses == [
        (order.id, "src/Caller.cs", 7, "", "inherit"),
        (save.id, "src/Caller.cs", 9, "Caller.Run", "ref"),
    ]
    assert unresolved == [("Foo", "src/Caller.cs", 11)]
    assert registrations == [
        ("App.Order", order.id, None, None, "singleton", None, "src/Di.cs", 2),
        ("App.IOrder", None, "App.Order", order.id, "scoped", '"a"', "src/Caller.cs", 13),
    ]


@pytest.mark.parametrize(
    "export",
    [
        RoslynExport(uses=[Use("T:App.Gone", "src/App.csproj", "src/A.cs", 1, None, "ref")]),
        RoslynExport(
            symbols=[_symbol("T:App.A", "class", "src/A.cs", 1)],
            contracts=[Contract("T:App.Gone", "src/App.csproj", "T:App.A", "src/App.csproj")],
        ),
        RoslynExport(
            symbols=[_symbol("T:App.A", "class", "src/A.cs", 1)],
            contracts=[Contract("T:App.A", "src/App.csproj", "T:App.A", "src/Other.csproj")],
        ),
        RoslynExport(
            registrations=[
                Registration("I", None, None, "App.Gone", "T:App.Gone", "src/App.csproj", "scoped", None, "src/A.cs", 1)
            ]
        ),
    ],
    ids=["use", "contract_member", "contract_base_in_other_project", "registration"],
)
def test_write_roslyn_rejects_a_use_of_an_unknown_symbol(tmp_path, export):
    db = BuildDb(tmp_path / "g.db")
    with pytest.raises(BuildError, match="unknown symbol"):
        db.write_roslyn(export)
    db.discard()
