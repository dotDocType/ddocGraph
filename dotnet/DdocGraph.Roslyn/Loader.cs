using Microsoft.Build.Construction;
using Microsoft.Build.Evaluation;
using Microsoft.Build.Exceptions;
using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.MSBuild;
using NuGet.Configuration;
using NuGet.Frameworks;
using Project = Microsoft.CodeAnalysis.Project;

namespace DdocGraph.Roslyn;

/// <summary>A .csproj and its compilations, one per target framework; none when it could not be loaded.</summary>
internal sealed record LoadedProject(string Path, bool Loaded, bool Restored, IReadOnlyList<ProjectInput> Inputs);

/// <summary>
/// Opens the projects and gives those without a restore the references a restore would have added.
/// MSBuildLocator must have registered MSBuild before this class is used.
/// </summary>
internal static class Loader
{
    public static async Task<IReadOnlyList<LoadedProject>> LoadAsync(Request request, Counters counters, CancellationToken ct)
    {
        var inventory = new Inventory(request.Root, request.Projects);
        string Name(string path) => inventory.Find(path) ?? Path.GetRelativePath(request.Root, path).Replace(Path.DirectorySeparatorChar, '/');

        // Before MSBuild reads a project: it would download the packages of versioned SDKs.
        var packageFolder = SettingsUtility.GetGlobalPackagesFolder(Settings.LoadDefaultSettings(request.Root));
        CachedSdkResolver.Register(packageFolder);
        using var workspace = MSBuildWorkspace.Create();
        var problems = await OpenAsync(workspace, request, ct);
        problems.AddRange(workspace.Diagnostics.Select(diagnostic => diagnostic.Message));
        var opened = workspace.CurrentSolution.Projects.Where(project => project.HasDocuments).ToLookup(project => Name(project.FilePath!));
        if (opened.Count == 0)
        {
            throw new InvalidOperationException($"No project could be loaded. {problems.FirstOrDefault()}");
        }

        foreach (var problem in problems)
        {
            // Without the root, samples have the same paths as the rest of the output.
            counters.Add("load_diagnostics", problem.Replace(request.Root + Path.DirectorySeparatorChar, "").ReplaceLineEndings(" "));
        }

        var names = request.Projects.Union(opened.Select(project => project.Key)).Order(StringComparer.Ordinal).ToList();
        var evaluations = Evaluate(names.Select(name => (name, inventory.FullPath(name))), counters);
        foreach (var name in names)
        {
            var references = evaluations[name].SelectMany(evaluation => evaluation.ProjectReferences).Select(Name).Distinct();
            foreach (var reference in references.Where(reference => !opened.Contains(reference)))
            {
                counters.Add("project_references_missing", $"{name} -> {reference}");
            }
        }

        var projects = opened.OrderBy(project => project.Key, StringComparer.Ordinal)
            .SelectMany(flavors => flavors.OrderBy(flavor => flavor.Name, StringComparer.Ordinal), (flavors, flavor) =>
                new ProjectNode(flavors.Key, flavor, Match(flavor, evaluations[flavors.Key])))
            .ToList();
        var packRoots = evaluations.Values.SelectMany(found => found).Select(evaluation => evaluation.PackRoot).Where(root => root != "").Distinct();
        var graph = new ReferenceGraph(projects, new ReferenceSupply(packageFolder, [.. packRoots], counters));
        graph.Complete();
        foreach (var (project, assembly) in graph.MissingAssemblies().DistinctBy(missing => (missing.Project.Path, missing.Assembly.Name)))
        {
            counters.Add("load_diagnostics", $"{project.Path} -> {assembly.Name} ({Name(assembly.Path)})");
        }

        var solution = workspace.CurrentSolution;
        foreach (var project in projects)
        {
            solution = solution
                .WithProjectReferences(project.Id, project.ProjectReferences)
                .WithProjectMetadataReferences(project.Id, project.MetadataReferences);
        }

        var compilations = await Task.WhenAll(projects.Select(project => Task.Run(() => solution.GetProject(project.Id)!.GetCompilationAsync(ct), ct)));
        var inputs = projects.Zip(compilations, (project, compilation) => new ProjectInput(project.Path, compilation!)).ToLookup(input => input.Path);
        return [.. names.Select(name => new LoadedProject(
            name, inputs.Contains(name), evaluations[name].Any(evaluation => evaluation.Restored), [.. inputs[name]]))];
    }

