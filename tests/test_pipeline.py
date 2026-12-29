import json
import os
import sqlite3

import pytest

from conftest import make_config
from ddocgraph.config import SECTION_FOR_EXTRACTOR
from ddocgraph.errors import BuildError, ConfigError
from ddocgraph.extractors import REGISTRY
from ddocgraph.extractors.base import ExtractionResult
from ddocgraph.models import Edge, EdgeType, Node, NodeType, SourceKind
from ddocgraph.pipeline import check_staleness, run_build
from ddocgraph.roslyn_export import RoslynExport, Symbol, Use
from ddocgraph.store import build_lock, open_reader, read_counters, read_meta, read_nodes

SCAN = {"include": ["**/*"], "exclude": [], "test_globs": ["tests/**"], "respect_gitignore": False}


def _repo(tmp_path, count=3):
    root = tmp_path / "repo"
    root.mkdir()
    for i in range(count):
        (root / f"f{i}.cs").write_text(f"class F{i} {{}}")
    return root


def _config(tmp_path, root, **over):
    return make_config(tmp_path, root, scan={**SCAN, **over})


def _with_extractor(monkeypatch, fn, tmp_path, root):
    """Register a fake extractor under a known name and enable it."""
    monkeypatch.setitem(REGISTRY, "dotnet_projects", fn)
    return make_config(
        tmp_path,
        root,
        scan=SCAN,
        extractors={"enabled": ["files", "dotnet_projects"]},
        dotnet={"solutions": [], "namespace_prefixes": []},
    )


def _node(id_):
    return Node(id=id_, type=NodeType.PROJECT, path=id_, name=id_, module="m")


def test_registry_matches_section_for_extractor():
    assert set(REGISTRY) <= set(SECTION_FOR_EXTRACTOR)


def test_enabled_name_missing_from_registry_is_config_error(tmp_path, monkeypatch):
    monkeypatch.delitem(REGISTRY, "js_imports")
    config = make_config(
        tmp_path,
        _repo(tmp_path),
        scan=SCAN,
        extractors={"enabled": ["files", "js_imports"]},
        js={"projects": [], "module_dirs": [], "extensions": [], "module_ref_calls": []},
    )
    with pytest.raises(ConfigError):
        run_build(config)


def test_build_runs_js_imports_from_the_registry(tmp_path):
    root = tmp_path / "web"
    root.mkdir()
    (root / "a.js").write_text('import "./b";', encoding="utf-8")
    (root / "b.js").write_text("", encoding="utf-8")
    config = make_config(
        tmp_path,
        root,
        scan={**SCAN, "include": ["**/*.js"]},
        extractors={"enabled": ["files", "js_imports"]},
        js={"projects": ["."], "module_dirs": [], "extensions": [".js"], "module_ref_calls": []},
    )
    report = run_build(config)
    assert report.status == "ok" and report.edges == 1
    assert report.counters["js_imports"]["imports_linked"] == 1


def test_build_creates_live_db_with_file_nodes(tmp_path):
    config = _config(tmp_path, _repo(tmp_path))
    report = run_build(config)
    assert report.status == "ok" and report.nodes == 3 and report.error is None
    assert report.counters["inventory"]["files_included"] == 3
    with open_reader(config.storage.db_path) as conn:
        assert {n.id for n in read_nodes(conn)} == {"file:f0.cs", "file:f1.cs", "file:f2.cs"}
        assert read_counters(conn)["inventory"]["files_included"][0] == 3


def test_build_writes_meta_contract(tmp_path):
    config = _config(tmp_path, _repo(tmp_path))
    run_build(config)
    with open_reader(config.storage.db_path) as conn:
        meta = read_meta(conn)
    assert set(meta) == {
        "schema_version", "build_id", "built_at", "project_name", "config_hash", "duration_ms", "extractors",
    }
    assert meta["project_name"] == config.project.name
    assert json.loads(meta["extractors"]) == ["files"]
    assert int(meta["duration_ms"]) >= 0


