using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;

namespace DdocGraph.Roslyn.Tests;

public class AnalyzerTests
{
    private readonly Counters counters = new();

    private AnalysisResult Analyze(params ProjectInput[] projects) => Analyzer.Analyze(projects, Compile.Inventory(projects), counters);

    private IEnumerable<string> Counts() => counters.Records().Select(record => $"{record.Key} {record.Count} [{string.Join(", ", record.Samples)}]");

    /// <summary>The uses in C.cs as "line by form symbol", when it is compiled with these declarations.</summary>
    private IEnumerable<string> UsesInC(string declarations, string source) =>
        Analyze(Compile.Project("App.csproj", [("Lib.cs", declarations), ("C.cs", source)])).Uses
            .Where(use => use.File == "C.cs").Select(use => $"{use.Line} {use.By ?? "-"} {use.Form} {use.Symbol}");

    [Fact]
    public void Member_use_without_the_type_name()
    {
        var lib = Compile.Project("Lib/Lib.csproj", [("Lib/Order.cs", """
            namespace Lib;
            public class Customer { public string Name = ""; }
            public class Order { public Customer Customer { get; } = new(); }
            public class Orders { public static Order Last = new(); }
            """)]);
        var app = Compile.Project("App/App.csproj", [("App/C.cs", """
            namespace App;
            class C
            {
                string M()
                {
                    var order = Lib.Orders.Last;
                    return order.Customer
                        .Name;
                }
            }
            """)], lib);

        var result = Analyze(lib, app);

        Assert.Equal(
        [
            new UseRecord("F:Lib.Orders.Last", "Lib/Lib.csproj", "App/C.cs", 6, "C.M", "ref"),
            new UseRecord("T:Lib.Orders", "Lib/Lib.csproj", "App/C.cs", 6, "C.M", "ref"),
            new UseRecord("P:Lib.Order.Customer", "Lib/Lib.csproj", "App/C.cs", 7, "C.M", "ref"),
            new UseRecord("F:Lib.Customer.Name", "Lib/Lib.csproj", "App/C.cs", 8, "C.M", "ref"),
        ], result.Uses.Where(use => use.File == "App/C.cs"));
        Assert.Empty(result.Unresolved);
        Assert.Equal(["App/C.cs", "Lib/Order.cs"], result.Files.Order(StringComparer.Ordinal));
        Assert.Equal((4, 0), result.Shares["App/App.csproj"]);
        Assert.Empty(counters.Records());
    }

    private const string Library = """
        global using App;
        namespace App;
        public class Order
        {
            public Order() { }
            public Order(int id) { }
            public int Id;
            public void Save() { }
            public void Save(int n) { }
            public int this[int i] { get => i; set { } }
            public static Order operator +(Order a, Order b) => a;
            public static Order operator ++(Order a) => a;
            public static implicit operator Money(Order o) => new();
            public static explicit operator string(Order o) => "";
        }
        public class Money { public decimal Value { get; set; } }
        public class Repo<T> { public T? Get<K>() => default; }
        public static class Tools { public static void Ship(this Order o) { } public static void Run() { } public static int Max = 1; }
        public class MarkAttribute : System.Attribute { public MarkAttribute(int n = 0) { } public int Level { get; set; } }
        public class Outer { public class Inner { } }
        """;