    /// <summary>Opens every project of the solutions and of the inventory, and returns the reasons of what failed.</summary>
    private static async Task<List<string>> OpenAsync(MSBuildWorkspace workspace, Request request, CancellationToken ct)
    {
        var problems = new List<string>();
        async Task<bool> TryAsync(Func<Task> open)
        {
            try
            {
                await open();
                return true;
            }
            catch (Exception exception) when (exception is not OperationCanceledException)
            {
                problems.Add(exception.Message);
                return false;
            }
        }

        var tried = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        var remaining = new List<string>();
        foreach (var path in request.Solutions.Select(solution => Path.GetFullPath(solution, request.Root)))
        {
            IReadOnlyList<string> listed = [];
            await TryAsync(() => Task.FromResult(listed = ProjectsOf(path)));

            // Opening a solution closes the one before, so only one is opened as a whole.
            if (tried.Count == 0 && listed.Count > 0 && await TryAsync(() => workspace.OpenSolutionAsync(path, cancellationToken: ct)))
            {
                tried.UnionWith(listed);
            }
            else
            {
                remaining.AddRange(listed);
            }
        }

        foreach (var path in remaining.Concat(request.Projects.Select(project => Path.GetFullPath(project, request.Root))))
        {
            // Opening a project also opens the projects it references.
            if (tried.Add(path) && !workspace.CurrentSolution.Projects.Any(project => path.Equals(project.FilePath, StringComparison.OrdinalIgnoreCase)))
            {
                await TryAsync(() => workspace.OpenProjectAsync(path, cancellationToken: ct));
            }
        }

        return problems;
    }

    private static IReadOnlyList<string> ProjectsOf(string solution) =>
        [.. SolutionFile.Parse(solution).ProjectsInOrder.Select(project => project.AbsolutePath)
            .Where(path => path.EndsWith(".csproj", StringComparison.OrdinalIgnoreCase))];

    /// <summary>What the project files say, per target framework; empty for a project that cannot be evaluated.</summary>
    private static Dictionary<string, IReadOnlyList<Evaluation>> Evaluate(IEnumerable<(string Name, string Path)> projects, Counters counters)
    {
        using var collection = new ProjectCollection();
        var evaluations = new Dictionary<string, IReadOnlyList<Evaluation>>();
        foreach (var (name, path) in projects)
        {
            try
            {
                var project = collection.LoadProject(path);
                var targets = project.GetPropertyValue("TargetFrameworks")
                    .Split(';', StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries).Distinct();
                evaluations[name] = project.GetPropertyValue("TargetFramework") == "" && targets.Any()
                    ? [.. targets.Select(target => new Evaluation(
                        target, collection.LoadProject(path, new Dictionary<string, string> { ["TargetFramework"] = target }, toolsVersion: null)))]
                    : [new Evaluation("", project)];
            }
            catch (InvalidProjectFileException)
            {
                counters.Add("project_evaluation_failed", name);
                evaluations[name] = [];
            }
        }

        return evaluations;
    }

    // The workspace names a project with several target frameworks after the project and the framework: App(net10.0).
    private static Evaluation? Match(Project flavor, IReadOnlyList<Evaluation> evaluations) =>
        evaluations.FirstOrDefault(evaluation => flavor.Name.EndsWith($"({evaluation.Target})", StringComparison.OrdinalIgnoreCase))
        ?? evaluations.FirstOrDefault();
}

/// <summary>What a project file asks for, for one target framework.</summary>
internal sealed class Evaluation
{
    private readonly Dictionary<string, string> _packNames;

