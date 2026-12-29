namespace DdocGraph.Roslyn.Tests;

public class ContractTests
{
    [Fact]
    public void Records_are_json_lines_with_the_fields_of_the_contract()
    {
        var writer = new StringWriter();

        JsonLines.Write(writer,
        [
            new ProjectRecord("A.csproj", true, false, 2, 1),
            new FileRecord("A.cs"),
            new SymbolRecord("T:A", "A.csproj", "A", "N.A", "N.A", "class", "A.cs", 1),
            new ContractRecord("M:A.M", "A.csproj", "M:I.M", "I.csproj"),
            new UseRecord("T:A", "A.csproj", "A.cs", 2, null, "ref"),
            new UnresolvedRecord("Foo", "A.cs", 3),
            new RegistrationRecord("N.I", "T:N.I", "I.csproj", null, null, null, "scoped", null, "A.cs", 4),
            new CountRecord("load_diagnostics", 1, ["x"]),
            new EndRecord(7),
        ]);

        Assert.Equal("""
            {"t":"project","path":"A.csproj","loaded":true,"restored":false,"resolved":2,"unresolved":1}
            {"t":"file","path":"A.cs"}
            {"t":"symbol","id":"T:A","project":"A.csproj","name":"A","qualified":"N.A","display":"N.A","kind":"class","file":"A.cs","line":1}
            {"t":"contract","member":"M:A.M","member_project":"A.csproj","base":"M:I.M","base_project":"I.csproj"}
            {"t":"use","symbol":"T:A","project":"A.csproj","file":"A.cs","line":2,"by":null,"form":"ref"}
            {"t":"unresolved","name":"Foo","file":"A.cs","line":3}
            {"t":"registration","service":"N.I","service_id":"T:N.I","service_project":"I.csproj","implementation":null,"implementation_id":null,"implementation_project":null,"lifetime":"scoped","key":null,"file":"A.cs","line":4}
            {"t":"count","key":"load_diagnostics","count":1,"samples":["x"]}
            {"t":"end","records":7}

            """.ReplaceLineEndings("\n"), writer.ToString());
    }

    [Fact]
    public void Counters_keep_five_samples_whatever_the_order()
    {
        var counters = new Counters();
        Parallel.For(0, 100, i => counters.Add("b", $"{(i * 7) % 100:00}"));
        counters.Add("a");

        Assert.Equal([("a", 1, ""), ("b", 100, "00 01 02 03 04")],
            counters.Records().Select(record => (record.Key, record.Count, string.Join(' ', record.Samples))));
    }
}
