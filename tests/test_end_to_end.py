"""The whole stack on the fixtures, several processes on one database, and suite hermeticity."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from conftest import write_config
from ddocgraph.config import Config, load_config
from ddocgraph.extractors import REGISTRY
from ddocgraph.models import SourceKind
from ddocgraph.store import open_reader, read_edges
from ddocgraph.tools import TOOLS

TESTS = Path(__file__).parent
FIXTURES = TESTS / "fixtures"
TIMEOUT = 60  # seconds, per subprocess and per wait

# Files the shared fixtures lack: routes, dispatch, a handler, inheritance, injection and a DbSet.
EXTRA_FILES = {
    "backend/App.Domain/IOrderRepository.cs": """
namespace App.Domain { public interface IOrderRepository {} }
""",
    "backend/App.Domain/SpecialOrder.cs": """
namespace App.Domain { public class SpecialOrder : Order {} }
""",
    "backend/App.Web/Services/OrderService.cs": """
using App.Domain;

namespace App.Web.Services;

public class OrderService
{
    public OrderService(IOrderRepository repository) {}

    public Order Find() => null;
}
""",
    "backend/App.Web/Services/Resender.cs": """
namespace App.Web.Services;

public class Resender
{
    public async Task Resend()
    {
        await _bus.SendCommandAsync(new AddOrderCommand());
    }
}
""",
    "backend/App.Web/Controllers/OrdersController.cs": """
namespace App.Web.Controllers;

[Route("api/orders")]
[Authorize]
public class OrdersController : ControllerBase
{
    [HttpPost]
    public async Task Add()
    {
        await _bus.SendCommandAsync(new AddOrderCommand());
    }
}
""",
    "backend/App.Web/Handlers/AddOrderHandler.cs": """
namespace App.Web.Handlers;

public class AddOrderHandler
{
    public Task Handle(AddOrderCommand command) => null;
}
""",
    "ef6/Entities/Registro.cs": """
namespace Demo.Entities;

public class Registro { public int Id { get; set; } }
""",
    "ef6/DemoContext.cs": """
using Demo.Entities;

namespace Demo;

public class DemoContext
{
    public DbSet<Registro> Registros { get; set; }
}
""",
    "docs/orders.md": "# Orders\n",
}

BACKEND_SECTIONS = {
    "scan": {
        "include": ["**/*.cs", "**/*.csproj", "**/*.sln", "**/*.md"],
        "exclude": ["**/bin/**"],
        "test_globs": ["backend/App.Tests/**"],
        "respect_gitignore": False,
    },
    "extractors": {"enabled": [name for name in REGISTRY if name not in ("js_imports", "roslyn")]},
    "dotnet": {"solutions": ["backend/App.sln"], "namespace_prefixes": ["App", "Demo"]},
    "routes": {"controller_globs": ["**/*Controller.cs"], "auth_attributes": ["Authorize"]},
    "messaging": {
        "dispatch_methods": ["SendCommandAsync"],
        "message_suffixes": ["Command"],
        "handler_methods": ["Handle"],
        "handler_interfaces": ["IAsyncHandler"],
    },
    "db": {
        "dialect": "tsql",
        "default_schema": "dbo",
        "ef6": {
            "config_base_types": ["EntityTypeConfiguration"],
            "pluralize": False,
            "schema_attributes": [],
        },
        "raw_sql": {"call_methods": ["QueryAsync", "ExecuteAsync"], "exclude": []},
    },
    # Two commits must share a pair, so the initial commit of everything links nothing.
    "git": {"log_depth": 10, "cochange_threshold": 2},
}

_CONTROLLER = "file:backend/App.Web/Controllers/OrdersController.cs"
_HANDLER = "file:backend/App.Web/Handlers/AddOrderHandler.cs"
_SERVICE = "file:backend/App.Web/Services/OrderService.cs"

EXPECTED_BACKEND_EDGES = {
    SourceKind.CSPROJ: (
        "project:backend/App.Web/App.Web.csproj",
        "project:backend/App.Domain/App.Domain.csproj",
    ),
    SourceKind.CS_USING: (_SERVICE, "file:backend/App.Domain/Order.cs"),
    SourceKind.CS_INHERIT: (
        "file:backend/App.Domain/SpecialOrder.cs",
        "file:backend/App.Domain/Order.cs",
    ),
    SourceKind.CS_DI: (_SERVICE, "file:backend/App.Domain/IOrderRepository.cs"),
    SourceKind.ROUTE_DISPATCH: (_CONTROLLER, _HANDLER),
    SourceKind.MESSAGE_DISPATCH: ("file:backend/App.Web/Services/Resender.cs", _HANDLER),
    SourceKind.EF6_CONFIG: ("file:ef6/Entities/Role.cs", "table:dbo.role"),
    SourceKind.EF6_CONVENTION: ("file:ef6/Entities/Registro.cs", "table:dbo.registro"),
    SourceKind.EF6_JOIN: ("file:ef6/Entities/Account.cs", "table:dbo.accountrole"),
    SourceKind.RAW_SQL: ("file:sql/SelectJoin.cs", "table:dbo.pedido"),
    SourceKind.GIT_COCHANGE: ("file:README.md", "file:docs/orders.md"),
}


def _write(root: Path, rel: str, content: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8", newline="\n")


def _git(root: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
        cwd=root,
        check=True,
        capture_output=True,
        timeout=TIMEOUT,
    )


@pytest.fixture
def isolated_git(monkeypatch):
    """Keep the developer's git config and repository variables out of the test."""
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_CEILING_DIRECTORIES"):
        monkeypatch.delenv(name, raising=False)


