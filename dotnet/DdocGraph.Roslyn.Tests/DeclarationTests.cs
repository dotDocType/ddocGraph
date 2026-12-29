namespace DdocGraph.Roslyn.Tests;

public class DeclarationTests
{
    private readonly Counters counters = new();

    private DeclarationSet Collect(params ProjectInput[] projects) =>
        Declarations.Collect(projects, Compile.Inventory(projects), counters);

    [Fact]
    public void Partial_type_has_one_record_per_file()
    {
        var project = Compile.Project("App.csproj",
        [
            ("B.cs", "namespace App;\npartial class Order { partial void Check() { } }"),
            ("A.cs", "namespace App;\n\npartial class Order { partial void Check(); }\npartial class Order { }"),
        ]);

        Assert.Equal(
        [
            new SymbolRecord("M:App.Order.Check", "App.csproj", "Check", "App.Order.Check", "App.Order.Check()", "method", "A.cs", 3),
            new SymbolRecord("M:App.Order.Check", "App.csproj", "Check", "App.Order.Check", "App.Order.Check()", "method", "B.cs", 2),
            new SymbolRecord("T:App.Order", "App.csproj", "Order", "App.Order", "App.Order", "class", "A.cs", 3),
            new SymbolRecord("T:App.Order", "App.csproj", "Order", "App.Order", "App.Order", "class", "B.cs", 2),
        ], Collect(project).Symbols);
    }

    [Fact]
    public void Names_of_overloads_generics_constructors_and_explicit_implementations()
    {
        var project = Compile.Project("App.csproj", [("Repo.cs", """
            namespace App.Data;
            class Order { }
            interface IFoo { void Run(); }
            class Repo<T> : IFoo
            {
                public Repo(IFoo foo) { }
                public void Save() { }
                public void Save(Order order) { }
                public K Get<K>(K key) => key;
                void IFoo.Run() { }
            }
            """)]);

        SymbolRecord Record(string id, string name, string qualified, string display, string kind, int line) =>
            new(id, "App.csproj", name, qualified, display, kind, "Repo.cs", line);

        Assert.Equal(
        [
            Record("M:App.Data.IFoo.Run", "Run", "App.Data.IFoo.Run", "App.Data.IFoo.Run()", "method", 3),
            Record("M:App.Data.Repo`1.#ctor(App.Data.IFoo)", ".ctor", "App.Data.Repo..ctor", "App.Data.Repo<T>..ctor(IFoo)", "constructor", 6),
            Record("M:App.Data.Repo`1.App#Data#IFoo#Run", "Run", "App.Data.Repo.Run", "App.Data.Repo<T>.Run()", "method", 10),
            Record("M:App.Data.Repo`1.Get``1(``0)", "Get", "App.Data.Repo.Get", "App.Data.Repo<T>.Get<K>(K)", "method", 9),
            Record("M:App.Data.Repo`1.Save", "Save", "App.Data.Repo.Save", "App.Data.Repo<T>.Save()", "method", 7),
            Record("M:App.Data.Repo`1.Save(App.Data.Order)", "Save", "App.Data.Repo.Save", "App.Data.Repo<T>.Save(Order)", "method", 8),
            Record("T:App.Data.IFoo", "IFoo", "App.Data.IFoo", "App.Data.IFoo", "interface", 3),
            Record("T:App.Data.Order", "Order", "App.Data.Order", "App.Data.Order", "class", 2),
            Record("T:App.Data.Repo`1", "Repo", "App.Data.Repo", "App.Data.Repo<T>", "class", 4),
        ], Collect(project).Symbols);
    }

    [Theory]
    [InlineData("class X { }", "class X X T:X")]
    [InlineData("struct X { }", "struct X X T:X")]
    [InlineData("enum X { A }", "field X.A X.A F:X.A", "enum X X T:X")]
    [InlineData("delegate void X(int i);", "delegate X X T:X")]
    [InlineData("record X(int Id);", "constructor X..ctor X..ctor(int) M:X.#ctor(System.Int32)", "property X.Id X.Id P:X.Id", "record X X T:X")]
    [InlineData("record struct X;", "record X X T:X")]
    [InlineData("class X { int a, b; }", "field X.a X.a F:X.a", "field X.b X.b F:X.b", "class X X T:X")]
    [InlineData("class X { event System.Action? E; }", "event X.E X.E E:X.E", "class X X T:X")]
    [InlineData("class X { int P { get; set; } }", "property X.P X.P P:X.P", "class X X T:X")]
    [InlineData("class X { int this[string key] => 1; }", "indexer X.this[] X.this[](string) P:X.Item(System.String)", "class X X T:X")]
    [InlineData("class X { public static X operator -(X x) => x; }",
        "operator X.op_UnaryNegation X.op_UnaryNegation(X) M:X.op_UnaryNegation(X)", "class X X T:X")]
    [InlineData("class X { class Y<T> { T? f; } }", "field X.Y.f X.Y<T>.f F:X.Y`1.f", "class X X T:X", "class X.Y X.Y<T> T:X.Y`1")]
    [InlineData("static class X { extension(string s) { int P => 1; } }",
        "property X.P X.P P:X.<G>$34505F560D9EACF86A87F3ED1F85E448.P", "class X X T:X")]
    [InlineData("class Ação { void Início() { } }", "method Ação.Início Ação.Início() M:Ação.Início", "class Ação Ação T:Ação")]
    public void Every_kind_of_declaration(string source, params string[] expected) =>
        Assert.Equal(expected, Collect(Compile.Project("App.csproj", [("X.cs", source)])).Symbols
            .Select(symbol => $"{symbol.Kind} {symbol.Qualified} {symbol.Display} {symbol.Id}"));

