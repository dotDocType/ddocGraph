using NuGet.Frameworks;
using NuGet.Packaging;
using NuGet.Versioning;

namespace DdocGraph.Roslyn;

/// <summary>A package as a project asks for it. <c>Version</c> is as written: it can be a range, floating or empty.</summary>
internal sealed record PackageRequest(string Id, string Version);

/// <summary>
/// The assemblies a restore would have supplied, as far as this machine has them. It never downloads. What is missing
/// or replaced by another version is counted once, however many projects need it. Not safe to use from several threads.
/// </summary>
internal sealed class ReferenceSupply(string packageFolder, IReadOnlyList<string> packRoots, Counters counters)
{
    private const string NetCorePack = "Microsoft.NETCore.App.Ref";
    private const string NetStandardPack = "NETStandard.Library.Ref";
    private const string NetStandardPackage = "NETStandard.Library";

    private readonly Dictionary<(string Pack, Version Version), IReadOnlyList<string>> _packs = [];
    private readonly Dictionary<string, IReadOnlyList<NuGetVersion>> _versions = new(StringComparer.OrdinalIgnoreCase);
    private readonly Dictionary<string, NuspecReader> _nuspecs = [];
    private readonly Dictionary<(string Folder, NuGetFramework Framework), PackageContent> _contents = [];
    private readonly HashSet<string> _counted = new(StringComparer.OrdinalIgnoreCase);

    /// <summary>
    /// <c>Assemblies</c> is null when the package has some, but none for the target framework.
    /// Without a readable nuspec there are no dependencies or framework references.
    /// </summary>
    private sealed record PackageContent(
        IReadOnlyList<string>? Assemblies, bool IsNuspecReadable, IReadOnlyList<PackageRequest> Dependencies, IReadOnlyList<string> FrameworkReferences);

    /// <summary>The assemblies of the base framework, and for .NET (Core) of the other reference packs that are asked for.</summary>
    public IReadOnlyList<string> Packs(NuGetFramework framework, IEnumerable<string> packs)
    {
        var version = new Version(framework.Version.Major, framework.Version.Minor);
        switch (framework.Framework)
        {
            case FrameworkConstants.FrameworkIdentifiers.NetCoreApp:
                // A referenced netstandard2.1 project asks for NETStandard.Library.Ref, which is no shared framework.
                return [.. packs.Prepend(NetCorePack).Distinct(StringComparer.OrdinalIgnoreCase)
                    .Where(name => !name.Equals(NetStandardPack, StringComparison.OrdinalIgnoreCase))
                    .SelectMany(name => Pack(name, version))];
            case FrameworkConstants.FrameworkIdentifiers.NetStandard when version >= new Version(2, 1):
                return Pack(NetStandardPack, version);
            case FrameworkConstants.FrameworkIdentifiers.NetStandard when version == new Version(2, 0) && Versions(NetStandardPackage) is [.., var latest]:
                return Assemblies(Path.Combine(PackageFolder(NetStandardPackage, latest), "build", "netstandard2.0", "ref"));
            default:
                CountOnce("reference_packs_missing", framework.GetShortFolderName());
                return [];
        }
    }

