"""tsconfig/jsconfig reader: paths aliases and baseUrl."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ddocgraph.jsconfig import JsProject, clear_cache, read_project


@pytest.fixture(autouse=True)
def _fresh_cache() -> None:
    clear_cache()


def _write(path: Path, obj) -> None:
    text = obj if isinstance(obj, str) else json.dumps(obj)
    path.write_text(text, encoding="utf-8", newline="\n")


_SRC_ALIAS = {"compilerOptions": {"baseUrl": ".", "paths": {"@/*": ["./src/*"]}}}


def test_basic_paths_and_baseurl(tmp_path: Path) -> None:
    _write(tmp_path / "tsconfig.json", _SRC_ALIAS)
    assert read_project(tmp_path).aliases == {"@/": [tmp_path / "src"]}


def test_jsonc_comments_and_trailing_commas(tmp_path: Path) -> None:
    _write(
        tmp_path / "tsconfig.json",
        """{
        /* block comment
           spanning lines */
        "compilerOptions": {
            // full line comment
            "baseUrl": ".",
            "paths": {
                "@/*": ["./src/*"],
            },
        },
    }""",
    )
    assert read_project(tmp_path).aliases == {"@/": [tmp_path / "src"]}


def test_byte_order_mark_is_tolerated(tmp_path: Path) -> None:
    _write(tmp_path / "tsconfig.json", "\ufeff" + json.dumps(_SRC_ALIAS))
    assert read_project(tmp_path).aliases == {"@/": [tmp_path / "src"]}


def test_http_string_value_survives(tmp_path: Path) -> None:
    _write(tmp_path / "tsconfig.json", {**_SRC_ALIAS, "note": "see http://example.com/docs"})
    assert read_project(tmp_path).aliases == {"@/": [tmp_path / "src"]}


def test_extends_child_paths_win_parent_baseurl(tmp_path: Path) -> None:
    _write(
        tmp_path / "base.json",
        {"compilerOptions": {"baseUrl": "app", "paths": {"@/*": ["./old/*"]}}},
    )
    _write(
        tmp_path / "tsconfig.json",
        {"extends": "./base.json", "compilerOptions": {"paths": {"@/*": ["./new/*"]}}},
    )
    assert read_project(tmp_path) == JsProject(
        aliases={"@/": [tmp_path / "app" / "new"]}, base_url=tmp_path / "app"
    )


def test_extends_chain_bounded_at_five_hops(tmp_path: Path) -> None:
    # tsconfig (a copy of c0) extends c1 extends ... extends c6
    for i in range(7):
        cfg: dict = {"compilerOptions": {"baseUrl": "."}}
        if i < 6:
            cfg["extends"] = f"./c{i + 1}.json"
        if i == 6:
            cfg["compilerOptions"]["paths"] = {"@deep/*": ["./deep/*"]}
        _write(tmp_path / f"c{i}.json", cfg)
    _write(tmp_path / "tsconfig.json", (tmp_path / "c0.json").read_text(encoding="utf-8"))
    assert read_project(tmp_path).aliases == {}


def test_extends_cycle_terminates(tmp_path: Path) -> None:
    a = {"extends": "./b.json", "compilerOptions": {"paths": {"@a/*": ["./a/*"]}}}
    _write(tmp_path / "a.json", a)
    _write(tmp_path / "b.json", {"extends": "./a.json", "compilerOptions": {"baseUrl": "."}})
    _write(tmp_path / "tsconfig.json", a)
    assert "@a/" in read_project(tmp_path).aliases


def test_no_config_means_no_aliases(tmp_path: Path) -> None:
    assert read_project(tmp_path) == JsProject(aliases={}, base_url=None)


def test_config_without_paths_means_no_aliases(tmp_path: Path) -> None:
    _write(tmp_path / "tsconfig.json", {"compilerOptions": {"baseUrl": "."}})
    assert read_project(tmp_path) == JsProject(aliases={}, base_url=tmp_path)


def test_malformed_json_means_no_aliases(tmp_path: Path) -> None:
    _write(tmp_path / "tsconfig.json", '{ "compilerOptions": { "paths": ')
    assert read_project(tmp_path) == JsProject(aliases={}, base_url=None, unreadable=(tmp_path / "tsconfig.json",))


def test_memoization_and_clear_cache(tmp_path: Path) -> None:
    cfg = tmp_path / "tsconfig.json"
    _write(cfg, _SRC_ALIAS)
    assert read_project(tmp_path).aliases == {"@/": [tmp_path / "src"]}

    # Change the file; without clear_cache the cached result is returned.
    _write(cfg, {"compilerOptions": {"baseUrl": ".", "paths": {"@/*": ["./lib/*"]}}})
    assert read_project(tmp_path).aliases == {"@/": [tmp_path / "src"]}

    clear_cache()
    assert read_project(tmp_path).aliases == {"@/": [tmp_path / "lib"]}


def test_jsconfig_is_read_when_no_tsconfig(tmp_path: Path) -> None:
    _write(tmp_path / "jsconfig.json", _SRC_ALIAS)
    assert read_project(tmp_path).aliases == {"@/": [tmp_path / "src"]}


def test_base_url_exposed(tmp_path: Path) -> None:
    _write(tmp_path / "jsconfig.json", {"compilerOptions": {"baseUrl": "./src/"}})
    assert read_project(tmp_path).base_url == tmp_path / "src"


def test_paths_pointing_at_missing_dirs_are_kept_but_harmless(tmp_path: Path) -> None:
    # "./src/..." relative to a baseUrl that is already "./src/" doubles the folder.
    (tmp_path / "src" / "services").mkdir(parents=True)
    _write(
        tmp_path / "jsconfig.json",
        {
            "compilerOptions": {
                "baseUrl": "./src/",
                "paths": {"services/*": ["./src/services/*"]},
            }
        },
    )
    assert read_project(tmp_path) == JsProject(
        aliases={"services/": [tmp_path / "src" / "src" / "services"]},
        base_url=tmp_path / "src",
    )


@pytest.mark.parametrize("comment", ["", "/* block */", "// inline"])
def test_comment_markers_inside_strings_survive(tmp_path: Path, comment: str) -> None:
    # "@/*" opens and "src/**/*.ts" closes what a naive strip reads as a block comment.
    _write(
        tmp_path / "tsconfig.json",
        f"""{{
        "compilerOptions": {{"baseUrl": ".", "paths": {{"@/*": ["./src/*"]}}}}, {comment}
        "include": ["src/**/*.ts"]
    }}""",
    )
    assert read_project(tmp_path).aliases == {"@/": [tmp_path / "src"]}


def test_trailing_comma_inside_a_string_is_kept(tmp_path: Path) -> None:
    _write(tmp_path / "tsconfig.json", '{"compilerOptions": {"baseUrl": ".", "paths": {"a,]/*": ["./x/*",],},},}')
    assert read_project(tmp_path).aliases == {"a,]/": [tmp_path / "x"]}


@pytest.mark.parametrize(("files", "cut"), [(6, False), (7, True)])
def test_extends_chain_past_the_bound_is_reported(tmp_path: Path, files: int, cut: bool) -> None:
    for i in range(files):
        _write(tmp_path / f"c{i}.json", {"extends": f"./c{i + 1}"} if i < files - 1 else {})
    _write(tmp_path / "c0.json", {"extends": "./c1"})
    (tmp_path / "c0.json").rename(tmp_path / "tsconfig.json")
    assert read_project(tmp_path).unreadable == ((tmp_path / "c6.json",) if cut else ())
