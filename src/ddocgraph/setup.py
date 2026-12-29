"""`ddocgraph setup`: checks the programs ddocGraph uses, offers to install them, explains the use.

Nothing is installed or written without a yes to a question that shows the command or the path.
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys
import textwrap
import time
import tomllib
from collections import Counter
from collections.abc import Sequence
from pathlib import Path

from ddocgraph.errors import ConfigError

CHECKOUT = Path(__file__).resolve().parents[2]
_START_SECONDS = 10  # a service that was just installed needs a moment
_MANAGERS = {"darwin": ("brew",), "win32": ("winget",), "linux": ("apt-get", "dnf", "sh")}


def load_data() -> dict:
    return tomllib.loads(Path(__file__).with_name("setup.toml").read_text(encoding="utf-8"))


def _ask(question: str) -> str:
    return input(question)


def _answer(question: str) -> str:
    """The typed line; empty when there is no terminal to ask."""
    try:
        return _ask(question).strip()
    except EOFError:
        print()
        return ""


def _confirm(question: str) -> bool:
    return _answer(f"{question} [y/N] ").lower() in ("y", "yes")


def _is_root() -> bool:
    return hasattr(os, "geteuid") and os.geteuid() == 0


def _shown(command: Sequence[str]) -> str:
    if command[:2] == ["sh", "-c"]:
        return command[2]
    return subprocess.list2cmdline(command) if sys.platform == "win32" else shlex.join(command)


def _label(tool: dict) -> str:
    return f".NET SDK {tool['sdk']}" if "sdk" in tool else tool["command"]


def _present(tool: dict) -> bool:
    path = shutil.which(tool["command"])
    if path is None or "sdk" not in tool:
        return path is not None
    listed = subprocess.run([path, "--list-sdks"], capture_output=True, text=True)
    return any(line.startswith(f"{tool['sdk']}.") for line in listed.stdout.splitlines())


def _install_commands(tool: dict) -> list[list[str]]:
    for manager in _MANAGERS.get(sys.platform, ()):
        if manager in tool["install"] and (manager == "sh" or shutil.which(manager)):
            commands = tool["install"][manager]
            return [c[1:] if c[0] == "sudo" and _is_root() else c for c in commands]
    return []


def _run_all(commands: list[list[str]]) -> bool:
    return all(subprocess.run(command).returncode == 0 for command in commands)


def _ensure(tool: dict, check_only: bool) -> bool:
    if _present(tool):
        print(f"[ok]      {_label(tool)}")
        return True
    print(f"[missing] {_label(tool)}: {tool['why']}")
    commands = _install_commands(tool)
    if not commands:
        print(f"          Install it from {tool['page']}")
        return False
    for command in commands:
        print(f"          {_shown(command)}")
    if check_only or not _confirm(f"          Install {_label(tool)} with the command(s) above?"):
        return False
    if not _run_all(commands):
        print(f"          The installation failed. See {tool['page']}")
        return False
    if not _present(tool):
        print("          Installed, but not visible here yet: open a new terminal and run setup again.")
        return False
    print(f"[ok]      {_label(tool)}")
    return True


def _ensure_model(model: str, check_only: bool) -> bool:
    for _ in range(_START_SECONDS):
        listed = subprocess.run(["ollama", "list"], capture_output=True, text=True)
        if listed.returncode == 0:
            break
        time.sleep(1)
    else:
        print("[missing] Ollama is installed but does not answer. Open its app, or run `ollama serve`")
        print("          in another terminal, then run setup again.")
        return False
    if model not in {line.split()[0] for line in listed.stdout.splitlines()[1:] if line.strip()}:
        command = ["ollama", "pull", model]
        print(f"[missing] embedding model {model}: used by `graph_search`")
        print(f"          {_shown(command)}")
        if check_only or not _confirm("          Download the model with the command above?"):
            return False
        if not _run_all([command]):
            print("          The download failed.")
            return False
    print(f"[ok]      embedding model {model}")
    return True


def _folder(text: str) -> Path:
    # A path dropped on a terminal often arrives in quotes.
    return Path(text.strip().strip("\"'")).expanduser().resolve()


def _project(text: str) -> Path:
    root = _folder(text)
    if not root.is_dir():
        raise ConfigError(f"project folder is not a directory: {root}")
    return root


def _ask_projects() -> list[Path]:
    print("\nProjects to map. Type one folder per line; an empty line ends the list.")
    roots: list[Path] = []
    while text := _answer(f"Project folder {len(roots) + 1}: "):
        try:
            roots.append(_project(text))
        except ConfigError as exc:
            print(exc)
    return roots


def _names(roots: list[Path]) -> list[str]:
    """Folder names; with the parent's name in front where two projects share one."""
    count = Counter(root.name for root in roots)
    return [root.name if count[root.name] == 1 else f"{root.parent.name}-{root.name}" for root in roots]


def _section(name: str, values: dict) -> str:
    return "\n".join(["", f"[{name}]", *(f"{key} = {json.dumps(value)}" for key, value in values.items()), ""])