    public Evaluation(string target, Microsoft.Build.Evaluation.Project project)
    {
        Target = target;
        // A project without a target framework has no moniker, or "_,Version=v0.0" from the SDK.
        var moniker = project.GetPropertyValue("TargetFrameworkMoniker");
        Framework = moniker == "" || moniker.StartsWith('_')
            ? NuGetFramework.UnsupportedFramework
            : NuGetFramework.ParseComponents(moniker, project.GetPropertyValue("TargetPlatformMoniker"));
        var fallbacks = project.GetPropertyValue("AssetTargetFallback")
            .Split(';', StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries).Select(NuGetFramework.Parse).ToList();
        PackageFramework = fallbacks.Count > 0 ? new FallbackFramework(Framework, fallbacks) : Framework;
        Restored = File.Exists(project.GetPropertyValue("ProjectAssetsFile"));
        PackRoot = project.GetPropertyValue("NetCoreTargetingPackRoot");
        FrameworkReferences = [.. project.GetItems("FrameworkReference").Select(item => item.EvaluatedInclude)];
        _packNames = project.GetItems("KnownFrameworkReference")
            .Where(item => NuGetFramework.Parse(item.GetMetadataValue("TargetFramework")) is var known
                && known.Framework == Framework.Framework && known.Version == Framework.Version)
            .GroupBy(item => item.EvaluatedInclude, StringComparer.OrdinalIgnoreCase)
            .ToDictionary(items => items.Key, items => items.First().GetMetadataValue("TargetingPackName"), StringComparer.OrdinalIgnoreCase);
        ProjectReferences =
        [
            .. project.GetItems("ProjectReference")
                .Where(item => !item.GetMetadataValue("ReferenceOutputAssembly").Equals("false", StringComparison.OrdinalIgnoreCase))
                .Select(item => item.GetMetadataValue("FullPath")),
        ];

        Assemblies =
        [
            .. project.GetItems("Reference").Where(item => item.GetMetadataValue("HintPath") != "").Select(item => (
                item.EvaluatedInclude.Split(',')[0].Trim(),
                Path.GetFullPath(item.GetMetadataValue("HintPath").Replace('\\', Path.DirectorySeparatorChar), project.DirectoryPath))),
        ];

        var centralVersions = project.GetItems("PackageVersion")
            .GroupBy(item => item.EvaluatedInclude, StringComparer.OrdinalIgnoreCase)
            .ToDictionary(items => items.Key, items => items.Last().GetMetadataValue("Version"), StringComparer.OrdinalIgnoreCase);
        Packages =
        [
            .. project.GetItems("PackageReference").Select(item => new PackageRequest(
                item.EvaluatedInclude,
                new[] { item.GetMetadataValue("VersionOverride"), item.GetMetadataValue("Version") }.FirstOrDefault(version => version != "")
                    ?? centralVersions.GetValueOrDefault(item.EvaluatedInclude, ""))),
        ];
    }

    /// <summary>As written in TargetFrameworks; empty for a project with a single one.</summary>
    public string Target { get; }

    public NuGetFramework Framework { get; }

    /// <summary>The framework to choose package assets with: it includes the project's AssetTargetFallback.</summary>
    public NuGetFramework PackageFramework { get; }

    public bool Restored { get; }

    public string PackRoot { get; }

    public IReadOnlyList<PackageRequest> Packages { get; }

    public IReadOnlyList<string> FrameworkReferences { get; }

    /// <summary>Absolute paths of the referenced projects whose assembly is used.</summary>
    public IReadOnlyList<string> ProjectReferences { get; }

    /// <summary>The assemblies referenced by file, with the absolute path of the file. It may not exist.</summary>
    public IReadOnlyList<(string Name, string Path)> Assemblies { get; }

    /// <summary>The reference pack of a framework reference. Several can share one, as WPF and Windows Forms do.</summary>
    public string PackOf(string frameworkReference) => _packNames.GetValueOrDefault(frameworkReference, frameworkReference + ".Ref");
}

