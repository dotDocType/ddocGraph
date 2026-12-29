using System.Diagnostics;
using System.IO.Compression;
using System.Reflection;
using System.Text.Json;

namespace DdocGraph.Roslyn.Tests;

/// <summary>
/// Runs the exporter as a process on projects nobody restored: MSBuild can be registered only once per process, and
/// the in-memory tests must not see it. The package folder is a fake one, so nothing outside the SDK is found.
/// </summary>
public sealed class LoaderTests : IDisposable
{
    private const string SdkProps = """<Project><Import Project="Sdk.props" Sdk="Microsoft.NET.Sdk" /></Project>""";
    private const string SdkTargets = """<Project><Import Project="Sdk.targets" Sdk="Microsoft.NET.Sdk" /></Project>""";

    private readonly TempFolder _folder = new();
    private string _root = "repo";

    // Null: the one nuget.config names.
    private string? _packageFolder = "packages";

    public void Dispose() => _folder.Dispose();

    [Fact]
    public void Unrestored_chain_resolves()
    {
        Project("A/A.csproj");
        Write("A/Order.cs", "namespace A; public class Order { public void Save() { } }");
        Project("B/B.csproj", """<ItemGroup><ProjectReference Include="..\A\A.csproj" /></ItemGroup>""");
        Write("B/Base.cs", "namespace B; public class Base { public A.Order Order => new(); }");
        Project("C/C.csproj", """<ItemGroup><ProjectReference Include="../B/B.csproj" /></ItemGroup>""");
        Write("C/Job.cs", "class Job : B.Base {\n void Run(A.Order order) => Order.Save();\n}");
        Solution("App.sln", "A/A.csproj", "B/B.csproj", "C/C.csproj");

        var export = Export("App.sln");

        Assert.Equal(
            ["T:B.Base B/B.csproj 1 inherit", "M:A.Order.Save A/A.csproj 2 ref", "P:B.Base.Order B/B.csproj 2 ref", "T:A.Order A/A.csproj 2 ref"],
            export.Uses("C/Job.cs"));
        Assert.Empty(export.Of<UnresolvedRecord>());
        Assert.Equal(
            [new("A/A.csproj", true, false, 0, 0), new("B/B.csproj", true, false, 1, 0), new("C/C.csproj", true, false, 4, 0)],
            export.Of<ProjectRecord>());
        Assert.Equal(["A/Order.cs", "B/Base.cs", "C/Job.cs"], export.Of<FileRecord>().Select(file => file.Path));
        Assert.Equal(export.Records.Count - 1, Assert.IsType<EndRecord>(export.Records[^1]).Records);
    }

    [Fact]
    public void Central_package_versions_and_directory_props_are_read()
    {
        Write("Directory.Build.props", "<Project><PropertyGroup><TargetFramework>net10.0</TargetFramework></PropertyGroup></Project>");
        Write("Directory.Packages.props", """
            <Project>
              <PropertyGroup><ManagePackageVersionsCentrally>true</ManagePackageVersionsCentrally></PropertyGroup>
              <ItemGroup><PackageVersion Include="No.Such.Package" Version="1.2.3" /></ItemGroup>
            </Project>
            """);
        Write("A/A.csproj", """
            <Project Sdk="Microsoft.NET.Sdk"><ItemGroup><PackageReference Include="No.Such.Package" /></ItemGroup></Project>
            """);
        Write("A/A.cs", "class A { System.Uri Uri; }");

        var export = Export();

        Assert.Equal((1, "No.Such.Package 1.2.3"), export.Count("packages_missing"));
        Assert.Equal((0, ""), export.Count("reference_packs_missing"));
        Assert.Equal((0, ""), export.Count("names_unresolved_external"));
    }

