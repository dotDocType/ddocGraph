"""The real exporter on a small repository. Opt-in: needs the .NET SDK and, the first time, nuget.org."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from conftest import make_config
from ddocgraph.models import SourceKind
from ddocgraph.store import open_reader, read_edges
from ddocgraph.tools import TOOLS

pytestmark = pytest.mark.skipif(
    os.environ.get("RUN_ROSLYN_E2E") != "1", reason="set RUN_ROSLYN_E2E=1 to run the .NET exporter"
)

PROJECT = """<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup><TargetFramework>net10.0</TargetFramework></PropertyGroup>
  {items}
</Project>
"""
SOLUTION = """Microsoft Visual Studio Solution File, Format Version 12.00
Project("{9A19103F-16F7-4668-BE54-9A1E7A4F7556}") = "Domain", "Domain\\Domain.csproj", "{11111111-1111-1111-1111-111111111111}"
EndProject
Project("{9A19103F-16F7-4668-BE54-9A1E7A4F7556}") = "Web", "Web\\Web.csproj", "{22222222-2222-2222-2222-222222222222}"
EndProject
Global
EndGlobal
"""
FILES = {
    "App.sln": SOLUTION,
    "Domain/Domain.csproj": PROJECT.format(
        items='<ItemGroup><Compile Remove="Old/**" /></ItemGroup>'
    ),
    "Domain/IOrderService.cs": "namespace App.Domain;\n\npublic interface IOrderService\n{\n    void Save();\n}\n",
    "Domain/OrderService.cs": "namespace App.Domain;\n\npublic class OrderService : IOrderService\n{\n    public void Save() { }\n}\n",
    "Domain/Old/Removed.cs": "namespace App.Domain;\n\npublic class Removed { }\n",
    "Web/Web.csproj": PROJECT.format(
        items='<ItemGroup><ProjectReference Include="../Domain/Domain.csproj" />'
        '<FrameworkReference Include="Microsoft.AspNetCore.App" /></ItemGroup>'
    ),
    "Web/Startup.cs": """using App.Domain;
using Microsoft.Extensions.DependencyInjection;

namespace App.Web;

public static class Startup
{
    public static void Add(IServiceCollection services) =>
        services.AddScoped<IOrderService>(_ => new OrderService());
}
""",
    "Web/OrdersController.cs": """using App.Domain;

namespace App.Web;

public class OrdersController
{
    private readonly IOrderService _orders;

    public OrdersController(IOrderService orders) => _orders = orders;

    public void Post() => _orders.Save();
}
""",
}


def _files(root: Path) -> set[str]:
    return {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}


async def test_build_resolves_references_with_the_compiler(tmp_path):
    root = tmp_path / "repo"
    for rel, content in FILES.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8", newline="\n")
    config = make_config(
        tmp_path,
        root,
        scan={
            "include": ["**/*.cs", "**/*.csproj", "**/*.sln"],
            "exclude": ["**/bin/**", "**/obj/**"],
            "test_globs": [],
            "respect_gitignore": False,
        },
        extractors={"enabled": ["files", "dotnet_projects", "roslyn", "csharp_refs"]},
        dotnet={"solutions": ["App.sln"], "namespace_prefixes": ["App"]},
        roslyn={"timeout_seconds": 600},
    )
    before = _files(root)

    report = await TOOLS["graph_build"](config)

    assert report["status"] == "ok", report["error"]
    with open_reader(config.storage.db_path) as conn:
        edges = {(e.source_id, e.target_id, e.source_kind) for e in read_edges(conn)}
        metadata = dict(conn.execute("SELECT id, metadata FROM nodes"))
    contract = "file:Domain/IOrderService.cs"
    controller = "file:Web/OrdersController.cs"
    assert ("file:Domain/OrderService.cs", contract, SourceKind.ROSLYN_INHERIT) in edges
    assert (controller, contract, SourceKind.ROSLYN_DI) in edges
    assert (controller, contract, SourceKind.ROSLYN_REF) in edges
    assert json.loads(metadata["file:Domain/Old/Removed.cs"])["compiled"] is False

    uses = await TOOLS["graph_uses"](config, symbol="OrderService.Save")
    assert uses["counts"]["uses"] == 1, uses
    [used] = uses["uses"]
    assert used["file"] == "Web/OrdersController.cs"
    [at] = used["at"]
    assert (at["line"], at["in"]) == (11, "OrdersController.Post")
    assert "IOrderService.Save" in at["via"]
    assert uses["registrations"] == [
        {
            "service": "App.Domain.IOrderService",
            "implementation": "App.Domain.OrderService",
            "lifetime": "scoped",
            "file": "Web/Startup.cs",
            "line": 9,
        }
    ]

    check = await TOOLS["graph_check"](config)
    assert check["is_stale"] is False, check

    after = _files(root)
    assert before <= after
    assert all(rel.split("/")[1:2] in (["bin"], ["obj"]) for rel in after - before), after - before
