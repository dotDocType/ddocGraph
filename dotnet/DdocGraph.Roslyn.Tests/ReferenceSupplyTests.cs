using NuGet.Frameworks;

namespace DdocGraph.Roslyn.Tests;

public sealed class ReferenceSupplyTests : IDisposable
{
    private readonly TempFolder _folder = new();
    private readonly Counters _counters = new();
    private readonly ReferenceSupply _supply;

    public ReferenceSupplyTests() => _supply = new(_folder.FullPath("packages"), [_folder.FullPath("packs")], _counters);

    public void Dispose() => _folder.Dispose();

    [Fact]
    public void Pack_of_the_same_major_minor_wins_highest_patch()
    {
        Pack("packs/Microsoft.NETCore.App.Ref/8.0.9/ref/net8.0");
        Pack("packs/Microsoft.NETCore.App.Ref/8.0.23/ref/net8.0");
        Pack("packs/Microsoft.NETCore.App.Ref/9.0.1/ref/net9.0");
        Pack("packs/Microsoft.AspNetCore.App.Ref/8.0.23/ref/net8.0");

        Assert.Equal(["packs/Microsoft.NETCore.App.Ref/8.0.23/ref/net8.0/A.dll"], Packs("net8.0"));
        Assert.Equal(
            ["packs/Microsoft.NETCore.App.Ref/8.0.23/ref/net8.0/A.dll", "packs/Microsoft.AspNetCore.App.Ref/8.0.23/ref/net8.0/A.dll"],
            Packs("net8.0", "Microsoft.NETCore.App.Ref", "Microsoft.AspNetCore.App.Ref"));
        Assert.Equal([], Counts());
    }

    [Fact]
    public void Pack_falls_back_to_the_package_folder_then_to_the_nearest_higher_version()
    {
        Pack("packs/Microsoft.NETCore.App.Ref/6.0.1/ref/net6.0");
        Pack("packs/Microsoft.NETCore.App.Ref/10.0.0/ref/net10.0");
        Pack("packages/microsoft.netcore.app.ref/8.0.4/ref/net8.0");
        Pack("packages/microsoft.netcore.app.ref/9.0.1/ref/net9.0");
        Pack("packages/microsoft.netcore.app.ref/9.0.3/ref/net9.0");

        Assert.Equal(["packages/microsoft.netcore.app.ref/8.0.4/ref/net8.0/A.dll"], Packs("net8.0"));
        Assert.Equal([], Counts());

        Assert.Equal(["packs/Microsoft.NETCore.App.Ref/10.0.0/ref/net10.0/A.dll"], Packs("net10.0"));
        Assert.Equal(["packages/microsoft.netcore.app.ref/8.0.4/ref/net8.0/A.dll"], Packs("net7.0"));
        Assert.Equal(["packages/microsoft.netcore.app.ref/8.0.4/ref/net8.0/A.dll"], Packs("net7.0"));
        Assert.Equal(["reference_packs_substituted 1: Microsoft.NETCore.App.Ref 7.0 -> 8.0.4"], Counts());
    }

    [Fact]
    public void No_pack_is_counted_missing()
    {
        Pack("packs/Microsoft.NETCore.App.Ref/8.0.0/ref/net8.0");

        Assert.Equal([], Packs("net48"));
        Assert.Equal([], Packs("net9.0"));
        Assert.Equal([], Packs("net9.0"));
        Assert.Equal(["reference_packs_missing 2: Microsoft.NETCore.App.Ref 9.0, net48"], Counts());
    }

    [Fact]
    public void Netstandard20_uses_the_netstandard_library_package()
    {
        Package("NETStandard.Library", "2.0.0", "build/netstandard2.0/ref/A.dll");
        Package("NETStandard.Library", "2.0.3", "build/netstandard2.0/ref/A.dll");
        Pack("packs/NETStandard.Library.Ref/2.1.0/ref/netstandard2.1");

        Assert.Equal(["packages/netstandard.library/2.0.3/build/netstandard2.0/ref/A.dll"], Packs("netstandard2.0"));
        // A netstandard project can reach a FrameworkReference of a package, but has no pack for it.
        Assert.Equal(["packs/NETStandard.Library.Ref/2.1.0/ref/netstandard2.1/A.dll"], Packs("netstandard2.1", "NETStandard.Library.Ref"));
        Assert.Equal([], Counts());
    }