def _backend_repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    shutil.copytree(FIXTURES / "dotnet_small", root)
    shutil.copytree(FIXTURES / "ef6_small", root / "ef6")
    shutil.copytree(FIXTURES / "sql_cases", root / "sql")
    for rel, content in EXTRA_FILES.items():
        _write(root, rel, content)
    _git(root, "init")
    _git(root, "add", "-A")
    _git(root, "commit", "-m", "initial")
    _write(root, "README.md", "# Demo\n\nOrders.\n")
    _write(root, "docs/orders.md", "# Orders\n\nMore.\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-m", "orders")
    return root


async def _build(config: Config) -> set[tuple[str, str, SourceKind]]:
    report = await TOOLS["graph_build"](config)
    assert report["status"] == "ok", report["error"]
    with open_reader(config.storage.db_path) as conn:
        return {(e.source_id, e.target_id, e.source_kind) for e in read_edges(conn)}


async def _call_every_tool(config: Config, tmp_path: Path, changed: str, source: str, target: str):
    snapshot = str(tmp_path / "snapshot.json")
    arguments = {
        "graph_search": {"query": "orders"},
        "graph_impact": {"changed_files": [changed]},
        "graph_path": {"source_path": source, "target_path": target},
        "graph_snapshot": {"output_path": snapshot},
        "graph_diff": {"base_snapshot_path": snapshot},
        "graph_export": {"format": "mermaid", "output_path": str(tmp_path / "graph.mmd")},
        "graph_uses": {"symbol": "OrderService"},
    }
    for name, tool in TOOLS.items():
        result = await tool(config, **arguments.get(name, {}))
        if name == "graph_search":  # no [embedding] section: disabled by design
            assert result["error"].startswith("graph_search is disabled"), result
        elif name == "graph_uses":  # these fixtures do not enable the extractor
            assert result["error"].startswith("the roslyn extractor is not enabled"), result
        else:
            assert not result.get("error"), (name, result["error"])
            assert result.get("status") != "failed", (name, result)


async def test_full_stack_on_dotnet_fixture(tmp_path, isolated_git):
    root = _backend_repo(tmp_path)
    config = load_config(write_config(tmp_path, root, **BACKEND_SECTIONS), {})
    edges = await _build(config)

    roslyn = {SourceKind.ROSLYN_INHERIT, SourceKind.ROSLYN_DI, SourceKind.ROSLYN_REF}
    assert set(EXPECTED_BACKEND_EDGES) == set(SourceKind) - {SourceKind.JS_IMPORT} - roslyn
    for kind, (source, target) in EXPECTED_BACKEND_EDGES.items():
        assert (source, target, kind) in edges, kind

    await _call_every_tool(
        config,
        tmp_path,
        changed="backend/App.Domain/Order.cs",
        source=_CONTROLLER.removeprefix("file:"),
        target=_HANDLER.removeprefix("file:"),
    )


async def test_full_stack_on_js_fixture(tmp_path):
    root = tmp_path / "repo"
    shutil.copytree(FIXTURES / "js_small", root)
    config = load_config(
        write_config(
            tmp_path,
            root,
            scan={
                "include": ["**/*.js", "**/*.jsx", "**/*.json"],
                "exclude": [],
                "test_globs": ["**/*.test.js"],
                "respect_gitignore": False,
            },
            extractors={"enabled": ["files", "js_imports"]},
            js={
                "projects": ["."],
                "module_dirs": [],
                "extensions": [".js", ".jsx"],
                "module_ref_calls": ["jest.mock"],
            },
        ),
        {},
    )
    edges = await _build(config)

    for source, target in (
        ("src/components/App.jsx", "src/services/index.js"),
        ("src/services/orders.js", "src/utilities/request/http_client.js"),
    ):
        assert (f"file:{source}", f"file:{target}", SourceKind.JS_IMPORT) in edges

    await _call_every_tool(
        config,
        tmp_path,
        changed="src/utilities/request/http_client.js",
        source="src/components/App.jsx",
        target="src/services/orders.js",
    )


