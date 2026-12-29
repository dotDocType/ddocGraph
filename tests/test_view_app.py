import mimetypes
import re
import shlex
import signal
import subprocess
import sys
import urllib.request

import pytest
from conftest import fedge, fnode, make_config, write_config
from starlette.testclient import TestClient

from ddocgraph import cli, engine
from ddocgraph.config import load_config
from ddocgraph.errors import BuildError, ConfigError
from ddocgraph.view import serve
from ddocgraph.view import groups
from ddocgraph.view.app import build_command, create_app

BASE = "http://127.0.0.1"
ODD_MODULE = "Módulo A & B #1~x"
ODD_PATH = "Módulo A/Pedido & Nota #1.cs"


@pytest.fixture
def static(tmp_path):
    folder = tmp_path / "static"
    folder.mkdir()
    (folder / "index.html").write_text("<!doctype html><title>ddocGraph</title>", encoding="utf-8")
    (folder / "app.js").write_text("export {}", encoding="utf-8")
    return folder


@pytest.fixture
def app(tmp_path, static, monkeypatch):
    graph = engine.load_from_rows(
        [fnode("w.cs", "web"), fnode("c.cs", "core"), fnode(ODD_PATH, ODD_MODULE)],
        [fedge("w.cs", "c.cs"), fedge("w.cs", ODD_PATH)],
    )
    meta = {"build_id": "b1", "built_at": "2026-01-02T03:04:05+00:00"}
    monkeypatch.setattr(engine, "get_graph_and_meta", lambda config: (graph, meta))
    return create_app(make_config(tmp_path, tmp_path), static)


@pytest.fixture
def client(app):
    return TestClient(app, base_url=BASE)


def failure(response):
    return response.status_code, response.json()["error"]["code"]


def test_a_foreign_host_header_is_refused(app):  # DNS rebinding
    assert TestClient(app, base_url="http://evil.example").get("/api/status").status_code == 400


@pytest.mark.parametrize("base", ["http://127.0.0.1:8123", "http://localhost:8123"])
def test_the_local_names_are_served_on_any_port(app, base):
    assert TestClient(app, base_url=base).get("/api/status").status_code == 200


def test_only_get_is_served(client):
    assert client.post("/api/map").status_code == 405


@pytest.mark.parametrize("path", ["/api/status", "/api/map?grain=nope", "/", "/missing"])
def test_security_headers(client, path):
    r = client.get(path)
    assert r.headers["content-security-policy"] == "default-src 'self'; base-uri 'none'; frame-ancestors 'none'"
    assert r.headers["x-content-type-options"] == "nosniff" and r.headers["cache-control"] == "no-store"
    assert "access-control-allow-origin" not in r.headers


def test_status(client, app):
    assert client.get("/api/status").json() == {
        "project": "demo",
        "build_id": "b1",
        "built_at": "2026-01-02T03:04:05+00:00",
        "build_command": app.state.build_command,
    }


def test_the_map_carries_the_build_it_came_from(client):
    data = client.get("/api/map").json()
    assert data["build_id"] == "b1" and data["grain"] == "module"
    assert {x["id"] for x in data["groups"]} == {"web", "core", ODD_MODULE}


def test_odd_characters_in_ids_round_trip(client):
    r = client.get("/api/group", params={"grain": "module", "id": ODD_MODULE})
    assert r.status_code == 200 and r.json()["total"] == 1
    r = client.get("/api/impact", params={"grain": "module", "path": ODD_PATH})
    assert r.status_code == 200 and r.json()["path"] == ODD_PATH
    r = client.get("/api/link", params={"grain": "module", "source": "web", "target": ODD_MODULE})
    assert r.json()["edges"][0]["target"] == ODD_PATH


def test_scope_can_be_given_twice(client):
    r = client.get("/api/map", params={"grain": "file", "within": "module", "scope": ["web", "core"]})
    assert [x["id"] for x in r.json()["groups"]] == ["w.cs", "c.cs"]


def test_search(client):
    assert client.get("/api/search", params={"q": "nota"}).json()["files"][0]["group"] == ODD_MODULE


@pytest.mark.parametrize(
    "path",
    [
        "/api/group?id=nope",
        "/api/link?source=web&target=nope",
        "/api/impact?path=nope.cs",
        "/api/nope",
    ],
)
def test_what_is_not_there_is_not_found(client, path):
    assert failure(client.get(path)) == (404, "not_found")


@pytest.mark.parametrize(
    "path",
    [
        "/api/map?grain=galaxy",
        "/api/map?grain=file&scope=web",
        "/api/map?grain=module&scope=web",
        "/api/map?tests=yes",
        "/api/link?source=web&target=core&offset=two",
        "/api/link?source=web&target=core&off=nothing",
        "/api/link?source=web&target=core&offset=-1",
        "/api/link?source=web",
        "/api/group",
    ],
)
def test_bad_parameters_are_refused(client, path):
    assert failure(client.get(path)) == (400, "bad_request")


