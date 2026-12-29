from conftest import make_config
from ddocgraph.context import BuildContext
from ddocgraph.extractors.base import ExtractionResult
from ddocgraph.extractors.files import extract
from ddocgraph.inventory import assign_modules, walk
from ddocgraph.models import NodeType


def _ctx(tmp_path, root, **scan):
    base = {"include": ["**/*"], "exclude": [], "test_globs": ["tests/**"], "respect_gitignore": False}
    base.update(scan)
    config = make_config(tmp_path, root, scan=base)
    return BuildContext(config, assign_modules(walk(config, ExtractionResult()), {}))


def test_bom_and_invalid_bytes_do_not_raise(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "a.cs").write_bytes(b"\xef\xbb\xbfclass A {} \xff end")
    ctx = _ctx(tmp_path, root)
    text = ctx.text("a.cs")
    assert "﻿" not in text
    assert text.startswith("class A")
    assert ctx.text("a.cs") is text
    result = extract(ctx)
    assert [n.id for n in result.nodes] == ["file:a.cs"]


def test_node_types_summary_and_metadata(tmp_path):
    root = tmp_path / "repo"
    (root / "tests").mkdir(parents=True)
    (root / "src").mkdir()
    (root / "src" / "A.cs").write_text("x")
    (root / "README.md").write_text("hello\n\n   world " + "z" * 500)
    (root / "app.json").write_text("{}")
    (root / "tests" / "AT.cs").write_text("x")
    ctx = _ctx(tmp_path, root)
    nodes = {n.path: n for n in extract(ctx).nodes}
    assert nodes["src/A.cs"].type == NodeType.CODE_FILE
    assert nodes["README.md"].type == NodeType.DOC_FILE
    assert nodes["app.json"].type == NodeType.CONFIG_FILE
    assert nodes["tests/AT.cs"].type == NodeType.TEST_FILE
    assert nodes["src/A.cs"].name == "A"
    assert nodes["src/A.cs"].metadata == {"ext": ".cs"}
    assert nodes["README.md"].summary.startswith("hello world zzz")
    assert len(nodes["README.md"].summary) == 400


def test_config_files_store_no_summary(tmp_path):
    root = tmp_path / "repo"
    (root / "tests").mkdir(parents=True)
    secret = '{"ConnectionStrings": {"Main": "Server=x;Password=y"}}'
    (root / "appsettings.json").write_text(secret)
    (root / "deploy.yml").write_text("password: y")
    (root / "tests" / "appsettings.json").write_text(secret)
    ctx = _ctx(tmp_path, root)
    nodes = {n.path: n for n in extract(ctx).nodes}
    assert nodes["appsettings.json"].type == NodeType.CONFIG_FILE
    assert nodes["tests/appsettings.json"].type == NodeType.TEST_FILE
    assert {nodes[p].summary for p in nodes} == {""}


def test_files_with_suffix_filters_tests(tmp_path):
    root = tmp_path / "repo"
    (root / "tests").mkdir(parents=True)
    (root / "A.cs").write_text("x")
    (root / "tests" / "T.cs").write_text("x")
    (root / "b.md").write_text("x")
    ctx = _ctx(tmp_path, root)
    assert {f.path for f in ctx.files_with_suffix(".cs")} == {"A.cs", "tests/T.cs"}
    assert {f.path for f in ctx.files_with_suffix(".cs", include_tests=False)} == {"A.cs"}
