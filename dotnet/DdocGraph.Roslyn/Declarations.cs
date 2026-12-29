using System.Collections.Concurrent;
using System.Text;
using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;
using Microsoft.CodeAnalysis.CSharp.Syntax;
using Microsoft.CodeAnalysis.Text;

namespace DdocGraph.Roslyn;

/// <summary>A project to analyse, once per target framework. <c>Path</c> is the repo-relative .csproj.</summary>
internal sealed record ProjectInput(string Path, Compilation Compilation);

/// <summary>The files ddocGraph indexes. Only these appear in the output, in this spelling.</summary>
internal sealed class Inventory
{
    private readonly string _root;
    private readonly HashSet<string> _files;
    private readonly Dictionary<string, string> _byFoldedPath = new(StringComparer.OrdinalIgnoreCase);

    public Inventory(string root, IEnumerable<string> files)
    {
        _root = root;
        _files = files.ToHashSet(StringComparer.Ordinal);
        foreach (var file in _files.Order(StringComparer.Ordinal))
        {
            _byFoldedPath.TryAdd(Fold(file), file);
        }
    }

    public IReadOnlySet<string> Files => _files;

    public string? Find(string absolutePath)
    {
        // Generated trees have a relative path or none.
        if (!Path.IsPathFullyQualified(absolutePath))
        {
            return null;
        }

        var relative = Path.GetRelativePath(_root, absolutePath).Replace(Path.DirectorySeparatorChar, '/');
        return _files.Contains(relative) ? relative : _byFoldedPath.GetValueOrDefault(Fold(relative));
    }

    public string FullPath(string file) => Path.Combine(_root, file);

    // macOS can report an accented name decomposed when the inventory has it composed.
    private static string Fold(string path) => path.Normalize(NormalizationForm.FormC);
}

/// <summary>What a symbol refers to. <c>Project</c> is null when no inventoried file declares it.</summary>
internal sealed record Declaration(string Id, string? Project);

internal sealed record DeclarationSet(
    IReadOnlyList<SymbolRecord> Symbols, IReadOnlyList<ContractRecord> Contracts, IReadOnlySet<string> Names, SourceMap Sources);

/// <summary>
/// Which project and inventoried file each syntax tree belongs to. Declarations are found through their trees and
/// not through assemblies, because a retargeted symbol keeps its trees.
/// </summary>
internal sealed class SourceMap
{
    private readonly Dictionary<SyntaxTree, (string Project, string? File)> _trees = [];
    private readonly ConcurrentDictionary<ISymbol, Declaration?> _declarations = new(SymbolEqualityComparer.Default);

    public SourceMap(IReadOnlyList<ProjectInput> projects, Inventory inventory)
    {
        foreach (var project in projects)
        {
            foreach (var tree in project.Compilation.SyntaxTrees)
            {
                _trees.TryAdd(tree, (project.Path, inventory.Find(tree.FilePath)));
            }
        }

        Files = _trees.Values.Select(tree => tree.File).OfType<string>().ToHashSet(StringComparer.Ordinal);
    }

    /// <summary>The inventoried files that some project compiles.</summary>
    public IReadOnlySet<string> Files { get; }

    public string? FileOf(SyntaxTree tree) => _trees.GetValueOrDefault(tree).File;

    /// <summary>The declaration of an original definition, or null when it is not declared in source.</summary>
    public Declaration? Find(ISymbol symbol) => _declarations.GetOrAdd(symbol, Locate);

    /// <summary>The inventoried places that declare a symbol: every part of a partial type or member.</summary>
    public IEnumerable<(string Project, string File, int Line)> Places(ISymbol symbol)
    {
        foreach (var location in SourceLocations(symbol))
        {
            if (_trees.TryGetValue(location.SourceTree!, out var tree) && tree.File is not null)
            {
                yield return (tree.Project, tree.File, location.GetLineSpan().StartLinePosition.Line + 1);
            }
        }
    }

    private Declaration? Locate(ISymbol symbol)
    {
        if (!SourceLocations(symbol).Any() || symbol.GetDocumentationCommentId() is not { } id)
        {
            return null;
        }

        return new Declaration(id, Places(symbol).Select(place => place.Project).FirstOrDefault());
    }

    private static IEnumerable<Location> SourceLocations(ISymbol symbol)
    {
        ISymbol? implementation = symbol switch
        {
            IMethodSymbol method => method.PartialImplementationPart,
            IPropertySymbol property => property.PartialImplementationPart,
            IEventSymbol @event => @event.PartialImplementationPart,
            _ => null,
        };
        return symbol.Locations.Concat(implementation?.Locations ?? []).Where(location => location.IsInSource);
    }
}