    [Theory]
    [InlineData("class C { void M(Order o) {\no.Save(); o?.Save(1); } }",
        "1 C.M ref T:App.Order", "2 C.M ref M:App.Order.Save", "2 C.M ref M:App.Order.Save(System.Int32)",
        TestDisplayName = "invocation")]
    [InlineData("class C { object M() =>\nnew App\n.Order(1); }",
        "3 C.M ref M:App.Order.#ctor(System.Int32)", "3 C.M ref T:App.Order",
        TestDisplayName = "creation")]
    [InlineData("class C { object M() => new Money(); }", "1 C.M ref T:App.Money",
        TestDisplayName = "creation with an implicit constructor")]
    [InlineData("class C { Order f =\nnew(); }", "1 C.f ref T:App.Order", "2 C.f ref M:App.Order.#ctor",
        TestDisplayName = "target-typed creation")]
    [InlineData("class C : Order { C() :\nbase(1) { } C(int i) :\nthis() { } }",
        "1 C inherit T:App.Order", "2 C..ctor ref M:App.Order.#ctor(System.Int32)", "3 C..ctor ref M:C.#ctor",
        TestDisplayName = "constructor initializers")]
    [InlineData("class C() :\nOrder(1);", "2 C ref M:App.Order.#ctor(System.Int32)", "2 C inherit T:App.Order",
        TestDisplayName = "primary constructor base")]
    [InlineData("class C { void M(Order o) {\n_ = o[0];\n_ = o?[0];\n_ = new Order { [1] = 2 }; } }",
        "1 C.M ref T:App.Order", "2 C.M ref P:App.Order.Item(System.Int32)", "3 C.M ref P:App.Order.Item(System.Int32)",
        "4 C.M ref M:App.Order.#ctor", "4 C.M ref P:App.Order.Item(System.Int32)", "4 C.M ref T:App.Order",
        TestDisplayName = "indexer")]
    [InlineData("class C { void M(Order o) {\n_ = o + o;\no += o;\no++; ++o; } }",
        "1 C.M ref T:App.Order", "2 C.M ref M:App.Order.op_Addition(App.Order,App.Order)",
        "3 C.M ref M:App.Order.op_Addition(App.Order,App.Order)", "4 C.M ref M:App.Order.op_Increment(App.Order)",
        TestDisplayName = "operators")]
    [InlineData("class C { string M(Order o) =>\n(string)o; }",
        "1 C.M ref T:App.Order", "2 C.M ref M:App.Order.op_Explicit(App.Order)~System.String",
        TestDisplayName = "explicit conversion")]
    [InlineData("class C { Money M(Order o) =>\no; }",
        "1 C.M ref T:App.Money", "1 C.M ref T:App.Order", "2 C.M ref M:App.Order.op_Implicit(App.Order)~App.Money",
        TestDisplayName = "implicit conversion")]
    [InlineData("[Mark(1)] class C {\n[App.MarkAttribute(Level = 2)] void M() { } }",
        "1 C ref T:App.MarkAttribute", "2 C.M ref P:App.MarkAttribute.Level", "2 C.M ref T:App.MarkAttribute",
        TestDisplayName = "attribute")]
    [InlineData("[Mark(\"\")] class C { }", "1 C ref T:App.MarkAttribute",
        TestDisplayName = "attribute with a bad argument")]
    [InlineData("class C { void M() {\nSystem.Action a = Tools.Run;\nSystem.Delegate d = Tools.Run; } }",
        "2 C.M ref M:App.Tools.Run", "2 C.M ref T:App.Tools", "3 C.M ref M:App.Tools.Run", "3 C.M ref T:App.Tools",
        TestDisplayName = "method groups")]
    [InlineData("class C { string M() => nameof(Order.Save) +\nnameof(Tools.Run); }",
        "1 C.M ref M:App.Order.Save", "1 C.M ref M:App.Order.Save(System.Int32)", "1 C.M ref T:App.Order",
        "2 C.M ref M:App.Tools.Run", "2 C.M ref T:App.Tools",
        TestDisplayName = "nameof")]
    [InlineData("class C { void M(Order o) {\no.Ship(); } }", "1 C.M ref T:App.Order", "2 C.M ref M:App.Tools.Ship(App.Order)",
        TestDisplayName = "extension method")]
    [InlineData("class C { void M() {\nnew Repo<Money>()\n.Get<Order>(); } }",
        "2 C.M ref T:App.Money", "2 C.M ref T:App.Repo`1", "3 C.M ref M:App.Repo`1.Get``1", "3 C.M ref T:App.Order",
        TestDisplayName = "generic instantiation")]
    [InlineData("using static App.Tools;\nclass C { void M() => Run(); }", "1 - ref T:App.Tools", "2 C.M ref M:App.Tools.Run",
        TestDisplayName = "using static")]
    [InlineData("using O = App.Order;\nclass C { O? f; }", "1 - ref T:App.Order", "2 C.f ref T:App.Order",
        TestDisplayName = "alias")]
    [InlineData("class C { object f = new Money {\nValue = 1 }; }", "1 C.f ref T:App.Money", "2 C.f ref P:App.Money.Value",
        TestDisplayName = "object initializer")]
    [InlineData("class C { bool M(object o) => o is Money {\nValue: 1 }; }", "1 C.M ref T:App.Money", "2 C.M ref P:App.Money.Value",
        TestDisplayName = "property pattern")]
    [InlineData("class C { Outer\n.Inner? f; }", "1 C.f ref T:App.Outer", "2 C.f ref T:App.Outer.Inner",
        TestDisplayName = "nested type")]
    [InlineData("using static App.Tools;\nclass C { int M() => Max; }", "1 - ref T:App.Tools", "2 C.M ref F:App.Tools.Max",
        TestDisplayName = "field by its bare name")]
    public void Every_kind_of_reference(string source, params string[] expected) =>
        Assert.Equal(expected, UsesInC(Library, source));