def test_a_selection_with_too_many_files_gives_the_numbers(client, monkeypatch):
    monkeypatch.setattr(groups, "MAX_FILES", 1)
    r = client.get("/api/map", params={"grain": "file", "within": "module", "scope": ["web", "core"]})
    assert failure(r) == (400, "too_many_files")
    assert (r.json()["error"]["files"], r.json()["error"]["limit"]) == (2, 1)


def test_no_database_is_no_graph_and_says_how_to_build(tmp_path, static):
    config = make_config(tmp_path, tmp_path)
    r = TestClient(create_app(config, static), base_url=BASE).get("/api/map")
    assert failure(r) == (503, "no_graph")
    assert r.json()["error"]["build_command"] == build_command(config)
    assert r.json()["error"]["project"] == config.project.name


def test_another_schema_is_unreadable(tmp_path, static, monkeypatch):
    config = make_config(tmp_path, tmp_path)
    config.storage.db_path.write_bytes(b"")

    def refuse(config):
        raise BuildError("graph schema version 1 differs from 2")

    monkeypatch.setattr(engine, "get_graph_and_meta", refuse)
    r = TestClient(create_app(config, static), base_url=BASE).get("/api/status")
    assert failure(r) == (503, "unreadable")
    assert r.json()["error"]["message"] == "graph schema version 1 differs from 2"


def test_a_file_that_is_no_database_is_unreadable(tmp_path, static):
    config = make_config(tmp_path, tmp_path)
    config.storage.db_path.write_bytes(b"not a database" * 100)
    r = TestClient(create_app(config, static), base_url=BASE).get("/api/map")
    assert failure(r) == (503, "unreadable")


def test_freshness_after_a_real_build(tmp_path, static, capsys):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "a.cs").write_text("class A {}")
    path = write_config(tmp_path, root)
    assert cli.main(["--config", str(path), "build"], {}) == 0
    client = TestClient(create_app(load_config(path, {}), static), base_url=BASE)
    assert client.get("/api/freshness").json()["is_stale"] is False
    (root / "b.cs").write_text("class B {}")
    data = client.get("/api/freshness").json()
    assert data == {"is_stale": True, "config_changed": False, "added": 1, "removed": 0, "changed": 0}


def test_the_page_and_its_script_are_served(tmp_path, static):
    # The registry of a Windows machine may call .js plain text, which `nosniff` then blocks.
    before = mimetypes.guess_type("a.js")[0]
    mimetypes.add_type("text/plain", ".js")
    try:
        client = TestClient(create_app(make_config(tmp_path, tmp_path), static), base_url=BASE)
        assert "ddocGraph" in client.get("/").text
        assert client.get("/app.js").headers["content-type"].startswith("text/javascript")
    finally:
        mimetypes.add_type(before, ".js")


def test_a_missing_build_of_the_screen_says_what_to_run(tmp_path):
    with pytest.raises(ConfigError, match="npm --prefix web run build"):
        create_app(make_config(tmp_path, tmp_path), tmp_path / "none")


def test_the_build_command_can_be_pasted(tmp_path, monkeypatch):
    folder = tmp_path / "my graphs"
    folder.mkdir()
    config = load_config(write_config(folder, tmp_path), {})
    expected = [sys.executable, "-m", "ddocgraph", "--config", str(config.config_path), "build"]
    monkeypatch.setattr(sys, "platform", "linux")
    assert shlex.split(build_command(config)) == expected
    monkeypatch.setattr(sys, "platform", "win32")
    assert build_command(config) == subprocess.list2cmdline(expected)


def test_the_browser_opens_at_the_real_port(tmp_path, static, monkeypatch, capsys):
    opened = []
    monkeypatch.setattr(serve, "STATIC", static)
    monkeypatch.setattr(serve.webbrowser, "open", opened.append)

    def interrupted(self, sockets):
        raise KeyboardInterrupt

    monkeypatch.setattr(serve.uvicorn.Server, "run", interrupted)
    config = make_config(tmp_path, tmp_path, view={"host": "127.0.0.1", "port": 0})
    assert serve.run_view(config, open_browser=True) == 0
    [url] = re.findall(r"http://127\.0\.0\.1:\d+/", capsys.readouterr().out)
    assert opened == [url] and ":0/" not in url
    assert serve.run_view(config, open_browser=False) == 0 and len(opened) == 1


@pytest.mark.skipif(sys.platform == "win32", reason="sends SIGINT")
def test_the_command_serves_until_ctrl_c(tmp_path, static):
    path = write_config(tmp_path, tmp_path, view={"host": "127.0.0.1", "port": 0})
    code = (
        "import sys; from pathlib import Path; from ddocgraph import cli; from ddocgraph.view import serve; "
        "serve.STATIC = Path(sys.argv[1]); sys.exit(cli.main(sys.argv[2:]))"
    )
    command = [sys.executable, "-c", code, str(static), "--config", str(path), "view", "--no-open"]
    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as process:
        try:
            line = process.stdout.readline()
            assert "Ctrl+C stops it" in line
            url = re.search(r"http://\S+", line)[0]
            with urllib.request.urlopen(url, timeout=10) as page:
                assert b"ddocGraph" in page.read()
            process.send_signal(signal.SIGINT)
            assert process.wait(timeout=10) == 0
            assert process.stderr.read() == ""
        finally:
            process.kill()
