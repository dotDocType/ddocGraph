"""Co-change edges from git history: files that repeatedly change in the same commit."""

from __future__ import annotations

import os
import shutil
import subprocess
from collections import defaultdict
from itertools import combinations
from typing import TYPE_CHECKING

from ddocgraph.extractors.base import ExtractionResult
from ddocgraph.models import Constraint, Edge, EdgeType, SourceKind, file_id

if TYPE_CHECKING:
    from ddocgraph.context import BuildContext

BULK_COMMIT_FILES = 100
_MARKER = "---COMMIT---"
_NO_COMMITS = "does not have any commits yet"


def _git(root, *args: str) -> subprocess.CompletedProcess[str]:
    # LC_ALL=C pins git's messages to English so the empty-history check is deterministic.
    return subprocess.run(
        ["git", "-c", "core.quotepath=off", *args],
        cwd=root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env={**os.environ, "LC_ALL": "C"},
        check=False,
    )


def extract(ctx: BuildContext) -> ExtractionResult:
    result = ExtractionResult()
    root = ctx.config.project.root
    git = ctx.config.git
    if shutil.which("git") is None:
        result.bump("git_unavailable")
        return result
    probe = _git(root, "rev-parse", "--is-inside-work-tree")
    if probe.returncode != 0 or probe.stdout.strip() != "true":
        result.bump("git_unavailable")
        return result

    log = _git(
        root,
        "log",
        f"--max-count={git.log_depth}",
        "--name-only",
        "--relative",
        f"--pretty=format:{_MARKER}",
    )
    if log.returncode != 0:
        result.bump("git_history_too_short" if _NO_COMMITS in log.stderr else "git_unavailable")
        return result

    commits: list[list[str]] = []
    for line in log.stdout.splitlines():
        line = line.strip()
        if line == _MARKER:
            commits.append([])
        elif line and commits:
            commits[-1].append(line)
    if len(commits) < git.cochange_threshold:
        result.bump("git_history_too_short")
        return result

    pair_counts: dict[tuple[str, str], int] = defaultdict(int)
    for paths in commits:
        relevant = sorted({p for p in paths if ctx.has_node(file_id(p))})
        if len(relevant) > BULK_COMMIT_FILES:
            result.bump("git_bulk_commit_skipped")
            continue
        for pair in combinations(relevant, 2):
            pair_counts[pair] += 1

    for (a, b), count in pair_counts.items():
        if count < git.cochange_threshold:
            continue
        confidence = min(0.3 + (count - git.cochange_threshold) * 0.05, 0.7)
        result.add_edge(
            Edge(
                file_id(a),
                file_id(b),
                EdgeType.CO_CHANGES_WITH,
                SourceKind.GIT_COCHANGE,
                confidence=round(confidence, 2),
                constraint=Constraint.MAY,
                label=f"co-changed {count} times",
            )
        )
    return result
