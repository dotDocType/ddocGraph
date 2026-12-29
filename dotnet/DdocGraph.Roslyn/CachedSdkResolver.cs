using System.Text.Json;
using Microsoft.Build.Framework;

namespace DdocGraph.Roslyn;

/// <summary>
/// Finds the MSBuild SDKs that come from NuGet packages in the package folder of this machine. It never downloads, so
/// it stands in for NuGet's own resolver, which does. MSBuild creates it, here and in the workspace's build host: it is
/// public for that, and uses nothing but the runtime and MSBuild, because the build host has other NuGet assemblies.
/// </summary>
public sealed class CachedSdkResolver : SdkResolver
{
    private const string PackageFolderVariable = "DDOCGRAPH_SDK_PACKAGE_FOLDER";

    private static readonly JsonDocumentOptions GlobalJson = new() { AllowTrailingCommas = true, CommentHandling = JsonCommentHandling.Skip };

    public override string Name => "ddocGraph package cache";

    // After the resolvers of the .NET SDK.
    public override int Priority => 10000;

    /// <summary>Puts this resolver in the place of NuGet's, for this process and those it starts.</summary>
    internal static void Register(string packageFolder)
    {
        Environment.SetEnvironmentVariable("MSBUILDDISABLENUGETSDKRESOLVER", "1");
        Environment.SetEnvironmentVariable("MSBUILDADDITIONALSDKRESOLVERSFOLDER_NET", Path.Combine(AppContext.BaseDirectory, "SdkResolvers"));
        Environment.SetEnvironmentVariable(PackageFolderVariable, packageFolder);
    }

    public override SdkResult? Resolve(SdkReference sdkReference, SdkResolverContext resolverContext, SdkResultFactory factory)
    {
        var version = string.IsNullOrEmpty(sdkReference.Version)
            ? VersionInGlobalJson(sdkReference.Name, resolverContext.SolutionFilePath is { Length: > 0 } solution ? solution : resolverContext.ProjectFilePath)
            : sdkReference.Version;
        if (version is null || Environment.GetEnvironmentVariable(PackageFolderVariable) is not { } packages)
        {
            return null;
        }

        var package = Path.Combine(packages, sdkReference.Name.ToLowerInvariant(), version.ToLowerInvariant());
        var folder = new[] { "Sdk", "sdk" }.Select(name => Path.Combine(package, name)).FirstOrDefault(Directory.Exists);
        return folder is null
            ? factory.IndicateFailure([$"{sdkReference.Name} {version} is not in the package folder {packages}."])
            : factory.IndicateSuccess(folder, version);
    }

    /// <summary>The version under <c>msbuild-sdks</c> in the nearest global.json.</summary>
    private static string? VersionInGlobalJson(string sdk, string? startFile)
    {
        for (var folder = Path.GetDirectoryName(startFile); folder is not null; folder = Path.GetDirectoryName(folder))
        {
            var file = Path.Combine(folder, "global.json");
            if (File.Exists(file))
            {
                using var json = JsonDocument.Parse(File.ReadAllText(file), GlobalJson);
                return json.RootElement.TryGetProperty("msbuild-sdks", out var sdks)
                    ? sdks.EnumerateObject().Where(entry => entry.Name.Equals(sdk, StringComparison.OrdinalIgnoreCase)).Select(entry => entry.Value.GetString()).FirstOrDefault()
                    : null;
            }
        }

        return null;
    }
}