    /// <summary>
    /// The compile-time assemblies of the packages and their dependencies, and the shared frameworks they need.
    /// With a <see cref="FallbackFramework"/>, its fallbacks apply to what has nothing for the framework itself.
    /// </summary>
    public (IReadOnlyList<string> Assemblies, IReadOnlyList<string> FrameworkReferences) Packages(
        IEnumerable<PackageRequest> requests, NuGetFramework framework)
    {
        var roots = requests.ToList();

        // First settle the highest version asked for of each package, then follow only the versions that won.
        var wanted = new Dictionary<string, PackageRequest>(StringComparer.OrdinalIgnoreCase);
        var queue = new Queue<PackageRequest>(roots);
        while (queue.TryDequeue(out var request))
        {
            if (wanted.TryGetValue(request.Id, out var current) && Comparer<NuGetVersion>.Default.Compare(Minimum(current), Minimum(request)) >= 0)
            {
                continue;
            }

            wanted[request.Id] = request;
            if (Choose(request) is { } version)
            {
                foreach (var dependency in Content(request.Id, version, framework).Dependencies)
                {
                    queue.Enqueue(dependency);
                }
            }
        }

        var assemblies = new List<string>();
        var frameworkReferences = new SortedSet<string>(StringComparer.OrdinalIgnoreCase);
        var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        var ids = new Queue<string>(roots.Select(request => request.Id));
        while (ids.TryDequeue(out var id))
        {
            if (!seen.Add(id))
            {
                continue;
            }

            var request = wanted[id];
            if (Choose(request) is not { } version)
            {
                if (_counted.Add(id))
                {
                    counters.Add("packages_missing", $"{request.Id} {request.Version}".TrimEnd());
                }

                continue;
            }

            if (!IsAsAsked(request, version))
            {
                CountOnce("packages_substituted", $"{request.Id} {request.Version} -> {version}");
            }

            var content = Content(id, version, framework);
            if (!content.IsNuspecReadable)
            {
                CountOnce("packages_missing", $"{request.Id} {version} (unreadable nuspec)");
            }
            else if (content.Assemblies is null)
            {
                CountOnce("packages_missing", $"{request.Id} {version} (no assets for {framework.GetShortFolderName()})");
            }

            assemblies.AddRange(content.Assemblies ?? []);
            frameworkReferences.UnionWith(content.FrameworkReferences);
            foreach (var dependency in content.Dependencies)
            {
                ids.Enqueue(dependency.Id);
            }
        }

        return (assemblies, [.. frameworkReferences]);
    }

    private IReadOnlyList<string> Pack(string pack, Version version)
    {
        if (_packs.TryGetValue((pack, version), out var assemblies))
        {
            return assemblies;
        }

        var places = packRoots.Select(root => Path.Combine(root, pack)).Append(Path.Combine(packageFolder, pack.ToLowerInvariant()));
        var candidates = places
            .SelectMany((place, order) => VersionFolders(place).Select(found => (
                Order: order, found.Version, Band: new Version(found.Version.Major, found.Version.Minor),
                Folder: Path.Combine(found.Folder, "ref"))))
            .Where(candidate => candidate.Band >= version && Directory.Exists(candidate.Folder))
            .OrderBy(candidate => candidate.Band)
            .ThenBy(candidate => candidate.Band == version ? candidate.Order : 0)
            .ThenByDescending(candidate => candidate.Version)
            .ToList();
        if (candidates is [var best, ..])
        {
            if (best.Band != version)
            {
                CountOnce("reference_packs_substituted", $"{pack} {version} -> {best.Version}");
            }

            // A pack has one folder, for its own target framework.
            assemblies = [.. Directory.GetDirectories(best.Folder).SelectMany(Assemblies)];
        }
        else
        {
            CountOnce("reference_packs_missing", $"{pack} {version}");
            assemblies = [];
        }

        return _packs[(pack, version)] = assemblies;
    }

    /// <summary>The version to use: what a restore would pick from this folder, else the nearest higher, else the highest.</summary>
    private NuGetVersion? Choose(PackageRequest request)
    {
        var versions = Versions(request.Id);
        var range = Range(request);
        return range.FindBestMatch(versions)
            ?? versions.FirstOrDefault(version => range.MinVersion is not null && version > range.MinVersion)
            ?? versions.LastOrDefault();
    }

    private static bool IsAsAsked(PackageRequest request, NuGetVersion version)
    {
        var range = Range(request);
        return range.IsFloating ? range.Float!.Satisfies(version) : range.MinVersion is null || version == range.MinVersion;
    }

    private static VersionRange Range(PackageRequest request) =>
        VersionRange.TryParse(request.Version, out var range) ? range : VersionRange.All;

    private static NuGetVersion? Minimum(PackageRequest request) => Range(request).MinVersion;

