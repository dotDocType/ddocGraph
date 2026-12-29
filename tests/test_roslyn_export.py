import asyncio
import contextlib
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import make_config

from ddocgraph import roslyn_export
from ddocgraph.errors import BuildError
from ddocgraph.extractors import REGISTRY
from ddocgraph.extractors.base import ExtractionResult
from ddocgraph.pipeline import run_build
from ddocgraph.roslyn_export import (
    Contract,
    ProjectResult,
    Registration,
    RoslynExport,
    Symbol,
    Unresolved,
    Use,
    exporter_command,
    parse_export,
    run_exporter,
)
from ddocgraph.tools.build import graph_build

REQUEST = {
    "root": "/repo",
    "solutions": [],
    "projects": ["Módulo A/A.csproj"],
    "files": ["Módulo A/Pedido Ação.cs"],
}
EXPORTER_DIR = Path(__file__).resolve().parents[1] / "dotnet" / "DdocGraph.Roslyn"

FILE = "Módulo A/Pedido Ação.cs"
PROJECT = "Módulo A/A.csproj"
RECORDS = [
    {"t": "project", "path": PROJECT, "loaded": True, "restored": False,
     "resolved": 7, "unresolved": 2},
    {"t": "file", "path": FILE},
    {"t": "symbol", "id": "M:App.Pedido.Salvar", "project": PROJECT, "name": "Salvar",
     "qualified": "App.Pedido.Salvar", "display": "App.Pedido.Salvar()", "kind": "method",
     "file": FILE, "line": 3},
    {"t": "contract", "member": "M:App.Pedido.Salvar", "member_project": PROJECT,
     "base": "M:App.IPedido.Salvar", "base_project": "B/B.csproj"},
    {"t": "use", "symbol": "T:App.Pedido", "project": PROJECT, "file": FILE, "line": 9,
     "by": None, "form": "ref"},
    {"t": "unresolved", "name": "Ausente", "file": FILE, "line": 4},
    {"t": "registration", "service": "App.IPedido", "service_id": "T:App.IPedido", "service_project": "B/B.csproj",
     "implementation": None, "implementation_id": None, "implementation_project": None,
     "lifetime": "scoped", "key": None, "file": FILE, "line": 8},
    {"t": "count", "key": "packages_missing", "count": 6, "samples": ["A", "B"]},
]  # fmt: skip
SYMBOL = RECORDS[2]


def jsonl(*records, end=True) -> str:
    lines = [json.dumps(record, ensure_ascii=False) for record in records]
    if end:
        lines.append(json.dumps({"t": "end", "records": len(records)}))
    return "".join(f"{line}\n" for line in lines)