def _config_text(root: Path, name: str, data: dict, dotnet: bool, embeddings: bool) -> str:
    from ddocgraph.cli import _starter, _toml_list

    text = _starter(root)
    detected = tomllib.loads(text)
    enabled = ["files"]
    if detected["dotnet"]["solutions"] or "**/*.csproj" in detected["scan"]["include"]:
        enabled += ["dotnet_projects", "csharp_refs"]
        print(f"\n{root} has C# projects. The compiler gives exact references, but loading the projects")
        print("runs their build files, so say yes only for a repository you would build.")
        if dotnet and _confirm("Use the compiler for this project?"):
            enabled.insert(2, "roslyn")
            text += _section("roslyn", data["roslyn"])
    if "js" in detected:
        enabled.append("js_imports")
    if embeddings:
        text += _section("embedding", data["embedding"])
    text += _section("view", data["view"])
    text = text.replace('enabled = ["files"]', f"enabled = {_toml_list(enabled)}")
    return text.replace('db_path = "ddocgraph.db"', f"db_path = {json.dumps(name + '.db')}")


def _is_config_of(path: Path, root: Path) -> bool:
    try:
        configured = tomllib.loads(path.read_text(encoding="utf-8-sig"))["project"]["root"]
        return (path.parent / configured).resolve() == root
    except (ValueError, KeyError, TypeError):
        return False


def _prepare(path: Path, root: Path, name: str, data: dict, dotnet: bool, embeddings: bool) -> bool:
    """True when `path` is, or now became, the config of `root`."""
    if path.exists():
        if _is_config_of(path, root):
            print(f"\n{path} already exists and was kept.")
            return True
        print(f"\n{path} belongs to another project and was kept.")
        print(f"Run setup again for {root} with another --config-dir.")
        return False
    text = _config_text(root, name, data, dotnet, embeddings)
    if not _confirm(f"\nWrite the config {path}?"):
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return True


def _guide(projects: list[tuple[Path, str, Path]], view: dict) -> None:
    run = ["uv", "run", "--directory", str(CHECKOUT)]
    print("\nHow to use ddocGraph\n")
    for root, name, config in projects:
        build = [*run, "ddocgraph", "--config", str(config), "build"]
        screen = [*build[:-1], "view"]
        server = [*run, "python", "-m", "ddocgraph.server"]
        add = ["claude", "mcp", "add", f"ddocgraph-{name}", "-e", f"DDOCGRAPH_CONFIG={config}", "--", *server]
        print(f"{name}: {root}")
        print(f"  1. Review {config}")
        text = config.read_text(encoding="utf-8-sig")
        if '"csharp_refs"' in text:
            print("     Fill `namespace_prefixes` with the namespaces of your own C# code, such as [\"MyCompany\"].")
        print(f"  2. Build the graph:\n     {_shown(build)}")
        print("  3. See the architecture in the browser; Ctrl+C stops it:")
        if "view" not in tomllib.loads(text):  # a config from before the screen existed
            print(f"     First add this to {config}:")
            print(textwrap.indent(_section("view", view), "     "))
        print(f"     {_shown(screen)}")
        print(f"  4. Register the server in Claude Code; run this inside {root}:\n     {_shown(add)}")
        print("  5. Open a new Claude Code session there and ask, for example, \"what breaks if I change X?\"\n")
    if len(projects) > 1:
        print("Several projects: each one has its own config, graph and server, as above. Add `--scope user`")
        print("after `claude mcp add` to see all the servers from any folder. To follow links between the")
        print("projects instead, run setup with the folder that contains them as one project: that gives one")
        print("graph. If that folder is not a git repository, git-ignored files are not left out of it.\n")
    print("After changing code, call `graph_build` or run the build command again; `graph_check` tells when.")
    print("Other MCP clients: see Registration in the README. More extractors: docs/config-reference.md.")


def run_setup(projects: Sequence[str], config_dir: str | None, check_only: bool) -> int:
    data = load_data()
    roots = list(dict.fromkeys(_project(text) for text in projects))

    print("Programs ddocGraph can use. Each one is optional; without it, what is described is off.\n")
    present = {tool["command"]: _ensure(tool, check_only) for tool in data["tools"]}
    embeddings = present["ollama"] and _ensure_model(data["embedding"]["model"], check_only)
    if shutil.which("claude") is None:
        print("[note]    Claude Code was not found. Any other MCP client works too.")
    if check_only:
        return 0

    roots = roots or list(dict.fromkeys(_ask_projects()))
    if not roots:
        print("\nTo prepare projects, run setup again with their folders:")
        script = "powershell -ExecutionPolicy Bypass -File setup.ps1" if sys.platform == "win32" else "./setup.sh"
        print(f"  {script} --config-dir <folder for configs and graphs> <project folder> [<project folder> ...]")
        return 0
    text = config_dir or _answer("Folder for the configs and graphs, outside the projects: ")
    if not text:
        print("No folder was given, so no config was written.")
        return 0
    folder = _folder(text)
    for root in roots:
        if folder.is_relative_to(root):
            raise ConfigError(f"the folder for configs and graphs must be outside the project {root}: {folder}")

    ready = []
    for root, name in zip(roots, _names(roots), strict=True):
        path = folder / f"{name}.toml"
        if _prepare(path, root, name, data, present["dotnet"], embeddings):
            ready.append((root, name, path))
    if ready:
        _guide(ready, data["view"])
    return 0