    [Theory]
    [InlineData("class C {\nint P { get => Tools.Max; }\nint a = Tools.Max, b;\nTools.X c, d;\nvoid M() { int L() => Tools.Max; System.Func<int> f = () => Tools.Max; } }",
        "2 C.P", "3 C.a", "4 C", "5 C.M")]
    [InlineData("enum C { A = Tools.Max }", "1 C.A")]
    [InlineData("class O { class C {\nint f = Tools.Max; } }", "2 C.f")]
    [InlineData("class C { public static C operator +(C a, int b) =>\n(Tools.Max, a).a; ~C() {\n_ = Tools.Max; } }", "2 C.op_Addition", "3 C.Finalize")]
    [InlineData("static class C { extension(string s) { int P =>\nTools.Max; } }", "2 C.P")]
    [InlineData("interface I { void Run(); } class C : I { void I.Run() =>\n_ = Tools.Max; }", "2 C.Run")]
    [InlineData("[assembly: System.Reflection.AssemblyVersion(Tools.V)]", "1 -")]
    [InlineData("_ = Tools.Max;", "1 Program")]
    public void By_is_the_nearest_enclosing_declaration(string source, params string[] expected) =>
        Assert.Equal(expected, UsesInC(
            "public static class Tools { public const int Max = 1; public const string V = \"1.0\"; public class X { } }", source)
            .Where(use => use.EndsWith("T:Tools")).Select(use => use[..use.IndexOf(" ref")]));

    [Fact]
    public void Forms()
    {
        const string declarations = """
            public class Order { }
            public class Base<T> { public Base(int i = 0) { } }
            public interface IFoo { }
            public interface IRepo<T> { }
            """;

        Assert.Equal(
        [
            "1 A inherit T:Base`1",
            "1 A implement T:IFoo",
            "1 A inject T:IRepo`1",
            "1 A ref T:Order",
            "2 R ref T:Order",
            "3 B..ctor inject T:IFoo",
            "3 B..ctor inject T:Order",
            "4 B..ctor ref T:IFoo",
            "4 B..ctor ref T:Order",
            "5 B.M ref T:IFoo",
            "6 I implement T:IRepo`1",
            "6 I ref T:Order",
            "7 D inherit T:Base`1",
            "7 D ref T:Order",
        ], UsesInC(declarations, """
            class A(IRepo<Order>? r) : Base<Order>, IFoo { }
            record R(Order O);
            class B { B(IFoo[]? foos, global::Order order) { }
            B(System.Lazy<IFoo> foo) { System.Action<Order> a = (Order o) => { }; }
            void M(IFoo foo) { } }
            interface I : IRepo<Order> { }
            class D() : Base<Order>;
            """).Where(use => !use.Contains("#ctor")));
    }

    [Fact]
    public void Implicit_members_count_as_their_type() =>
        Assert.Equal(
        [
            "1 C inherit T:Plain",
            "2 C..ctor ref T:Plain",
            "3 C.f ref T:Plain",
            "4 C.handler ref T:Handler",
            "5 C.M ref F:C.handler",
            "5 C.M ref T:Handler",
            "6 C.M ref F:C.handler",
            "7 C.M ref T:Handler",
            "8 C.M ref T:R",
            "9 C.M ref T:R",
            "10 D inherit T:Plain",
        ], UsesInC("public class Plain { } public delegate void Handler(); public record R(int Id);", """
            class C : Plain {
            C() : base() { }
            Plain f = new();
            Handler? handler;
            void M(object o) { handler();
            handler
            .Invoke();
            var same = (R)o
            == null; } }
            class D() : Plain();
            """));