def export_file(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "export.jsonl"
    path.write_text(text, encoding="utf-8", newline="\n")
    return path


def test_one_record_of_each_type_is_parsed(tmp_path):
    assert parse_export(export_file(tmp_path, jsonl(*RECORDS))) == RoslynExport(
        projects=[ProjectResult(PROJECT, True, False, 7, 2)],
        files={FILE},
        symbols=[
            Symbol("M:App.Pedido.Salvar", PROJECT, "Salvar", "App.Pedido.Salvar",
                   "App.Pedido.Salvar()", "method", FILE, 3)
        ],  # fmt: skip
        contracts=[
            Contract("M:App.Pedido.Salvar", PROJECT, "M:App.IPedido.Salvar", "B/B.csproj")
        ],
        uses=[Use("T:App.Pedido", PROJECT, FILE, 9, None, "ref")],
        unresolved=[Unresolved("Ausente", FILE, 4)],
        registrations=[
            Registration(
                "App.IPedido", "T:App.IPedido", "B/B.csproj", None, None, None, "scoped", None, FILE, 8
            )
        ],
        counters={"packages_missing": 6},
        samples={"packages_missing": ["A", "B"]},
    )


@pytest.mark.parametrize(
    "text,message",
    [
        (jsonl(*RECORDS, end=False), r"no 'end' record"),
        (jsonl(end=False), r"no 'end' record"),
        (jsonl(SYMBOL, end=False) + '{"t": "end", "records": 2}\n', r"line 2: .*records"),
        (jsonl(SYMBOL) + jsonl(SYMBOL, end=False), r"line 3: .*after 'end'"),
        (jsonl(SYMBOL, end=False) + '{"t": "symbol", "id', r"line 2"),
        (jsonl(SYMBOL, end=False) + "\n", r"line 2"),
        (jsonl(SYMBOL, {"t": "mystery"}), r"line 2: .*mystery"),
        (jsonl(SYMBOL, {"path": FILE}), r"line 2"),
        (jsonl(SYMBOL, [1]), r"line 2"),
        (jsonl(SYMBOL, {**SYMBOL, "extra": 1}), r"line 2: .*extra"),
        (jsonl(SYMBOL, {"t": "file"}), r"line 2: .*path"),
        (jsonl(SYMBOL, {**SYMBOL, "line": "3"}), r"line 2: .*'line'"),
        (jsonl(SYMBOL, {**SYMBOL, "line": True}), r"line 2: .*'line'"),
        (jsonl(SYMBOL, {**RECORDS[0], "resolved": 1.5}), r"line 2: .*'resolved'"),
    ],
    ids=[
        "no end", "empty", "wrong records", "after end", "broken line", "blank line",
        "unknown t", "no t", "not an object", "extra field", "missing field",
        "string for int", "bool for int", "float for int",
    ],  # fmt: skip
)
def test_a_bad_export_is_a_build_error(tmp_path, text, message):
    with pytest.raises(BuildError, match=message):
        parse_export(export_file(tmp_path, text))


def test_bytes_that_are_not_utf8_name_their_line(tmp_path):
    path = export_file(tmp_path, jsonl(SYMBOL, end=False))
    path.write_bytes(path.read_bytes() + b"\xff\n")
    with pytest.raises(BuildError, match="line 2"):
        parse_export(path)


USE = RECORDS[4]
COUNT = RECORDS[6]
BY_TYPE = {record["t"]: record for record in RECORDS}


@pytest.mark.parametrize(
    "kind,field,value",
    [
        ("file", "path", 5),
        ("file", "path", None),
        ("symbol", "id", None),
        ("symbol", "file", [FILE]),
        ("project", "loaded", "false"),
        ("project", "restored", 0),
        ("count", "samples", None),
        ("count", "samples", "abc"),
        ("count", "samples", ["A", 1]),
        ("use", "by", 7),
        ("use", "form", None),
    ],
)
def test_a_field_of_the_wrong_type_is_a_build_error(tmp_path, kind, field, value):
    text = jsonl(SYMBOL, {**BY_TYPE[kind], field: value})
    with pytest.raises(BuildError, match=rf"line 2: '{field}' must be"):
        parse_export(export_file(tmp_path, text))


def test_a_string_is_accepted_where_null_is_too(tmp_path):
    export = parse_export(export_file(tmp_path, jsonl({**USE, "by": "Pedido.Salvar"})))
    assert export.uses[0].by == "Pedido.Salvar"


def test_exporter_command_runs_the_project_of_the_checkout(monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda name: f"/somewhere/{name}")
    request = Path("request.json").resolve()
    assert exporter_command(request) == [
        "dotnet", "run", "--project", str(EXPORTER_DIR), "-c", "Release",
        "--no-launch-profile", "--property:UseSharedCompilation=false", "--", str(request),
    ]  # fmt: skip


def test_missing_checkout_is_explained(monkeypatch, tmp_path):
    monkeypatch.setattr(shutil, "which", lambda name: name)
    monkeypatch.setattr(roslyn_export, "EXPORTER_DIR", tmp_path / "absent")
    with pytest.raises(BuildError, match="checkout"):
        exporter_command(tmp_path / "request.json")


def test_missing_dotnet_is_explained(monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda name: None)
    with pytest.raises(BuildError, match=r"dotnet.*PATH"):
        run_exporter(REQUEST, 5, None)


def fake_exporter(monkeypatch, script: str, *args: str) -> None:
    """Run `script` in Python instead of the exporter; argv[1] is the request path."""
    monkeypatch.setattr(
        roslyn_export,
        "exporter_command",
        lambda request: [sys.executable, "-c", script, str(request), *args],
    )


# Reports what it was given as `file` records, and copies the request file to argv[2].
ECHO = """
import json, os, shutil, sys
shutil.copyfile(sys.argv[1], sys.argv[2])
with open(sys.argv[1], encoding="utf-8") as f:
    request = json.load(f)
seen = [os.getcwd(), os.environ["MSBUILDDISABLENODEREUSE"]]
with open(request["output"], "w", encoding="utf-8") as f:
    for path in seen:
        f.write(json.dumps({"t": "file", "path": path}) + "\\n")
    f.write(json.dumps({"t": "end", "records": len(seen)}) + "\\n")
print("noise on stdout")
"""


def test_run_passes_the_request_and_reads_the_output(monkeypatch, tmp_path):
    copy = tmp_path / "request-copy.json"
    fake_exporter(monkeypatch, ECHO, str(copy))
    request = dict(REQUEST)
    export = run_exporter(request, 30, None)
    assert request == REQUEST
    assert "1" in export.files
    text = copy.read_text(encoding="utf-8")
    assert FILE in text  # accents are not escaped
    sent = json.loads(text)
    output = Path(sent.pop("output"))
    assert sent == REQUEST
    assert output.is_absolute() and not output.parent.exists()


def test_exporter_does_not_run_in_the_analysed_repository(monkeypatch, tmp_path):
    fake_exporter(monkeypatch, ECHO, str(tmp_path / "request-copy.json"))
    monkeypatch.chdir(tmp_path)
    export = run_exporter({**REQUEST, "root": str(tmp_path)}, 30, None)
    (cwd,) = export.files - {"1"}
    assert Path(cwd).resolve() == EXPORTER_DIR


# Copies its environment to argv[2] and exports nothing.
DUMP_ENVIRONMENT = """
import json, os, sys
with open(sys.argv[2], "w", encoding="utf-8") as f:
    json.dump(dict(os.environ), f)
with open(sys.argv[1], encoding="utf-8") as f:
    output = json.load(f)["output"]
with open(output, "w", encoding="utf-8") as f:
    f.write('{"t": "end", "records": 0}\\n')
"""


def test_exporter_gets_only_the_variables_dotnet_needs(monkeypatch, tmp_path):
    needed = {
        "DOTNET_CLI_TELEMETRY_OPTOUT": "1",
        "NUGET_PACKAGES": "/packages",
        "LC_ALL": "C",
        "https_proxy": "http://proxy.example",
    }
    private = {
        "GITHUB_TOKEN": "secret",
        "NUGET_API_KEY": "secret",
        "NuGetPackageSourceCredentials_Private": "secret",
        "DDOCGRAPH_CONFIG": "secret",
    }
    for name, value in (needed | private).items():
        monkeypatch.setenv(name, value)
    dump = tmp_path / "environment.json"
    fake_exporter(monkeypatch, DUMP_ENVIRONMENT, str(dump))

    run_exporter(REQUEST, 30, None)

    # Windows reports names in upper case.
    seen = {
        name.upper(): value for name, value in json.loads(dump.read_text(encoding="utf-8")).items()
    }
    assert "secret" not in seen.values()
    assert {name: seen.get(name.upper()) for name in needed} == needed
    assert seen["PATH"] == os.environ["PATH"]


def test_failure_reports_the_last_lines(monkeypatch):
    fake_exporter(
        monkeypatch,
        "import sys\n"
        "for i in range(1, 50): print(f'line-{i:02}', flush=True)\n"
        "print('the reason', file=sys.stderr)\n"
        "sys.exit(3)",
    )
    with pytest.raises(BuildError) as exc:
        run_exporter(REQUEST, 30, None)
    message = str(exc.value)
    assert "exit code 3" in message
    assert message.splitlines()[1:] == [f"line-{i:02}" for i in range(31, 50)] + ["the reason"]


def test_missing_output_after_success_is_a_build_error(monkeypatch):
    fake_exporter(monkeypatch, "pass")
    with pytest.raises(BuildError, match="no output"):
        run_exporter(REQUEST, 30, None)


# The child starts a grandchild; each writes its pid and sleeps.
SLEEPER = """
import os, pathlib, sys, time
pathlib.Path(sys.argv[1]).write_text(str(os.getpid()), encoding="ascii")
time.sleep(60)
"""
PARENT = f"""
import os, pathlib, subprocess, sys, time
print("building the exporter", flush=True)
pathlib.Path(sys.argv[3]).write_text(str(os.getpid()), encoding="ascii")
subprocess.Popen([sys.executable, "-c", {SLEEPER!r}, sys.argv[2]])
time.sleep(60)
"""


def read_pid(path: Path) -> int | None:
    text = path.read_text(encoding="ascii") if path.exists() else ""
    return int(text) if text else None


def is_running(pid: int) -> bool:
    if os.name == "nt":  # os.kill(pid, 0) sends Ctrl+C on Windows
        import ctypes

        synchronize, wait_timeout = 0x00100000, 0x102
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(synchronize, False, pid)
        if not handle:
            return False
        try:
            return kernel32.WaitForSingleObject(handle, 0) == wait_timeout
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    try:  # on Linux a killed process stays a zombie until something reaps it
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="ascii", errors="replace")
    except FileNotFoundError:
        return True
    return stat.rsplit(")", 1)[1].split()[0] != "Z"