/// <summary>The types and members the repository declares, and which member implements or overrides which.</summary>
internal static class Declarations
{
    // Parameter types without namespace.
    private static readonly SymbolDisplayFormat ParameterType = SymbolDisplayFormat.MinimallyQualifiedFormat;

    public static DeclarationSet Collect(IReadOnlyList<ProjectInput> projects, Inventory inventory, Counters counters)
    {
        var sources = new SourceMap(projects, inventory);
        var collected = projects.AsParallel().AsOrdered().Select(project => CollectProject(project.Compilation, sources)).ToList();

        var symbols = collected.SelectMany(project => project.Symbols)
            .GroupBy(symbol => (symbol.Id, symbol.Project, symbol.File))
            .Select(sameFile => sameFile.MinBy(symbol => symbol.Line)!)
            .OrderBy(symbol => symbol.Id, StringComparer.Ordinal)
            .ThenBy(symbol => symbol.Project, StringComparer.Ordinal)
            .ThenBy(symbol => symbol.File, StringComparer.Ordinal)
            .ToList();
        var contracts = collected.SelectMany(project => project.Contracts).Distinct()
            .OrderBy(contract => contract.Member, StringComparer.Ordinal)
            .ThenBy(contract => contract.MemberProject, StringComparer.Ordinal)
            .ThenBy(contract => contract.Base, StringComparer.Ordinal)
            .ThenBy(contract => contract.BaseProject, StringComparer.Ordinal)
            .ToList();

        CountDuplicates(symbols, counters);
        var names = symbols.Select(symbol => symbol.Name)
            .Concat(inventory.Files.Except(sources.Files).AsParallel().SelectMany(file => TypeNames(inventory.FullPath(file))))
            .ToHashSet(StringComparer.Ordinal);
        return new DeclarationSet(symbols, contracts, names, sources);
    }

    /// <summary>
    /// True for a type or member the author wrote: not an accessor, and nothing the compiler adds or names itself.
    /// </summary>
    public static bool IsWritten(ISymbol symbol) =>
        !symbol.IsImplicitlyDeclared
        && symbol.Name is not ("" or ['<', ..])
        && symbol is not IMethodSymbol { AssociatedSymbol: not null };

    /// <summary>The simple name; an explicit interface implementation is called like the member it implements.</summary>
    public static string SimpleName(ISymbol symbol) =>
        symbol is IMethodSymbol { MethodKind: MethodKind.Constructor or MethodKind.StaticConstructor }
            ? symbol.Name
            : symbol.Name[(symbol.Name.LastIndexOf('.') + 1)..];

    /// <summary>The type, or for an extension block, which has no name, the class around it.</summary>
    public static INamedTypeSymbol NamedType(INamedTypeSymbol type) =>
        type is { Name: "", ContainingType: { } container } ? NamedType(container) : type;

    private static (List<SymbolRecord> Symbols, List<ContractRecord> Contracts) CollectProject(Compilation compilation, SourceMap sources)
    {
        var symbols = new List<SymbolRecord>();
        var contracts = new List<ContractRecord>();
        foreach (var type in Types(compilation.Assembly.GlobalNamespace))
        {
            var members = type.GetMembers().Where(member => member is not INamedTypeSymbol).ToList();
            foreach (var symbol in members.Prepend(type).Where(IsWritten))
            {
                symbols.AddRange(Records(symbol, sources));
            }

            foreach (var (member, contract) in Contracts(type, members))
            {
                if (IsWritten(member) && IsWritten(contract)
                    && sources.Find(member) is { Project: { } memberProject } from
                    && sources.Find(contract) is { Project: { } baseProject } to)
                {
                    contracts.Add(new ContractRecord(from.Id, memberProject, to.Id, baseProject));
                }
            }
        }

        return (symbols, contracts);
    }

    private static IEnumerable<INamedTypeSymbol> Types(INamespaceOrTypeSymbol container) =>
        container.GetMembers().OfType<INamespaceOrTypeSymbol>()
            .SelectMany(member => member is INamedTypeSymbol type ? Types(type).Prepend(type) : Types(member));

    private static IEnumerable<SymbolRecord> Records(ISymbol symbol, SourceMap sources)
    {
        if (sources.Find(symbol) is not { Project: not null } declaration)
        {
            return [];
        }

        var name = SimpleName(symbol);
        var qualified = Qualify(symbol, name, typeParameters: false);
        var display = Qualify(symbol, name, typeParameters: true) + Parameters(symbol);
        return sources.Places(symbol).Select(place => new SymbolRecord(
            declaration.Id, place.Project, name, qualified, display, Kind(symbol), place.File, place.Line));
    }