    [Fact]
    public void Ignored()
    {
        var project = Compile.Project("App.csproj", [("C.cs", """
            using System;
            namespace App.Data;
            /// <summary><see cref="C"/> <paramref name="value"/></summary>
            class C
            {
                T M<T>(T value) where T : notnull
                {
                    var local = value;
                    var anonymous = new { Count = 1 };
                    (int First, string Second) tuple = (anonymous.Count, "");
                    int Local() => tuple.First;
                    _ = Local();
                    foreach (var item in "") { if (item == 'a') goto end; }
                    end:
                    _ = nameof(tuple);
                    return local;
                }
                U N<U>(U u) where U : unmanaged => this.N(u: u);
            }
            """)]);

        var result = Analyze(project);

        Assert.Equal([new UseRecord("M:App.Data.C.N``1(``0)", "App.csproj", "C.cs", 18, "C.N", "ref")], result.Uses);
        Assert.Empty(result.Unresolved);
        Assert.Equal((1, 0), result.Shares["App.csproj"]);
        Assert.Empty(counters.Records());
    }

    [Fact]
    public void Property_named_like_a_type_is_the_property() =>
        Assert.Equal(
        [
            "1 C.Customer ref T:Customer",
            "2 C.M ref P:C.Customer",
            "3 C.M ref F:Customer.Name",
            "3 C.M ref P:C.Customer",
            "4 C.M ref F:Customer.Default",
            "4 C.M ref T:Customer",
        ], UsesInC("public class Customer { public static Customer Default = new(); public string Name = \"\"; }", """
            class C { public Customer Customer { get; set; } = null!;
            object M() { _ = Customer;
            _ = Customer.Name;
            return Customer.Default; } }
            """));

    [Fact]
    public void Code_that_does_not_compile_still_exports_the_rest()
    {
        var project = Compile.Project("App.csproj",
        [
            ("Lib.cs", "public class Order { public void Save(int n) { } public int Id; private int secret; }"),
            ("C.cs", """
                class C : Missing, IDisposabl {
                void M(Order o) { o.Save("");
                _ = o.Id;
                _ = o.secret;
                o.
                }
                string Half => ;
                Order? last;
                }
                class { }
                """),
        ]);

        var result = Analyze(project);

        Assert.Equal(
        [
            new UseRecord("T:Order", "App.csproj", "C.cs", 2, "C.M", "ref"),
            new UseRecord("F:Order.Id", "App.csproj", "C.cs", 3, "C.M", "ref"),
            new UseRecord("T:Order", "App.csproj", "C.cs", 8, "C.last", "ref"),
        ], result.Uses);
        Assert.Equal([new UnresolvedRecord("Save", "C.cs", 2), new UnresolvedRecord("secret", "C.cs", 4)], result.Unresolved);
        Assert.Equal(["F:C.last", "F:Order.Id", "F:Order.secret", "M:C.M(Order)", "M:Order.Save(System.Int32)", "P:C.Half", "T:C", "T:Order"],
            result.Symbols.Select(symbol => symbol.Id));
        Assert.Equal((3, 2), result.Shares["App.csproj"]);
        Assert.Equal(["names_unresolved_external 2 [IDisposabl, Missing]"], Counts());
    }

    [Fact]
    public void Unresolved_only_for_names_the_repository_declares()
    {
        // Two projects, and the second does not reference the first.
        var lib = Compile.Project("Lib.csproj",
            [("Lib.cs", "namespace Lib; public class Foo { public int Size; } public class BarAttribute : System.Attribute { }")]);
        var app = Compile.Project("App.csproj", [("C.cs", """
            using Lib;
            using F = Lib.Foo;
            [Bar] class C {
            Foo? foo; External? external;
            int M() => foo.Size + external.Length;
            void N() => M(Foo: 1);
            [External(Foo = 1)] void O(Bar bar) { } }
            """)]);

        var result = Analyze(lib, app);

        Assert.Equal(
        [
            new UnresolvedRecord("Foo", "C.cs", 2),
            new UnresolvedRecord("Bar", "C.cs", 3),
            new UnresolvedRecord("Foo", "C.cs", 4),
            new UnresolvedRecord("Size", "C.cs", 5),
            new UnresolvedRecord("M", "C.cs", 6),
            new UnresolvedRecord("Foo", "C.cs", 7),
        ], result.Unresolved);
        // Bar outside an attribute, External twice and Length.
        Assert.Equal(["names_unresolved_external 4 [Bar, External, Length]"], Counts());
        // Bound: foo and external in M. The call of M does not bind, because of its argument name.
        Assert.Equal((2, 6), result.Shares["App.csproj"]);
    }