    [Fact]
    public void Packages_and_frameworks_of_referenced_projects_are_supplied()
    {
        Library("packages/fake.lib/1.0.1/lib/net10.0/Fake.Lib.dll", "namespace Fake; public class Thing;");
        _folder.Write("packages/fake.lib/1.0.1/fake.lib.nuspec", """
            <package><metadata><id>Fake.Lib</id><version>1.0.1</version></metadata></package>
            """);
        Library("packages/old.lib/1.0.0/lib/net45/Old.Lib.dll", "namespace Old; public class Thing;");
        _folder.Write("packages/old.lib/1.0.0/old.lib.nuspec", """
            <package><metadata><id>Old.Lib</id><version>1.0.0</version></metadata></package>
            """);
        Project("A/A.csproj", """
            <ItemGroup>
              <PackageReference Include="Fake.Lib" Version="1.0.0" />
              <PackageReference Include="Old.Lib" Version="1.0.0" />
              <FrameworkReference Include="Microsoft.AspNetCore.App" />
            </ItemGroup>
            """);
        Write("A/A.cs", "public class A;");
        Project("B/B.csproj", """<ItemGroup><ProjectReference Include="../A/A.csproj" /></ItemGroup>""");
        Write("B/B.cs", "class B { Fake.Thing Thing; Old.Thing Old; Microsoft.AspNetCore.Http.HttpContext Context; }");

        var export = Export();

        Assert.Empty(export.Of<UnresolvedRecord>());
        Assert.Equal((0, ""), export.Count("names_unresolved_external"));
        Assert.Equal((1, "Fake.Lib 1.0.0 -> 1.0.1"), export.Count("packages_substituted"));
    }

    [Fact]
    public void Pack_name_comes_from_the_sdk()
    {
        // The SDK has the real pack on Windows only; elsewhere this one is found.
        Library("packages/microsoft.windowsdesktop.app.ref/10.0.0/ref/net10.0/PresentationFramework.dll", "namespace System.Windows; public class Window;");
        Project("A/A.csproj", """
            <PropertyGroup><UseWPF>true</UseWPF><EnableWindowsTargeting>true</EnableWindowsTargeting></PropertyGroup>
            """, "net10.0-windows");
        Write("A/A.cs", "class A : System.Windows.Window;");

        var export = Export();

        Assert.Equal((0, ""), export.Count("reference_packs_missing"));
        Assert.Equal((0, ""), export.Count("names_unresolved_external"));
    }

    [Fact]
    public void Restored_project_is_given_nothing()
    {
        Project("A/A.csproj", """<ItemGroup><PackageReference Include="No.Such.Package" Version="1.0.0" /></ItemGroup>""");
        Write("A/A.cs", "class A { System.Uri Uri; }");
        Write("A/obj/project.assets.json", """
            {"version": 3, "targets": {"net10.0": {}}, "libraries": {}, "projectFileDependencyGroups": {"net10.0": []}, "packageFolders": {}}
            """);

        var export = Export();

        Assert.Equal([new("A/A.csproj", true, true, 0, 0)], export.Of<ProjectRecord>());
        Assert.Equal((0, ""), export.Count("packages_missing"));
    }

    [Fact]
    public void Multi_target_project_gives_one_input_per_framework()
    {
        // The reference pack of netstandard2.0 is a package, so here it is missing.
        Project("A/A.csproj", framework: "net10.0;netstandard2.0");
        Write("A/A.cs", """
            #if NETSTANDARD
            public class OnStandard;
            #else
            public class OnNet;
            #endif
            public class A { public A Next; }
            """);
        Project("B/B.csproj", """<ItemGroup><ProjectReference Include="../A/A.csproj" /></ItemGroup>""");
        Write("B/B.cs", "public class B { OnNet Net; }");
        // C reaches A in both frameworks: through B and through S. The one for net10.0 is right.
        Project("S/S.csproj", """<ItemGroup><ProjectReference Include="../A/A.csproj" /></ItemGroup>""", "netstandard2.0");
        Write("S/S.cs", "public class S { OnStandard Standard; }");
        Project("C/C.csproj", """
            <ItemGroup><ProjectReference Include="../B/B.csproj" /><ProjectReference Include="../S/S.csproj" /></ItemGroup>
            """);
        Write("C/C.cs", "class C { OnNet Net; A A; }");

        var export = Export();

        Assert.Equal(["T:A", "T:OnNet", "T:OnStandard"],
            export.Of<SymbolRecord>().Where(symbol => symbol.File == "A/A.cs" && symbol.Kind == "class").Select(symbol => symbol.Id).Order());
        Assert.Equal(["T:A A/A.csproj 1 ref", "T:OnNet A/A.csproj 1 ref"], export.Uses("C/C.cs"));
        Assert.Equal(
            [new("A/A.csproj", true, false, 1, 0), new("B/B.csproj", true, false, 1, 0), new("C/C.csproj", true, false, 2, 0), new("S/S.csproj", true, false, 1, 0)],
            export.Of<ProjectRecord>());
        Assert.Equal((1, "netstandard2.0"), export.Count("reference_packs_missing"));
    }