    private static string Qualify(ISymbol symbol, string name, bool typeParameters)
    {
        if (typeParameters)
        {
            name += TypeParameters(symbol);
        }

        if (symbol.ContainingType is { } containing)
        {
            var type = NamedType(containing);
            return $"{Qualify(type, type.Name, typeParameters)}.{name}";
        }

        return symbol.ContainingNamespace is { IsGlobalNamespace: false } @namespace ? $"{@namespace.ToDisplayString()}.{name}" : name;
    }

    private static string TypeParameters(ISymbol symbol)
    {
        var parameters = symbol switch
        {
            INamedTypeSymbol type => type.TypeParameters,
            IMethodSymbol method => method.TypeParameters,
            _ => [],
        };
        return parameters.IsEmpty ? "" : $"<{string.Join(", ", parameters.Select(parameter => parameter.Name))}>";
    }

    private static string Parameters(ISymbol symbol)
    {
        var parameters = symbol switch
        {
            IMethodSymbol method => method.Parameters,
            IPropertySymbol { IsIndexer: true } indexer => indexer.Parameters,
            _ => default,
        };
        return parameters.IsDefault ? "" : $"({string.Join(", ", parameters.Select(parameter => parameter.Type.ToDisplayString(ParameterType)))})";
    }

    private static string Kind(ISymbol symbol) => symbol switch
    {
        INamedTypeSymbol { IsRecord: true } => "record",
        INamedTypeSymbol { TypeKind: TypeKind.Struct } => "struct",
        INamedTypeSymbol { TypeKind: TypeKind.Interface } => "interface",
        INamedTypeSymbol { TypeKind: TypeKind.Enum } => "enum",
        INamedTypeSymbol { TypeKind: TypeKind.Delegate } => "delegate",
        INamedTypeSymbol => "class",
        IMethodSymbol { MethodKind: MethodKind.Constructor or MethodKind.StaticConstructor } => "constructor",
        IMethodSymbol { MethodKind: MethodKind.UserDefinedOperator or MethodKind.Conversion } => "operator",
        IMethodSymbol => "method",
        IPropertySymbol { IsIndexer: true } => "indexer",
        IPropertySymbol => "property",
        IEventSymbol => "event",
        IFieldSymbol => "field",
        _ => throw new InvalidOperationException($"unexpected declaration {symbol.Kind} {symbol}"),
    };

    private static IEnumerable<(ISymbol Member, ISymbol Base)> Contracts(INamedTypeSymbol type, IEnumerable<ISymbol> members)
    {
        foreach (var member in members)
        {
            var (overridden, implemented) = member switch
            {
                IMethodSymbol method => ((ISymbol?)method.OverriddenMethod, method.ExplicitInterfaceImplementations.CastArray<ISymbol>()),
                IPropertySymbol property => (property.OverriddenProperty, property.ExplicitInterfaceImplementations.CastArray<ISymbol>()),
                IEventSymbol @event => (@event.OverriddenEvent, @event.ExplicitInterfaceImplementations.CastArray<ISymbol>()),
                _ => (null, []),
            };
            foreach (var contract in overridden is null ? implemented : implemented.Add(overridden))
            {
                yield return (member, contract.OriginalDefinition);
            }
        }

        if (type.TypeKind is not (TypeKind.Class or TypeKind.Struct))
        {
            yield break;
        }

        // Also finds the member of a base class that satisfies an interface only this type names.
        foreach (var contract in type.AllInterfaces.Where(contract => !contract.DeclaringSyntaxReferences.IsEmpty).SelectMany(contract => contract.GetMembers()))
        {
            if (type.FindImplementationForInterfaceMember(contract) is { } implementation
                && !SymbolEqualityComparer.Default.Equals(implementation, contract))
            {
                yield return (implementation.OriginalDefinition, contract.OriginalDefinition);
            }
        }
    }

    // A file linked into two projects declares the same ids in both; that is one declaration, not a clash.
    private static void CountDuplicates(IEnumerable<SymbolRecord> symbols, Counters counters)
    {
        foreach (var sameId in symbols.GroupBy(symbol => symbol.Id))
        {
            var filesByProject = sameId.GroupBy(symbol => symbol.Project, (_, records) => records.Select(record => record.File).ToHashSet()).ToList();
            if (filesByProject.Any(files => !files.SetEquals(filesByProject[0])))
            {
                counters.Add("duplicate_documentation_ids", sameId.Key);
            }
        }
    }

    private static List<string> TypeNames(string path)
    {
        using var stream = File.OpenRead(path);
        return [.. CSharpSyntaxTree.ParseText(SourceText.From(stream)).GetRoot().DescendantNodes()
            .Select(node => node switch
            {
                BaseTypeDeclarationSyntax type => type.Identifier.ValueText,
                DelegateDeclarationSyntax type => type.Identifier.ValueText,
                _ => "",
            })
            .Where(name => name.Length > 0)];
    }
}