/// <summary>A project in one target framework, with the references it is going to be compiled with.</summary>
internal sealed class ProjectNode(string path, Project project, Evaluation? evaluation)
{
    public string Path { get; } = path;

    public ProjectId Id { get; } = project.Id;

    public string AssemblyName { get; } = project.AssemblyName;

    public Evaluation? Evaluation { get; } = evaluation;

    public List<ProjectReference> ProjectReferences { get; } = [.. project.AllProjectReferences];

    public List<MetadataReference> MetadataReferences { get; } = [.. project.MetadataReferences];
}

/// <summary>The references between the loaded projects, and what they need from outside.</summary>
internal sealed class ReferenceGraph
{
    private readonly IReadOnlyList<ProjectNode> _projects;
    private readonly ReferenceSupply _supply;
    private readonly Dictionary<ProjectId, ProjectNode> _byId;
    private readonly ILookup<string, ProjectNode> _byAssembly;
    private readonly Dictionary<ProjectNode, IReadOnlySet<ProjectNode>> _closures = [];
    private readonly Dictionary<string, MetadataReference> _files = [];

    public ReferenceGraph(IReadOnlyList<ProjectNode> projects, ReferenceSupply supply)
    {
        _projects = projects;
        _supply = supply;
        _byId = projects.ToDictionary(project => project.Id);
        _byAssembly = projects.ToLookup(project => project.AssemblyName, StringComparer.OrdinalIgnoreCase);
    }

    public void Complete()
    {
        foreach (var project in _projects)
        {
            // The workspace refuses new references while there are some to projects that did not load.
            project.ProjectReferences.RemoveAll(reference => !_byId.ContainsKey(reference.ProjectId));
        }

        foreach (var project in _projects)
        {
            project.MetadataReferences.RemoveAll(reference => reference is PortableExecutableReference { FilePath: { } file }
                && ReferenceProducer(project, file, reference.Properties));
        }

        // The output of a project that was never built has no file, so the workspace says nothing about it.
        foreach (var (project, assembly) in MissingAssemblies().ToList())
        {
            ReferenceProducer(project, assembly.Path, MetadataReferenceProperties.Assembly);
        }

        // All closures first, because supplying adds to the references they are made of.
        foreach (var project in _projects)
        {
            Closure(project);
        }

        foreach (var project in _projects)
        {
            if (project.Evaluation is { Restored: false } evaluation)
            {
                Supply(project, evaluation);
            }
        }
    }

    /// <summary>The assemblies that projects reference by file, and that neither a file nor a loaded project supplies.</summary>
    public IEnumerable<(ProjectNode Project, (string Name, string Path) Assembly)> MissingAssemblies()
    {
        foreach (var project in _projects.Where(project => project.Evaluation is { Assemblies.Count: > 0 }))
        {
            var supplied = project.MetadataReferences.OfType<PortableExecutableReference>()
                .Select(reference => Path.GetFileNameWithoutExtension(reference.FilePath))
                .Concat(Direct(project).Select(reference => reference.AssemblyName))
                .ToHashSet(StringComparer.OrdinalIgnoreCase);
            foreach (var assembly in project.Evaluation!.Assemblies)
            {
                if (!supplied.Contains(assembly.Name) && !supplied.Contains(Path.GetFileNameWithoutExtension(assembly.Path)))
                {
                    yield return (project, assembly);
                }
            }
        }
    }

