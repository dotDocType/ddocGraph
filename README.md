# ddocGraph

ddocGraph builds a code knowledge graph of .NET and JavaScript repositories and serves it to agents over MCP.

ddocGraph is developer tooling: its SQLite file is a local, rebuildable index of source code, never application data, and never read or written by the indexed application at runtime.

## Quick start

Clone this repository:

```
git clone https://github.com/dotDocType/ddocGraph.git
cd ddocGraph
```

Then run the setup script. It checks what ddocGraph uses, shows the command that installs each missing program and runs it only after you answer `y`, then prepares your projects.

macOS and Linux:

```
./setup.sh
```

Windows:

```
powershell -ExecutionPolicy Bypass -File setup.ps1
```

| Program | Needed for |
|---|---|
| [uv](https://docs.astral.sh/uv/) | Running ddocGraph. It also downloads Python and the Python packages. |
| git | Leaving git-ignored files out of the graph, and co-change edges. |
| .NET 10 SDK | The `roslyn` extractor. |
| Ollama and an embedding model | `graph_search`. See [Embeddings](#embeddings). |

Only uv is required. `--check` reports what is missing and changes nothing.

### One project or several

Give the project folders on the command line, or let the script ask for them:

```
./setup.sh --config-dir <folder for configs and graphs> <project folder> [<project folder> ...]
```

For each project the script writes `<name>.toml` in that folder, after asking, and never replaces an existing file. It then prints the commands that build the graph, open [the architecture screen](#the-architecture-screen) and register the MCP server. The folder must be outside the projects.

- **Separate projects:** each one gets its own config, graph and server. An answer covers one project.
- **Projects that refer to each other:** give the folder that contains them as a single project. That gives one graph, with links between them. If that folder is not a git repository, git-ignored files are not left out and there are no co-change edges.

The config enables the extractors that need no further settings. Routes, messaging, database tables and co-change are described in the [config reference](docs/config-reference.md).

## Manual setup

You need [uv](https://docs.astral.sh/uv/) and a checkout of this repository. `ddocgraph` is not put on your `PATH`; run it through `uv`. `--directory` changes the working directory to the checkout, so **give every path as an absolute path**.

1. Print a starter config for your repository. The command writes nothing.

   ```
   uv run --directory <absolute path to the ddocGraph checkout> ddocgraph init <absolute path to the target repo>
   ```

2. Save the output where you want it, for example by redirecting it to a file. The file must be UTF-8. Windows PowerShell 5.1 writes UTF-16 with `>`; append `| Out-File -Encoding utf8 <config file>` instead.

3. Review every value before the first build:

   - Set `storage.db_path` to a place outside `project.root`. The printed default, `ddocgraph.db`, is relative to the config file, so a config saved in the target repository would put the database inside it.
   - Only the `files` extractor is enabled. Fill in the sections of the other extractors and add them to `extractors.enabled`. See the [config reference](docs/config-reference.md).

4. Build. `--config` goes before the subcommand.

   ```
   uv run --directory <absolute path to the ddocGraph checkout> ddocgraph --config <absolute path to the config> build
   ```

Other subcommands:

```
uv run --directory <absolute path to the ddocGraph checkout> ddocgraph --config <absolute path to the config> check
uv run --directory <absolute path to the ddocGraph checkout> ddocgraph --config <absolute path to the config> stats
uv run --directory <absolute path to the ddocGraph checkout> ddocgraph --config <absolute path to the config> tool graph_query --args '{"limit": 5}'
```

`build` also takes `--no-embed` (do not call the embedding service) and `--force` (skip the node-count shrink guard, replace an unreadable database and embed everything again). A build replaces the live database only when its health checks pass.

## The architecture screen

`ddocgraph view` opens a local web page that shows how the parts of a repository depend on each other. Build the graph first.

1. Add the address to the config. Port 0 takes a free port. The setup script writes this section in new configs.

   ```toml
   [view]
   host = "127.0.0.1"
   port = 0
   ```

2. Run the command. It prints the address and opens the browser; `--no-open` only prints it. Ctrl+C stops it.

   ```
   uv run --directory <absolute path to the ddocGraph checkout> ddocgraph --config <absolute path to the config> view
   ```

The page draws one matrix. Each row is a module, or a folder when the repository has a single module, and marks the columns it uses. Modules are sorted so that each one comes before what it uses, so a mark below the diagonal, in red, is a link against that order. Select a mark to see the files and lines behind it, or a module to see its files and what a change to one of them affects. The list at the left has every module by name, with a filter. In the details, the name of a neighbor leads to it and its number of edges leads to the link, and the Back button of the browser retraces each step. The same links are also in a table, and in a constellation: a dot for each module and a line for each link, where the wheel zooms and a drag moves the view.

What to know before you draw conclusions:

- **The order is a heuristic.** Inside a cycle there is no right order, and another one could put other links in red. The number of red links is not a proven minimum.
- Co-change edges are not on the map, because they have no direction. All database tables form one group.
- A map of files shows at most 1,000 of them. Below 1,000 px of width the page starts with the table.
- JavaScript imports and project references have no line number.

The screen is in Portuguese, English and Spanish. It starts in the language of the browser, and the buttons PT, EN and ES at the top change it. The command line and the details of a few rare errors are always in English.

The screen is local and read-only. It listens only on this machine, loads nothing from another address, and changes neither the graph nor the repository. It says when files changed since the build and gives the command that builds again, but does not run it.

## Tools

The MCP server offers these tools; `ddocgraph tool <name>` runs any of them from the command line.

| Tool | What it does |
|---|---|
| `graph_build` | Build the graph and swap it in when healthy. |
| `graph_check` | Report whether the graph is stale. |
| `graph_stats` | Totals, coupling per module, build counters and the share of resolved C# references. |
| `graph_query` | One node with its edges, or nodes matching filters. |
| `graph_search` | Search nodes by meaning. Needs an `[embedding]` section and built vectors. |
| `graph_impact` | What a change to some files affects. |
| `graph_uses` | Who uses a C# type or member, and on which line. Needs the `roslyn` extractor. |
| `graph_path` | Shortest dependency path between two files. Co-change edges are not followed. |
| `graph_cycles` | Circular dependencies. Co-change edges are not followed. |
| `graph_communities` | Clusters of the graph. |
| `graph_snapshot` | Write the graph to a JSON file. |
| `graph_diff` | Compare the graph with a snapshot. |
| `graph_export` | Write a mermaid or dot diagram. |
| `graph_anomalies` | Coupling and code patterns worth a look. Findings are leads, not proven defects. |

The server runs in the ddocGraph checkout, so give `graph_snapshot`, `graph_diff` and `graph_export` absolute file paths.

## Compiler-resolved C# references

The optional extractor `roslyn` asks the C# compiler what each name refers to. It gives C# edges from those answers and fills the tables that `graph_uses` reads. To use it, add `roslyn` to `extractors.enabled` and add the `[dotnet]` and [`[roslyn]`](docs/config-reference.md#roslyn-needed-by-roslyn) sections. Keep `csharp_refs` enabled for the files and names the compiler has no answer for.

What it needs and does:

- The .NET 10 SDK, with `dotnet` on `PATH`. Repositories that do not enable `roslyn` need no SDK.
- `build` runs an exporter from this checkout with `dotnet run`. Its first run downloads the exporter's own packages from the NuGet sources configured on the machine, normally nuget.org. A source that needs a sign-in can make that first run fail.
- **Enable it only for a repository you would build.** Loading a project runs the repository's own MSBuild props, targets and tasks, and may load its analyzers and source generators.
- The exporter, and with it that build logic, gets only the environment variables that .NET and NuGet commonly need, such as `PATH`, `HOME`, `DOTNET_*`, `NUGET_PACKAGES` and the proxy settings. Tokens in other variables stay out of its environment, but it can still read your files. A project that depends on a variable of its own is analyzed as if it were not set. NuGet credentials in variables are left out too: if the exporter's own packages need them, run `dotnet restore dotnet/DdocGraph.Roslyn` once yourself.
- ddocGraph itself writes nothing in the analyzed repository, but MSBuild creates `bin` and `obj` beside every project it loads, and the repository's own targets may write more. Exclude both folders in `scan.exclude`. Referenced projects outside `project.root` are loaded too and get the same folders; the counter `projects_outside_root` counts them.
- ddocGraph neither restores the analyzed projects nor compiles them to output, and never contacts a package feed for them. A project that was not restored gets its references from the installed SDK and the local NuGet cache, so **results depend on what that cache holds**. Missing and substituted packages and reference packs are counted. Restoring a project or changing the NuGet cache changes the results, and `graph_check` does not notice it: rebuild after it.
- `graph_stats` reports under `roslyn` the share of resolved references, for the repository and for the projects with the lowest share. The share counts only names that the repository declares, and projects that did not load do not lower it, so read it together with `projects_failed` and `files_not_compiled`.

`graph_uses` takes a simple name (`Save`), a dotted suffix (`OrderService.Save`), a whole `display` as it prints them (`App.OrderService.Save(Order)`) or a documentation id. On a type it lists the uses of the type's name, not of its members. A use through an interface or a base member is marked `via`, and names the compiler did not bind are listed apart as `possible_uses`.

`registrations` in the answer says how the type, or the type that declares the member, is registered with `Microsoft.Extensions.DependencyInjection`: service, implementation, lifetime, key, file and line. It covers `AddScoped`, `AddTransient` and `AddSingleton` with their `Try` and `Keyed` forms, the same methods of `ServiceDescriptor`, `AddHostedService<T>` and `AddHttpClient<T>`. For a factory or an instance, the implementation is the class the compiler sees it return; when it sees only an interface or several classes, the registration has no `implementation`.

Limits:

- Only the default configuration is analyzed. Code under an inactive `#if` is not seen, and the counter `files_with_inactive_code` counts such files.
- Uses in Razor, `.cshtml` and Visual Basic files are not listed by `graph_uses`.
- A project whose MSBuild SDK comes from a NuGet package (`Sdk="Name/Version"`, for example Aspire or MSTest.Sdk) loads only when the local NuGet cache holds that exact version, because ddocGraph does not download it. Restoring the project puts it there. Otherwise the project is counted, and its files keep their text edges.
- Calls without a name in the source are not recorded as uses: `foreach`, `Deconstruct`, collection initializers, query syntax, `await`, `using` and implicit `base()` calls.
- A constructor, indexer or operator that the compiler cannot bind leaves no possible use.
- `registrations` are what the code can register, not what runs: conditions, order, later replacements and other containers are not evaluated. Three counters show where the answer is only known at run time: `registrations_unresolved` (a factory or wrapper the compiler cannot follow), `registrations_by_scanning` (assembly scanning) and `reflection_calls` (common reflection calls such as `Type.GetType` and `Activator.CreateInstance`). What those reach stays invisible.

### .NET versions of the analyzed projects

The .NET 10 SDK is needed to run the exporter, not by the analyzed projects. They can target an older framework:

| Target of the project | Not restored | After `dotnet restore` |
|---|---|---|
| .NET 6 and later | Resolved | Resolved |
| .NET 5 and .NET Core 1.0 to 3.1 | Resolved with the reference pack of a later version, which is counted | Resolved |
| .NET Standard 1.6 to 2.1 | Resolved; 2.0 and earlier need their packages in the local NuGet cache | Resolved |
| .NET Framework 3.5 to 4.8, SDK-style project | Partly: names reached through framework types, such as `List<T>`, stay unresolved | Resolved |

.NET Framework projects in the old format, without an `Sdk` attribute, are not supported.

This was checked on macOS with one small project for each of .NET 10, 8, 6 and 5, .NET Core 3.1, 2.1 and 1.0, .NET Standard 2.1, 2.0 and 1.6, and .NET Framework 4.8, 4.6.2 and 3.5. The restored case was run for .NET Framework and .NET Core 3.1 only.

## What is verified

- `graph_search` was checked with Ollama and `qwen3-embedding:0.6b` on one large .NET repository, with `roslyn` enabled and 22 questions in English and Portuguese: the expected file was among the first ten results for 18 questions, and for 20 with `type="code_file"`. The questions were written for this check, and the query prefix shown under [Embeddings](#embeddings) was chosen on the same questions, so expect somewhat less elsewhere. Without `roslyn`, and for JavaScript, the quality was not measured on a full repository.
- Vue and TypeScript import extraction is tested on fixtures only, not verified on a real codebase.
- `raw_sql` is validated on the `tsql` dialect only.
- `roslyn` is verified on macOS only. On small sample projects, unrestored ones are covered by the automated tests and restored ones were checked by hand (the automated test of that case only stands in a restore output file). Acceptance passed on a large real .NET repository that was not restored and on a restored copy of another repository: the build finished within its limits, over 99 % of the references to names declared in the repository were resolved, sampled added and removed file pairs and `graph_uses` answers were checked by hand against the source, and the analyzed repository gained only `bin` and `obj`. Windows and Linux are not verified.
- The architecture screen was checked on macOS, in Chromium, on one large .NET repository and one JavaScript repository: its counts agree with a separate measurement, and sampled links were compared with the source. Other browsers, screen readers, Windows and Linux are not verified.

## Embeddings

Embeddings are optional. Without an `[embedding]` section every tool except `graph_search` works.

Any HTTP service with the [request format](docs/config-reference.md#embedding-optional) works. [Ollama](https://ollama.com) runs one locally. The [setup script](#quick-start) does steps 1 and 2 for a new config.

1. Install Ollama and start it, then download a model: `ollama pull qwen3-embedding:0.6b` (639 MB).
2. Add this section to the config, with the address your Ollama listens on:

   ```toml
   [embedding]
   url = "http://localhost:11434/api"
   model = "qwen3-embedding:0.6b"
   query_prefix = "Instruct: Given a description of behavior in a codebase, retrieve the source file that implements it\nQuery:"
   dimensions = 1024
   batch_size = 16
   max_concurrency = 1
   retry_attempts = 2
   timeout_seconds = 120
   ```

3. Build. The first build embeds every node and can take long: about 8,000 nodes took 19 minutes on an Apple M4. Later builds embed only the nodes whose text changed.

Notes:

- The text sent to the service is name, path, module, type and summary (up to the first 400 characters of the file; config files send no content). With `roslyn`, a C# file also sends the names of the types and members it declares. `graph_search` also sends the query, and `graph_impact` sends the given paths that are not in the graph. This matters when the service is not local.
- With an `[embedding]` section and the service down, the default build fails. `--no-embed` builds and keeps the vectors of unchanged nodes. Removing the section drops all vectors.
- `batch_size` must respect the input limit of the service, because the preflight sends a single text.
- A changed `model` embeds everything again. Without that key, build with `--force` after changing the model behind the same URL.

## JavaScript limits

- tsconfig `references` and array or package `extends` are not followed. Layouts that keep `paths` in `tsconfig.app.json` get no alias edges.
- A `.js` specifier for a `.ts` file, `.d.ts` files, `?query` suffixes and `<script src>` are not resolved.
- Hoisted monorepo dependencies and Node built-ins without `node:` count as unknown packages.
- A local folder wins over a package of the same name.
- Extraction is by regular expression: comment stripping and chained or `?.(` module-reference calls have known gaps.
- The scan must include `package.json` and the tsconfig/jsconfig files, or `graph_check` does not notice their changes.
- Adding images or other binary files to `scan.include` is not supported.

Details are in the [config reference](docs/config-reference.md#js-needed-by-js_imports).

## Registration

The server is `python -m ddocgraph.server`, speaking MCP over stdio. It reads its config from `DDOCGRAPH_CONFIG`. Build the graph first (see above) or call `graph_build` from the client. If you set `DDOCGRAPH_DB_PATH` for the server, set the same value in your shell when you build from the command line.

One server instance serves one repository. To cover two repositories, register two instances under different names.

### Option A: project `.mcp.json` in the target repository

Put the config next to it as `ddocgraph.toml` with `root = "."`, so that it can be committed; machine values go through the environment. `[storage]` may then be left out of the file. The `.mcp.json` below holds paths of one machine.

```json
{
  "mcpServers": {
    "ddocgraph": {
      "command": "uv",
      "args": ["run", "--directory", "<absolute path to the ddocGraph checkout>", "python", "-m", "ddocgraph.server"],
      "env": {
        "DDOCGRAPH_CONFIG": "<absolute path to the target repo>/ddocgraph.toml",
        "DDOCGRAPH_DB_PATH": "<absolute path outside the target repo>/<project>.db"
      }
    }
  }
}
```

### Option B: nothing written into the target repository

Keep the config outside the repository, with `project.root` set to the absolute path of the target repository, and add the server at user or local scope:

```
claude mcp add --scope user <server name> \
  -e DDOCGRAPH_CONFIG=<absolute path to the config kept outside the repo> \
  -e DDOCGRAPH_DB_PATH=<absolute path outside the target repo>/<project>.db \
  -- uv run --directory <absolute path to the ddocGraph checkout> python -m ddocgraph.server
```

With `--scope local` (the default) the server is available only in the directory where you run the command; with `--scope user` it is available everywhere.

## Developing the screen

Only changes to the screen need [Node](https://nodejs.org) 22.22.2 or later in version 22, 24.15 or later in version 24, or 26 and later. The source is in `web/`, and its compiled form is committed in `src/ddocgraph/view/static`.

```
npm --prefix web ci
npm --prefix web test
npm --prefix web run build
```

The texts of the screen are in `web/src/texts`, one file per language. A text that is missing in one of them stops the build.

For a page that reloads while you edit, start `ddocgraph view --no-open` and pass the address it prints:

```
DDOCGRAPH_VIEW_URL=<printed address> npm --prefix web run dev
```

The rules for its look and behavior are in [DESIGN.md](DESIGN.md).

After a change in `web/`, build and commit `src/ddocgraph/view/static` too. A test fails when the compiled files do not belong to the source.

## Supported platforms

macOS, Linux and Windows. The Windows path has not been verified yet.

The setup script offers installs through Homebrew, winget, apt or dnf, and shows the download page when none of them is there. It was run on macOS and, with real installs, on Ubuntu 24.04. `setup.ps1` was only run in PowerShell 7 on macOS and Linux, never on Windows, and dnf was not tried. Debian and Ubuntu 22.04 need [another package source](https://learn.microsoft.com/dotnet/core/install/linux) before apt finds the .NET 10 SDK.

## Tests

```
uv sync --extra dev
uv run pytest -q
```

The exporter has its own tests, and one end-to-end test runs it through a build. Both need the .NET 10 SDK and, the first time, nuget.org; the end-to-end test is skipped unless `RUN_ROSLYN_E2E=1`.

```
dotnet run --project dotnet/DdocGraph.Roslyn.Tests
RUN_ROSLYN_E2E=1 uv run pytest -q tests/test_roslyn_end_to_end.py
```

In PowerShell, set the variable first:

```
$env:RUN_ROSLYN_E2E = "1"
uv run pytest -q tests/test_roslyn_end_to_end.py
```

## Security

To report a vulnerability, see [SECURITY.md](SECURITY.md).

## License

[MIT](LICENSE). Copyright (c) 2026 D DOC SOFTWARE LTDA.

The license covers the code. It gives no right to the dotDocType name or logos, which includes the image files of the logo in this repository. Replace them in a version that you publish under another name.

The compiled screen contains React (MIT), d3-force (ISC) and the typefaces DM Sans, Inter and JetBrains Mono (OFL-1.1). Their notices are in `src/ddocgraph/view/static`.
