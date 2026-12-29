"""Import edges for JS, TS and Vue projects."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from conftest import make_config
from ddocgraph.context import BuildContext
from ddocgraph.errors import ConfigError
from ddocgraph.extractors import files
from ddocgraph.extractors.base import ExtractionResult
from ddocgraph.extractors.js_imports import extract, import_specifiers, script_blocks
from ddocgraph.inventory import assign_modules, walk
from ddocgraph.models import Constraint, EdgeType, NodeType, SourceKind, Tier

FIXTURES = Path(__file__).parent / "fixtures"
JS = FIXTURES / "js_small"
VUE = FIXTURES / "vue_small"
EXTENSIONS = [".js", ".jsx", ".ts", ".tsx", ".vue"]
CALLS = ["jest.mock", "jest.requireActual"]
_OUTCOMES = (
    "imports_linked",
    "import_target_not_in_graph",
    "imports_external",
    "imports_unknown_package",
    "imports_unresolved",
)


def _tree(tmp_path: Path, contents: dict[str, str]) -> Path:
    root = tmp_path / "repo"
    for rel, body in contents.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8", newline="\n")
    return root


def _ctx(
    tmp_path: Path, root: Path, module_dirs=("src",), calls=CALLS, exclude=(), projects=(".",)
) -> BuildContext:
    config = make_config(
        tmp_path,
        root,
        scan={
            "include": ["**/*"],
            "exclude": list(exclude),
            "test_globs": ["**/*.test.js"],
            "respect_gitignore": False,
        },
        extractors={"enabled": ["files", "js_imports"]},
        js={
            "projects": list(projects),
            "module_dirs": list(module_dirs),
            "extensions": EXTENSIONS,
            "module_ref_calls": list(calls),
        },
    )
    ctx = BuildContext(config, assign_modules(walk(config, ExtractionResult()), {}))
    ctx.add_result("files", files.extract(ctx))
    return ctx


def _run(tmp_path: Path, root: Path, **kwargs) -> ExtractionResult:
    return extract(_ctx(tmp_path, root, **kwargs))


def _pairs(result: ExtractionResult) -> set[tuple[str, str]]:
    return {(e.source_id.removeprefix("file:"), e.target_id.removeprefix("file:")) for e in result.edges}


def _count(result: ExtractionResult, key: str) -> int:
    return result.counters.get(key, 0)


def test_relative_import_with_js_extension(tmp_path):
    result = _run(tmp_path, JS)
    assert ("src/services/orders.js", "src/services/format.js") in _pairs(result)
    edge = next(e for e in result.edges if e.target_id == "file:src/services/format.js")
    assert (edge.type, edge.source_kind) == (EdgeType.DEPENDS_ON, SourceKind.JS_IMPORT)
    assert (edge.confidence, edge.constraint, edge.tier) == (0.9, Constraint.MUST, Tier.INFERRED)


def test_index_file_resolution(tmp_path):
    assert ("src/components/App.jsx", "src/services/index.js") in _pairs(_run(tmp_path, JS))


def test_bare_root_import_resolves_through_base_url(tmp_path):
    result = _run(tmp_path, JS, module_dirs=())
    assert ("src/services/orders.js", "src/utilities/request/http_client.js") in _pairs(result)


def test_bare_root_import_resolves_through_module_dirs_without_jsconfig(tmp_path):
    root = _tree(tmp_path, {"src/a.js": 'import b from "lib/b";', "src/lib/b.js": ""})
    assert _pairs(_run(tmp_path, root)) == {("src/a.js", "src/lib/b.js")}


def test_broken_paths_alias_falls_through_to_base_url(tmp_path):
    root = _tree(
        tmp_path,
        {
            "jsconfig.json": json.dumps(
                {"compilerOptions": {"baseUrl": "./src/", "paths": {"lib/*": ["./src/lib/*"]}}}
            ),
            "src/a.js": 'import b from "lib/b";\nimport c from "lib/missing";',
            "src/lib/b.js": "",
        },
    )
    result = _run(tmp_path, root, module_dirs=())
    assert _pairs(result) == {("src/a.js", "src/lib/b.js")}
    assert result.samples["imports_unresolved"] == ["src/a.js -> lib/missing"]


def test_alias_longest_prefix_wins(tmp_path):
    root = _tree(
        tmp_path,
        {
            "tsconfig.json": json.dumps(
                {"compilerOptions": {"paths": {"@/*": ["./src/*"], "@/ui/*": ["./lib/ui/*"]}}}
            ),
            "src/a.ts": 'import b from "@/ui/button";',
            "src/ui/button.ts": "",
            "lib/ui/button.ts": "",
        },
    )
    assert _pairs(_run(tmp_path, root)) == {("src/a.ts", "lib/ui/button.ts")}


@pytest.mark.parametrize(
    ("paths", "declared"),
    [
        ({"@": ["./src"], "@/*": ["./src/*"]}, "@reduxjs/toolkit"),
        ({"vue": ["./src/vue-shim"]}, "vuex"),
        ({"@": ["./src"]}, "@components/x"),
    ],
)
def test_exact_alias_matches_only_the_identical_specifier(tmp_path, paths, declared):
    root = _tree(
        tmp_path,
        {
            "tsconfig.json": json.dumps({"compilerOptions": {"paths": paths}}),
            "package.json": json.dumps({"dependencies": {declared: "1"}}),
            "src/a.ts": f'import b from "{declared}";',
            "src/components/x.ts": "",
        },
    )
    result = _run(tmp_path, root, module_dirs=())
    assert result.samples["imports_external"] == [f"src/a.ts -> {declared}"]
    assert result.edges == []


def test_exact_alias_resolves_its_own_specifier(tmp_path):
    root = _tree(
        tmp_path,
        {
            "tsconfig.json": json.dumps({"compilerOptions": {"paths": {"@": ["./src"]}}}),
            "a.ts": 'import b from "@";',
            "src/index.ts": "",
        },
    )
    assert _pairs(_run(tmp_path, root, module_dirs=())) == {("a.ts", "src/index.ts")}


def test_package_import_is_external_not_unresolved(tmp_path):
    result = _run(tmp_path, JS)
    assert _count(result, "imports_external") == 2
    assert result.samples["imports_external"] == [
        "src/components/App.jsx -> react",
        "src/components/App.jsx -> @reduxjs/toolkit",
    ]
    assert _count(result, "imports_unresolved") == 0
    assert _count(result, "imports_unknown_package") == 0


def test_missing_file_under_base_url_is_unresolved_not_external(tmp_path):
    root = _tree(
        tmp_path,
        {
            "package.json": '{"dependencies": {"utilities": "1"}}',
            "src/a.js": 'import b from "utilities/nope";\nimport c from "./nope";',
            "src/utilities/x.js": "",
        },
    )
    result = _run(tmp_path, root)
    assert _count(result, "imports_unresolved") == 2
    assert _count(result, "imports_external") == 0


def test_undeclared_package_is_counted_apart(tmp_path):
    root = _tree(
        tmp_path,
        {
            "package.json": '{"peerDependencies": {"@a/b": "1"}}',
            "a.js": 'import x from "lodash";\nimport fs from "fs";\n'
            'import p from "node:path";\nimport y from "@a/b/deep";',
        },
    )
    result = _run(tmp_path, root)
    assert result.samples["imports_unknown_package"] == ["a.js -> lodash", "a.js -> fs"]
    assert _count(result, "imports_external") == 2


def test_module_ref_call_links_a_module_the_test_never_imports(tmp_path):
    root = _tree(tmp_path, {"src/a.test.js": 'jest.mock("services/x");', "src/services/x.js": ""})
    result = _run(tmp_path, root)
    assert _pairs(result) == {("src/a.test.js", "src/services/x.js")}
    assert _count(result, "module_refs_total") == 1
    assert _count(result, "imports_total") == 1


def test_module_ref_calls_come_from_config(tmp_path):
    root = _tree(tmp_path, {"src/a.test.js": 'jest.mock("services/x");', "src/services/x.js": ""})
    result = _run(tmp_path, root, calls=())
    assert result.edges == []
    assert _count(result, "module_refs_total") == 0


def test_module_ref_call_name_matches_whole(tmp_path):
    body = (
        'myjest.mock("./b");\njest.mocked("./b");\nx.jest.mock("./b");\n'
        'jest.mock <Type<string>> (\n  `./b`\n);\n'
        'const m = { ...jest.requireActual("./c"), ...require("./d") };\n'
    )
    root = _tree(tmp_path, {"a.js": body, "b.js": "", "c.js": "", "d.js": ""})
    result = _run(tmp_path, root)
    assert _pairs(result) == {("a.js", "b.js"), ("a.js", "c.js"), ("a.js", "d.js")}
    assert _count(result, "module_refs_total") == 2
    assert _count(result, "imports_total") == 3


@pytest.mark.parametrize(
    "call",
    [
        "jest.mock<() => void>('./b')",
        "jest.mock<Map<string, () => void>>('./b')",
        "jest\n  .mock('./b')",
        "jest?.mock('./b')",
    ],
)
def test_module_ref_call_shapes(tmp_path, call):
    root = _tree(tmp_path, {"a.test.js": call, "b.js": "", "package.json": "{}"})
    assert _pairs(_run(tmp_path, root)) == {("a.test.js", "b.js")}


def test_catch_all_alias_keeps_packages_external(tmp_path):
    root = _tree(
        tmp_path,
        {
            "a.js": 'import "react"; import "lib/b"; import "nowhere";',
            "types/lib/b.js": "",
            "package.json": '{"dependencies": {"react": "1"}}',
            "tsconfig.json": '{"compilerOptions": {"baseUrl": ".", "paths": {"*": ["types/*"]}}}',
        },
    )
    result = _run(tmp_path, root)
    assert _pairs(result) == {("a.js", "types/lib/b.js")}
    assert _count(result, "imports_external") == _count(result, "imports_unknown_package") == 1
    assert _count(result, "imports_unresolved") == 0


def test_missing_project_directory_is_config_error(tmp_path):
    root = _tree(tmp_path, {"web/a.js": ""})
    with pytest.raises(ConfigError, match=r"js\.projects.*wbe.*config file"):
        _run(tmp_path, root, projects=["wbe"])


@pytest.mark.parametrize("project", ["..", "../other"])
def test_project_outside_the_root_is_config_error(tmp_path, project):
    (tmp_path / "other").mkdir()
    root = _tree(tmp_path, {"web/a.js": ""})
    with pytest.raises(ConfigError, match=r"js\.projects.*under the root"):
        _run(tmp_path, root, projects=[project])


def test_comment_after_a_template_with_an_escaped_newline(tmp_path):
    code = "const q = `a \\\nb`;\n// import './c'\nconst r = `x`;\nimport './b'"
    root = _tree(tmp_path, {"a.js": code, "b.js": "", "c.js": ""})
    assert _pairs(_run(tmp_path, root)) == {("a.js", "b.js")}


def test_file_outside_every_project_is_counted(tmp_path):
    root = _tree(tmp_path, {"web/a.js": 'import "./b";', "web/b.js": "", "tools/c.js": 'import "./d";'})
    result = _run(tmp_path, root, projects=["web"])
    assert _pairs(result) == {("web/a.js", "web/b.js")}
    assert result.counters["js_files_outside_projects"] == 1
    assert result.samples["js_files_outside_projects"] == ["tools/c.js"]


@pytest.mark.parametrize(("jsconfig", "extended"), [("{oops", None), ('{"extends": "./base"}', "{oops")])
def test_unreadable_project_files_are_counted(tmp_path, jsconfig, extended):
    contents = {"a.js": "", "jsconfig.json": jsconfig, "package.json": "{oops"}
    if extended:
        contents["base.json"] = extended
    result = _run(tmp_path, _tree(tmp_path, contents))
    assert result.counters["js_config_unreadable"] == result.counters["js_package_json_unreadable"] == 1
    (sample,) = result.samples["js_config_unreadable"]
    assert sample.endswith("base.json" if extended else "jsconfig.json")


def test_readable_project_files_are_not_counted(tmp_path):
    counters = _run(tmp_path, JS).counters
    assert "js_config_unreadable" not in counters and "js_package_json_unreadable" not in counters


def test_name_too_long_for_the_file_system_is_not_found(tmp_path):
    """Fails without `os.path` on Python 3.12 and 3.13 only, where `Path.is_file` raises."""
    name = "x" * 300
    result = _run(tmp_path, _tree(tmp_path, {"a.js": f'import "./{name}"; import "{name}";'}))
    assert _count(result, "imports_unresolved") == _count(result, "imports_unknown_package") == 1


def test_module_ref_with_a_variable_is_counted(tmp_path):
    body = 'const n = "./b";\njest.mock(n);\njest.mock(`./${n}`);\njest.mock("./" + n);\n'
    result = _run(tmp_path, _tree(tmp_path, {"a.js": body, "b.js": ""}))
    assert result.edges == []
    assert _count(result, "module_ref_not_literal") == 3
    assert result.samples["module_ref_not_literal"] == ["a.js:2", "a.js:3", "a.js:4"]
    assert _count(result, "imports_total") == 0


def test_import_and_mock_of_one_module_are_one_edge(tmp_path):
    body = 'import b from "./b";\njest.mock("./b");\n'
    result = _run(tmp_path, _tree(tmp_path, {"a.js": body, "b.js": ""}))
    assert len(result.edges) == 1
    assert _count(result, "imports_linked") == 2


def test_import_counters_add_up(tmp_path):
    body = (
        'import a from "./b";\nimport c from "./hidden.bin";\nimport r from "react";\n'
        'import u from "unknown";\nimport m from "./missing";\njest.mock("./b");\n'
    )
    root = _tree(
        tmp_path,
        {"package.json": '{"dependencies": {"react": "1"}}', "a.js": body, "b.js": "", "hidden.bin": ""},
    )
    result = _run(tmp_path, root, exclude=("hidden.bin",))
    assert _count(result, "imports_total") == 6
    assert [_count(result, k) for k in _OUTCOMES] == [2, 1, 1, 1, 1]
    assert result.samples["import_target_not_in_graph"] == ["a.js -> ./hidden.bin"]
    for key in ("imports_total", "module_refs_total", *_OUTCOMES):
        assert result.samples[key]


def test_js_module_ref_calls_required(tmp_path):
    with pytest.raises(ConfigError, match="js.module_ref_calls"):
        make_config(tmp_path, tmp_path, js={"projects": [], "module_dirs": [], "extensions": []})


def test_require_relative(tmp_path):
    root = _tree(tmp_path, {"a.js": 'const b = require("./b");', "b.js": ""})
    assert _pairs(_run(tmp_path, root)) == {("a.js", "b.js")}


def test_dynamic_import(tmp_path):
    root = _tree(tmp_path, {"a.js": 'const b = () => import(/* chunk */ "./b");', "b.js": ""})
    assert _pairs(_run(tmp_path, root)) == {("a.js", "b.js")}


def test_reexport_star(tmp_path):
    assert ("src/services/index.js", "src/services/orders.js") in _pairs(_run(tmp_path, JS))
    text = 'export * as ns from "./a";\nexport {\n  x,\n  y as z,\n} from "./b";\nexport type { T } from "./c";'
    assert import_specifiers(text) == ["./a", "./b", "./c"]


def test_side_effect_import_of_scss(tmp_path):
    assert ("src/components/App.jsx", "src/components/App.scss") in _pairs(_run(tmp_path, JS))


def test_commented_import_ignored(tmp_path):
    text = (
        '// import a from "./a";\n/* require("./b") */\nconst u = "//x"; const g = "src/**";\n'
        'const r = s.replace(/\\/*$/, "");\nimport c from "./c"; /* tail */'
    )
    assert import_specifiers(text) == ["./c"]


def test_test_file_edges_come_from_test_file_nodes(tmp_path):
    ctx = _ctx(tmp_path, JS)
    result = extract(ctx)
    source = "file:src/services/orders.test.js"
    assert ctx.nodes[source].type == NodeType.TEST_FILE
    assert {e.target_id for e in result.edges if e.source_id == source} == {
        "file:src/services/orders.js",
        "file:src/utilities/request/http_client.js",
    }


def test_vue_script_setup_imports_extracted(tmp_path):
    result = _run(tmp_path, VUE)
    setup = "src/components/Setup.vue"
    assert {t for s, t in _pairs(result) if s == setup} == {
        "src/types.ts",
        "src/composables/useThing.ts",
        "src/widgets/Panel.tsx",
    }


def test_vue_two_script_blocks_both_read(tmp_path):
    result = _run(tmp_path, VUE)
    two = "src/components/TwoScripts.vue"
    assert {t for s, t in _pairs(result) if s == two} == {"src/types.ts", "src/components/Setup.vue"}


def test_script_blocks_preserve_line_numbers():
    text = (
        '<template/>\n<script generic="T extends Record<string, T>">\nimport a from "a";\n</script>\n\n'
        "<script setup>\nimport b from 'b';\n</script>\n"
    )
    lines = script_blocks(text).split("\n")
    assert lines[2] == 'import a from "a";'
    assert lines[6] == "import b from 'b';"
    assert script_blocks("<template><p/></template>") == ""


def test_vue_template_text_resembling_import_ignored(tmp_path):
    result = _run(tmp_path, VUE)
    assert not [p for p in _pairs(result) if p[0] == "src/components/TemplateOnly.vue"]


def test_vue_without_script_counted(tmp_path):
    result = _run(tmp_path, VUE)
    assert _count(result, "vue_files_without_script") == 1
    assert result.samples["vue_files_without_script"] == ["src/components/TemplateOnly.vue"]


def test_tsx_and_ts_candidates(tmp_path):
    root = _tree(
        tmp_path,
        {"a.ts": 'import b from "./b";\nimport c from "./c";', "b.ts": "", "c/index.tsx": ""},
    )
    assert _pairs(_run(tmp_path, root)) == {("a.ts", "b.ts"), ("a.ts", "c/index.tsx")}
