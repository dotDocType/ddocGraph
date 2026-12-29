"""`ddocgraph setup` with a pretended machine: nothing is installed and no program is started."""

import subprocess
import tomllib
from pathlib import Path

import pytest

from ddocgraph import cli, setup
from ddocgraph.config import load_config

MODEL = setup.load_data()["embedding"]["model"]


class Machine:
    """Programs on PATH, answers to the questions, and what was run."""

    def __init__(self, platform: str, *programs: str):
        self.platform = platform
        self.programs = set(programs)
        self.sdks = ["10.0.100 [/sdk]"]
        self.models = [MODEL]
        self.running = True
        self.starts_after = 0  # seconds until Ollama answers
        self.fails = False
        self.waited = 0
        self.answers: list[str] = []
        self.questions: list[str] = []
        self.ran: list[list[str]] = []

    def sleep(self, seconds):
        self.waited += seconds

    def which(self, name):
        return f"/bin/{name}" if name in self.programs else None

    def ask(self, question):
        self.questions.append(question)
        if not self.answers:
            raise EOFError
        return self.answers.pop(0)

    def run(self, command, capture_output=False, **_):
        if capture_output:
            if Path(command[0]).name == "dotnet":
                return subprocess.CompletedProcess(command, 0, "\n".join(self.sdks), "")
            lines = ["NAME  ID  SIZE", *(f"{m}  abc  1 MB" for m in self.models)]
            return subprocess.CompletedProcess(command, 0 if self.running and self.waited >= self.starts_after else 1, "\n".join(lines), "")
        self.ran.append(command)
        if not self.fails:
            if command[-1] == MODEL:
                self.models.append(MODEL)
            self.programs |= {t for t in ("git", "dotnet", "ollama") if t in " ".join(command)}
            if "dotnet" in " ".join(command):
                self.sdks.append("10.0.405 [/sdk]")
        return subprocess.CompletedProcess(command, 1 if self.fails else 0)


@pytest.fixture
def machine(monkeypatch):
    def make(platform, *programs):
        m = Machine(platform, *programs)
        monkeypatch.setattr(setup.sys, "platform", platform)
        monkeypatch.setattr(setup.shutil, "which", m.which)
        monkeypatch.setattr(setup.subprocess, "run", m.run)
        monkeypatch.setattr(setup, "_ask", m.ask)
        monkeypatch.setattr(setup.time, "sleep", m.sleep)
        monkeypatch.setattr(setup, "_is_root", lambda: False)
        return m

    return make


ALL = ("git", "dotnet", "ollama", "claude")


def test_nothing_missing_asks_nothing(machine, capsys):
    m = machine("darwin", "brew", *ALL)
    assert cli.main(["setup", "--check"], {}) == 0
    assert m.questions == [] and m.ran == []
    assert "missing" not in capsys.readouterr().out


def test_check_reports_and_never_asks_or_installs(machine, capsys):
    m = machine("darwin", "brew")
    m.answers = ["y"] * 9
    assert cli.main(["setup", "--check"], {}) == 0
    assert m.questions == [] and m.ran == []
    out = capsys.readouterr().out
    assert out.count("missing") >= 3 and "brew install git" in out


@pytest.mark.parametrize("answer", ["", "n", "no", "maybe"])
def test_only_a_yes_installs(machine, answer):
    m = machine("darwin", "brew", "dotnet", "ollama")
    m.answers = [answer]
    cli.main(["setup"], {})
    assert m.ran == []


def test_no_terminal_means_no(machine):
    m = machine("darwin", "brew")
    assert cli.main(["setup"], {}) == 0
    assert m.ran == []


@pytest.mark.parametrize(
    ("platform", "manager", "command"),
    [
        ("darwin", "brew", ["brew", "install", "--cask", "dotnet-sdk@10"]),
        ("win32", "winget", ["winget", "install", "--id", "Microsoft.DotNet.SDK.10", "-e"]),
        ("linux", "apt-get", ["sudo", "apt-get", "install", "-y", "dotnet-sdk-10.0"]),
        ("linux", "dnf", ["sudo", "dnf", "install", "-y", "dotnet-sdk-10.0"]),
    ],
)
def test_the_command_is_shown_before_the_question_and_then_run(machine, capsys, platform, manager, command):
    m = machine(platform, manager, "git", "ollama")
    m.answers = ["y"]
    cli.main(["setup"], {})
    assert m.ran[-1] == command
    assert " ".join(command) in capsys.readouterr().out


def test_another_sdk_version_is_not_enough(machine, capsys):
    m = machine("darwin", "brew", *ALL)
    m.sdks = ["8.0.417 [/sdk]", "11.0.101 [/sdk]"]
    cli.main(["setup", "--check"], {})
    assert ".NET SDK 10" in capsys.readouterr().out and m.sdks