    // Lib is not referenced. Expected: the unresolved names as "line name", the external ones, and the unresolved share.
    [Theory]
    [InlineData("class C { bool M(External e) => e is {\nValue: 1 }; }", "2 Value", "External", 1,
        TestDisplayName = "property pattern on an unknown type")]
    [InlineData("class Known { }\nclass C { bool M(Known k) => k is {\nValue: 1, Other: 2 }; }", "3 Value", "Other", 1,
        TestDisplayName = "property pattern on a type without the member")]
    [InlineData("class C { bool M(External e) => e is\n(Value: 1, 2) { Inner.Value: 1 }; }", "2 Value", "External, Inner", 1,
        TestDisplayName = "positional pattern")]
    [InlineData("using F =\nLib.Money;\nclass C { F? f; }", "2 Money", "F", 1, TestDisplayName = "alias target")]
    [InlineData("using F =\nLib.Repo<Lib.Money>;", "2 Money, 2 Repo", "Lib", 2, TestDisplayName = "alias target with a type argument")]
    [InlineData("using F = Lib.Money[];", "1 Money", "", 1, TestDisplayName = "alias of an array")]
    [InlineData("using F = Lib.Unknown;", "", "Unknown", 0, TestDisplayName = "alias of an external type")]
    [InlineData("using static\nLib.Tools;", "2 Tools", "", 1, TestDisplayName = "using static target")]
    [InlineData("class KnownAttribute : System.Attribute { }\n[Known(Value = 1, Other = 2)] class C { }", "2 Value", "Other", 1,
        TestDisplayName = "attribute property")]
    [InlineData("using Lib;\nusing Lib.Money;\nusing Money;", "", "", 0, TestDisplayName = "plain import")]
    [InlineData("class C { void M() { _ = new { Value = 1 }; M(Value: 1); } }", "1 M", "", 1, TestDisplayName = "argument and anonymous member")]
    public void Unbound_names_of_patterns_directives_and_arguments(string source, string unresolved, string external, int share)
    {
        var lib = Compile.Project("Lib.csproj", [("Lib.cs", """
            namespace Lib;
            public class Money { public int Value; }
            public class Repo<T> { }
            public static class Tools { }
            """)]);

        var result = Analyze(lib, Compile.Project("App.csproj", [("C.cs", source)]));

        Assert.Equal(unresolved, string.Join(", ", result.Unresolved.Select(name => $"{name.Line} {name.Name}")));
        Assert.Equal(external, string.Join(", ", counters.Records().SelectMany(record => record.Samples)));
        Assert.Equal(share, result.Shares["App.csproj"].Unresolved);
    }

    [Fact]
    public void Nameof_overloads_of_two_types_is_unresolved()
    {
        var result = Analyze(Compile.Project("App.csproj",
            [("C.cs", "class A { protected void Run() { } }\nclass C : A { void Run(int i) { }\nstring M() => nameof(Run); }")]));

        Assert.Equal([new UseRecord("T:A", "App.csproj", "C.cs", 2, "C", "inherit")], result.Uses);
        Assert.Equal([new UnresolvedRecord("Run", "C.cs", 3)], result.Unresolved);
        Assert.Equal((1, 1), result.Shares["App.csproj"]);
    }

    [Fact]
    public void Type_in_a_file_no_project_compiles_makes_its_users_unresolved()
    {
        var root = Directory.CreateTempSubdirectory("ddocgraph");
        try
        {
            File.WriteAllText(Path.Combine(root.FullName, "Removed.cs"), "class Removed { void Inner() { } } delegate void Gone(); enum Status { }");
            var project = Compile.Project("App.csproj", [("C.cs", "class C { Removed? a; Gone? b; Status c;\nvoid M() => Inner(); }")]);
            var inventory = new Inventory(root.FullName, ["Removed.cs", "C.cs"]);
            var tree = project.Compilation.SyntaxTrees.Single();
            project = project with
            {
                Compilation = project.Compilation.ReplaceSyntaxTree(tree, tree.WithFilePath(Path.Combine(root.FullName, "C.cs"))),
            };

            var result = Analyzer.Analyze([project], inventory, counters);

            Assert.Equal([new UnresolvedRecord("Gone", "C.cs", 1), new UnresolvedRecord("Removed", "C.cs", 1), new UnresolvedRecord("Status", "C.cs", 1)],
                result.Unresolved);
            Assert.Equal(["C.cs"], result.Files);
            Assert.DoesNotContain(result.Symbols, symbol => symbol.File == "Removed.cs");
            Assert.Equal(["names_unresolved_external 1 [Inner]"], Counts());
        }
        finally
        {
            root.Delete(recursive: true);
        }
    }