    [Fact]
    public void Project_outside_the_solution_is_loaded()
    {
        Project("A/A.csproj");
        Write("A/A.cs", "public class A;");
        Project("B/B.csproj", """<ItemGroup><ProjectReference Include="../A/A.csproj" /></ItemGroup>""");
        Write("B/B.cs", "class B : A;");
        Project("C/C.csproj");
        Write("C/C.cs", "class C;");
        Solution("App.sln", "A/A.csproj");
        Solution("Other.sln", "C/C.csproj");

        var export = Export("App.sln", "Other.sln");

        Assert.Equal(["A/A.csproj True", "B/B.csproj True", "C/C.csproj True"], export.Projects());
        Assert.Equal(["T:A A/A.csproj 1 inherit"], export.Uses("B/B.cs"));
    }

    [Fact]
    public void Referenced_project_outside_the_root_is_loaded()
    {
        _folder.Write("Shared/S/S.csproj", """
            <Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>net10.0</TargetFramework></PropertyGroup></Project>
            """);
        _folder.Write("Shared/S/S.cs", "public class S;");
        Project("A/A.csproj", """<ItemGroup><ProjectReference Include="../../Shared/S/S.csproj" /></ItemGroup>""");
        Write("A/A.cs", "class A : S;");

        // The extractor counts these projects by the "../".
        Assert.Equal(["../Shared/S/S.csproj True", "A/A.csproj True"], Export().Projects());
    }

    [Fact]
    public void Broken_solution_and_project_leave_the_rest()
    {
        Project("A/A.csproj", """<ItemGroup><ProjectReference Include="../B/B.csproj" /></ItemGroup>""");
        Write("A/A.cs", "class A;");
        Write("B/B.csproj", "<Project Sdk=");
        Write("C/C.csproj", "<Project />");
        Write("D/D.csproj", """<Project Sdk="Microsoft.NET.Sdk" />""");
        Write("D/D.cs", "class D;");
        Write("App.sln", "not a solution");

        var export = Export("App.sln");

        Assert.Equal(["A/A.csproj True", "B/B.csproj False", "C/C.csproj False", "D/D.csproj True"], export.Projects());
        Assert.Equal((1, "B/B.csproj"), export.Count("project_evaluation_failed"));
        Assert.Equal((1, "A/A.csproj -> B/B.csproj"), export.Count("project_references_missing"));
        Assert.Equal((1, "unsupported"), export.Count("reference_packs_missing"));
        Assert.DoesNotContain(_folder.Path, string.Join('\n', export.Of<CountRecord>().SelectMany(count => count.Samples)));
    }

    [Fact]
    public void Compile_remove_is_respected()
    {
        Project("A/A.csproj", """<ItemGroup><Compile Remove="Old/**" /></ItemGroup>""");
        Write("A/A.cs", "class A;");
        Write("A/Old/Old.cs", "class Old;");

        Assert.Equal(["A/A.cs"], Export().Of<FileRecord>().Select(file => file.Path));
    }

    [Fact]
    public void Reference_to_a_missing_project_is_counted()
    {
        Project("A/A.csproj", """
            <ItemGroup>
              <ProjectReference Include="../Gone/Gone.csproj" />
              <ProjectReference Include="../web/web.esproj" ReferenceOutputAssembly="false" />
            </ItemGroup>
            """);
        Write("A/A.cs", "class A;");

        var export = Export();

        Assert.Equal(["A/A.csproj True"], export.Projects());
        Assert.Equal((1, "A/A.csproj -> Gone/Gone.csproj"), export.Count("project_references_missing"));
    }

    [Fact]
    public void Reference_to_the_output_of_a_project_becomes_a_project_reference()
    {
        Library("repo/lib/A.dll", "public class A;");
        Project("A/A.csproj");
        Write("A/A.cs", "public class A;");
        Project("B/B.csproj", """<ItemGroup><Reference Include="A"><HintPath>../lib/A.dll</HintPath></Reference></ItemGroup>""");
        Write("B/B.cs", "class B : A;");

        Assert.Equal(["T:A A/A.csproj 1 inherit"], Export().Uses("B/B.cs"));
    }

