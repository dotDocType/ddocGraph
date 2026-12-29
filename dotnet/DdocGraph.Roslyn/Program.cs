using System.Runtime.CompilerServices;
using System.Text.Json;
using DdocGraph.Roslyn;
using Microsoft.Build.Locator;

if (args is not [var requestPath])
{
    Console.Error.WriteLine("usage: DdocGraph.Roslyn <request.json>");
    return 2;
}

try
{
    var request = JsonSerializer.Deserialize<Request>(File.ReadAllText(requestPath), JsonLines.Options)!;
    // An older output must not pass for the result of a run that fails.
    File.Delete(request.Output);
    MSBuildLocator.RegisterDefaults();
    await ExportAsync(request);
    return 0;
}
catch (Exception exception)
{
    // The reason goes last, because the caller shows the last lines.
    Console.Error.WriteLine(exception.StackTrace);
    Console.Error.WriteLine($"{exception.GetType().Name}: {exception.Message}");
    return 1;
}

// Not inlined: MSBuild must be registered before the runtime loads a method that needs it.
[MethodImpl(MethodImplOptions.NoInlining)]
static async Task ExportAsync(Request request)
{
    var counters = new Counters();
    var projects = await Loader.LoadAsync(request, counters, CancellationToken.None);
    var result = Analyzer.Analyze([.. projects.SelectMany(project => project.Inputs)], new Inventory(request.Root, request.Files), counters);

    List<ExportRecord> records =
    [
        .. projects.Select(project =>
        {
            var (resolved, unresolved) = result.Shares.GetValueOrDefault(project.Path);
            return new ProjectRecord(project.Path, project.Loaded, project.Restored, resolved, unresolved);
        }),
        .. result.Files.Order(StringComparer.Ordinal).Select(file => new FileRecord(file)),
        .. result.Symbols,
        .. result.Contracts,
        .. result.Uses,
        .. result.Unresolved,
        .. result.Registrations,
        .. counters.Records(),
    ];
    using var writer = new StreamWriter(request.Output);
    JsonLines.Write(writer, [.. records, new EndRecord(records.Count)]);
}