    [Fact]
    public void Dynamic_member_is_unresolved_but_not_in_the_share()
    {
        var result = Analyze(Compile.Project("App.csproj", [("C.cs", """
            class C { void Save(int i) { }
            void M(dynamic d) { d.Save(1);
            d?.Other();
            Save(d); } }
            """)]));

        Assert.Equal([new UseRecord("M:C.Save(System.Int32)", "App.csproj", "C.cs", 4, "C.M", "ref")], result.Uses);
        Assert.Equal([new UnresolvedRecord("Save", "C.cs", 2)], result.Unresolved);
        Assert.Equal((1, 0), result.Shares["App.csproj"]);
        Assert.Equal(["references_dynamic 2 [Other, Save]"], Counts());
    }

    [Fact]
    public void Two_target_frameworks_merge()
    {
        var lib = Compile.Project("Lib.csproj", [("Lib.cs", "public class Foo { } public class Bar { }")]);
        (string, string)[] sources = [("C.cs", "class Own { }\nclass C { Own? a; Foo? b; External? c;\nBar? d; }")];
        var withLib = Compile.Project("App.csproj", sources, lib);
        var without = Compile.Project("App.csproj", sources);

        var result = Analyze(lib, withLib, without);

        Assert.Equal(
        [
            new UseRecord("T:Foo", "Lib.csproj", "C.cs", 2, "C.b", "ref"),
            new UseRecord("T:Own", "App.csproj", "C.cs", 2, "C.a", "ref"),
            new UseRecord("T:Bar", "Lib.csproj", "C.cs", 3, "C.d", "ref"),
        ], result.Uses);
        Assert.Empty(result.Unresolved);
        Assert.Equal((3, 0), result.Shares["App.csproj"]);
        Assert.Equal(["names_unresolved_external 1 [External]"], Counts());
    }

    [Fact]
    public void File_in_two_projects_has_a_share_in_each()
    {
        var lib = Compile.Project("Lib.csproj", [("Lib.cs", "public class Foo { }")]);
        (string, string)[] sources = [("Shared.cs", "class C { Foo? foo; C? next; }")];
        var one = Compile.Project("One.csproj", sources, lib);
        var two = Compile.Project("Two.csproj", sources);

        var result = Analyze(lib, one, two);

        Assert.Equal(
        [
            new UseRecord("T:C", "One.csproj", "Shared.cs", 1, "C.next", "ref"),
            new UseRecord("T:C", "Two.csproj", "Shared.cs", 1, "C.next", "ref"),
            new UseRecord("T:Foo", "Lib.csproj", "Shared.cs", 1, "C.foo", "ref"),
        ], result.Uses);
        Assert.Empty(result.Unresolved);
        Assert.Equal((2, 0), result.Shares["One.csproj"]);
        Assert.Equal((1, 1), result.Shares["Two.csproj"]);
        Assert.Equal((0, 0), result.Shares["Lib.csproj"]);
    }

    [Fact]
    public void Reference_outside_the_inventory_is_counted()
    {
        var project = Compile.Project("App.csproj",
        [
            ("C.cs", "class C { Generated? a; Order? b; }"),
            ("Order.cs", "partial class Order { }"),
            ("obj/Generated.cs", "class Generated { C? c; } partial class Order { }"),
        ]);

        var result = Analyzer.Analyze([project], new Inventory(Compile.Root, ["C.cs", "Order.cs"]), counters);

        Assert.Equal([new UseRecord("T:Order", "App.csproj", "C.cs", 1, "C.b", "ref")], result.Uses);
        Assert.Empty(result.Unresolved);
        Assert.Equal(["C.cs", "Order.cs"], result.Files.Order(StringComparer.Ordinal));
        Assert.Equal((1, 0), result.Shares["App.csproj"]);
        Assert.Equal(["references_outside_inventory 1 [T:Generated]"], Counts());
    }