def test_build_creates_missing_db_directory(tmp_path):
    config = make_config(tmp_path, _repo(tmp_path), scan=SCAN, storage={"db_path": str(tmp_path / "a" / "b" / "g.db")})
    assert run_build(config).status == "ok"
    assert config.storage.db_path.exists()


def test_failed_extractor_leaves_live_db_untouched(tmp_path, monkeypatch):
    root = _repo(tmp_path)
    config = _config(tmp_path, root)
    run_build(config)
    before = config.storage.db_path.read_bytes()

    def boom(ctx):
        raise RuntimeError("kaput")

    config = _with_extractor(monkeypatch, boom, tmp_path, root)
    with pytest.raises(BuildError, match="dotnet_projects"):
        run_build(config)
    assert config.storage.db_path.read_bytes() == before
    assert not list(tmp_path.glob("*.building*"))


def test_zero_nodes_fails_health(tmp_path):
    config = _config(tmp_path, _repo(tmp_path), include=["**/*.nothing"])
    report = run_build(config)
    assert report.status == "failed"
    assert any("zero nodes" in h for h in report.health)
    assert not config.storage.db_path.exists()
    assert not list(tmp_path.glob("*.building*"))


def test_shrink_guard_blocks_and_force_overrides(tmp_path):
    root = _repo(tmp_path, 60)
    config = _config(tmp_path, root)
    assert run_build(config).nodes == 60
    for i in range(40):
        (root / f"f{i}.cs").unlink()
    blocked = run_build(config)
    assert blocked.status == "failed" and any("dropped" in h for h in blocked.health)
    with open_reader(config.storage.db_path) as conn:
        assert len(read_nodes(conn)) == 60
    forced = run_build(config, force=True)
    assert forced.status == "ok" and forced.nodes == 20