def test_two_processes_read_while_third_builds(tmp_path):
    root = tmp_path / "repo"
    shutil.copytree(FIXTURES / "dotnet_small", root)
    config_path = write_config(tmp_path, root)
    db_path = load_config(config_path, {}).storage.db_path
    building = db_path.with_name(db_path.name + ".building")
    env = {k: v for k, v in os.environ.items() if not k.startswith("DDOCGRAPH_")}

    def command(name: str) -> list[str]:
        return [sys.executable, "-m", "ddocgraph", "--config", str(config_path), name]

    def run(name: str) -> dict:
        done = subprocess.run(
            command(name), env=env, capture_output=True, encoding="utf-8", timeout=TIMEOUT
        )
        assert done.returncode == 0, done.stderr
        return json.loads(done.stdout)

    run("build")
    first = run("stats")
    _write(root, "backend/App.Domain/Invoice.cs", "namespace App.Domain { public class Invoice {} }\n")

    build_started = threading.Event()
    build_exited = threading.Event()
    build = None
    outputs: list[list[dict]] = [[], []]
    during_build = [0, 0]

    def read_loop(reader: int) -> None:
        last = False
        while not last:
            last = build_exited.is_set()  # one more run after the build has exited
            began_in_build = build_started.is_set()
            outputs[reader].append(run("stats"))
            if began_in_build and build.poll() is None:
                during_build[reader] += 1

    with ThreadPoolExecutor(max_workers=2) as pool:
        try:
            readers = [pool.submit(read_loop, n) for n in range(2)]
            # A shared lock held here keeps the build from swapping, so it cannot finish
            # before both readers have run next to it.
            with open_reader(db_path):
                build = subprocess.Popen(
                    command("build"),
                    env=env,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    encoding="utf-8",
                )
                deadline = time.monotonic() + TIMEOUT
                while min(during_build) < 2 and not any(r.done() for r in readers):
                    assert build.poll() is None, build.communicate()
                    assert time.monotonic() < deadline, f"readers made no progress: {during_build}"
                    if building.exists():
                        build_started.set()
                    time.sleep(0.05)
            stdout, stderr = build.communicate(timeout=TIMEOUT)
        finally:
            if build is not None and build.poll() is None:
                build.kill()
                build.communicate()
            build_exited.set()
        for reader in readers:
            reader.result()

    assert build.returncode == 0, stderr
    assert json.loads(stdout)["status"] == "ok"
    second = run("stats")
    assert second["total_nodes"] == first["total_nodes"] + 1
    assert second["meta"]["build_id"] == json.loads(stdout)["build_id"]
    for reader in range(2):
        assert during_build[reader] >= 2
        assert all(out in (first, second) for out in outputs[reader])
        assert first in outputs[reader]
        assert outputs[reader][-1] == second


def _hermeticity_offences(source: str) -> list[str]:
    """Personal absolute paths, and reads of this tool's variables from the real environment."""
    # Split literals, so that this module does not match its own patterns.
    personal = "/(?:Us" + r"ers|Vol" + r"umes)/\w"
    name = r"""(?:["']DDOC""" + r"""GRAPH_|(?:\w+\.)*ENV_(?:CONFIG|DB_PATH|EMBEDDING_URL)\b)"""
    whole = r"\b(?:load_config|create_server)\([^()]*(?:\([^()]*\)[^()]*)*\benviron\s*\)"
    read = r"(?:\benviron(?:\.(?:get|pop|setdefault))?\s*[\[(]|\bgetenv\s*\()\s*" + name
    membership = name + r"""\w*["']?\s+(?:not\s+)?in\s+(?:os\.)?environ\b"""
    return [m.group() for m in re.finditer("|".join((personal, read, membership, whole)), source)]


def test_suite_is_hermetic():
    prefix = "DDOC" + "GRAPH_"
    for offending in (
        f'os.environ["{prefix}CONFIG"]',
        f"os.environ.get('{prefix}DB_PATH')",
        f'os.getenv(\n    "{prefix}DB_PATH")',
        "environ[" + "ENV_DB_PATH]",
        "os.environ[" + "ENV_CONFIG]",
        "os.environ.get(" + "config.ENV_DB_PATH)",
        "load_config" + "(Path(p), os.environ)",
        "create_server" + "(os.environ)",
        f'"{prefix}CONFIG" in os.environ',
        'Path("/Vol' + 'umes/x/repo")',
        'Path("/Us' + 'ers/x/repo")',
    ):
        assert _hermeticity_offences(offending), offending
    assert not _hermeticity_offences(f'monkeypatch.delenv("{prefix}CONFIG", raising=False)')
    assert not _hermeticity_offences(f'load_config(path, {{"{prefix}DB_PATH": "x"}})')

    modules = sorted(TESTS.rglob("*.py"))
    assert {Path(__file__).name, "conftest.py"} <= {m.name for m in modules}
    found = {
        module.relative_to(TESTS).as_posix(): offences
        for module in modules
        if (offences := _hermeticity_offences(module.read_text(encoding="utf-8-sig")))
    }
    assert not found