    [Fact]
    public void Reference_to_the_output_of_a_project_stays_when_it_would_make_a_cycle()
    {
        Library("repo/lib/A.dll", "public class A;");
        Project("A/A.csproj", """<ItemGroup><ProjectReference Include="../B/B.csproj" /></ItemGroup>""");
        Write("A/A.cs", "public class A { B B; }");
        Project("B/B.csproj", """<ItemGroup><Reference Include="A"><HintPath>../lib/A.dll</HintPath></Reference></ItemGroup>""");
        Write("B/B.cs", "public class B { A A; }");

        var export = Export();

        Assert.Equal(["T:B B/B.csproj 1 ref"], export.Uses("A/A.cs"));
        Assert.Empty(export.Uses("B/B.cs"));
        Assert.Empty(export.Of<UnresolvedRecord>());
    }

    [Fact]
    public void Reference_to_the_missing_output_of_a_project_becomes_a_project_reference()
    {
        Project("A/A.csproj");
        Write("A/A.cs", "public class A;");
        Project("B/B.csproj", """<ItemGroup><Reference Include="A"><HintPath>..\A\bin\Release\A.dll</HintPath></Reference></ItemGroup>""");
        Write("B/B.cs", "class B : A;");

        var export = Export();

        Assert.Equal(["T:A A/A.csproj 1 inherit"], export.Uses("B/B.cs"));
        Assert.Equal((0, ""), export.Count("load_diagnostics"));
    }

    [Fact]
    public void Missing_assembly_is_counted_once_per_project()
    {
        Library("repo/lib/Here.dll", "namespace Here; public class Thing;");
        const string items = """
            <ItemGroup>
              <Reference Include="Gone, Version=1.0.0.0, Culture=neutral"><HintPath>..\lib\Gone.dll</HintPath></Reference>
              <Reference Include="Here"><HintPath>../lib/Here.dll</HintPath></Reference>
              <Reference Include="No.Hint" />
            </ItemGroup>
            """;
        Project("A/A.csproj", items, "net10.0;netstandard2.0");
        Write("A/A.cs", "class A { Gone.Thing Gone; }");
        Project("B/B.csproj", items);
        Write("B/B.cs", "class B { Here.Thing Here; }");

        var samples = Export().Of<CountRecord>().Single(count => count.Key == "load_diagnostics").Samples;

        Assert.Equal(
            ["A/A.csproj -> Gone (lib/Gone.dll)", "B/B.csproj -> Gone (lib/Gone.dll)"], samples.Where(sample => sample.Contains("->")));
    }

    [Fact]
    public void Paths_with_accents_and_spaces()
    {
        _root = "Repositório Um";
        Project("Módulo A/Módulo A.csproj");
        Write("Módulo A/Pedido Ação.cs", "namespace N; public class Pedido;");
        Project("Módulo B/B.csproj", """<ItemGroup><ProjectReference Include="../Módulo A/Módulo A.csproj" /></ItemGroup>""");
        Write("Módulo B/Usa Pedido.cs", "class B : N.Pedido;");
        Solution("Solução.sln", "Módulo A/Módulo A.csproj", "Módulo B/B.csproj");

        var export = Export("Solução.sln");

        Assert.Equal(["Módulo A/Pedido Ação.cs", "Módulo B/Usa Pedido.cs"], export.Of<FileRecord>().Select(file => file.Path));
        Assert.Equal(["T:N.Pedido Módulo A/Módulo A.csproj 1 inherit"], export.Uses("Módulo B/Usa Pedido.cs"));
    }

    [Fact]
    public void Missing_sdk_in_global_json_fails_with_the_reason()
    {
        Write("global.json", """{"sdk": {"version": "9.0.100", "rollForward": "disable"}}""");
        Project("A/A.csproj");
        Write("A/A.cs", "class A;");
        Solution("App.sln", "A/A.csproj");
        _folder.Write("output.jsonl", """{"t":"end","records":0}""");

        var (exitCode, error) = Run("App.sln");

        Assert.NotEqual(0, exitCode);
        Assert.Contains("global.json", error);
        Assert.False(File.Exists(_folder.FullPath("output.jsonl")));
    }

    [Fact]
    public void Only_bin_and_obj_are_created()
    {
        Project("A/A.csproj");
        Write("A/A.cs", "class A;");
        Solution("App.sln", "A/A.csproj");
        var before = _folder.Files().ToList();

        Export("App.sln");

        AssertOnlyBinAndObjAdded(before);
    }

