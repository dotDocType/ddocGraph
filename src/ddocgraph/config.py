"""Strict per-project TOML configuration: no code defaults, unknown keys are errors."""

from __future__ import annotations

import hashlib
import json
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from sqlglot.dialects.dialect import Dialect

from ddocgraph.errors import ConfigError

ENV_DB_PATH = "DDOCGRAPH_DB_PATH"
ENV_EMBEDDING_URL = "DDOCGRAPH_EMBEDDING_URL"

SECTION_FOR_EXTRACTOR: dict[str, str] = {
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

# Sub-tables of [db] that are required by a specific extractor.
_DB_SUBTABLE_FOR_EXTRACTOR = {"ef6_tables": "ef6", "raw_sql": "raw_sql"}


@dataclass(frozen=True)
class ProjectConfig:
    name: str
    root: Path


@dataclass(frozen=True)
class StorageConfig:
    db_path: Path


@dataclass(frozen=True)
class ScanConfig:
    include: tuple[str, ...]
    exclude: tuple[str, ...]
    test_globs: tuple[str, ...]
    respect_gitignore: bool


@dataclass(frozen=True)
class ExtractorsConfig:
    enabled: tuple[str, ...]


@dataclass(frozen=True)
class DotnetConfig:
    solutions: tuple[str, ...]
    namespace_prefixes: tuple[str, ...]


@dataclass(frozen=True)
class RoslynConfig:
    timeout_seconds: int


@dataclass(frozen=True)
class RoutesConfig:
    controller_globs: tuple[str, ...]
    auth_attributes: tuple[str, ...]


@dataclass(frozen=True)
class MessagingConfig:
    dispatch_methods: tuple[str, ...]
    message_suffixes: tuple[str, ...]
    handler_methods: tuple[str, ...]
    handler_interfaces: tuple[str, ...]


@dataclass(frozen=True)
class Ef6Config:
    config_base_types: tuple[str, ...]
    pluralize: bool
    schema_attributes: tuple[str, ...]


@dataclass(frozen=True)
class RawSqlConfig:
    call_methods: tuple[str, ...]
    exclude: tuple[str, ...]


@dataclass(frozen=True)
class DbConfig:
    dialect: str
    default_schema: str
    ef6: Ef6Config | None
    raw_sql: RawSqlConfig | None


@dataclass(frozen=True)
class JsConfig:
    projects: tuple[str, ...]
    module_dirs: tuple[str, ...]
    extensions: tuple[str, ...]
    module_ref_calls: tuple[str, ...]


@dataclass(frozen=True)
class GitConfig:
    log_depth: int
    cochange_threshold: int


@dataclass(frozen=True)
class EmbeddingConfig:
    url: str
    dimensions: int
    batch_size: int
    max_concurrency: int
    retry_attempts: int
    timeout_seconds: int
    model: str | None
    query_prefix: str | None
    task_passage: str | None
    task_query: str | None


@dataclass(frozen=True)
class ViewConfig:
    host: str
    port: int


@dataclass(frozen=True)
class Config:
    project: ProjectConfig
    storage: StorageConfig
    scan: ScanConfig
    extractors: ExtractorsConfig
    dotnet: DotnetConfig | None
    roslyn: RoslynConfig | None
    routes: RoutesConfig | None
    messaging: MessagingConfig | None
    db: DbConfig | None
    js: JsConfig | None
    git: GitConfig | None
    embedding: EmbeddingConfig | None
    view: ViewConfig | None
    config_path: Path
    config_hash: str


# Minimum allowed value per int key.
_INT_MINIMUMS = {
    "roslyn.timeout_seconds": 1,
    "git.log_depth": 1,
    "git.cochange_threshold": 1,
    "embedding.dimensions": 1,
    "embedding.batch_size": 1,
    "embedding.max_concurrency": 1,
    "embedding.timeout_seconds": 1,
    "embedding.retry_attempts": 0,
    "view.port": 0,
}

# The screen is local: its server never listens on another address.
_VIEW_HOSTS = ("127.0.0.1", "localhost")
_MAX_PORT = 65535

# Keys that locate the graph rather than shape it; excluded from config_hash.
_HASH_EXCLUDED = {"storage": "db_path", "embedding": "url"}

# Field kinds: "str", "int", "bool", "strlist".
_KINDS = {"str": str, "int": int, "bool": bool}


class _Reader:
    def __init__(self, config_path: Path, env: Mapping[str, str]):
        self.config_path = config_path
        self.env = env

    def fail(self, message: str) -> ConfigError:
        return ConfigError(f"{message} (config file: {self.config_path})")

    def table(
        self,
        name: str,
        data: object,
        required: Mapping[str, str],
        optional: Mapping[str, str] = {},
        env_keys: Mapping[str, str] = {},
        nested: tuple[str, ...] = (),
    ) -> dict:
        """Validate one table; return its values (nested tables are left as raw dicts)."""
        if not isinstance(data, dict):
            raise self.fail(f"[{name}] must be a table")
        known = set(required) | set(optional) | set(nested)
        for key in data:
            if key not in known:
                raise self.fail(f"Unknown key '{name}.{key}'")
        out: dict = {}
        for key, kind in {**required, **optional}.items():
            if key in data:
                label = f"{name}.{key}"
                out[key] = self.value(label, data[key], kind)
                if kind == "str" and key in required and out[key] == "":
                    env_var = env_keys.get(key)
                    hint = f" (from {env_var})" if env_var and env_var in self.env else ""
                    raise self.fail(f"'{label}' must not be empty{hint}")
                if kind == "int" and label in _INT_MINIMUMS and out[key] < _INT_MINIMUMS[label]:
                    raise self.fail(f"'{label}' must be >= {_INT_MINIMUMS[label]}")
            elif key in optional:
                out[key] = None
            else:
                hint = f"; or set {env_keys[key]}" if key in env_keys else ""
                raise self.fail(f"Missing required key '{name}.{key}'{hint}")
        for key in nested:
            if key in data:
                out[key] = data[key]
        return out

    def value(self, label: str, raw: object, kind: str):
        if kind == "strlist":
            if not isinstance(raw, list) or not all(isinstance(x, str) for x in raw):
                raise self.fail(f"'{label}' must be a list of strings")
            return tuple(raw)
        expected = _KINDS[kind]
        if not isinstance(raw, expected) or (kind == "int" and isinstance(raw, bool)):
            raise self.fail(f"'{label}' must be of type {kind}")
        return raw


def _resolve(base: Path, value: str) -> Path:
    path = Path(value)
    return (path if path.is_absolute() else base / path).resolve()


def load_config(path: Path, env: Mapping[str, str]) -> Config:
    path = Path(path)
    if not path.is_file():
        raise ConfigError(f"Config file not found: {path}")
    path = path.resolve()
    rd = _Reader(path, env)
    try:
        # utf-8-sig: editors and Windows shells may prepend a BOM.
        text = path.read_text(encoding="utf-8-sig")
        if "\0" in text:  # UTF-16 without a byte order mark decodes as UTF-8 with NULs
            raise rd.fail("The file must be UTF-8: it contains NUL characters")
        raw = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise rd.fail(f"Invalid TOML: {exc}") from exc
    except UnicodeDecodeError as exc:
        raise rd.fail(f"The file must be UTF-8: {exc}") from exc

    known_sections = {
        "project", "storage", "scan", "extractors", "dotnet", "roslyn",
        "routes", "messaging", "db", "js", "git", "embedding", "view",
    }  # fmt: skip
    for name in raw:
        if name not in known_sections:
            raise rd.fail(f"Unknown section '[{name}]'")
    # [storage] holds only db_path, so a committed config may omit it when env supplies it.
    if "storage" not in raw and ENV_DB_PATH in env:
        raw["storage"] = {}
    for name in ("project", "storage", "scan", "extractors"):
        if name not in raw:
            hint = f" (or set {ENV_DB_PATH})" if name == "storage" else ""
            raise rd.fail(f"Missing required section '[{name}]'{hint}")

    # Environment values win over the file; they are merged before validation and hashing.
    if ENV_DB_PATH in env and isinstance(raw["storage"], dict):
        raw["storage"] = {**raw["storage"], "db_path": env[ENV_DB_PATH]}
    if ENV_EMBEDDING_URL in env and isinstance(raw.get("embedding"), dict):
        raw["embedding"] = {**raw["embedding"], "url": env[ENV_EMBEDDING_URL]}

    project = rd.table("project", raw["project"], {"name": "str", "root": "str"})
    storage = rd.table(
        "storage", raw["storage"], {"db_path": "str"}, env_keys={"db_path": ENV_DB_PATH}
    )
    scan = rd.table(
        "scan",
        raw["scan"],
        {
            "include": "strlist",
            "exclude": "strlist",
            "test_globs": "strlist",
            "respect_gitignore": "bool",
        },
    )
    extractors = rd.table("extractors", raw["extractors"], {"enabled": "strlist"})

    enabled = extractors["enabled"]
    for name in enabled:
        if enabled.count(name) > 1:
            raise rd.fail(f"Duplicate extractor '{name}' in extractors.enabled")
        if name not in SECTION_FOR_EXTRACTOR:
            raise rd.fail(
                f"Unknown extractor '{name}' in extractors.enabled; "
                f"known: {', '.join(SECTION_FOR_EXTRACTOR)}"
            )
    for name in enabled:
        section = SECTION_FOR_EXTRACTOR[name]
        if section not in raw:
            raise rd.fail(f"Extractor '{name}' is enabled but section [{section}] is missing")
    # The exporter is given the solutions of [dotnet].
    if "roslyn" in enabled and "dotnet" not in raw:
        raise rd.fail("Extractor 'roslyn' is enabled but section [dotnet] is missing")

    dotnet = roslyn = routes = messaging = db = js = git = embedding = view = None
    if "dotnet" in raw:
        dotnet = DotnetConfig(
            **rd.table(
                "dotnet", raw["dotnet"],
                {"solutions": "strlist", "namespace_prefixes": "strlist"},
            )
        )  # fmt: skip
    if "roslyn" in raw:
        roslyn = RoslynConfig(**rd.table("roslyn", raw["roslyn"], {"timeout_seconds": "int"}))
    if "routes" in raw:
        routes = RoutesConfig(
            **rd.table(
                "routes", raw["routes"],
                {"controller_globs": "strlist", "auth_attributes": "strlist"},
            )
        )  # fmt: skip
    if "messaging" in raw:
        messaging = MessagingConfig(
            **rd.table(
                "messaging", raw["messaging"],
                {
                    "dispatch_methods": "strlist",
                    "message_suffixes": "strlist",
                    "handler_methods": "strlist",
                    "handler_interfaces": "strlist",
                },
            )
        )  # fmt: skip
    if "db" in raw:
        d = rd.table(
            "db", raw["db"],
            {"dialect": "str", "default_schema": "str"},
            nested=("ef6", "raw_sql"),
        )  # fmt: skip
        ef6 = raw_sql = None
        if "ef6" in d:
            ef6 = Ef6Config(
                **rd.table(
                    "db.ef6", d["ef6"],
                    {"config_base_types": "strlist", "pluralize": "bool", "schema_attributes": "strlist"},
                )
            )  # fmt: skip
        if "raw_sql" in d:
            raw_sql = RawSqlConfig(
                **rd.table(
                    "db.raw_sql", d["raw_sql"],
                    {"call_methods": "strlist", "exclude": "strlist"},
                )
            )  # fmt: skip
        for extractor, sub in _DB_SUBTABLE_FOR_EXTRACTOR.items():
            if extractor in enabled and (ef6 if sub == "ef6" else raw_sql) is None:
                raise rd.fail(f"Extractor '{extractor}' is enabled but section [db.{sub}] is missing")
        if "raw_sql" in enabled:
            try:
                Dialect.get_or_raise(d["dialect"])
            except ValueError as exc:
                raise rd.fail(f"Invalid 'db.dialect': {exc}") from exc
        db = DbConfig(d["dialect"], d["default_schema"], ef6, raw_sql)
    if "js" in raw:
        js = JsConfig(
            **rd.table(
                "js", raw["js"],
                {
                    "projects": "strlist",
                    "module_dirs": "strlist",
                    "extensions": "strlist",
                    "module_ref_calls": "strlist",
                },
            )
        )  # fmt: skip
    if "git" in raw:
        git = GitConfig(
            **rd.table("git", raw["git"], {"log_depth": "int", "cochange_threshold": "int"})
        )
    if "embedding" in raw:
        embedding = EmbeddingConfig(
            **rd.table(
                "embedding", raw["embedding"],
                {
                    "url": "str",
                    "dimensions": "int",
                    "batch_size": "int",
                    "max_concurrency": "int",
                    "retry_attempts": "int",
                    "timeout_seconds": "int",
                },
                optional={"model": "str", "query_prefix": "str", "task_passage": "str", "task_query": "str"},
                env_keys={"url": ENV_EMBEDDING_URL},
            )
        )  # fmt: skip

    if "view" in raw:
        view = ViewConfig(**rd.table("view", raw["view"], {"host": "str", "port": "int"}))
        if view.host not in _VIEW_HOSTS:
            raise rd.fail(f"'view.host' must be {' or '.join(_VIEW_HOSTS)}: the screen is only for this machine")
        if view.port > _MAX_PORT:
            raise rd.fail(f"'view.port' must be <= {_MAX_PORT}")

    base = path.parent
    root = _resolve(base, project["root"])
    if not root.is_dir():
        raise rd.fail(f"project.root does not exist or is not a directory: {root}")

    hashed = {
        section: (
            {k: v for k, v in values.items() if k != _HASH_EXCLUDED[section]}
            if section in _HASH_EXCLUDED and isinstance(values, dict)
            else values
        )
        for section, values in raw.items()
        if section != "view"  # it does not shape the graph
    }
    canonical = json.dumps(hashed, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    config_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    return Config(
        project=ProjectConfig(name=project["name"], root=root),
        storage=StorageConfig(db_path=_resolve(base, storage["db_path"])),
        scan=ScanConfig(**scan),
        extractors=ExtractorsConfig(enabled=enabled),
        dotnet=dotnet,
        roslyn=roslyn,
        routes=routes,
        messaging=messaging,
        db=db,
        js=js,
        git=git,
        embedding=embedding,
        view=view,
        config_path=path,
        config_hash=config_hash,
    )