    [Fact]
    public void File_with_inactive_code_is_counted_once()
    {
        (string File, string Source)[] sources =
        [
            ("Twice.cs", "#if LEGACY\nclass Old { }\n#endif\nclass Twice { }\n#if LEGACY\nclass Older { }\n#endif"),
            ("Else.cs", "class Else {\n#if LEGACY\n    int a;\n#else\n    int b;\n#endif\n}"),
            ("Active.cs", "#if !LEGACY\nclass Active { }\n#endif"),
            ("Plain.cs", "#region Plain\nclass Plain { }\n#endregion"),
            ("obj/Hidden.cs", "#if LEGACY\nclass Hidden { }\n#endif"),
        ];
        var inventory = new Inventory(Compile.Root, sources.Select(source => source.File).Where(file => !file.StartsWith("obj/")));

        Analyzer.Analyze([Compile.Project("App.csproj", sources)], inventory, counters);

        Assert.Equal(["files_with_inactive_code 2 [Else.cs, Twice.cs]"], Counts());
    }

    [Fact]
    public void Code_active_in_one_compilation_is_not_counted_as_inactive()
    {
        ProjectInput Project(string path, params string[] symbols)
        {
            var project = Compile.Project(path, []);
            var options = new CSharpParseOptions(preprocessorSymbols: symbols);
            return project with
            {
                Compilation = project.Compilation.AddSyntaxTrees(
                    CSharpSyntaxTree.ParseText("#if MODERN\nclass New { }\n#endif", options, Path.Combine(Compile.Root, "Modern.cs")),
                    CSharpSyntaxTree.ParseText("#if LEGACY\nclass Old { }\n#endif", options, Path.Combine(Compile.Root, "Legacy.cs"))),
            };
        }

        Analyze(Project("App.csproj"), Project("App.csproj", "MODERN"), Project("Other.csproj"));

        Assert.Equal(["files_with_inactive_code 1 [Legacy.cs]"], Counts());
    }

    [Fact]
    public void Retargeted_symbols_belong_to_the_project_that_declares_them()
    {
        MetadataReference Shared(string version) => CSharpCompilation.Create("Shared",
            [CSharpSyntaxTree.ParseText($"[assembly: System.Reflection.AssemblyVersion(\"{version}\")] public class Shared {{ }}")],
            [MetadataReference.CreateFromFile(typeof(object).Assembly.Location)],
            new CSharpCompilationOptions(OutputKind.DynamicallyLinkedLibrary)).ToMetadataReference();

        var lib = Compile.Project("Lib.csproj", [("Lib.cs", "public class Repo { public Shared? Get() => null; }")]);
        lib = lib with { Compilation = lib.Compilation.AddReferences(Shared("1.0.0.0")) };
        var app = Compile.Project("App.csproj", [("C.cs", "class C { object? M(Repo repo) => repo.Get(); }")], lib);
        app = app with { Compilation = app.Compilation.AddReferences(Shared("2.0.0.0")) };
        // The premise: the app does not see the library's own symbol, but a retargeted copy of it.
        Assert.NotEqual(lib.Compilation.GetTypeByMetadataName("Repo"), app.Compilation.GetTypeByMetadataName("Repo"), SymbolEqualityComparer.Default);

        Assert.Equal(
        [
            new UseRecord("M:Repo.Get", "Lib.csproj", "C.cs", 1, "C.M", "ref"),
            new UseRecord("T:Repo", "Lib.csproj", "C.cs", 1, "C.M", "ref"),
        ], Analyze(lib, app).Uses.Where(use => use.File == "C.cs"));
    }

    [Fact]
    public void Accents_in_paths_and_identifiers()
    {
        var project = Compile.Project("Módulo A/App.csproj",
            [("Módulo A/Pedido Ação.cs", "class Ação { void Início() => Início(); Opção? o; }")]);

        var result = Analyze(project);

        Assert.Equal([new UseRecord("M:Ação.Início", "Módulo A/App.csproj", "Módulo A/Pedido Ação.cs", 1, "Ação.Início", "ref")], result.Uses);
        Assert.Equal(["names_unresolved_external 1 [Opção]"], Counts());
    }
}
