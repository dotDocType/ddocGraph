"""SQLite store: schema, build writer and cross-platform file locks."""

from __future__ import annotations

import contextlib
import json
import os
import sqlite3
import sys
from collections.abc import Iterable, Iterator
from contextlib import AbstractContextManager
from pathlib import Path
from typing import Any

import numpy as np

from ddocgraph.errors import BuildError
from ddocgraph.models import Constraint, Edge, EdgeType, FileEntry, Node, NodeType, SourceKind, Tier
from ddocgraph.roslyn_export import RoslynExport

SCHEMA_VERSION = 3

_SCHEMA = """
CREATE TABLE meta     (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE nodes    (id TEXT PRIMARY KEY, type TEXT NOT NULL, path TEXT NOT NULL, name TEXT NOT NULL,
                       module TEXT NOT NULL, summary TEXT NOT NULL, metadata TEXT NOT NULL);
CREATE TABLE edges    (source_id TEXT NOT NULL, target_id TEXT NOT NULL, type TEXT NOT NULL,
                       source_kind TEXT NOT NULL, confidence REAL NOT NULL, tier TEXT NOT NULL,
                       "constraint" TEXT NOT NULL, label TEXT NOT NULL, metadata TEXT NOT NULL,
                       PRIMARY KEY (source_id, target_id, type, source_kind)) WITHOUT ROWID;
CREATE INDEX edges_target ON edges(target_id);
CREATE TABLE vectors  (node_id TEXT PRIMARY KEY, text_hash TEXT NOT NULL, vec BLOB NOT NULL);
CREATE TABLE files    (path TEXT PRIMARY KEY, size INTEGER NOT NULL, mtime_ns INTEGER NOT NULL);
CREATE TABLE counters (extractor TEXT NOT NULL, key TEXT NOT NULL, count INTEGER NOT NULL,
                       samples TEXT NOT NULL, PRIMARY KEY (extractor, key));
CREATE TABLE source_files (key INTEGER PRIMARY KEY, path TEXT NOT NULL UNIQUE);
CREATE TABLE symbols      (key INTEGER PRIMARY KEY, id TEXT NOT NULL, project TEXT NOT NULL, name TEXT NOT NULL,
                           qualified TEXT NOT NULL, display TEXT NOT NULL, kind TEXT NOT NULL, UNIQUE (id, project));
CREATE INDEX symbols_name ON symbols(name);
CREATE TABLE declarations (symbol INTEGER NOT NULL, file INTEGER NOT NULL, line INTEGER NOT NULL,
                           PRIMARY KEY (symbol, file, line)) WITHOUT ROWID;
CREATE TABLE contracts    (member INTEGER NOT NULL, base INTEGER NOT NULL, PRIMARY KEY (member, base)) WITHOUT ROWID;
CREATE INDEX contracts_base ON contracts(base);
CREATE TABLE uses         (symbol INTEGER NOT NULL, file INTEGER NOT NULL, line INTEGER NOT NULL,
                           owner TEXT NOT NULL, form TEXT NOT NULL,
                           PRIMARY KEY (symbol, file, line, owner, form)) WITHOUT ROWID;
CREATE TABLE unresolved   (name TEXT NOT NULL, file INTEGER NOT NULL, line INTEGER NOT NULL,
                           PRIMARY KEY (name, file, line)) WITHOUT ROWID;
CREATE TABLE registrations (service INTEGER, implementation INTEGER, service_name TEXT NOT NULL,
                            implementation_name TEXT, lifetime TEXT NOT NULL, service_key TEXT,
                            file INTEGER NOT NULL, line INTEGER NOT NULL);
CREATE INDEX registrations_service ON registrations(service);
CREATE INDEX registrations_implementation ON registrations(implementation);
"""

_ERROR_LOCK_VIOLATION = 33


@contextlib.contextmanager
def _file_lock(lock_path: Path, *, shared: bool, blocking: bool) -> Iterator[None]:
    """Hold an OS lock on lock_path for the duration of the context.

    Locks are per open handle, so two handles in one process conflict like two processes.
    A taken lock with blocking=False raises BlockingIOError on every platform.
    """
    fd = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o644)
    try:
        if sys.platform == "win32":
            unlock = _win_lock(fd, shared=shared, blocking=blocking)
        else:
            import fcntl

            flags = fcntl.LOCK_SH if shared else fcntl.LOCK_EX
            if not blocking:
                flags |= fcntl.LOCK_NB
            fcntl.flock(fd, flags)

            def unlock() -> None:
                fcntl.flock(fd, fcntl.LOCK_UN)

        try:
            yield
        finally:
            unlock()
    finally:
        os.close(fd)