    [Fact]
    public void Package_version_exact_then_nearest_higher_then_highest()
    {
        foreach (var version in new[] { "1.0.0", "1.2.0", "1.10.0", "2.0.0" })
        {
            Package("Some.Lib", version, "lib/net8.0/Some.Lib.dll");
        }

        Assert.Equal(["some.lib/1.2.0/lib/net8.0/Some.Lib.dll"], Assemblies(("Some.Lib", "1.2.0")));
        Assert.Equal(["some.lib/1.2.0/lib/net8.0/Some.Lib.dll"], Assemblies(("Some.Lib", "[1.2]")));
        Assert.Equal(["some.lib/1.10.0/lib/net8.0/Some.Lib.dll"], Assemblies(("Some.Lib", "1.*")));
        Assert.Equal([], Counts());

        Assert.Equal(["some.lib/1.10.0/lib/net8.0/Some.Lib.dll"], Assemblies(("Some.Lib", "1.3.0")));
        Assert.Equal(["some.lib/2.0.0/lib/net8.0/Some.Lib.dll"], Assemblies(("Some.Lib", "3.0.0")));
        Assert.Equal(["some.lib/2.0.0/lib/net8.0/Some.Lib.dll"], Assemblies(("Some.Lib", "3.0.0")));
        Assert.Equal(["some.lib/1.10.0/lib/net8.0/Some.Lib.dll"], Assemblies(("Some.Lib", "[1.4.0]")));
        Assert.Equal(["some.lib/1.2.0/lib/net8.0/Some.Lib.dll"], Assemblies(("Some.Lib", "(1.0.0, 1.1.0)")));
        Assert.Equal(
            ["packages_substituted 4: Some.Lib (1.0.0, 1.1.0) -> 1.2.0, Some.Lib 1.3.0 -> 1.10.0, Some.Lib 3.0.0 -> 2.0.0, Some.Lib [1.4.0] -> 1.10.0"],
            Counts());
    }

    [Fact]
    public void Missing_package_is_counted_once_per_id()
    {
        Package("Some.Lib", "1.0.0", "lib/net8.0/Some.Lib.dll", """<dependency id="no.such.package" version="1.0.0" />""");

        Assert.Equal(["some.lib/1.0.0/lib/net8.0/Some.Lib.dll"], Assemblies(("No.Such.Package", "1.2.3"), ("Some.Lib", "1.0.0")));
        Assert.Equal([], Assemblies(("No.Such.Package", "2.0.0")));
        Assert.Equal(["packages_missing 1: No.Such.Package 1.2.3"], Counts());
    }

    [Fact]
    public void Dependencies_follow_the_nearest_group_and_the_highest_version_wins()
    {
        Package("Some.Lib", "1.0.0", "lib/netstandard2.0/Some.Lib.dll", """
            <group targetFramework=".NETStandard2.0"><dependency id="Old" version="1.0.0" /></group>
            <group targetFramework="net6.0"><dependency id="Base" version="1.5.0" /></group>
            <group targetFramework="net9.0"><dependency id="New" version="1.0.0" /></group>
            """);
        Package("Base", "1.5.0", "lib/net6.0/Base.dll");
        Package("Base", "2.0.0", "lib/net6.0/Base.dll");

        // 1.0.0 is not there, but nothing uses it either: Some.Lib asks for 1.5.0.
        Assert.Equal(
            ["base/1.5.0/lib/net6.0/Base.dll", "some.lib/1.0.0/lib/netstandard2.0/Some.Lib.dll"],
            Assemblies(("Base", "1.0.0"), ("Some.Lib", "1.0.0")));
        Assert.Equal(
            ["base/2.0.0/lib/net6.0/Base.dll", "some.lib/1.0.0/lib/netstandard2.0/Some.Lib.dll"],
            Assemblies(("Some.Lib", "1.0.0"), ("Base", "2.0.0")));
        Assert.Equal([], Counts());
    }

    [Fact]
    public void Ref_folder_wins_over_lib()
    {
        Package("Some.Lib", "1.0.0", "lib/net8.0/Some.Lib.dll");
        _folder.Write("packages/some.lib/1.0.0/ref/netstandard2.0/Some.Lib.dll");
        _folder.Write("packages/some.lib/1.0.0/ref/net9.0/Some.Lib.dll");
        Package("No.Compile", "1.0.0", "lib/net8.0/No.Compile.dll");
        _folder.Write("packages/no.compile/1.0.0/ref/net8.0/_._");

        Assert.Equal(["some.lib/1.0.0/ref/netstandard2.0/Some.Lib.dll"], Assemblies(("Some.Lib", "1.0.0"), ("No.Compile", "1.0.0")));
    }

    [Fact]
    public void Framework_references_of_a_package_are_returned()
    {
        Package("Some.Web", "1.0.0", "lib/net8.0/Some.Web.dll", """<dependency id="Some.Base" version="1.0.0" />""");
        Package("Some.Base", "1.0.0", "lib/net8.0/Some.Base.dll", frameworkReferences: """
            <group targetFramework="net8.0"><frameworkReference name="Microsoft.AspNetCore.App" /></group>
            <group targetFramework="net9.0"><frameworkReference name="Other" /></group>
            """);

        var (_, frameworkReferences) = _supply.Packages([new("Some.Web", "1.0.0")], NuGetFramework.Parse("net8.0"));

        Assert.Equal(["Microsoft.AspNetCore.App"], frameworkReferences);
    }

