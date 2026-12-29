using Microsoft.CodeAnalysis;
using Microsoft.Extensions.DependencyInjection;

namespace DdocGraph.Roslyn.Tests;

/// <summary>What the code registers for dependency injection, against the real API.</summary>
public class RegistrationTests
{
    private const string Library = """
        global using App;
        global using Microsoft.Extensions.DependencyInjection;
        global using Microsoft.Extensions.DependencyInjection.Extensions;
        namespace App;
        public interface IRepo { }
        public class SqlRepo : IRepo { public static SqlRepo Open() => new(); public static IRepo Any() => new SqlRepo(); }
        public class FastRepo : IRepo { }
        public interface IStore<T> { }
        public class Store<T> : IStore<T> { }
        public class Order { }
        """;

    private readonly Counters counters = new();

    private AnalysisResult Analyze(string source)
    {
        var project = Compile.Project("App.csproj", [("Lib.cs", Library), ("C.cs", source)]);
        project = project with
        {
            Compilation = project.Compilation.AddReferences(MetadataReference.CreateFromFile(typeof(IServiceCollection).Assembly.Location)),
        };
        Assert.Empty(project.Compilation.GetDiagnostics().Where(diagnostic => diagnostic.Severity == DiagnosticSeverity.Error));
        return Analyzer.Analyze([project], Compile.Inventory(project), counters);
    }

    private AnalysisResult Register(string statement) => Analyze($"class C {{ void M(IServiceCollection s, IRepo any, SqlRepo sql) {{\n{statement} }} }}");

    private static string Show(RegistrationRecord record) =>
        $"{record.Service} -> {record.Implementation ?? "?"} {record.Lifetime}{(record.Key is null ? "" : $" [{record.Key}]")}";

    private IEnumerable<string> Counts() => counters.Records()
        .Where(record => record.Key.StartsWith("registrations_") || record.Key == "reflection_calls")
        .Select(record => $"{record.Key} {record.Count} [{string.Join(", ", record.Samples)}]");

    [Theory]
    [InlineData("s.AddScoped<IRepo, SqlRepo>();", "App.IRepo -> App.SqlRepo scoped")]
    [InlineData("s.AddTransient<SqlRepo>();", "App.SqlRepo -> App.SqlRepo transient")]
    [InlineData("s.TryAddSingleton<IRepo, SqlRepo>();", "App.IRepo -> App.SqlRepo singleton")]
    [InlineData("s.AddScoped(typeof(IRepo), typeof(SqlRepo));", "App.IRepo -> App.SqlRepo scoped")]
    [InlineData("s.AddScoped(typeof(SqlRepo));", "App.SqlRepo -> App.SqlRepo scoped")]
    [InlineData("s.AddScoped(typeof(IStore<>), typeof(Store<>));", "App.IStore<> -> App.Store<> scoped")]
    [InlineData("s.AddScoped<IStore<Order>, Store<Order>>();", "App.IStore<App.Order> -> App.Store<App.Order> scoped")]
    [InlineData("s.AddKeyedScoped<IRepo, FastRepo>(\"fast\");", "App.IRepo -> App.FastRepo scoped [\"fast\"]")]
    [InlineData("ServiceCollectionServiceExtensions.AddScoped<IRepo, SqlRepo>(s);", "App.IRepo -> App.SqlRepo scoped")]
    [InlineData("s.TryAddEnumerable(ServiceDescriptor.Singleton<IRepo, SqlRepo>());", "App.IRepo -> App.SqlRepo singleton")]
    public void Types_that_the_call_names(string statement, string expected)
    {
        Assert.Equal([expected], Register(statement).Registrations.Select(Show));
        Assert.Empty(Counts());
    }