def test_dangling_edges_are_counted_not_written(tmp_path, monkeypatch):
    def fake(ctx):
        result = ExtractionResult()
        result.add_edge(Edge("file:f0.cs", "file:f1.cs", EdgeType.DEPENDS_ON, SourceKind.CS_USING))
        result.add_edge(Edge("file:f0.cs", "file:ghost.cs", EdgeType.DEPENDS_ON, SourceKind.CS_USING))
        return result

    config = _with_extractor(monkeypatch, fake, tmp_path, _repo(tmp_path))
    report = run_build(config)
    assert report.edges == 1
    assert report.counters["pipeline"]["edges_dangling"] == 1
    assert report.samples["pipeline"]["edges_dangling"] == ["file:f0.cs -> file:ghost.cs"]
    with open_reader(config.storage.db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM edges").fetchone()[0] == 1


def test_duplicate_node_id_is_counted(tmp_path, monkeypatch):
    def fake(ctx):
        result = ExtractionResult()
        result.add_node(Node("file:f0.cs", NodeType.PROJECT, "x", "x", "m", "other"))
        return result

    config = _with_extractor(monkeypatch, fake, tmp_path, _repo(tmp_path))
    report = run_build(config)
    assert report.counters["dotnet_projects"]["nodes_duplicate_id"] == 1
    assert report.samples["dotnet_projects"]["nodes_duplicate_id"] == ["file:f0.cs"]
    with open_reader(config.storage.db_path) as conn:
        node = next(n for n in read_nodes(conn) if n.id == "file:f0.cs")
    assert node.type == NodeType.CODE_FILE


def test_node_roles_merged_into_metadata(tmp_path, monkeypatch):
    def fake(ctx):
        result = ExtractionResult()
        result.node_roles["file:f0.cs"] = {"zeta", "alpha"}
        result.node_metadata["file:f0.cs"] = {"note": "n"}
        return result

    config = _with_extractor(monkeypatch, fake, tmp_path, _repo(tmp_path))
    run_build(config)
    with open_reader(config.storage.db_path) as conn:
        node = next(n for n in read_nodes(conn) if n.id == "file:f0.cs")
    assert node.metadata == {"ext": ".cs", "roles": ["alpha", "zeta"], "note": "n"}


_SYMBOL_TABLES = ("source_files", "symbols", "declarations", "contracts", "uses", "unresolved", "registrations")


def _row_counts(db_path):
    with open_reader(db_path) as conn:
        return {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in _SYMBOL_TABLES}


def test_build_without_roslyn_leaves_symbol_tables_empty(tmp_path):
    config = _config(tmp_path, _repo(tmp_path))
    assert run_build(config).status == "ok"
    assert _row_counts(config.storage.db_path) == dict.fromkeys(_SYMBOL_TABLES, 0)


def test_build_writes_what_an_extractor_left_in_ctx_roslyn(tmp_path, monkeypatch):
    def fake(ctx):
        ctx.roslyn = RoslynExport(
            symbols=[Symbol("T:F0", "A.csproj", "F0", "F0", "F0", "class", "f0.cs", 1)],
            uses=[Use("T:F0", "A.csproj", "f1.cs", 1, "F1", "ref")],
        )
        return ExtractionResult()

    config = _with_extractor(monkeypatch, fake, tmp_path, _repo(tmp_path))
    assert run_build(config).status == "ok"
    assert _row_counts(config.storage.db_path) == {
        "source_files": 2, "symbols": 1, "declarations": 1, "contracts": 0, "uses": 1, "unresolved": 0,
        "registrations": 0,
    }


def test_second_build_does_not_delete_running_build_file(tmp_path):
    config = _config(tmp_path, _repo(tmp_path))
    building = config.storage.db_path.with_name(config.storage.db_path.name + ".building")
    with build_lock(config.storage.db_path):
        building.write_bytes(b"in progress")
        with pytest.raises(BuildError, match="another build"):
            run_build(config)
        assert building.read_bytes() == b"in progress"


def test_check_on_never_built(tmp_path):
    result = check_staleness(_config(tmp_path, _repo(tmp_path)))
    assert result["is_stale"] is True
    assert result["built_at"] is None
    assert "built" in result["reason"]


def test_check_up_to_date_after_build(tmp_path):
    config = _config(tmp_path, _repo(tmp_path))
    run_build(config)
    result = check_staleness(config)
    assert result["is_stale"] is False
    assert result["built_at"]


def test_check_reports_added_removed_changed(tmp_path):
    root = _repo(tmp_path)
    config = _config(tmp_path, root)
    run_build(config)
    (root / "f0.cs").unlink()
    (root / "new.cs").write_text("class N {}")
    stat = (root / "f1.cs").stat()
    os.utime(root / "f1.cs", ns=(stat.st_atime_ns, stat.st_mtime_ns + 5_000_000_000))
    result = check_staleness(config)
    assert result["is_stale"] is True
    assert result["added"] == ["new.cs"]
    assert result["removed"] == ["f0.cs"]
    assert result["changed"] == ["f1.cs"]
    assert result["config_changed"] is False


def test_check_reports_config_change(tmp_path):
    root = _repo(tmp_path)
    run_build(_config(tmp_path, root))
    result = check_staleness(_config(tmp_path, root, test_globs=["other/**"]))
    assert result["config_changed"] is True and result["is_stale"] is True


def test_check_works_without_git(tmp_path, monkeypatch):
    root = _repo(tmp_path)
    config = _config(tmp_path, root, respect_gitignore=True)
    run_build(config)
    empty = tmp_path / "emptybin"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    result = check_staleness(config)
    assert result["is_stale"] is False


def test_check_reports_schema_version_mismatch(tmp_path):
    config = _config(tmp_path, _repo(tmp_path))
    run_build(config)
    conn = sqlite3.connect(config.storage.db_path)
    conn.execute("UPDATE meta SET value='999' WHERE key='schema_version'")
    conn.commit()
    conn.close()
    result = check_staleness(config)
    assert result["is_stale"] is True
    assert "rebuild" in result["reason"]


def test_check_reports_schema_mismatch_before_reading_files(tmp_path):
    config = _config(tmp_path, _repo(tmp_path))
    run_build(config)
    conn = sqlite3.connect(config.storage.db_path)
    conn.execute("UPDATE meta SET value='999' WHERE key='schema_version'")
    conn.execute("DROP TABLE files")
    conn.commit()
    conn.close()
    result = check_staleness(config)
    assert result["is_stale"] is True
    assert "rebuild" in result["reason"]