def written_pid(path: Path) -> int:
    pid = read_pid(path)
    assert pid is not None, f"{path.name} was not written: the process did not start in time"
    return pid


def kill_leftovers(*pid_files: Path) -> None:
    for pid in filter(None, map(read_pid, pid_files)):
        if is_running(pid):
            with contextlib.suppress(OSError):
                os.kill(pid, signal.SIGTERM)


def gone_within(pid: int, seconds: float) -> bool:
    deadline = time.monotonic() + seconds
    while is_running(pid):
        if time.monotonic() > deadline:
            return False
        time.sleep(0.05)
    return True


# Seconds for the fake exporter and its child to start on a slow, loaded machine.
START_SECONDS = 30
TIMEOUT_SECONDS = 10


@pytest.fixture
def process_tree(monkeypatch, tmp_path):
    """A fake exporter with a grandchild; yields the grandchild's pid file."""
    grandchild, child = tmp_path / "grandchild.pid", tmp_path / "child.pid"
    fake_exporter(monkeypatch, PARENT, str(grandchild), str(child))
    yield grandchild
    kill_leftovers(child, grandchild)


def test_timeout_stops_the_whole_process_tree(process_tree):
    with pytest.raises(BuildError, match=r"roslyn\.timeout_seconds") as exc:
        run_exporter(REQUEST, TIMEOUT_SECONDS, None)
    assert "building the exporter" in str(exc.value)
    assert gone_within(written_pid(process_tree), 5)


