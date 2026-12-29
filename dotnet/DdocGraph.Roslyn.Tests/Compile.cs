using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;

namespace DdocGraph.Roslyn.Tests;

internal static class Compile
{
    public static readonly string Root = Path.GetFullPath("/repo");

    private static readonly MetadataReference[] Framework =
        [.. ((string)AppContext.GetData("TRUSTED_PLATFORM_ASSEMBLIES")!)
            .Split(Path.PathSeparator)
            .Where(path => Path.GetDirectoryName(path) == Path.GetDirectoryName(typeof(object).Assembly.Location))
            .Select(path => MetadataReference.CreateFromFile(path))];

    /// <summary>A library with these sources, in files relative to <see cref="Root"/>. It may have errors.</summary>
    public static ProjectInput Project(string path, (string File, string Source)[] sources, params ProjectInput[] references) =>
        new(path, CSharpCompilation.Create(
            Path.GetFileNameWithoutExtension(path),
            sources.Select(source => CSharpSyntaxTree.ParseText(source.Source, path: Path.Combine(Root, source.File))),
            [.. Framework, .. references.Select(reference => reference.Compilation.ToMetadataReference())],
            new CSharpCompilationOptions(OutputKind.DynamicallyLinkedLibrary, nullableContextOptions: NullableContextOptions.Enable)));

    /// <summary>An inventory with every file of these projects.</summary>
    public static Inventory Inventory(params ProjectInput[] projects) =>
        new(Root, projects.SelectMany(project => project.Compilation.SyntaxTrees)
            .Select(tree => Path.GetRelativePath(Root, tree.FilePath).Replace(Path.DirectorySeparatorChar, '/')).Distinct());
}
