import json
import socket
import tomllib

import pytest

from conftest import write_config
from ddocgraph import cli

SCAN = {"include": ["**/*"], "exclude": [], "test_globs": [], "respect_gitignore": False}


def _setup(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "a.cs").write_text("class A {}")
    return write_config(tmp_path, root, scan=SCAN)


def test_cli_build_then_stats_roundtrip(tmp_path, capsys):
    cfg = _setup(tmp_path)
    assert cli.main(["--config", str(cfg), "build", "--no-embed"], {}) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "ok"
    assert cli.main(["--config", str(cfg), "stats"], {}) == 0
    assert json.loads(capsys.readouterr().out)["total_nodes"] == 1
    assert cli.main(["--config", str(cfg), "check"], {}) == 0
    assert json.loads(capsys.readouterr().out)["is_stale"] is False
    assert cli.main(["--config", str(cfg), "tool", "graph_query", "--args", '{"name": "a"}'], {}) == 0
    assert json.loads(capsys.readouterr().out)["total_nodes"] == 1


def test_cli_without_config_is_setup_error(capsys):
    assert cli.main(["stats"], {}) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "--config" in json.loads(captured.err)["error"]


def test_init_prints_detected_solutions_and_writes_nothing(tmp_path, capsys):
    root = tmp_path / "repo"
    (root / "backend" / "bin").mkdir(parents=True)
    (root / "backend" / "App.Tests").mkdir()
    (root / "backend" / "App.sln").write_text("")
    (root / "backend" / "A.cs").write_text("class A {}")
    (root / "web").mkdir()
    (root / "web" / "package.json").write_text("{}")

    def listing():
        return sorted(p.relative_to(tmp_path).as_posix() for p in tmp_path.rglob("*"))

    before = listing()
    assert cli.main(["init", str(root)], {}) == 0
    out = capsys.readouterr().out
    assert listing() == before
    assert 'solutions = ["backend/App.sln"]' in out
    assert 'projects = ["web"]' in out
    assert '"**/*.cs"' in out and '"**/bin/**"' in out and "backend/App.Tests/**" in out
    cfg = tmp_path / "starter.toml"
    cfg.write_text(out, encoding="utf-8")
    from ddocgraph.config import load_config

    loaded = load_config(cfg, {})
    assert loaded.dotnet.solutions == ("backend/App.sln",)
    assert loaded.js.module_ref_calls == ()


@pytest.mark.parametrize(
    ("solution", "exclude"), [(True, ["**/bin/**", "**/obj/**"]), (False, [])]
)
def test_init_excludes_bin_and_obj_when_a_solution_exists(tmp_path, capsys, solution, exclude):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "A.cs").write_text("class A {}")
    if solution:
        (root / "App.sln").write_text("")

    assert cli.main(["init", str(root)], {}) == 0

    assert tomllib.loads(capsys.readouterr().out)["scan"]["exclude"] == exclude


def _tool(cfg, name, args):
    return cli.main(["--config", str(cfg), "tool", name, "--args", args], {})


def test_cli_tool_unknown_argument_is_setup_error(tmp_path, capsys):
    cfg = _setup(tmp_path)
    assert _tool(cfg, "graph_cycles", '{"nope": 1}') == 2
    assert "bad arguments for graph_cycles" in json.loads(capsys.readouterr().err)["error"]


def test_cli_tool_missing_required_argument_is_setup_error(tmp_path, capsys):
    cfg = _setup(tmp_path)
    assert _tool(cfg, "graph_path", '{"source_path": "a.cs"}') == 2
    assert "target_path" in json.loads(capsys.readouterr().err)["error"]


def test_cli_tool_internal_type_error_is_not_reported_as_bad_arguments(tmp_path, monkeypatch):
    import pytest

    from ddocgraph.tools import TOOLS

    async def broken(config, x: int = 1):
        raise TypeError("internal bug")

    monkeypatch.setitem(TOOLS, "graph_broken", broken)
    with pytest.raises(TypeError, match="internal bug"):
        _tool(_setup(tmp_path), "graph_broken", "{}")


def test_cli_runs_graph_anomalies(tmp_path, capsys):
    cfg = _setup(tmp_path)
    assert cli.main(["--config", str(cfg), "build", "--no-embed"], {}) == 0
    capsys.readouterr()
    assert _tool(cfg, "graph_anomalies", "{}") == 0
    assert json.loads(capsys.readouterr().out)["rules"]["cross_module_ambiguous_coupling"]["count"] == 0


def test_view_without_its_section_says_what_to_add(tmp_path, capsys):
    cfg = write_config(tmp_path, tmp_path)
    assert cli.main(["--config", str(cfg), "view", "--no-open"], {}) == 2
    error = json.loads(capsys.readouterr().err)["error"]
    assert "[view]" in error and "host" in error and "port" in error


def test_port_in_use_names_the_key(tmp_path, capsys):
    with socket.create_server(("127.0.0.1", 0)) as taken:
        cfg = write_config(tmp_path, tmp_path, view={"host": "127.0.0.1", "port": taken.getsockname()[1]})
        assert cli.main(["--config", str(cfg), "view", "--no-open"], {}) == 2
    error = json.loads(capsys.readouterr().err)["error"]
    assert "view.port" in error and "0 " in error