def test_interrupt_stops_the_whole_process_tree(process_tree, monkeypatch):
    real_wait = subprocess.Popen.wait

    def interrupted(self, timeout=None):
        if timeout is None:  # the wait that follows the kill
            return real_wait(self)
        deadline = time.monotonic() + START_SECONDS
        while read_pid(process_tree) is None and time.monotonic() < deadline:
            time.sleep(0.05)
        raise KeyboardInterrupt

    monkeypatch.setattr(subprocess.Popen, "wait", interrupted)
    with pytest.raises(KeyboardInterrupt):
        run_exporter(REQUEST, 60, None)
    assert gone_within(written_pid(process_tree), 5)


def test_a_failed_taskkill_still_stops_the_process(monkeypatch):
    process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(20)"])
    monkeypatch.setattr(roslyn_export, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: None)
    started = time.monotonic()
    roslyn_export._stop_tree(process)
    assert time.monotonic() - started < 10


def built_project(tmp_path: Path) -> tuple[dict, bytes]:
    """A repository with a live graph; returns the sections that enable roslyn and the graph."""
    root = tmp_path / "repo"
    root.mkdir()
    (root / "a.cs").write_text("class A {}", encoding="utf-8")
    config = make_config(tmp_path, root)
    assert run_build(config).status == "ok"
    sections = {
        "extractors": {"enabled": ["files", "roslyn"]},
        "dotnet": {"solutions": [], "namespace_prefixes": []},
        "roslyn": {"timeout_seconds": 60},
    }
    return sections, config.storage.db_path.read_bytes()


