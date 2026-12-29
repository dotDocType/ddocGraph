import pytest
from conftest import make_config, write_config, write_toml

from ddocgraph.config import SECTION_FOR_EXTRACTOR, load_config
from ddocgraph.errors import ConfigError

MESSAGING = {
    "dispatch_methods": ["Send"],
    "message_suffixes": ["Command"],
    "handler_methods": ["Handle"],
    "handler_interfaces": ["IHandler"],
}
EMBEDDING = {
    "url": "from-file",
    "dimensions": 8,
    "batch_size": 4,
    "max_concurrency": 2,
    "retry_attempts": 1,
    "timeout_seconds": 5,
}


@pytest.fixture
def root(tmp_path):
    r = tmp_path / "repo"
    r.mkdir()
    return r


def test_minimal_valid_config_loads(tmp_path, root):
    cfg = make_config(tmp_path, root)
    assert cfg.project.name == "demo"
    assert cfg.project.root.is_absolute() and cfg.project.root == root.resolve()
    assert cfg.storage.db_path.is_absolute()
    assert cfg.extractors.enabled == ("files",)
    assert cfg.embedding is None and cfg.messaging is None
    assert cfg.config_path.is_absolute()


def test_missing_config_path_is_error(tmp_path):
    missing = tmp_path / "nope.toml"
    with pytest.raises(ConfigError, match="nope.toml"):
        load_config(missing, {})


def test_missing_required_key_names_the_key(tmp_path, root):
    path = write_config(tmp_path, root, storage={})
    with pytest.raises(ConfigError) as exc:
        load_config(path, {})
    assert "storage.db_path" in str(exc.value)
    assert "DDOCGRAPH_DB_PATH" in str(exc.value)


def test_env_supplies_db_path_and_embedding_url(tmp_path, root):
    path = write_config(
        tmp_path, root, storage={"db_path": "file.db"}, embedding=dict(EMBEDDING)
    )
    env = {"DDOCGRAPH_DB_PATH": str(tmp_path / "env.db"), "DDOCGRAPH_EMBEDDING_URL": "from-env"}
    cfg = load_config(path, env)
    assert cfg.storage.db_path == (tmp_path / "env.db").resolve()
    assert cfg.embedding.url == "from-env"

    no_url = {k: v for k, v in EMBEDDING.items() if k != "url"}
    path = write_config(tmp_path, root, embedding=no_url)
    assert load_config(path, {"DDOCGRAPH_EMBEDDING_URL": "x"}).embedding.url == "x"
    with pytest.raises(ConfigError, match="DDOCGRAPH_EMBEDDING_URL"):
        load_config(path, {})


def test_enabled_extractor_requires_its_section(tmp_path, root):
    with pytest.raises(ConfigError, match=r"\[messaging\]"):
        make_config(tmp_path, root, extractors={"enabled": ["messaging"]})


def test_enabled_extractor_with_section_loads(tmp_path, root):
    cfg = make_config(
        tmp_path, root, extractors={"enabled": ["messaging"]}, messaging=MESSAGING
    )
    assert cfg.messaging.dispatch_methods == ("Send",)


def test_unknown_key_is_error(tmp_path, root):
    scan = {
        "include": [],
        "exclude": [],
        "test_globs": [],
        "respect_gitignore": False,
        "inculde": [],
    }
    with pytest.raises(ConfigError, match=r"scan\.inculde"):
        make_config(tmp_path, root, scan=scan)


def test_unknown_section_is_error(tmp_path, root):
    with pytest.raises(ConfigError, match="mystery"):
        make_config(tmp_path, root, mystery={"a": 1})


def test_unknown_extractor_name_is_error(tmp_path, root):
    with pytest.raises(ConfigError, match="bogus"):
        make_config(tmp_path, root, extractors={"enabled": ["bogus"]})