    private void Supply(ProjectNode project, Evaluation evaluation)
    {
        // Of a project reached in several target frameworks the compiler would keep any one, so choose it here.
        var closure = Closure(project);
        var direct = Direct(project).Select(reference => reference.Path).ToHashSet();
        foreach (var flavors in closure.Where(reference => !direct.Contains(reference.Path)).GroupBy(reference => reference.Path))
        {
            project.ProjectReferences.Add(new ProjectReference(Nearest(flavors, evaluation.Framework).Id));
        }

        var evaluations = closure.Select(reference => reference.Evaluation).OfType<Evaluation>().Prepend(evaluation).ToList();
        var (assemblies, frameworkReferences) = _supply.Packages(evaluations.SelectMany(needed => needed.Packages), evaluation.PackageFramework);

        var files = project.MetadataReferences.OfType<PortableExecutableReference>().Select(reference => reference.FilePath).OfType<string>().ToList();
        var names = files.Select(file => Path.GetFileName(file)).ToHashSet(StringComparer.OrdinalIgnoreCase);
        var missingPacks = evaluations.SelectMany(needed => needed.FrameworkReferences).Concat(frameworkReferences)
            .Select(evaluation.PackOf)
            .Distinct(StringComparer.OrdinalIgnoreCase)
            .Where(pack => !files.Any(file => file.Contains($"{Path.DirectorySeparatorChar}{pack}{Path.DirectorySeparatorChar}", StringComparison.OrdinalIgnoreCase)))
            .ToList();
        var hasFramework = names.Contains("System.Runtime.dll") || names.Contains("mscorlib.dll");
        var packs = hasFramework && missingPacks.Count == 0 ? [] : _supply.Packs(evaluation.Framework, missingPacks);

        foreach (var file in packs.Concat(assemblies))
        {
            if (names.Add(Path.GetFileName(file)) && !ReferenceProducer(project, file, MetadataReferenceProperties.Assembly))
            {
                if (!_files.TryGetValue(file, out var reference))
                {
                    _files[file] = reference = MetadataReference.CreateFromFile(file);
                }

                project.MetadataReferences.Add(reference);
            }
        }
    }

    /// <summary>
    /// References the loaded project that produces an assembly instead of the assembly, whose symbols have no source.
    /// False when no project does, or when the reference would close a cycle.
    /// </summary>
    private bool ReferenceProducer(ProjectNode project, string file, MetadataReferenceProperties properties)
    {
        var producers = _byAssembly[Path.GetFileNameWithoutExtension(file)].ToList();
        if (producers.Count == 0)
        {
            return false;
        }

        if (Direct(project).Any(producers.Contains))
        {
            return true;
        }

        var producer = Nearest(producers, project.Evaluation?.Framework ?? NuGetFramework.AnyFramework);
        if (Reaches(producer, project))
        {
            return false;
        }

        project.ProjectReferences.Add(new ProjectReference(producer.Id, properties.Aliases, properties.EmbedInteropTypes));
        return true;
    }

    private IEnumerable<ProjectNode> Direct(ProjectNode project) => project.ProjectReferences.Select(reference => _byId[reference.ProjectId]);

    /// <summary>The projects this one references, directly or not. There are no cycles.</summary>
    private IReadOnlySet<ProjectNode> Closure(ProjectNode project)
    {
        if (!_closures.TryGetValue(project, out var closure))
        {
            var references = new HashSet<ProjectNode>();
            foreach (var reference in Direct(project))
            {
                references.Add(reference);
                references.UnionWith(Closure(reference));
            }

            _closures[project] = closure = references;
        }

        return closure;
    }

    private bool Reaches(ProjectNode from, ProjectNode to)
    {
        var seen = new HashSet<ProjectNode>();
        var stack = new Stack<ProjectNode>([from]);
        while (stack.TryPop(out var project))
        {
            if (project == to)
            {
                return true;
            }

            if (seen.Add(project))
            {
                foreach (var reference in Direct(project))
                {
                    stack.Push(reference);
                }
            }
        }

        return false;
    }

    private static ProjectNode Nearest(IEnumerable<ProjectNode> flavors, NuGetFramework framework)
    {
        var candidates = flavors.ToList();
        return NuGetFrameworkUtility.GetNearest(candidates, framework, flavor => flavor.Evaluation?.Framework ?? NuGetFramework.AnyFramework)
            ?? candidates[0];
    }
}