    [Fact]
    public void Contracts_link_implicit_explicit_inherited_and_overriding_members()
    {
        var contracts = Compile.Project("Contracts.csproj", [("IRepo.cs", """
            public class Order { }
            public interface IRepo<T> { void Save(T item); T Last { get; } }
            public interface IRun { void Run(); void Stop() { } }
            """)]);
        var app = Compile.Project("App.csproj", [("App.cs", """
            class Base { public void Run() { } }
            class Derived : Base, IRun { }
            class Repo : IRepo<Order>
            {
                public virtual void Save(Order item) { }
                Order IRepo<Order>.Last => new();
            }
            class Special : Repo { public override void Save(Order item) { } public override string ToString() => ""; }
            interface IFast : IRun { void IRun.Stop() { } }
            """)], contracts);

        Assert.Equal(
        [
            new ContractRecord("M:Base.Run", "App.csproj", "M:IRun.Run", "Contracts.csproj"),
            new ContractRecord("M:IFast.IRun#Stop", "App.csproj", "M:IRun.Stop", "Contracts.csproj"),
            new ContractRecord("M:Repo.Save(Order)", "App.csproj", "M:IRepo`1.Save(`0)", "Contracts.csproj"),
            new ContractRecord("M:Special.Save(Order)", "App.csproj", "M:Repo.Save(Order)", "App.csproj"),
            new ContractRecord("P:Repo.IRepo{Order}#Last", "App.csproj", "P:IRepo`1.Last", "Contracts.csproj"),
        ], Collect(contracts, app).Contracts);
    }

    [Fact]
    public void Same_id_in_two_projects_is_kept_and_counted()
    {
        var one = Compile.Project("One.csproj", [("One/Startup.cs", "class Startup { }"), ("Shared/Linked.cs", "class Linked { }")]);
        var two = Compile.Project("Two.csproj", [("Two/Startup.cs", "class Startup { }"), ("Shared/Linked.cs", "class Linked { }")]);

        Assert.Equal(
        [
            new SymbolRecord("T:Linked", "One.csproj", "Linked", "Linked", "Linked", "class", "Shared/Linked.cs", 1),
            new SymbolRecord("T:Linked", "Two.csproj", "Linked", "Linked", "Linked", "class", "Shared/Linked.cs", 1),
            new SymbolRecord("T:Startup", "One.csproj", "Startup", "Startup", "Startup", "class", "One/Startup.cs", 1),
            new SymbolRecord("T:Startup", "Two.csproj", "Startup", "Startup", "Startup", "class", "Two/Startup.cs", 1),
        ], Collect(one, two).Symbols);
        var count = Assert.Single(counters.Records());
        Assert.Equal(("duplicate_documentation_ids", 1), (count.Key, count.Count));
        Assert.Equal(["T:Startup"], count.Samples);
    }

    [Fact]
    public void Declarations_outside_the_inventory_have_no_record()
    {
        var project = Compile.Project("App.csproj",
        [
            ("Order.cs", "partial class Order { public int Id; }"),
            ("obj/Order.g.cs", "partial class Order { public int Generated; } class Hidden : IHidden { public void Run() { } }"),
            ("IHidden.cs", "interface IHidden { void Run(); }"),
        ]);

        var set = Declarations.Collect([project], new Inventory(Compile.Root, ["Order.cs", "IHidden.cs"]), counters);

        Assert.Equal(["F:Order.Id Order.cs", "M:IHidden.Run IHidden.cs", "T:IHidden IHidden.cs", "T:Order Order.cs"],
            set.Symbols.Select(symbol => $"{symbol.Id} {symbol.File}"));
        Assert.Empty(set.Contracts);
    }

    [Fact]
    public void Two_target_frameworks_give_one_record_per_declaration()
    {
        var net8 = Compile.Project("App.csproj", [("A.cs", "class A { }"), ("Net8.cs", "class Net8 { }")]);
        var net10 = Compile.Project("App.csproj", [("A.cs", "class A { }"), ("Net10.cs", "class Net10 { }")]);

        Assert.Equal(["T:A A.cs", "T:Net10 Net10.cs", "T:Net8 Net8.cs"],
            Collect(net8, net10).Symbols.Select(symbol => $"{symbol.Id} {symbol.File}"));
        Assert.Empty(counters.Records());
    }

    [Fact]
    public void Inventory_finds_its_own_spelling()
    {
        var inventory = new Inventory(Compile.Root, ["src/Order.cs", "src/order.cs", "Módulo A/Pedido Ação.cs"]);
        string? Find(string path) => inventory.Find(Path.Combine(Compile.Root, path));

        Assert.Equal("src/order.cs", Find("src/order.cs"));
        Assert.Equal("src/Order.cs", Find("src/Order.cs"));
        Assert.Equal("src/Order.cs", Find("SRC/ORDER.cs"));
        Assert.Equal("src/Order.cs", Find("other/../src/Order.cs"));
        Assert.Equal("Módulo A/Pedido Ação.cs", Find("módulo a/Pedido Ação.cs"));
        // macOS may report the decomposed form of a name that git lists composed.
        Assert.Equal("Módulo A/Pedido Ação.cs", Find("Módulo A/Pedido Ação.cs".Normalize(System.Text.NormalizationForm.FormD)));
        Assert.Null(Find("src/Other.cs"));
        Assert.Null(Find("../src/Order.cs"));
        Assert.Null(inventory.Find(""));
        Assert.Null(inventory.Find("src/Order.cs"));
    }
}