def test_section_for_extractor_table():
    assert SECTION_FOR_EXTRACTOR == {
        "files": "scan",
        "dotnet_projects": "dotnet",
        "csharp_refs": "dotnet",
        "routes": "routes",
        "messaging": "messaging",
        "ef6_tables": "db",
        "raw_sql": "db",
        "js_imports": "js",
        "git_cochange": "git",
        "roslyn": "roslyn",
    }


DOTNET = {"solutions": [], "namespace_prefixes": []}


@pytest.mark.parametrize("section", [{}, {"timeout_seconds": 0}], ids=["missing", "zero"])
def test_roslyn_timeout_is_required_and_positive(tmp_path, root, section):
    with pytest.raises(ConfigError, match=r"roslyn\.timeout_seconds"):
        make_config(tmp_path, root, roslyn=section)


@pytest.mark.parametrize("missing", ["roslyn", "dotnet"])
def test_roslyn_extractor_requires_its_sections(tmp_path, root, missing):
    sections = {"roslyn": {"timeout_seconds": 60}, "dotnet": DOTNET, missing: None}
    with pytest.raises(ConfigError, match=rf"\[{missing}\]"):
        make_config(tmp_path, root, extractors={"enabled": ["roslyn"]}, **sections)


def test_roslyn_section_loads(tmp_path, root):
    cfg = make_config(
        tmp_path,
        root,
        extractors={"enabled": ["roslyn"]},
        roslyn={"timeout_seconds": 60},
        dotnet=DOTNET,
    )
    assert cfg.roslyn.timeout_seconds == 60
    assert make_config(tmp_path, root).roslyn is None


@pytest.mark.parametrize("missing", list(EMBEDDING))
def test_embedding_section_requires_url_dimensions_batch_size_concurrency_retries_timeout(
    tmp_path, root, missing
):
    emb = {k: v for k, v in EMBEDDING.items() if k != missing}
    with pytest.raises(ConfigError, match=f"embedding.{missing}"):
        make_config(tmp_path, root, embedding=emb)


def test_embedding_tasks_are_optional(tmp_path, root):
    cfg = make_config(tmp_path, root, embedding=dict(EMBEDDING))
    assert cfg.embedding.task_passage is None and cfg.embedding.task_query is None
    assert cfg.embedding.model is None and cfg.embedding.query_prefix is None
    emb = {**EMBEDDING, "task_passage": "p", "task_query": "q", "model": "m", "query_prefix": "x:"}
    cfg = make_config(tmp_path, root, embedding=emb)
    assert (cfg.embedding.task_passage, cfg.embedding.task_query, cfg.embedding.model) == ("p", "q", "m")
    assert cfg.embedding.query_prefix == "x:"


def test_wrong_type_is_error(tmp_path, root):
    with pytest.raises(ConfigError, match="embedding.dimensions"):
        make_config(tmp_path, root, embedding={**EMBEDDING, "dimensions": "8"})


def test_root_relative_to_config_file(tmp_path, root):
    path = write_config(tmp_path, root, project={"name": "demo", "root": "repo"})
    assert load_config(path, {}).project.root == root.resolve()


def test_root_must_exist(tmp_path):
    with pytest.raises(ConfigError, match="project.root"):
        make_config(tmp_path, tmp_path / "absent")


def test_ef6_schema_attributes_required(tmp_path, root):
    ef6 = {"config_base_types": ["EntityTypeConfiguration"], "pluralize": False}
    db = {"dialect": "tsql", "default_schema": "dbo", "ef6": ef6}
    with pytest.raises(ConfigError, match="db.ef6.schema_attributes"):
        make_config(tmp_path, root, db=db, extractors={"enabled": ["files", "ef6_tables"]})
    cfg = make_config(tmp_path, root, db={**db, "ef6": {**ef6, "schema_attributes": ["SchemaAttribute"]}})
    assert cfg.db.ef6.schema_attributes == ("SchemaAttribute",)
    cfg = make_config(tmp_path, root, db={**db, "ef6": {**ef6, "schema_attributes": []}})
    assert cfg.db.ef6.schema_attributes == ()