    [Theory]
    [InlineData("s.AddScoped<IRepo>(sp => new SqlRepo());", "App.IRepo -> App.SqlRepo scoped")]
    [InlineData("s.AddScoped<IRepo>(sp => { System.Func<int> f = () => { return 1; }; return new SqlRepo(); });", "App.IRepo -> App.SqlRepo scoped")]
    [InlineData("s.AddScoped<IRepo>(sp => sp.GetRequiredService<SqlRepo>());", "App.IRepo -> App.SqlRepo scoped")]
    [InlineData("s.AddScoped<object>(sp => sp.GetRequiredService<IRepo>());", "object -> App.IRepo scoped")]
    [InlineData("s.AddScoped(typeof(IRepo), sp => new SqlRepo());", "App.IRepo -> App.SqlRepo scoped")]
    [InlineData("s.AddScoped<IRepo>(sp => SqlRepo.Open());", "App.IRepo -> App.SqlRepo scoped")]
    [InlineData("s.AddScoped(sp => new SqlRepo());", "App.SqlRepo -> App.SqlRepo scoped")]
    [InlineData("s.AddScoped<IRepo, SqlRepo>(sp => SqlRepo.Open());", "App.IRepo -> App.SqlRepo scoped")]
    [InlineData("s.AddSingleton<IRepo>(new SqlRepo());", "App.IRepo -> App.SqlRepo singleton")]
    [InlineData("s.AddSingleton<IRepo>(sql);", "App.IRepo -> App.SqlRepo singleton")]
    [InlineData("s.AddSingleton(typeof(IRepo), new SqlRepo());", "App.IRepo -> App.SqlRepo singleton")]
    [InlineData("s.AddKeyedScoped<IRepo>(1, (sp, key) => new SqlRepo());", "App.IRepo -> App.SqlRepo scoped [1]")]
    public void Type_that_a_factory_or_instance_has(string statement, string expected)
    {
        Assert.Equal([expected], Register(statement).Registrations.Select(Show));
        Assert.Empty(Counts());
    }

    [Theory]
    [InlineData("s.AddScoped<IRepo>(sp => SqlRepo.Any());", "AddScoped")]
    [InlineData("s.AddScoped<IRepo>(sp => sp is null ? new SqlRepo() : any);", "AddScoped")]
    [InlineData("s.AddScoped<IRepo>(sp => { if (sp is null) return new SqlRepo(); return new FastRepo(); });", "AddScoped")]
    [InlineData("s.AddSingleton<IRepo>(any);", "AddSingleton")]
    public void Unknown_implementation_is_kept_without_one_and_counted(string statement, string method)
    {
        var lifetime = method["Add".Length..].ToLowerInvariant();
        Assert.Equal([$"App.IRepo -> ? {lifetime}"], Register(statement).Registrations.Select(Show));
        Assert.Equal([$"registrations_unresolved 1 [C.cs:2 {method}]"], Counts());
    }

    [Fact]
    public void Service_from_outside_the_repository_with_an_unknown_implementation_is_counted()
    {
        // What the factory returns may be a class of the repository.
        Assert.Empty(Register("s.AddScoped<System.IServiceProvider>(sp => sp);").Registrations);
        Assert.Equal(["registrations_unresolved 1 [C.cs:2 AddScoped]"], Counts());
    }

    [Fact]
    public void Wrapper_with_type_parameters_is_only_counted()
    {
        var result = Analyze("static class W { static void Own<S, I>(this IServiceCollection s) where S : class where I : class, S => s.AddScoped<S, I>(); }");

        Assert.Empty(result.Registrations);
        Assert.Equal(["registrations_unresolved 1 [C.cs:1 AddScoped]"], Counts());
    }

    [Fact]
    public void Types_from_outside_the_repository_need_one_side_inside()
    {
        var registrations = Register("s.AddSingleton<System.IDisposable, System.IO.MemoryStream>(); s.AddScoped<object, SqlRepo>();").Registrations;

        Assert.Equal(
            [new RegistrationRecord("object", null, null, "App.SqlRepo", "T:App.SqlRepo", "App.csproj", "scoped", null, "C.cs", 2)], registrations);
        Assert.Empty(Counts());
    }