    [Fact]
    public void Sdk_from_a_package_feed_is_not_fetched()
    {
        _folder.Write("feed/my.feed.sdk.1.0.0.nupkg");
        using (var package = ZipFile.Open(_folder.FullPath("feed/my.feed.sdk.1.0.0.nupkg"), ZipArchiveMode.Update))
        {
            void Add(string path, string content)
            {
                using var writer = new StreamWriter(package.CreateEntry(path).Open());
                writer.Write(content);
            }

            Add("My.Feed.Sdk.nuspec", """
                <package><metadata><id>My.Feed.Sdk</id><version>1.0.0</version><authors>a</authors><description>d</description></metadata></package>
                """);
            Add("Sdk/Sdk.props", SdkProps);
            Add("Sdk/Sdk.targets", SdkTargets);
        }

        _packageFolder = null;
        Write("nuget.config", """
            <configuration>
              <config><add key="globalPackagesFolder" value="pkgs" /></config>
              <packageSources><clear /><add key="feed" value="../feed" /></packageSources>
              <fallbackPackageFolders><clear /></fallbackPackageFolders>
            </configuration>
            """);
        Write("A/A.csproj", """
            <Project Sdk="My.Feed.Sdk/1.0.0"><PropertyGroup><TargetFramework>net10.0</TargetFramework></PropertyGroup></Project>
            """);
        Write("A/A.cs", "class A;");
        Project("B/B.csproj");
        Write("B/B.cs", "class B;");
        Solution("App.sln", "A/A.csproj", "B/B.csproj");
        var before = _folder.Files().ToList();

        var export = Export("App.sln");

        AssertOnlyBinAndObjAdded(before);
        Assert.Equal(["A/A.csproj False", "B/B.csproj True"], export.Projects());
        Assert.Equal((1, "A/A.csproj"), export.Count("project_evaluation_failed"));
        Assert.Contains("My.Feed.Sdk", export.Count("load_diagnostics").Samples);
    }

    [Theory]
    [InlineData("""<Project Sdk="My.Feed.Sdk/1.0.0">""", "{}")]
    [InlineData("""<Project><Sdk Name="My.Feed.Sdk" Version="1.0.0" />""", "{}")]
    [InlineData("""<Project Sdk="My.Feed.Sdk">""", """
        {
          // As the .NET SDK, accept comments and trailing commas.
          "msbuild-sdks": { "my.feed.sdk": "1.0.0", },
        }
        """)]
    public void Sdk_in_the_package_cache_is_used(string projectStart, string globalJson)
    {
        CachedSdk("packages", "1.0.0");
        Write("global.json", globalJson);
        Write("A/A.csproj", projectStart + "<PropertyGroup><TargetFramework>net10.0</TargetFramework></PropertyGroup></Project>");
        Write("A/A.cs", "public class A;");
        Write("A/B.cs", "class B : A;");
        Solution("App.sln", "A/A.csproj");

        var export = Export("App.sln");

        Assert.Equal(["A/A.csproj True"], export.Projects());
        Assert.Equal(["T:A A/A.csproj 1 inherit"], export.Uses("A/B.cs"));
        Assert.Equal((0, ""), export.Count("project_evaluation_failed"));
        Assert.Equal((0, ""), export.Count("load_diagnostics"));
    }

    [Fact]
    public void Sdk_in_the_package_folder_of_nuget_config_is_used()
    {
        _packageFolder = null;
        CachedSdk("repo/pkgs", "1.0.0");
        Write("nuget.config", """<configuration><config><add key="globalPackagesFolder" value="pkgs" /></config></configuration>""");
        Write("A/A.csproj", """
            <Project Sdk="My.Feed.Sdk/1.0.0"><PropertyGroup><TargetFramework>net10.0</TargetFramework></PropertyGroup></Project>
            """);
        Write("A/A.cs", "class A;");

        Assert.Equal(["A/A.csproj True"], Export().Projects());
    }

    [Fact]
    public void Sdk_cached_in_another_version_leaves_the_rest()
    {
        CachedSdk("packages", "1.0.0");
        foreach (var (name, version) in new[] { ("A", "1.0.0"), ("B", "2.0.0") })
        {
            Write($"{name}/{name}.csproj", $"""
                <Project Sdk="My.Feed.Sdk/{version}"><PropertyGroup><TargetFramework>net10.0</TargetFramework></PropertyGroup></Project>
                """);
            Write($"{name}/{name}.cs", $"class {name};");
        }

        Solution("App.sln", "A/A.csproj", "B/B.csproj");

        var export = Export("App.sln");

        Assert.Equal(["A/A.csproj True", "B/B.csproj False"], export.Projects());
        Assert.Equal((1, "B/B.csproj"), export.Count("project_evaluation_failed"));
        Assert.Contains("My.Feed.Sdk/2.0.0", export.Count("load_diagnostics").Samples);
    }

