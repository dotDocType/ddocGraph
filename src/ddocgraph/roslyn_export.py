"""Runs the Roslyn exporter and reads the records of its export."""

from __future__ import annotations

import collections
import contextlib
import itertools
import json
import os
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from types import UnionType
from typing import NamedTuple, get_args, get_origin, get_type_hints

from ddocgraph.errors import BuildError

# The exporter is built from source, so it is found next to this checkout's `src`.
EXPORTER_DIR = Path(__file__).resolve().parents[2] / "dotnet" / "DdocGraph.Roslyn"
_LOG_TAIL_LINES = 20
_WAIT_STEP_SECONDS = 0.2  # how soon a cancelled build is noticed

# The variables the exporter gets, in upper case. It runs the build logic of the analysed repository,
# which must not see the others: they can hold tokens. So NuGet's are listed one by one.
_ENVIRONMENT = frozenset(
    """
    PATH HOME USER LOGNAME SHELL LANG LANGUAGE TZ TMPDIR TEMP TMP
    XDG_CACHE_HOME XDG_CONFIG_HOME XDG_DATA_HOME
    HTTP_PROXY HTTPS_PROXY ALL_PROXY NO_PROXY SSL_CERT_DIR SSL_CERT_FILE
    NUGET_PACKAGES NUGET_FALLBACK_PACKAGES NUGET_HTTP_CACHE_PATH NUGET_PLUGINS_CACHE_PATH NUGET_SCRATCH
    SYSTEMROOT SYSTEMDRIVE WINDIR COMSPEC PATHEXT OS NUMBER_OF_PROCESSORS
    PROCESSOR_ARCHITECTURE PROCESSOR_ARCHITEW6432
    USERNAME USERPROFILE HOMEDRIVE HOMEPATH APPDATA LOCALAPPDATA PROGRAMDATA ALLUSERSPROFILE
    PROGRAMFILES PROGRAMFILES(X86) PROGRAMW6432
    COMMONPROGRAMFILES COMMONPROGRAMFILES(X86) COMMONPROGRAMW6432
    """.split()
)
_ENVIRONMENT_PREFIXES = ("DOTNET_", "LC_")


class Symbol(NamedTuple):
    id: str  # documentation comment id of the original definition
    project: str  # declaring .csproj
    name: str
    qualified: str
    display: str
    kind: str
    file: str
    line: int


class Contract(NamedTuple):
    member: str
    member_project: str
    base: str
    base_project: str


class Use(NamedTuple):
    symbol: str
    project: str  # declaring project of the symbol
    file: str
    line: int
    by: str | None
    form: str


class Unresolved(NamedTuple):
    name: str
    file: str
    line: int


class Registration(NamedTuple):
    """A service registered for dependency injection. A type the repository does not declare has no id."""

    service: str
    service_id: str | None
    service_project: str | None
    implementation: str | None  # None when the compiler cannot tell it
    implementation_id: str | None
    implementation_project: str | None
    lifetime: str
    key: str | None  # of a keyed service, as written
    file: str
    line: int


class ProjectResult(NamedTuple):
    path: str
    loaded: bool
    restored: bool
    resolved: int
    unresolved: int


@dataclass
class RoslynExport:
    projects: list[ProjectResult] = field(default_factory=list)
    files: set[str] = field(default_factory=set)
    symbols: list[Symbol] = field(default_factory=list)
    contracts: list[Contract] = field(default_factory=list)
    uses: list[Use] = field(default_factory=list)
    unresolved: list[Unresolved] = field(default_factory=list)
    registrations: list[Registration] = field(default_factory=list)
    counters: dict[str, int] = field(default_factory=dict)
    samples: dict[str, list[str]] = field(default_factory=dict)


class _File(NamedTuple):
    path: str


class _Count(NamedTuple):
    key: str
    count: int
    samples: list[str]


class _End(NamedTuple):
    records: int


# The record type of each value of `t`; its fields are the fields of the line.
_RECORD_TYPES: dict[str, type] = {
    "project": ProjectResult,
    "file": _File,
    "symbol": Symbol,
    "contract": Contract,
    "use": Use,
    "unresolved": Unresolved,
    "registration": Registration,
    "count": _Count,
    "end": _End,
}
# The types each field accepts, in field order, as declared. `list[str]` is `list` here.
_FIELD_TYPES: dict[type, list[tuple[type, ...]]] = {
    record_type: [
        get_args(hint) if isinstance(hint, UnionType) else (get_origin(hint) or hint,)
        for hint in get_type_hints(record_type).values()
    ]
    for record_type in _RECORD_TYPES.values()
}
# Every combination of them, so that a good record costs one lookup. Exact types: a bool is no int.
_SIGNATURES = {
    record_type: frozenset(itertools.product(*fields))
    for record_type, fields in _FIELD_TYPES.items()
}


def _type_error(record: NamedTuple) -> str:
    hints = get_type_hints(type(record))
    for name, value, accepted in zip(record._fields, record, _FIELD_TYPES[type(record)]):
        if type(value) not in accepted:
            break
    hint = hints[name]
    return f"'{name}' must be {hint.__name__ if isinstance(hint, type) else hint}"


def exporter_command(request: Path) -> list[str]:
    if shutil.which("dotnet") is None:
        raise BuildError("the roslyn extractor needs the .NET SDK: 'dotnet' is not on PATH")
    if not EXPORTER_DIR.is_dir():
        raise BuildError(
            f"the exporter's sources are missing at {EXPORTER_DIR}: "
            "ddocGraph must run from its checkout to use the roslyn extractor"
        )
    return [
        "dotnet", "run", "--project", str(EXPORTER_DIR), "-c", "Release",
        "--no-launch-profile", "--property:UseSharedCompilation=false", "--", str(request),
    ]  # fmt: skip