def test_without_a_known_package_manager_the_download_page_is_shown(machine, capsys):
    m = machine("darwin", "dotnet", "ollama")
    m.answers = ["y"]
    cli.main(["setup"], {})
    assert m.ran == [] and "https://git-scm.com/downloads" in capsys.readouterr().out


def test_ollama_on_linux_uses_its_own_installer(machine):
    m = machine("linux", "apt-get", "git", "dotnet")
    m.answers = ["y"]
    cli.main(["setup"], {})
    assert m.ran[0][:2] == ["sh", "-c"] and "ollama.com/install.sh" in m.ran[0][2]


def test_root_needs_no_sudo(machine, monkeypatch):
    m = machine("linux", "apt-get", "dotnet", "ollama")
    monkeypatch.setattr(setup, "_is_root", lambda: True)
    m.answers = ["y"]
    cli.main(["setup"], {})
    assert m.ran == [["apt-get", "update"], ["apt-get", "install", "-y", "git"]]


def test_a_failed_install_stops_its_commands_and_points_to_the_page(machine, capsys):
    m = machine("linux", "apt-get", "dotnet", "ollama")
    m.fails, m.answers = True, ["y"]
    assert cli.main(["setup"], {}) == 0
    assert len(m.ran) == 1 and "https://git-scm.com/downloads" in capsys.readouterr().out


def test_missing_model_is_pulled_after_a_yes(machine):
    m = machine("darwin", "brew", *ALL)
    m.models, m.answers = [], ["y"]
    cli.main(["setup"], {})
    assert m.ran == [["ollama", "pull", MODEL]]


def test_ollama_not_running_is_said_and_no_model_is_pulled(machine, capsys):
    m = machine("darwin", "brew", *ALL)
    m.running, m.answers = False, ["y"]
    cli.main(["setup"], {})
    assert m.ran == [] and "ollama serve" in capsys.readouterr().out


def test_a_service_that_is_still_starting_is_waited_for(machine, capsys):
    m = machine("darwin", "brew", *ALL)
    m.starts_after = 3
    cli.main(["setup", "--check"], {})
    assert "does not answer" not in capsys.readouterr().out and m.waited == 3


def _project(base: Path, name: str, csharp=False, js=False) -> Path:
    root = base / name
    root.mkdir(parents=True)
    (root / "README.md").write_text("x")
    if csharp:
        (root / "App.sln").write_text("")
        (root / "A.cs").write_text("class A {}")
    if js:
        (root / "package.json").write_text("{}")
    return root


def test_one_project_gets_a_config_that_loads(machine, tmp_path, capsys):
    m = machine("darwin", "brew", *ALL)
    root = _project(tmp_path, "shop", csharp=True, js=True)
    graphs = tmp_path / "graphs"
    m.answers = ["y", "y"]  # the compiler question, then the file
    assert cli.main(["setup", "--config-dir", str(graphs), str(root)], {}) == 0
    config = load_config(graphs / "shop.toml", {})
    assert config.project.root == root.resolve()
    assert config.storage.db_path == (graphs / "shop.db").resolve()
    assert config.extractors.enabled == ("files", "dotnet_projects", "roslyn", "csharp_refs", "js_imports")
    assert (config.view.host, config.view.port) == ("127.0.0.1", 0)
    assert config.embedding.model == MODEL and config.embedding.query_prefix.endswith("\nQuery:")
    out = capsys.readouterr().out
    assert "claude mcp add" in out and "ddocgraph-shop" in out and str(graphs / "shop.toml") in out
    assert "several projects" not in out.lower() and "namespace_prefixes" in out


def test_the_guide_opens_the_screen_after_the_build(machine, tmp_path, capsys):
    m = machine("darwin", "brew", *ALL)
    m.answers = ["y"]
    cli.main(["setup", "--config-dir", str(tmp_path / "g"), str(_project(tmp_path, "shop"))], {})
    out = capsys.readouterr().out
    screen = f"ddocgraph --config {tmp_path / 'g' / 'shop.toml'} view\n"
    assert out.index(" build\n") < out.index(screen) < out.index("claude mcp add")
    assert "Ctrl+C" in out and "[view]" not in out  # a new config has the section


def test_the_guide_gives_the_section_that_an_older_config_lacks(machine, tmp_path, capsys):
    machine("darwin", "brew", *ALL)
    root = _project(tmp_path, "shop")
    (tmp_path / "g").mkdir()
    config = tmp_path / "g" / "shop.toml"
    config.write_text('[project]\nroot = "../shop"\n')
    cli.main(["setup", "--config-dir", str(tmp_path / "g"), str(root)], {})
    out = capsys.readouterr().out
    assert '     [view]\n     host = "127.0.0.1"\n     port = 0\n' in out
    assert out.index("[view]") < out.index(f"{config} view\n")