def test_config_hash_changes_when_any_value_changes(tmp_path, root):
    base = make_config(tmp_path, root)
    changed_scan = {
        "include": ["**/*.cs", "**/*.md"],
        "exclude": ["**/bin/**"],
        "test_globs": ["tests/**"],
        "respect_gitignore": False,
    }
    changed = make_config(tmp_path, root, scan=changed_scan)
    assert base.config_hash != changed.config_hash
    assert base.config_hash == make_config(tmp_path, root).config_hash

    ef6 = {"config_base_types": ["EntityTypeConfiguration"], "pluralize": True, "schema_attributes": []}
    db = {"dialect": "mssql", "default_schema": "dbo", "ef6": ef6}
    with_db = make_config(tmp_path, root, db=db)
    flipped = make_config(tmp_path, root, db={**db, "ef6": {**ef6, "pluralize": False}})
    assert with_db.config_hash != flipped.config_hash

    with_emb = make_config(tmp_path, root, embedding=dict(EMBEDDING))
    other = make_config(tmp_path, root, embedding={**EMBEDDING, "batch_size": 5})
    assert with_emb.config_hash != other.config_hash


def test_config_hash_ignores_db_path_and_embedding_url(tmp_path, root):
    path = write_config(
        tmp_path, root, storage={"db_path": "file.db"}, embedding=dict(EMBEDDING)
    )
    plain = load_config(path, {}).config_hash
    env = {"DDOCGRAPH_DB_PATH": str(tmp_path / "env.db"), "DDOCGRAPH_EMBEDDING_URL": "other"}
    assert load_config(path, env).config_hash == plain
    absolute = write_config(
        tmp_path, root, storage={"db_path": str(tmp_path / "file.db")}, embedding=dict(EMBEDDING)
    )
    assert load_config(absolute, {}).config_hash == plain


def test_empty_env_db_path_is_error(tmp_path, root):
    path = write_config(tmp_path, root)
    with pytest.raises(ConfigError, match="storage.db_path") as exc:
        load_config(path, {"DDOCGRAPH_DB_PATH": ""})
    assert "DDOCGRAPH_DB_PATH" in str(exc.value)


def test_empty_required_string_in_file_is_error(tmp_path, root):
    with pytest.raises(ConfigError, match="embedding.url"):
        make_config(tmp_path, root, embedding={**EMBEDDING, "url": ""})


@pytest.mark.parametrize(
    "key,value",
    [
        ("dimensions", 0),
        ("batch_size", 0),
        ("max_concurrency", 0),
        ("timeout_seconds", 0),
        ("retry_attempts", -1),
    ],
)
def test_non_positive_ints_are_errors(tmp_path, root, key, value):
    with pytest.raises(ConfigError, match=f"embedding.{key}"):
        make_config(tmp_path, root, embedding={**EMBEDDING, key: value})


@pytest.mark.parametrize("key", ["log_depth", "cochange_threshold"])
def test_non_positive_git_ints_are_errors(tmp_path, root, key):
    git = {"log_depth": 10, "cochange_threshold": 2, key: 0}
    with pytest.raises(ConfigError, match=f"git.{key}"):
        make_config(tmp_path, root, git=git)


def test_zero_retry_attempts_is_allowed(tmp_path, root):
    cfg = make_config(tmp_path, root, embedding={**EMBEDDING, "retry_attempts": 0})
    assert cfg.embedding.retry_attempts == 0


def test_duplicate_enabled_extractor_is_error(tmp_path, root):
    with pytest.raises(ConfigError, match="files"):
        make_config(tmp_path, root, extractors={"enabled": ["files", "files"]})


