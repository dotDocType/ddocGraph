import os
import subprocess

import pytest

from conftest import make_config
from ddocgraph.context import BuildContext
from ddocgraph.extractors.base import ExtractionResult
from ddocgraph.extractors.git_cochange import extract
from ddocgraph.inventory import assign_modules, walk
from ddocgraph.models import Constraint, EdgeType, SourceKind, Tier


@pytest.fixture(autouse=True)
def _isolated_git(monkeypatch):
    """Keep the developer's git config and repository variables out of these tests."""
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_CEILING_DIRECTORIES"):
        monkeypatch.delenv(name, raising=False)


def _git(root, *args):
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
        cwd=root,
        check=True,
        capture_output=True,
    )


def _commit(root, files, message="c"):
    for name in files:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(path.read_text() + "x" if path.exists() else "x")
    _git(root, "add", "-A")
    _git(root, "commit", "-m", message)


def _ctx(tmp_path, root, threshold=1, depth=100):
    scan = {
        "include": ["**/*.cs"],
        "exclude": [],
        "test_globs": ["tests/**"],
        "respect_gitignore": False,
    }
    config = make_config(
        tmp_path,
        root,
        scan=scan,
        git={"log_depth": depth, "cochange_threshold": threshold},
        extractors={"enabled": ["files", "git_cochange"]},
    )
    ctx = BuildContext(config, assign_modules(walk(config, ExtractionResult()), {}))
    from ddocgraph.extractors import files

    ctx.add_result("files", files.extract(ctx))
    return ctx


def test_no_git_binary_is_counted(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init")
    ctx = _ctx(tmp_path, root)
    monkeypatch.setenv("PATH", "")
    result = extract(ctx)
    assert result.counters == {"git_unavailable": 1} and not result.edges


def test_not_a_repo_is_counted(tmp_path):
    root = tmp_path / "plain"
    root.mkdir()
    (root / "A.cs").write_text("x")
    result = extract(_ctx(tmp_path, root))
    assert result.counters == {"git_unavailable": 1} and not result.edges


def test_single_commit_history_yields_zero_edges_and_counter(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init")
    _commit(root, ["A.cs", "B.cs"])
    result = extract(_ctx(tmp_path, root, threshold=2))
    assert result.edges == []
    assert result.counters == {"git_history_too_short": 1}


def test_empty_repo_counts_history_too_short(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init")
    result = extract(_ctx(tmp_path, root))
    assert result.counters == {"git_history_too_short": 1}


def test_pairs_above_threshold_become_edges(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init")
    _commit(root, ["A.cs", "B.cs"])
    _commit(root, ["A.cs", "B.cs"])
    _commit(root, ["A.cs", "C.cs"])
    result = extract(_ctx(tmp_path, root, threshold=2))
    assert len(result.edges) == 1
    edge = result.edges[0]
    assert (edge.source_id, edge.target_id) == ("file:A.cs", "file:B.cs")
    assert edge.type == EdgeType.CO_CHANGES_WITH and edge.source_kind == SourceKind.GIT_COCHANGE
    assert edge.tier == Tier.AMBIGUOUS and edge.constraint == Constraint.MAY
    assert edge.label == "co-changed 2 times"
    assert edge.confidence == 0.3


def test_bulk_commit_skipped(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init")
    _commit(root, [f"f{i}.cs" for i in range(101)])
    _commit(root, ["f0.cs", "f1.cs"])
    result = extract(_ctx(tmp_path, root, threshold=1))
    assert result.counters == {"git_bulk_commit_skipped": 1}
    assert [(e.source_id, e.target_id) for e in result.edges] == [("file:f0.cs", "file:f1.cs")]