    private void CachedSdk(string packageFolder, string version)
    {
        _folder.Write($"{packageFolder}/my.feed.sdk/{version}/Sdk/Sdk.props", SdkProps);
        _folder.Write($"{packageFolder}/my.feed.sdk/{version}/Sdk/Sdk.targets", SdkTargets);
    }

    private void Write(string path, string content) => _folder.Write($"{_root}/{path}", content);

    private void Project(string path, string items = "", string framework = "net10.0") => Write(path, $"""
        <Project Sdk="Microsoft.NET.Sdk">
          <PropertyGroup><TargetFrameworks>{framework}</TargetFrameworks></PropertyGroup>
          {items}
        </Project>
        """);

    private void Solution(string path, params string[] projects) => Write(path, $"""
        Microsoft Visual Studio Solution File, Format Version 12.00
        {string.Join('\n', projects.Select(project => $$"""
            Project("{9A19103F-16F7-4668-BE54-9A1E7A4F7556}") = "{{Path.GetFileNameWithoutExtension(project)}}", "{{project.Replace('/', '\\')}}", "{{Guid.NewGuid():B}}"
            EndProject
            """))}
        Global
        EndGlobal
        """);

    private void Library(string path, string source)
    {
        _folder.Write(path);
        using var stream = File.Create(_folder.FullPath(path));
        Assert.True(Compile.Project(Path.ChangeExtension(path, ".csproj"), [("Library.cs", source)]).Compilation.Emit(stream).Success);
    }

    private void AssertOnlyBinAndObjAdded(IEnumerable<string> before) => Assert.Equal(
        before.Append("output.jsonl").Append("request.json").Order(StringComparer.Ordinal),
        _folder.Files().Where(file => file.Split('/') is not ["repo", _, "bin" or "obj", ..]));

    private ExportFile Export(params string[] solutions)
    {
        var (exitCode, error) = Run(solutions);
        Assert.True(exitCode == 0, error);
        return new ExportFile([.. File.ReadLines(_folder.FullPath("output.jsonl"))
            .Select(line => JsonSerializer.Deserialize<ExportRecord>(line, JsonLines.Options)!)]);
    }

    private (int ExitCode, string Error) Run(params string[] solutions)
    {
        var files = _folder.Files().Where(file => file.StartsWith(_root + '/')).Select(file => file[(_root.Length + 1)..]).ToList();
        var request = new Request(
            _folder.FullPath(_root), _folder.FullPath("output.jsonl"), solutions,
            [.. files.Where(file => file.EndsWith(".csproj"))], [.. files.Where(file => file.EndsWith(".cs"))]);
        _folder.Write("request.json", JsonSerializer.Serialize(request, JsonLines.Options));

        var exporter = typeof(LoaderTests).Assembly.GetCustomAttributes<AssemblyMetadataAttribute>().Single(data => data.Key == "Exporter").Value!;
        var start = new ProcessStartInfo("dotnet", [exporter, _folder.FullPath("request.json")])
        {
            RedirectStandardError = true,
            WorkingDirectory = Path.GetDirectoryName(exporter),
            Environment = { ["MSBUILDDISABLENODEREUSE"] = "1", ["NUGET_PACKAGES"] = _packageFolder is null ? null : _folder.FullPath(_packageFolder) },
        };
        using var process = Process.Start(start)!;
        var error = process.StandardError.ReadToEnd();
        process.WaitForExit();
        return (process.ExitCode, error);
    }

    private sealed record ExportFile(IReadOnlyList<ExportRecord> Records)
    {
        public IEnumerable<T> Of<T>() => Records.OfType<T>();

        public IEnumerable<string> Projects() => Of<ProjectRecord>().Select(project => $"{project.Path} {project.Loaded}");

        public IEnumerable<string> Uses(string file) =>
            Of<UseRecord>().Where(use => use.File == file).Select(use => $"{use.Symbol} {use.Project} {use.Line} {use.Form}");

        public (int Count, string Samples) Count(string key) =>
            Of<CountRecord>().Where(count => count.Key == key).Select(count => (count.Count, string.Join(", ", count.Samples))).SingleOrDefault((0, ""));
    }
}