def test_config_hash_stable_across_key_order(tmp_path, root):
    a = write_toml(
        tmp_path / "a.toml",
        {
            "project": {"name": "demo", "root": str(root)},
            "storage": {"db_path": str(tmp_path / "x.db")},
            "scan": {"include": [], "exclude": [], "test_globs": [], "respect_gitignore": False},
            "extractors": {"enabled": ["files"]},
        },
    )
    b = write_toml(
        tmp_path / "b.toml",
        {
            "extractors": {"enabled": ["files"]},
            "scan": {"respect_gitignore": False, "test_globs": [], "exclude": [], "include": []},
            "storage": {"db_path": str(tmp_path / "x.db")},
            "project": {"root": str(root), "name": "demo"},
        },
    )
    assert load_config(a, {}).config_hash == load_config(b, {}).config_hash


def test_no_code_default_for_patterns(tmp_path, root):
    messaging = {k: v for k, v in MESSAGING.items() if k != "dispatch_methods"}
    with pytest.raises(ConfigError, match=r"messaging\.dispatch_methods"):
        make_config(tmp_path, root, extractors={"enabled": ["files"]}, messaging=messaging)


def test_storage_section_may_be_omitted_when_env_supplies_db_path(tmp_path, root):
    path = write_config(tmp_path, root, storage=None)
    cfg = load_config(path, {"DDOCGRAPH_DB_PATH": str(tmp_path / "env.db")})
    assert cfg.storage.db_path == (tmp_path / "env.db").resolve()


def test_missing_storage_section_without_env_names_env_var(tmp_path, root):
    path = write_config(tmp_path, root, storage=None)
    with pytest.raises(ConfigError) as exc:
        load_config(path, {})
    assert "[storage]" in str(exc.value)
    assert "DDOCGRAPH_DB_PATH" in str(exc.value)


def test_config_file_with_utf8_bom_loads(tmp_path, root):
    path = write_config(tmp_path, root)
    path.write_bytes(b"\xef\xbb\xbf" + path.read_bytes())
    cfg = load_config(path, {})
    assert cfg.project.name == "demo"


@pytest.mark.parametrize("encoding", ["utf-16", "utf-16-le", "utf-16-be"])
def test_config_file_in_utf16_is_a_config_error(tmp_path, root, encoding):
    """`utf-16`, with its byte order mark, is what `>` writes in Windows PowerShell 5.1."""
    path = write_config(tmp_path, root)
    path.write_bytes(path.read_text(encoding="utf-8").encode(encoding))
    with pytest.raises(ConfigError, match=r"must be UTF-8.*config file: "):
        load_config(path, {})


def test_unknown_dialect_is_rejected_when_raw_sql_is_enabled(tmp_path, root):
    db = {"dialect": "nope", "default_schema": "dbo", "raw_sql": {"call_methods": ["Run"], "exclude": []}}
    with pytest.raises(ConfigError, match=r"db\.dialect.*config file: "):
        make_config(tmp_path, root, db=db, extractors={"enabled": ["files", "raw_sql"]})
    ok = make_config(tmp_path, root, db={**db, "dialect": "tsql"}, extractors={"enabled": ["files", "raw_sql"]})
    assert ok.db.dialect == "tsql"


def test_view_section_is_optional_and_read(tmp_path, root):
    assert make_config(tmp_path, root).view is None
    view = make_config(tmp_path, root, view={"host": "127.0.0.1", "port": 0}).view
    assert (view.host, view.port) == ("127.0.0.1", 0)


def test_view_section_does_not_make_the_graph_stale(tmp_path, root):
    before = make_config(tmp_path, root).config_hash
    assert make_config(tmp_path, root, view={"host": "localhost", "port": 1}).config_hash == before


@pytest.mark.parametrize(
    ("view", "message"),
    [
        ({"host": "0.0.0.0", "port": 1}, "view.host"),
        ({"host": "127.0.0.1", "port": 65536}, "view.port"),
        ({"host": "127.0.0.1", "port": -1}, "view.port"),
        ({"host": "127.0.0.1"}, "view.port"),
    ],
)
def test_view_section_rejects(tmp_path, root, view, message):
    with pytest.raises(ConfigError, match=message):
        make_config(tmp_path, root, view=view)
