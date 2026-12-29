using System.Text.Json;
using System.Text.Json.Serialization;

namespace DdocGraph.Roslyn;

internal sealed record Request(
    string Root, string Output, IReadOnlyList<string> Solutions, IReadOnlyList<string> Projects, IReadOnlyList<string> Files);

/// <summary>One line of the output; <c>t</c> names the record type.</summary>
[JsonPolymorphic(TypeDiscriminatorPropertyName = "t")]
[JsonDerivedType(typeof(ProjectRecord), "project")]
[JsonDerivedType(typeof(FileRecord), "file")]
[JsonDerivedType(typeof(SymbolRecord), "symbol")]
[JsonDerivedType(typeof(ContractRecord), "contract")]
[JsonDerivedType(typeof(UseRecord), "use")]
[JsonDerivedType(typeof(UnresolvedRecord), "unresolved")]
[JsonDerivedType(typeof(RegistrationRecord), "registration")]
[JsonDerivedType(typeof(CountRecord), "count")]
[JsonDerivedType(typeof(EndRecord), "end")]
internal abstract record ExportRecord;

internal sealed record ProjectRecord(string Path, bool Loaded, bool Restored, int Resolved, int Unresolved) : ExportRecord;

internal sealed record FileRecord(string Path) : ExportRecord;

internal sealed record SymbolRecord(
    string Id, string Project, string Name, string Qualified, string Display, string Kind, string File, int Line) : ExportRecord;

internal sealed record ContractRecord(string Member, string MemberProject, string Base, string BaseProject) : ExportRecord;

internal sealed record UseRecord(string Symbol, string Project, string File, int Line, string? By, string Form) : ExportRecord;

internal sealed record UnresolvedRecord(string Name, string File, int Line) : ExportRecord;

/// <summary>
/// A service registered for dependency injection. The id and project of a type are null when the repository does not
/// declare it; <c>Implementation</c> is null too when the compiler cannot tell it. <c>Key</c> is as written.
/// </summary>
internal sealed record RegistrationRecord(
    string Service, string? ServiceId, string? ServiceProject,
    string? Implementation, string? ImplementationId, string? ImplementationProject,
    string Lifetime, string? Key, string File, int Line) : ExportRecord;

internal sealed record CountRecord(string Key, int Count, IReadOnlyList<string> Samples) : ExportRecord;

internal sealed record EndRecord(int Records) : ExportRecord;

internal static class JsonLines
{
    internal static readonly JsonSerializerOptions Options = new() { PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower };

    public static void Write(TextWriter writer, IEnumerable<ExportRecord> records)
    {
        foreach (var record in records)
        {
            writer.Write(JsonSerializer.Serialize(record, Options));
            writer.Write('\n');
        }
    }
}

/// <summary>What could not be resolved or supplied, by key. Safe to use from several threads.</summary>
internal sealed class Counters
{
    private const int MaxSamples = 5;

    private readonly SortedDictionary<string, (int Count, SortedSet<string> Samples)> _counts = new(StringComparer.Ordinal);

    public void Add(string key, string? sample = null)
    {
        lock (_counts)
        {
            var (count, samples) = _counts.TryGetValue(key, out var entry) ? entry : (0, new(StringComparer.Ordinal));
            // The first five in ordinal order, so that the order of the threads does not show.
            if (sample is not null && samples.Add(sample) && samples.Count > MaxSamples)
            {
                samples.Remove(samples.Max!);
            }

            _counts[key] = (count + 1, samples);
        }
    }

    public IEnumerable<CountRecord> Records()
    {
        lock (_counts)
        {
            return [.. _counts.Select(entry => new CountRecord(entry.Key, entry.Value.Count, [.. entry.Value.Samples]))];
        }
    }
}