    [Fact]
    public void Method_of_the_repository_with_the_same_name_is_no_registration()
    {
        var result = Analyze("class Bag { void AddScoped<A, B>() { } void M() => AddScoped<IRepo, SqlRepo>(); }");

        Assert.Empty(result.Registrations);
        Assert.Empty(Counts());
    }

    [Fact]
    public void Hosted_services_and_http_clients()
    {
        const string stubs = """
            namespace Microsoft.Extensions.DependencyInjection
            {
                public static class Stubs
                {
                    public static void AddHostedService<T>(this IServiceCollection s) { }
                    public static void AddHttpClient<T>(this IServiceCollection s, System.Action<object> configure) { }
                    public static void AddHttpClient<T, I>(this IServiceCollection s, string name) { }
                    public static void AddHttpClient(this IServiceCollection s, string name) { }
                }
            }
            class C { void M(IServiceCollection s) { s.AddHostedService<SqlRepo>(); s.AddHttpClient<FastRepo>(c => { }); s.AddHttpClient<IRepo, SqlRepo>("x"); s.AddHttpClient("y"); } }
            """;

        Assert.Equal(
            ["App.FastRepo -> App.FastRepo transient", "App.IRepo -> App.SqlRepo transient", "App.SqlRepo -> App.SqlRepo singleton"],
            Analyze(stubs).Registrations.Select(Show).Order(StringComparer.Ordinal));
        Assert.Empty(Counts());
    }

    [Fact]
    public void Scanning_is_counted()
    {
        var result = Analyze("""
            static class Scanner
            {
                static void Scan(this IServiceCollection s, System.Action<object> scan) { }
                static void AddValidators(this IServiceCollection s, System.Collections.Generic.IEnumerable<System.Reflection.Assembly> from) { }
                static void AddValidatorsFromAssemblyContaining<T>(this IServiceCollection s) { }
                static void M(IServiceCollection s)
                {
                    s.Scan(x => { });
                    s.AddValidators([]);
                    s.AddValidatorsFromAssemblyContaining<Order>();
                }
            }
            """);

        Assert.Empty(result.Registrations);
        Assert.Equal(["registrations_by_scanning 3 [C.cs:10 AddValidatorsFromAssemblyContaining, C.cs:8 Scan, C.cs:9 AddValidators]"], Counts());
    }

    [Fact]
    public void Reflection_is_counted()
    {
        Analyze("""
            class C
            {
                void M(System.Type t, System.Reflection.Assembly a, System.Reflection.MethodInfo m, System.IServiceProvider p)
                {
                    System.Type.GetType("App.Order");
                    System.Activator.CreateInstance(t);
                    a.GetTypes();
                    m.Invoke(null, null);
                    t.MakeGenericType(t);
                    ActivatorUtilities.CreateInstance(p, t);
                    ActivatorUtilities.CreateInstance<Order>(p);
                    t.ToString();
                }
            }
            """);

        Assert.Equal(["reflection_calls 6 [C.cs:10 ActivatorUtilities.CreateInstance, C.cs:5 Type.GetType, C.cs:6 Activator.CreateInstance, C.cs:7 Assembly.GetTypes, C.cs:8 MethodBase.Invoke]"], Counts());
    }

    [Fact]
    public void File_compiled_twice_counts_once()
    {
        var one = Compile.Project("App.csproj", [("Lib.cs", Library), ("C.cs", "class C { void M(IServiceCollection s, IRepo any) { s.AddScoped<IRepo, SqlRepo>(); s.AddSingleton(any); } }")]);
        one = one with { Compilation = one.Compilation.AddReferences(MetadataReference.CreateFromFile(typeof(IServiceCollection).Assembly.Location)) };
        var two = one with { Compilation = one.Compilation.WithAssemblyName("Two") };

        var result = Analyzer.Analyze([one, two], Compile.Inventory(one), counters);

        Assert.Equal(["App.IRepo -> ? singleton", "App.IRepo -> App.SqlRepo scoped"], result.Registrations.Select(Show).Order(StringComparer.Ordinal));
        Assert.Equal(["registrations_unresolved 1 [C.cs:1 AddSingleton]"], Counts());
    }
}