def test_no_to_the_compiler_leaves_roslyn_out(machine, tmp_path):
    m = machine("darwin", "brew", *ALL)
    root = _project(tmp_path, "shop", csharp=True)
    m.answers = ["n", "y"]
    cli.main(["setup", "--config-dir", str(tmp_path / "g"), str(root)], {})
    config = load_config(tmp_path / "g" / "shop.toml", {})
    assert config.extractors.enabled == ("files", "dotnet_projects", "csharp_refs") and config.roslyn is None


def test_no_embedding_section_and_no_roslyn_without_their_programs(machine, tmp_path):
    m = machine("darwin", "git")
    root = _project(tmp_path, "shop", csharp=True)
    m.answers = ["y"]
    cli.main(["setup", "--config-dir", str(tmp_path / "g"), str(root)], {})
    config = load_config(tmp_path / "g" / "shop.toml", {})
    assert config.embedding is None and config.roslyn is None


def test_a_group_gets_one_config_and_server_per_project(machine, tmp_path, capsys):
    m = machine("darwin", "brew", *ALL)
    roots = [_project(tmp_path / team, "api") for team in ("sales", "stock")]
    m.answers = ["y", "y"]
    cli.main(["setup", "--config-dir", str(tmp_path / "g"), *map(str, roots)], {})
    assert sorted(p.name for p in (tmp_path / "g").iterdir()) == ["sales-api.toml", "stock-api.toml"]
    out = capsys.readouterr().out
    assert "ddocgraph-sales-api" in out and "ddocgraph-stock-api" in out
    assert "several projects" in out.lower()


def test_an_existing_config_of_the_project_is_kept_and_used(machine, tmp_path, capsys):
    m = machine("darwin", "brew", *ALL)
    root = _project(tmp_path, "shop")
    (tmp_path / "g").mkdir()
    mine = '# mine\n[project]\nroot = "../shop"\n'
    (tmp_path / "g" / "shop.toml").write_text(mine)
    m.answers = ["y"] * 3
    cli.main(["setup", "--config-dir", str(tmp_path / "g"), str(root)], {})
    assert (tmp_path / "g" / "shop.toml").read_text() == mine
    assert m.questions == [] and "claude mcp add" in capsys.readouterr().out


@pytest.mark.parametrize("content", ["not toml", '[project]\nroot = "/elsewhere/shop"\n'])
def test_a_config_of_something_else_is_neither_replaced_nor_used(machine, tmp_path, capsys, content):
    m = machine("darwin", "brew", *ALL)
    root = _project(tmp_path, "shop")
    (tmp_path / "g").mkdir()
    (tmp_path / "g" / "shop.toml").write_text(content)
    m.answers = ["y"] * 3
    cli.main(["setup", "--config-dir", str(tmp_path / "g"), str(root)], {})
    assert (tmp_path / "g" / "shop.toml").read_text() == content
    out = capsys.readouterr().out
    assert "another project" in out and "claude mcp add" not in out


def test_a_csproj_without_a_solution_is_a_csharp_project(machine, tmp_path):
    m = machine("darwin", "brew", *ALL)
    root = _project(tmp_path, "shop")
    (root / "Shop.csproj").write_text("<Project />")
    m.answers = ["y", "y"]
    cli.main(["setup", "--config-dir", str(tmp_path / "g"), str(root)], {})
    config = load_config(tmp_path / "g" / "shop.toml", {})
    assert "roslyn" in config.extractors.enabled and "**/obj/**" in config.scan.exclude


def test_config_dir_inside_a_project_is_refused(machine, tmp_path, capsys):
    machine("darwin", "brew", *ALL)
    root = _project(tmp_path, "shop")
    assert cli.main(["setup", "--config-dir", str(root / "g"), str(root)], {}) == 2
    assert "outside" in capsys.readouterr().err and not (root / "g").exists()


def test_missing_project_folder_is_an_error_before_anything_else(machine, tmp_path, capsys):
    m = machine("darwin", "brew")
    m.answers = ["y"] * 5
    assert cli.main(["setup", str(tmp_path / "none")], {}) == 2
    assert m.ran == [] and "not a directory" in capsys.readouterr().err


def test_projects_and_folder_are_asked_for_when_not_given(machine, tmp_path):
    m = machine("darwin", "brew", *ALL)
    one, two = _project(tmp_path, "one"), _project(tmp_path, "two")
    m.answers = [str(one), f'"{two}"', "", str(tmp_path / "g"), "y", "y"]
    cli.main(["setup"], {})
    assert sorted(p.name for p in (tmp_path / "g").iterdir()) == ["one.toml", "two.toml"]


def test_every_tool_can_be_installed_on_each_platform():
    for tool in setup.load_data()["tools"]:
        assert {"brew", "winget"} <= set(tool["install"]), tool["command"]
        assert {"apt-get", "dnf"} <= set(tool["install"]) or "sh" in tool["install"], tool["command"]


def test_data_file_is_valid_toml():
    assert tomllib.loads(Path(setup.__file__).with_name("setup.toml").read_text(encoding="utf-8"))