def extract_with_exporter(ctx) -> ExtractionResult:
    run_exporter(REQUEST, ctx.config.roslyn.timeout_seconds, ctx.cancelled)
    return ExtractionResult()


def test_cancelling_graph_build_stops_the_exporter(process_tree, monkeypatch, tmp_path):
    monkeypatch.setitem(REGISTRY, "roslyn", extract_with_exporter)
    sections, live = built_project(tmp_path)
    config = make_config(tmp_path, tmp_path / "repo", **sections)

    async def cancel_once_started():
        task = asyncio.create_task(graph_build(config, embed=False))
        deadline = time.monotonic() + START_SECONDS
        while read_pid(process_tree) is None and time.monotonic() < deadline:
            await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        return time.monotonic()

    cancelled_at = asyncio.run(cancel_once_started())  # returns once the build thread has ended
    assert time.monotonic() - cancelled_at < 10
    assert gone_within(written_pid(process_tree), 5)
    assert config.storage.db_path.read_bytes() == live


# `ddocgraph build` with the fake exporter: argv is the config, the exporter and the two pid files.
BUILD = """
import asyncio, signal, sys
from pathlib import Path

from ddocgraph import roslyn_export
from ddocgraph.config import load_config
from ddocgraph.extractors import REGISTRY
from ddocgraph.extractors.base import ExtractionResult
from ddocgraph.tools.build import graph_build

config_path, script, grandchild, child = sys.argv[1:]
signal.signal(signal.SIGINT, signal.default_int_handler)  # a shell may have left it ignored
roslyn_export.exporter_command = lambda request: [
    sys.executable, "-c", script, str(request), grandchild, child]


def extract(ctx):
    roslyn_export.run_exporter({}, ctx.config.roslyn.timeout_seconds, ctx.cancelled)
    return ExtractionResult()


REGISTRY["roslyn"] = extract
asyncio.run(graph_build(load_config(Path(config_path), {}), embed=False))
"""


@pytest.mark.skipif(os.name == "nt", reason="Windows cannot send SIGINT to one child process")
def test_ctrl_c_on_a_build_stops_the_exporter(tmp_path):
    sections, live = built_project(tmp_path)
    config = make_config(tmp_path, tmp_path / "repo", **sections)
    grandchild, child = tmp_path / "grandchild.pid", tmp_path / "child.pid"
    build = subprocess.Popen(
        [sys.executable, "-c", BUILD,
         str(config.config_path), PARENT, str(grandchild), str(child)],
        stderr=subprocess.PIPE,
    )  # fmt: skip
    try:
        deadline = time.monotonic() + START_SECONDS
        while read_pid(grandchild) is None and time.monotonic() < deadline:
            assert build.poll() is None, build.stderr.read().decode(errors="replace")
            time.sleep(0.05)
        written_pid(grandchild)
        build.send_signal(signal.SIGINT)
        _, errors = build.communicate(timeout=10)
        assert b"KeyboardInterrupt" in errors
        assert gone_within(written_pid(child), 5)
        assert gone_within(written_pid(grandchild), 5)
        assert config.storage.db_path.read_bytes() == live
    finally:
        if build.poll() is None:
            build.kill()
            build.communicate()
        kill_leftovers(child, grandchild)