def run_exporter(
    request: dict, timeout_seconds: int, cancelled: threading.Event | None
) -> RoslynExport:
    """Run the exporter on `request`, to which `output` is added, and read what it wrote.

    The run is stopped when `cancelled` is set.
    """
    # A process that outlives the run may still hold a file (Windows).
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
        folder = Path(temp)
        request_path, output, log = (
            folder / name for name in ("request.json", "export.jsonl", "exporter.log")
        )
        request_path.write_text(
            json.dumps({**request, "output": str(output)}, ensure_ascii=False), encoding="utf-8"
        )
        code = _run(exporter_command(request_path), log, timeout_seconds, cancelled)
        if code != 0:
            raise BuildError(f"the exporter failed with exit code {code}:\n{_log_tail(log)}")
        return parse_export(output)


def _environment() -> dict[str, str]:
    kept = {
        name: value
        for name, value in os.environ.items()
        if name.upper() in _ENVIRONMENT or name.upper().startswith(_ENVIRONMENT_PREFIXES)
    }
    # No MSBuild node stays behind.
    return {**kept, "MSBUILDDISABLENODEREUSE": "1"}


def _log_tail(log: Path) -> str:
    with log.open(encoding="utf-8", errors="replace") as lines:
        return "".join(collections.deque(lines, maxlen=_LOG_TAIL_LINES)).rstrip()


def _run(
    command: list[str], log: Path, timeout_seconds: int, cancelled: threading.Event | None
) -> int:
    # A log file, not pipes: a surviving child would keep a pipe open.
    with log.open("wb") as sink:
        process = subprocess.Popen(
            command,
            # Outside the analysed repository, whose global.json would choose the SDK.
            cwd=EXPORTER_DIR,
            env=_environment(),
            # The MCP server's stdin carries its protocol.
            stdin=subprocess.DEVNULL,
            stdout=sink,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        try:
            return _wait(process, timeout_seconds, cancelled)
        except BaseException as exc:  # KeyboardInterrupt too: nothing is left running
            _stop_tree(process)
            if isinstance(exc, subprocess.TimeoutExpired):
                raise BuildError(
                    f"the exporter did not finish in {timeout_seconds} s "
                    f"(roslyn.timeout_seconds) and was stopped:\n{_log_tail(log)}"
                ) from exc
            raise


def _wait(
    process: subprocess.Popen, timeout_seconds: int, cancelled: threading.Event | None
) -> int:
    """`process.wait` in short steps: Ctrl+C reaches the main thread only, and a build runs outside it."""
    deadline = time.monotonic() + timeout_seconds
    while True:
        if cancelled is not None and cancelled.is_set():
            raise BuildError("the build was cancelled")
        left = deadline - time.monotonic()
        try:
            return process.wait(timeout=max(0, min(left, _WAIT_STEP_SECONDS)))
        except subprocess.TimeoutExpired:
            if left <= _WAIT_STEP_SECONDS:
                raise


def _stop_tree(process: subprocess.Popen) -> None:
    """Kill the process and everything it started."""
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/T", "/F", "/PID", str(process.pid)], capture_output=True, check=False
        )
        process.kill()  # if taskkill failed, the wait below must still end
    else:
        # The group may be gone already; macOS says "not permitted" when only a zombie is left.
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(process.pid, signal.SIGKILL)
    process.wait()


def parse_export(path: Path) -> RoslynExport:
    export = RoslynExport()
    add = {
        ProjectResult: export.projects.append,
        _File: lambda record: export.files.add(record.path),
        Symbol: export.symbols.append,
        Contract: export.contracts.append,
        Use: export.uses.append,
        Unresolved: export.unresolved.append,
        Registration: export.registrations.append,
    }
    number, ended = 0, False
    try:
        # Bytes, so that a line that is not UTF-8 is reported with its own number.
        with path.open("rb") as lines:
            for number, line in enumerate(lines, 1):
                if ended:
                    raise ValueError("a line after 'end'")
                values = json.loads(line.decode("utf-8"))
                if not isinstance(values, dict):
                    raise ValueError("not a JSON object")
                kind = values.pop("t", None)
                record_type = _RECORD_TYPES.get(kind)
                if record_type is None:
                    raise ValueError(f"unknown record type {kind!r}")
                record = record_type(**values)  # a missing or extra field is a TypeError
                if tuple(map(type, record)) not in _SIGNATURES[record_type]:
                    raise ValueError(_type_error(record))
                if record_type is _Count:
                    if not all(type(sample) is str for sample in record.samples):
                        raise ValueError("'samples' must be list[str]")
                    export.counters[record.key] = record.count
                    export.samples[record.key] = record.samples
                elif record_type is _End:
                    if record.records != number - 1:
                        raise ValueError(
                            f"'records' is {record.records}, but {number - 1} lines precede it"
                        )
                    ended = True
                else:
                    add[record_type](record)
    except FileNotFoundError as exc:
        raise BuildError("the exporter wrote no output") from exc
    except (ValueError, TypeError) as exc:
        raise BuildError(f"exporter output, line {number}: {exc}") from exc
    if not ended:
        raise BuildError(f"exporter output has no 'end' record after {number} lines")
    return export