def _win_lock(fd: int, *, shared: bool, blocking: bool):  # pragma: no cover - Windows only
    import ctypes
    import msvcrt
    from ctypes import wintypes

    class _Overlapped(ctypes.Structure):
        _fields_ = [
            ("Internal", ctypes.c_void_p),
            ("InternalHigh", ctypes.c_void_p),
            ("Offset", wintypes.DWORD),
            ("OffsetHigh", wintypes.DWORD),
            ("hEvent", wintypes.HANDLE),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.LockFileEx.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
        ctypes.POINTER(_Overlapped),
    ]
    kernel32.LockFileEx.restype = wintypes.BOOL
    kernel32.UnlockFileEx.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
        ctypes.POINTER(_Overlapped),
    ]
    kernel32.UnlockFileEx.restype = wintypes.BOOL

    handle = msvcrt.get_osfhandle(fd)
    flags = 0 if shared else 0x2  # LOCKFILE_EXCLUSIVE_LOCK
    if not blocking:
        flags |= 0x1  # LOCKFILE_FAIL_IMMEDIATELY
    overlapped = _Overlapped()
    if not kernel32.LockFileEx(handle, flags, 0, 1, 0, ctypes.byref(overlapped)):
        code = ctypes.get_last_error()
        if code == _ERROR_LOCK_VIOLATION:
            raise BlockingIOError(code, "file lock is held by another handle")
        raise OSError(code, f"LockFileEx failed with error {code}")

    def unlock() -> None:
        if not kernel32.UnlockFileEx(handle, 0, 1, 0, ctypes.byref(_Overlapped())):
            code = ctypes.get_last_error()
            raise OSError(code, f"UnlockFileEx failed with error {code}")

    return unlock


def build_lock(db_path: Path) -> AbstractContextManager[None]:
    """Exclusive, non-blocking lock that serialises builds for one database."""
    lock_path = db_path.with_name(db_path.name + ".build.lock")

    @contextlib.contextmanager
    def _held() -> Iterator[None]:
        try:
            with _file_lock(lock_path, shared=False, blocking=False):
                yield
        except BlockingIOError:
            raise BuildError(f"another build is running for {db_path}") from None

    return _held()


def _merge_metadata(base: dict[str, Any], other: dict[str, Any]) -> dict[str, Any]:
    merged = dict(base)
    for key, value in other.items():
        if isinstance(merged.get(key), list) and isinstance(value, list):
            merged[key] = merged[key] + value
        else:
            merged.setdefault(key, value)
    return merged