    [Fact]
    public void Net_framework_assets_are_used_when_no_others_fit()
    {
        Package("Old", "1.0.0", "lib/net45/Old.dll", """
            <group targetFramework=".NETFramework4.5"><dependency id="Older" version="1.0.0" /></group>
            """);
        Package("Older", "1.0.0", "lib/Older.dll");
        Package("Both", "1.0.0", "lib/netstandard2.0/Both.dll", """
            <group targetFramework=".NETFramework4.5"><dependency id="No.Such.Package" version="1.0.0" /></group>
            <group targetFramework=".NETStandard2.0" />
            """);
        _folder.Write("packages/both/1.0.0/ref/net45/Both.dll");

        var (assemblies, _) = _supply.Packages(
            [new("Old", "1.0.0"), new("Both", "1.0.0")],
            new FallbackFramework(NuGetFramework.Parse("net8.0"), [NuGetFramework.Parse("net461")]));

        Assert.Equal(
            ["packages/both/1.0.0/lib/netstandard2.0/Both.dll", "packages/old/1.0.0/lib/net45/Old.dll", "packages/older/1.0.0/lib/Older.dll"],
            assemblies.Select(_folder.Relative).Order(StringComparer.Ordinal));
        Assert.Equal([], Counts());
    }

    [Fact]
    public void Package_without_usable_assemblies_is_counted_missing()
    {
        Package("Too.New", "1.0.0", "lib/net9.0/Too.New.dll");
        Package("Too.Old", "1.0.0", "ref/net45/Too.Old.dll");
        Package("Tool", "1.0.0", "tools/net9.0/Tool.dll");
        Package("Analyzer", "1.0.0", "analyzers/dotnet/cs/Analyzer.dll");
        Package("Meta", "1.0.0", "lib/net9.0/_._");
        Package("Placeholder", "1.0.0", "lib/net9.0/Placeholder.dll");
        _folder.Write("packages/placeholder/1.0.0/lib/net8.0/_._");
        string[] ids = ["Too.New", "Too.Old", "Tool", "Analyzer", "Meta", "Placeholder"];

        Assert.Equal([], Assemblies([.. ids.Select(id => (id, "1.0.0"))]));
        Assert.Equal([], Assemblies([.. ids.Select(id => (id, "1.0.0"))]));
        Assert.Equal(
            ["packages_missing 2: Too.New 1.0.0 (no assets for net8.0), Too.Old 1.0.0 (no assets for net8.0)"], Counts());
    }

    [Theory]
    [InlineData("")]
    [InlineData("<package />")]
    public void Package_with_an_unreadable_nuspec_is_counted_and_supplied(string nuspec)
    {
        Package("Bad", "1.0.0", "lib/net8.0/Bad.dll");
        _folder.Write("packages/bad/1.0.0/bad.nuspec", nuspec);
        Package("Good", "1.0.0", "lib/net8.0/Good.dll");

        Assert.Equal(["bad/1.0.0/lib/net8.0/Bad.dll", "good/1.0.0/lib/net8.0/Good.dll"], Assemblies(("Bad", "1.0.0"), ("Good", "1.0.0")));
        Assert.Equal(["packages_missing 1: Bad 1.0.0 (unreadable nuspec)"], Counts());
    }

    private void Pack(string folder) => _folder.Write($"{folder}/A.dll");

    private void Package(string id, string version, string assembly, string dependencies = "", string frameworkReferences = "")
    {
        var folder = $"packages/{id}/{version}".ToLowerInvariant();
        _folder.Write($"{folder}/{assembly}");
        _folder.Write($"{folder}/{id.ToLowerInvariant()}.nuspec", $"""
            <?xml version="1.0" encoding="utf-8"?>
            <package xmlns="http://schemas.microsoft.com/packaging/2013/05/nuspec.xsd">
              <metadata>
                <id>{id}</id>
                <version>{version}</version>
                <dependencies>{dependencies}</dependencies>
                <frameworkReferences>{frameworkReferences}</frameworkReferences>
              </metadata>
            </package>
            """);
    }

    private IEnumerable<string> Packs(string framework, params string[] packs) =>
        _supply.Packs(NuGetFramework.Parse(framework), packs).Select(_folder.Relative);

    private IEnumerable<string> Assemblies(params (string Id, string Version)[] requests) =>
        _supply.Packages(requests.Select(request => new PackageRequest(request.Id, request.Version)), NuGetFramework.Parse("net8.0"))
            .Assemblies.Select(path => _folder.Relative(path)["packages/".Length..]).Order(StringComparer.Ordinal);

    private IEnumerable<string> Counts() =>
        _counters.Records().Select(record => $"{record.Key} {record.Count}: {string.Join(", ", record.Samples)}");
}
