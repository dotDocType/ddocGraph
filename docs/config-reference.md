# Configuration reference

ddocGraph reads one TOML file per project. It has no code defaults: a key is either in the file, supplied by an environment variable listed below, or an error. An unknown section or key is an error too, and every error names the config file and, where one is involved, the key.

`ddocgraph init <root>` prints a starter file (see the [README](../README.md#manual-setup)).

## General rules

- A relative `project.root` or `storage.db_path` is resolved against the directory of the config file, not against the working directory.
- The file must be UTF-8; a byte order mark is accepted. Windows PowerShell 5.1 writes UTF-16 with `>`, so use `Out-File -Encoding utf8` there.
- On Windows, write paths in the file with forward slashes or as single-quoted TOML strings.
- "list" below means a list of strings. A list may be empty unless the text says otherwise.
- A required text value must not be empty.

## Which sections are required

`[project]`, `[storage]`, `[scan]` and `[extractors]` are always required. `[storage]` may be omitted when `DDOCGRAPH_DB_PATH` is set.

Every other section is required when an enabled extractor needs it:

| Extractor | Section it needs |
|---|---|
| `files` | `[scan]` |
| `dotnet_projects` | `[dotnet]` |
| `roslyn` | `[dotnet]` and `[roslyn]` |
| `csharp_refs` | `[dotnet]` |
| `routes` | `[routes]` |
| `messaging` | `[messaging]` |
| `ef6_tables` | `[db]` and `[db.ef6]` |
| `raw_sql` | `[db]` and `[db.raw_sql]` |
| `js_imports` | `[js]` |
| `git_cochange` | `[git]` |

`[embedding]` and `[view]` are optional and belong to no extractor. A section that is present is validated even when nothing uses it. When a section is present, all its keys are required, except `embedding.model`, `embedding.query_prefix`, `embedding.task_passage` and `embedding.task_query`.

## Keys

### `[project]` (always required)

| Key | Type | Meaning |
|---|---|---|
| `name` | text | Project name, stored in the database. |
| `root` | text | Directory to index. It must exist. |

### `[storage]` (always required, see above)

| Key | Type | Meaning |
|---|---|---|
| `db_path` | text | SQLite file of the graph. Overridden by `DDOCGRAPH_DB_PATH`. |

Keep `db_path` outside `project.root`. Inside it, a catch-all `scan.include` indexes the database and its side files, and `graph_check` then reports the graph as stale forever. Next to the database ddocGraph creates `<db>.lock`, `<db>.build.lock`, `<db>-wal`, `<db>-shm` and, during a build, `<db>.building` with its own `-wal` and `-shm`.

### `[scan]` (always required)

| Key | Type | Meaning |
|---|---|---|
| `include` | list | Globs of the files to index. |
| `exclude` | list | Globs removed from the included files. A pattern ending in `/**` also stops the walk at that directory. |
| `test_globs` | list | Files treated as tests. They get the node type `test_file`; `messaging`, `raw_sql`, `ef6_tables` and `routes` do not read them as production code. |
| `respect_gitignore` | boolean | Leave out files that git ignores. |

- Globs match repo-relative paths written with `/`. `**` crosses directories, `*` and `?` do not.
- Globs are case-sensitive on every platform. The file systems of macOS and Windows usually are not, so a directory named `Bin/` escapes `**/bin/**`. List both spellings when needed.
- With `respect_gitignore = true` the inventory also honors your global git excludes. When the root is not a git work tree, nothing is left out and the counter `gitignore_unavailable` is set.
- `graph_check` compares only the scanned files. For a JavaScript project the scan must include `package.json` and the tsconfig/jsconfig files, otherwise their changes go unnoticed. With `roslyn`, restoring a project or changing the NuGet cache changes the results and goes unnoticed too: rebuild after it.
- With `roslyn` enabled, `exclude` must cover `bin` and `obj` (`**/bin/**`, `**/obj/**`): a build may create them, and included files in them would make the graph look stale. `ddocgraph init` prints both when it finds a `.sln` or a `.csproj`.
- Do not add images or other binary files to `include`: the `files` extractor builds node summaries from decoded text.
- For config formats (`.json`, `.yml`, `.yaml`, `.toml`, `.xml`, `.config`, `.props`) no content is stored, because such files often hold secrets. Other files store up to the first 400 characters as the summary.

### `[extractors]` (always required)

| Key | Type | Meaning |
|---|---|---|
| `enabled` | list | Extractors to run, from the table above, without duplicates. They run in a fixed order, not in the order listed. |

### `[dotnet]` (needed by `dotnet_projects`, `csharp_refs` and `roslyn`)

| Key | Type | Meaning |
|---|---|---|
| `solutions` | list | Repo-relative `.sln` paths. Used by `dotnet_projects`, where a listed file must exist, and by `roslyn`. |
| `namespace_prefixes` | list | Namespaces of the project's own code. Used by `csharp_refs`: a `using` directive outside these prefixes gives no namespace edge. |

### `[roslyn]` (needed by `roslyn`)

| Key | Type | Minimum | Meaning |
|---|---|---|---|
| `timeout_seconds` | integer | 1 | Time limit of one exporter run. Required, no default. |

- The limit covers the exporter's own build too, which on the first run includes downloading its packages. When it is exceeded, the exporter and the processes it started are stopped, the build fails and the live graph is untouched: raise the value and build again.
- Any other failure of the exporter also fails the build, with its last output lines. This includes a `global.json` of the analyzed repository that pins an SDK which is not installed, and a repository in which no project loads.
- `roslyn` loads the projects of `dotnet.solutions` and every `.csproj` in the scan, so `scan.include` must cover `.csproj` and `.cs` files.
- Enable `roslyn` only for a repository you would build: loading runs its MSBuild props, targets and tasks, and may load its analyzers and source generators. MSBuild creates `bin` and `obj` beside every loaded project, including referenced ones outside `project.root` (counter `projects_outside_root`), and the repository's own targets may write more.
- The [README](../README.md#compiler-resolved-c-references) lists the requirements and limits.

### `roslyn` and `csharp_refs`

`roslyn` gives three source kinds, at most one edge of each per pair of files: `roslyn_inherit` (base list; MUST for an interface, SHOULD for a base class), `roslyn_di` (type of a constructor parameter; the primary constructors of records are left out) and `roslyn_ref` (any reference). On a `roslyn_ref` edge, `references` counts distinct pairs of shown name and line, and `members` counts distinct shown names, so overloads count once. For `graph_impact`, a changed interface marks its implementer `MUST_UPDATE`, not the reverse.

With both enabled, a text edge of `csharp_refs` remains only where the compiler has no answer:

- its source file is compiled by no project (such a file also gets `compiled: false`), or
- its source file has an unbound name that matches a type declared in the target file, or that name plus `Attribute`.

The counters `text_edges_kept` and `text_edges_dropped` show the split. Without `csharp_refs`, files that no project compiles have no C# reference edges.

### `[routes]` (needed by `routes`)

| Key | Type | Meaning |
|---|---|---|
| `controller_globs` | list | Files read as ASP.NET controllers. |
| `auth_attributes` | list | Attribute names that count as authorization. When empty, the `endpoint_without_auth` anomaly reports nothing. |

Edges from an action to the handlers of the messages it dispatches need `messaging` to be enabled too. A route prefix inherited from a base class is not applied, only counted.

### `[messaging]` (needed by `messaging`)

| Key | Type | Meaning |
|---|---|---|
| `dispatch_methods` | list | Method names that send a command or event. |
| `message_suffixes` | list | Type-name suffixes of messages. |
| `handler_methods` | list | Method names that handle a message. |
| `handler_interfaces` | list | Interface **or base type** names whose first generic argument is the handled message. |

`dispatch_methods` must list every dispatch API of the project, including a second library such as MediatR (`Send`, `Publish`). A handler reached only through a method that is not listed appears in the `handler_never_dispatched` anomaly, so a finding there is a lead to inspect, not proof of a dead handler.

Base lists are not followed transitively, so every intermediate generic base must be listed in `handler_interfaces`. A configured type counts as evidence regardless of the message suffix.

### `[db]` (needed by `ef6_tables` and `raw_sql`)

| Key | Type | Meaning |
|---|---|---|
| `dialect` | text | A [sqlglot](https://github.com/tobymao/sqlglot) dialect name, checked when `raw_sql` is enabled. `raw_sql` is validated on `tsql` only. |
| `default_schema` | text | Schema of a table that names none. |

### `[db.ef6]` (needed by `ef6_tables`)

| Key | Type | Meaning |
|---|---|---|
| `config_base_types` | list | Base types of the fluent configuration classes. Base lists are not followed transitively, so list every intermediate generic base. |
| `pluralize` | boolean | Whether the model uses pluralized convention table names. With `false` a table without `ToTable` takes the entity class name. With `true` such tables are only counted (`ef6_convention_pluralized_unsupported`). |
| `schema_attributes` | list | Attribute types whose first argument names an entity's schema. |

### `[db.raw_sql]` (needed by `raw_sql`)

| Key | Type | Meaning |
|---|---|---|
| `call_methods` | list | Method names whose calls carry SQL text. |
| `exclude` | list | Globs of files that `raw_sql` does not read. |

`call_methods` must list your project's own SQL wrapper methods, not only the library ones. Every `sql_*` counter is relative to the configured names, and no counter can reveal a missing one. Before trusting the counters, take an independent read-only inventory and compare it with the list:

- methods declared with a SQL string parameter, whatever their name, including those with several generic parameters;
- the names of the `Query*` and `Execute*` calls in the code.

The counter `sql_lambda_wrapper_no_inner_site` also points at a gap: a call that takes a lambda holding no other configured call.

### `[js]` (needed by `js_imports`)

| Key | Type | Meaning |
|---|---|---|
| `projects` | list | Directories of the JavaScript projects, relative to the root. Each must be a directory under the root. |
| `module_dirs` | list | Directories, relative to each project, in which a bare specifier is also looked up. |
| `extensions` | list | Suffixes that are read and that are tried when resolving, for example `.js`, `.jsx`, `.ts`, `.tsx`, `.vue`. |
| `module_ref_calls` | list | Dotted call names whose first string argument is a module, for example `jest.mock`. |

Vue and TypeScript import extraction is tested on fixtures only, not verified on a real codebase.

Limits of the import extractor:

- From a tsconfig or jsconfig only `paths` and `baseUrl` are used. `references` and array or package `extends` are not followed, so a layout that keeps `paths` in `tsconfig.app.json` gets no alias edges.
- Not resolved: a `.js` specifier for a `.ts` file, `.d.ts` files, `?query` suffixes and `<script src>`.
- Hoisted monorepo dependencies, and Node built-ins written without `node:`, count as unknown packages.
- A local folder wins over a package of the same name.
- Extraction is by regular expression. Import text inside a string literal or JSX prose counts as an import. `require` and `import()` with a computed argument are ignored.
- Comment stripping: a `/*` inside a nested template literal or a regex character class opens a comment, so imports up to the next `*/` are lost.
- Of chained module-reference calls (`jest.mock("a").mock("b")`) only the first is seen, and `jest.mock?.("a")` is not seen.
- Files are resolved on disk, so on a case-insensitive volume a specifier in the wrong case counts as `import_target_not_in_graph`.

### `[git]` (needed by `git_cochange`)

| Key | Type | Minimum | Meaning |
|---|---|---|---|
| `log_depth` | integer | 1 | Number of commits read. |
| `cochange_threshold` | integer | 1 | Number of shared commits that makes two files co-change. A history with fewer commits than this gives no edge. |

Co-change edges (`co_changes_with`) are AMBIGUOUS and MAY. Their direction is only the alphabetical order of the two paths, so `graph_path` and `graph_cycles` never follow them, whatever `tiers` says. `graph_impact`, `graph_communities` and `graph_anomalies` use them.

### `[embedding]` (optional)

Without this section no vectors are built and `graph_search` is disabled. All other tools work.

| Key | Type | Minimum | Required | Meaning |
|---|---|---|---|---|
| `url` | text | | yes | Base URL of the embedding service; requests go to `<url>/embed`. Overridden by `DDOCGRAPH_EMBEDDING_URL`. |
| `dimensions` | integer | 1 | yes | Vector length. |
| `batch_size` | integer | 1 | yes | Texts per request. |
| `max_concurrency` | integer | 1 | yes | Requests in flight. |
| `retry_attempts` | integer | 0 | yes | Retries per request during a build. Queries are sent once. |
| `timeout_seconds` | integer | 1 | yes | Timeout per request. |
| `model` | text | | no | Sent as `model` with every request; services that hold several models, such as Ollama, need it. |
| `query_prefix` | text | | no | Put before the text of every query, not before node texts. For models that expect an instruction with the query, such as Qwen3-Embedding. |
| `task_passage` | text | | no | Sent as `task` when embedding nodes; omitted from the request when absent. |
| `task_query` | text | | no | Sent as `task` when embedding queries; omitted from the request when absent. |

The service receives a POST with `{"input": [...], "dimensions": N}` (plus `model` and `task`) and must answer `{"embeddings": [[...], ...]}`.

- The text sent for a node is its name, path, module, type and summary. The summary is up to the first 400 characters of the file; config files send no content. With `roslyn`, a C# file also sends the names of the types and members it declares, up to 1,200 characters. `graph_search` also sends the query text, and `graph_impact` sends the given paths that are not in the graph. This matters when the service is not local.
- With this section and the service down, the default build fails. `build --no-embed` builds anyway and keeps the vectors of unchanged nodes.
- Removing the section drops all vectors at the next build.
- `batch_size` must respect the input limit of the service: the preflight before a build sends a single text, so it does not catch a batch that is too large.
- A changed `url`, `model` or `task_passage` embeds everything again. Without `model`, a changed model behind the same URL cannot be detected: build with `--force`.
- When `dimensions` changes, the build fails until you pass `--force`.
- A build that embeds fails when fewer than 95 % of the nodes get a vector.

See [What is verified](../README.md#what-is-verified) for the measured quality of `graph_search`.

### `[view]` (needed by `ddocgraph view`)

| Key | Type | Meaning |
|---|---|---|
| `host` | text | Address the local screen listens on: `127.0.0.1` or `localhost`. Any other value is an error, because the screen is only for this machine. |
| `port` | integer | 0 to 65535. 0 lets the system pick a free port, so several repositories can be open at once. |

This section never makes the graph stale: changing it needs no rebuild.

## Environment variables

| Variable | Used by | Effect |
|---|---|---|
| `DDOCGRAPH_DB_PATH` | CLI and server | Overrides `storage.db_path`; `[storage]` may then be omitted. |
| `DDOCGRAPH_EMBEDDING_URL` | CLI and server | Overrides `embedding.url`; it has no effect without an `[embedding]` section. |
| `DDOCGRAPH_CONFIG` | server only | Path of the config file. The server requires it. The CLI does not read it and takes `--config`. |

A value from the environment wins over the file. A relative `DDOCGRAPH_DB_PATH` is resolved against the directory of the config file.

The CLI and the server must see the same `DDOCGRAPH_DB_PATH`. If the server has it and your shell does not, `ddocgraph build` writes a different database than the one the server reads.