class BuildDb:
    """Writer for a new database file; the live file is never touched."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.build_path = db_path.with_name(db_path.name + ".building")
        for suffix in ("", "-wal", "-shm"):
            Path(str(self.build_path) + suffix).unlink(missing_ok=True)
        self._conn: sqlite3.Connection | None = sqlite3.connect(self.build_path)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.executescript(_SCHEMA)
        self.set_meta("schema_version", str(SCHEMA_VERSION))

    @property
    def _db(self) -> sqlite3.Connection:
        if self._conn is None:
            raise BuildError("build database is already closed")
        return self._conn

    def node_count(self) -> int:
        return self._db.execute("SELECT COUNT(*) FROM nodes").fetchone()[0]

    def write_nodes(self, nodes: Iterable[Node]) -> None:
        self._db.executemany(
            "INSERT OR REPLACE INTO nodes VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                (n.id, str(n.type), n.path, n.name, n.module, n.summary, json.dumps(n.metadata))
                for n in nodes
            ),
        )
        self._db.commit()

    def write_edges(self, edges: Iterable[Edge]) -> None:
        db = self._db
        for edge in edges:
            row = db.execute(
                "SELECT confidence, tier, \"constraint\", label, metadata FROM edges "
                "WHERE source_id=? AND target_id=? AND type=? AND source_kind=?",
                edge.key,
            ).fetchone()
            confidence, tier, constraint, label = edge.confidence, str(edge.tier), str(edge.constraint), edge.label
            metadata = edge.metadata
            if row is not None:
                old_conf, old_tier, old_constraint, old_label, old_meta = row
                old_metadata = json.loads(old_meta)
                if old_conf >= edge.confidence:
                    confidence, tier, constraint, label = old_conf, old_tier, old_constraint, old_label
                    metadata = _merge_metadata(old_metadata, edge.metadata)
                else:
                    metadata = _merge_metadata(edge.metadata, old_metadata)
            db.execute(
                "INSERT OR REPLACE INTO edges VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (*edge.key, confidence, tier, constraint, label, json.dumps(metadata)),
            )
        db.commit()

    def write_files(self, entries: Iterable[FileEntry]) -> None:
        self._db.executemany(
            "INSERT OR REPLACE INTO files VALUES (?, ?, ?)",
            ((e.path, e.size, e.mtime_ns) for e in entries),
        )
        self._db.commit()

    def write_roslyn(self, export: RoslynExport) -> None:
        db = self._db
        file_keys: dict[str, int] = {}
        symbol_keys: dict[tuple[str, str], int] = {}
        symbol_rows: list[tuple[int, str, str, str, str, str, str]] = []
        for s in export.symbols:
            if (s.id, s.project) not in symbol_keys:
                key = symbol_keys[s.id, s.project] = len(symbol_keys) + 1
                symbol_rows.append((key, s.id, s.project, s.name, s.qualified, s.display, s.kind))

        def file_key(path: str) -> int:
            return file_keys.setdefault(path, len(file_keys) + 1)

        def symbol_key(symbol_id: str, project: str) -> int:
            key = symbol_keys.get((symbol_id, project))
            if key is None:
                raise BuildError(f"unknown symbol {symbol_id} in {project}")
            return key

        db.executemany("INSERT INTO symbols VALUES (?, ?, ?, ?, ?, ?, ?)", symbol_rows)
        db.executemany(
            "INSERT OR IGNORE INTO declarations VALUES (?, ?, ?)",
            ((symbol_keys[s.id, s.project], file_key(s.file), s.line) for s in export.symbols),
        )
        db.executemany(
            "INSERT OR IGNORE INTO contracts VALUES (?, ?)",
            (
                (symbol_key(c.member, c.member_project), symbol_key(c.base, c.base_project))
                for c in export.contracts
            ),
        )
        db.executemany(
            "INSERT OR IGNORE INTO uses VALUES (?, ?, ?, ?, ?)",
            (
                (symbol_key(u.symbol, u.project), file_key(u.file), u.line, u.by or "", u.form)
                for u in export.uses
            ),
        )
        db.executemany(
            "INSERT OR IGNORE INTO unresolved VALUES (?, ?, ?)",
            ((u.name, file_key(u.file), u.line) for u in export.unresolved),
        )

        def type_key(symbol_id: str | None, project: str | None) -> int | None:
            return None if symbol_id is None else symbol_key(symbol_id, project)

        db.executemany(
            "INSERT INTO registrations VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                (
                    type_key(r.service_id, r.service_project),
                    type_key(r.implementation_id, r.implementation_project),
                    r.service, r.implementation, r.lifetime, r.key, file_key(r.file), r.line,
                )
                for r in dict.fromkeys(export.registrations)
            ),
        )  # fmt: skip
        db.executemany("INSERT INTO source_files VALUES (?, ?)", ((k, p) for p, k in file_keys.items()))
        db.commit()

    def write_counters(
        self, extractor: str, counters: dict[str, int], samples: dict[str, list[str]]
    ) -> None:
        self._db.executemany(
            "INSERT OR REPLACE INTO counters VALUES (?, ?, ?, ?)",
            ((extractor, key, count, json.dumps(samples.get(key, []))) for key, count in counters.items()),
        )
        self._db.commit()

    def write_vectors(self, rows: Iterable[tuple[str, str, bytes]]) -> None:
        self._db.executemany("INSERT OR REPLACE INTO vectors VALUES (?, ?, ?)", rows)
        self._db.commit()

    def vector_sizes(self) -> list[int]:
        """Byte length of every stored vector blob."""
        return [row[0] for row in self._db.execute("SELECT LENGTH(vec) FROM vectors")]

    def set_meta(self, key: str, value: str) -> None:
        self._db.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)", (key, value))
        self._db.commit()

    def finalize(self) -> Path:
        db = self._db
        db.commit()
        db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        result = db.execute("PRAGMA integrity_check").fetchone()
        if result is None or result[0] != "ok":
            self.discard()
            raise BuildError(f"integrity check failed for {self.build_path}: {result}")
        db.close()
        self._conn = None
        return self.build_path

    def discard(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None
        for suffix in ("", "-wal", "-shm"):
            Path(str(self.build_path) + suffix).unlink(missing_ok=True)


def _lock_path(db_path: Path) -> Path:
    return db_path.with_name(db_path.name + ".lock")


@contextlib.contextmanager
def open_reader(db_path: Path) -> Iterator[sqlite3.Connection]:
    """Open a read-only connection under a shared lock so a swap cannot happen mid-read."""
    if not db_path.exists():
        raise BuildError(f"no graph has been built at {db_path}; run graph_build")
    with _file_lock(_lock_path(db_path), shared=True, blocking=True):
        conn = sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True)
        try:
            yield conn
        finally:
            conn.close()


def swap(build_path: Path, db_path: Path) -> None:
    """Atomically replace db_path with build_path once no reader holds the shared lock."""
    with _file_lock(_lock_path(db_path), shared=False, blocking=True):
        try:
            for suffix in ("-wal", "-shm"):
                Path(str(db_path) + suffix).unlink(missing_ok=True)
            os.replace(build_path, db_path)
        except PermissionError:
            raise BuildError(
                f"cannot replace {db_path}: another process holds it open"
            ) from None


def generation(db_path: Path) -> tuple[int, int] | None:
    try:
        stat = db_path.stat()
    except FileNotFoundError:
        return None
    return (stat.st_ino, stat.st_mtime_ns)


def read_nodes(conn: sqlite3.Connection) -> list[Node]:
    rows = conn.execute("SELECT id, type, path, name, module, summary, metadata FROM nodes ORDER BY id")
    return [
        Node(id=r[0], type=NodeType(r[1]), path=r[2], name=r[3], module=r[4], summary=r[5], metadata=json.loads(r[6]))
        for r in rows
    ]


def read_edges(conn: sqlite3.Connection) -> list[Edge]:
    rows = conn.execute(
        'SELECT source_id, target_id, type, source_kind, confidence, tier, "constraint", label, metadata '
        "FROM edges ORDER BY source_id, target_id, type, source_kind"
    )
    return [
        Edge(
            source_id=r[0],
            target_id=r[1],
            type=EdgeType(r[2]),
            source_kind=SourceKind(r[3]),
            confidence=r[4],
            tier=Tier(r[5]),
            constraint=Constraint(r[6]),
            label=r[7],
            metadata=json.loads(r[8]),
        )
        for r in rows
    ]


def read_meta(conn: sqlite3.Connection) -> dict[str, str]:
    return dict(conn.execute("SELECT key, value FROM meta"))


def read_counters(conn: sqlite3.Connection) -> dict[str, dict[str, tuple[int, list[str]]]]:
    """Counters grouped by extractor: {extractor: {key: (count, samples)}}."""
    result: dict[str, dict[str, tuple[int, list[str]]]] = {}
    for extractor, key, count, samples in conn.execute("SELECT extractor, key, count, samples FROM counters"):
        result.setdefault(extractor, {})[key] = (count, json.loads(samples))
    return result


def read_files(conn: sqlite3.Connection) -> dict[str, tuple[int, int]]:
    """Inventory as {path: (size, mtime_ns)}."""
    return {path: (size, mtime) for path, size, mtime in conn.execute("SELECT path, size, mtime_ns FROM files")}


def read_vector_rows(conn: sqlite3.Connection) -> list[tuple[str, str, bytes]]:
    """`(node_id, text_hash, vec)` rows, what a build carries over."""
    return conn.execute("SELECT node_id, text_hash, vec FROM vectors ORDER BY node_id").fetchall()


def read_vectors(conn: sqlite3.Connection) -> tuple[list[str], np.ndarray]:
    """Node ids and a float32 matrix with one row per id; vec blobs are float32 little-endian."""
    rows = conn.execute("SELECT node_id, vec FROM vectors ORDER BY node_id").fetchall()
    if not rows:
        return [], np.empty((0, 0), dtype=np.float32)
    ids = [r[0] for r in rows]
    return ids, np.vstack([np.frombuffer(r[1], dtype="<f4") for r in rows])