    private PackageContent Content(string id, NuGetVersion version, NuGetFramework framework)
    {
        var folder = PackageFolder(id, version);
        if (_contents.TryGetValue((folder, framework), out var content))
        {
            return content;
        }

        var assemblies = CompileAssets(folder, framework);
        try
        {
            content = ReadNuspec(folder, id, framework, assemblies);
        }
        catch (Exception)
        {
            // Whatever is wrong with the file, one bad package must not stop the export.
            content = new PackageContent(assemblies, false, [], []);
        }

        return _contents[(folder, framework)] = content;
    }

    private PackageContent ReadNuspec(string folder, string id, NuGetFramework framework, IReadOnlyList<string>? assemblies)
    {
        if (!_nuspecs.TryGetValue(folder, out var nuspec))
        {
            _nuspecs[folder] = nuspec = new NuspecReader(NuspecPath(folder, id));
        }

        return new PackageContent(
            assemblies,
            true,
            [.. NuGetFrameworkUtility.GetNearest(nuspec.GetDependencyGroups(), framework)?.Packages
                .Select(package => new PackageRequest(package.Id, package.VersionRange.OriginalString ?? package.VersionRange.ToString())) ?? []],
            [.. NuGetFrameworkUtility.GetNearest(nuspec.GetFrameworkRefGroups(), framework)?.FrameworkReferences.Select(reference => reference.Name) ?? []]);
    }

    private static IReadOnlyList<string>? CompileAssets(string folder, NuGetFramework framework)
    {
        var kinds = new[] { "ref", "lib" }.Select(kind => new DirectoryInfo(Path.Combine(folder, kind))).Where(kind => kind.Exists).ToList();

        // A fallback framework applies only when neither folder has anything for the framework itself.
        var attempts = framework is FallbackFramework
            ? new[] { new NuGetFramework(framework), framework }
            : [framework];
        foreach (var attempt in attempts)
        {
            foreach (var kind in kinds)
            {
                // Assemblies directly in the folder are for any .NET Framework.
                var candidates = kind.GetDirectories().Select(child => (Folder: child.FullName, Framework: NuGetFramework.ParseFolder(child.Name)));
                if (Assemblies(kind.FullName).Count > 0)
                {
                    candidates = candidates.Append((kind.FullName, new NuGetFramework(FrameworkConstants.FrameworkIdentifiers.Net, new Version(0, 0))));
                }

                var byFramework = candidates.ToLookup(candidate => candidate.Framework, candidate => candidate.Folder);
                if (new FrameworkReducer().GetNearest(attempt, byFramework.Select(group => group.Key)) is { } nearest)
                {
                    return Assemblies(byFramework[nearest].First());
                }
            }
        }

        return kinds.Any(kind => kind.EnumerateFiles("*.dll", SearchOption.AllDirectories).Any()) ? null : [];
    }

    /// <summary>The versions in the package folder, lowest first.</summary>
    private IReadOnlyList<NuGetVersion> Versions(string id)
    {
        if (!_versions.TryGetValue(id, out var versions))
        {
            _versions[id] = versions = [.. VersionFolders(Path.Combine(packageFolder, id.ToLowerInvariant()))
                .Where(found => File.Exists(NuspecPath(found.Folder, id))).Select(found => found.Version).Order()];
        }

        return versions;
    }

    private string PackageFolder(string id, NuGetVersion version) =>
        Path.Combine(packageFolder, id.ToLowerInvariant(), version.ToNormalizedString().ToLowerInvariant());

    private static string NuspecPath(string folder, string id) => Path.Combine(folder, $"{id.ToLowerInvariant()}.nuspec");

    private static IEnumerable<(NuGetVersion Version, string Folder)> VersionFolders(string folder)
    {
        foreach (var child in Directory.Exists(folder) ? Directory.GetDirectories(folder) : [])
        {
            if (NuGetVersion.TryParse(Path.GetFileName(child), out var version))
            {
                yield return (version, child);
            }
        }
    }

    private static IReadOnlyList<string> Assemblies(string folder) =>
        Directory.Exists(folder) ? [.. Directory.GetFiles(folder, "*.dll").Order(StringComparer.Ordinal)] : [];

    private void CountOnce(string key, string sample)
    {
        if (_counted.Add($"{key} {sample}"))
        {
            counters.Add(key, sample);
        }
    }
}
