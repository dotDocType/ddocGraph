import time

import pytest

from ddocgraph.csharp_text import (
    call_sites,
    line_of,
    member_name,
    member_span,
    namespace_at,
    sanitize,
    split_top_level_args,
)


def _slice(text: str, span: tuple[int, int]) -> str:
    return text[span[0] : span[1]]


def test_sanitize_preserves_length_and_newlines():
    text = 'int a; // note\n/* multi\nline */ var s = "x // y";\nchar c = \'"\';\n'
    no_comments, code_only = sanitize(text)
    assert len(no_comments) == len(code_only) == len(text)
    assert [i for i, c in enumerate(text) if c == "\n"] == [i for i, c in enumerate(code_only) if c == "\n"]
    assert [i for i, c in enumerate(text) if c == "\n"] == [i for i, c in enumerate(no_comments) if c == "\n"]
    assert "note" not in no_comments and "multi" not in no_comments
    assert '"x // y"' in no_comments
    assert "x // y" not in code_only


def test_sanitize_blanks_verbatim_interpolated_and_raw_strings():
    text = (
        'var a = @"C:\\dir // not ""comment""";\n'
        'var b = $"{x} // no";\n'
        'var c = """\n  raw // text "quoted"\n  """;\n'
        'var d = $$"""{{x}} /* no */""";\n'
        "var e = 1; // real\n"
    )
    no_comments, code_only = sanitize(text)
    assert len(code_only) == len(text)
    for fragment in ("dir", "comment", "{x}", "raw", "quoted", "{{x}}", "no */"):
        assert fragment not in code_only
        assert fragment in no_comments
    assert "real" not in no_comments
    assert "var e = 1;" in code_only


def test_member_span_block_method():
    text = "class A {\n  void M() { if (x) { y(); } }\n  void N() { }\n}"
    pos = text.index("y()")
    assert _slice(text, member_span(text, pos)).strip() == "void M() { if (x) { y(); } }"


def test_member_span_expression_bodied():
    text = "class A {\n  int P => Compute(1);\n  void N() { }\n}"
    pos = text.index("Compute")
    assert _slice(text, member_span(text, pos)).strip() == "int P => Compute(1);"


def test_member_span_nested_lambda_stays_in_outer_method():
    text = "class A {\n  void M() {\n    list.ForEach(x => { Send(x); });\n  }\n  void N() { }\n}"
    span = member_span(text, text.index("Send"))
    assert _slice(text, span).strip().startswith("void M()")
    assert _slice(text, span).strip().endswith("}")
    assert "void N" not in _slice(text, span)
    assert member_name(text, span) == "M"


def test_member_span_expression_body_with_nested_block_lambda():
    text = "class A { void M() => _bus.Run(x => { y(); }, _bus.Send(z)); void N() { } }"
    span = member_span(text, text.index("Send"))
    assert member_name(text, span) == "M"
    assert _slice(text, span).strip().endswith("Send(z));")


def test_member_span_expression_body_with_object_initializer():
    text = "class A { Foo M() => new Foo { A = 1 }.With(_bus.Send(x)); void N() { } }"
    span = member_span(text, text.index("Send"))
    assert member_name(text, span) == "M"
    assert _slice(text, span).strip().endswith("Send(x));")


def test_member_span_property_with_initializer():
    text = "class A { int P { get; set; } = Send(); void N() { } }"
    span = member_span(text, text.index("Send"))
    assert _slice(text, span).strip() == "int P { get; set; } = Send();"


def test_member_span_operator_equality_is_not_an_initializer():
    text = "class A { bool operator ==(A a, A b) { return Send(a); } void N() { } }"
    span = member_span(text, text.index("Send"))
    assert _slice(text, span).strip() == "bool operator ==(A a, A b) { return Send(a); }"


def test_member_span_generic_constraint_class_is_not_a_type():
    text = "class A { public Task Publish<T>(T e) where T : class { return _bus.Send(e); } }"
    span = member_span(text, text.index("Send"))
    assert member_name(text, span) == "Publish"


def test_member_span_file_scoped_namespace():
    text = "namespace App.Web;\n\npublic class C {\n  public C(int a) : base() { }\n  void M() { Go(); }\n}\n"
    span = member_span(text, text.index("Go"))
    assert _slice(text, span).strip() == "void M() { Go(); }"
    assert member_name(text, span) == "M"
    ctor = member_span(text, text.index("base"))
    assert member_name(text, ctor) == "C"


@pytest.mark.parametrize(
    ("header", "name"),
    [
        ("Task<(int A, int B)> M(int x)", "M"),
        ("(int A, int B) M()", "M"),
        ("(int, (int, int))? M<T>(T x) where T : class", "M"),
        ("Task<Dictionary<string, (int, int)>> M((int, int) x)", "M"),
        ("(int A, int B)[] M(int x = 1)", "M"),
        ("void M<T>((int, int) x) where T : class", "M"),
    ],
)
def test_member_name_after_a_tuple_type(header, name):
    code = "class C { " + header + " { Go(); } }"
    assert member_name(code, member_span(code, code.index("Go"))) == name


def test_member_name_skips_attributes_and_handles_properties():
    text = 'class A {\n  [Route("x")]\n  public Task<int> Get<T>(int id) { }\n  int P { get; set; }\n}'
    _, code = sanitize(text)
    assert member_name(code, member_span(code, code.index("Get"))) == "Get"
    assert member_name(code, member_span(code, code.index("P {"))) == ""


def test_call_sites_with_generic_args_and_multiline_arguments():
    text = (
        "class A { void M() {\n"
        "  await _bus.Send<Cmd, Dictionary<string, int>>(\n"
        "      new Cmd(a, b),\n"
        "      token);\n"
        "  _bus.SendAsync(x);\n"
        "} }"
    )
    _, code = sanitize(text)
    sites = list(call_sites(code, ["Send", "SendAsync"]))
    assert [s.name for s in sites] == ["Send", "SendAsync"]
    first = sites[0]
    assert first.generic_args == ["Cmd", "Dictionary<string, int>"]
    assert text[first.args_span[0] : first.args_span[1]].strip().startswith("new Cmd(a, b)")
    assert text[first.args_span[1]] == ")"
    assert text[sites[1].pos : sites[1].pos + 9] == "SendAsync"
    assert line_of(text, first.pos) == 2


def test_call_site_in_comment_or_string_not_found():
    text = 'class A { void M() {\n  // _bus.Send(x);\n  var s = "_bus.Send(y)";\n  /* _bus.Send(z) */\n} }'
    _, code = sanitize(text)
    assert list(call_sites(code, ["Send"])) == []


def test_split_args_ignores_commas_in_nested_calls_and_generics():
    text = "F(a, G(b, c), new Dictionary<string, int>(), x => x.Y(1, 2), [1, 2])"
    _, code = sanitize(text)
    site = next(call_sites("." + code, ["F"]))
    pieces = [text[a - 1 : b - 1] for a, b in split_top_level_args("." + code, site.args_span)]
    assert pieces == ["a", "G(b, c)", "new Dictionary<string, int>()", "x => x.Y(1, 2)", "[1, 2]"]


def test_less_than_comparison_is_not_a_generic_opener_in_arguments():
    text = "_bus.Send(x < 5, y)"
    _, code = sanitize(text)
    (site,) = call_sites(code, ["Send"])
    pieces = [text[a:b] for a, b in split_top_level_args(code, site.args_span)]
    assert pieces == ["x < 5", "y"]


def test_comparison_chain_is_not_a_generic_call_site():
    _, code = sanitize("var z = a.Name < b && c > (d);")
    assert list(call_sites(code, ["Name"])) == []
    _, code = sanitize("var z = a.Name < b || c > (d);")
    assert list(call_sites(code, ["Name"])) == []


def test_member_span_scales_linearly_with_many_sites():
    methods = "".join(f"  void M{i}() {{ _bus.Send(new C{i}()); }}\n" for i in range(3000))
    _, code = sanitize("class A {\n" + methods + "}\n")
    sites = list(call_sites(code, ["Send"]))
    assert len(sites) == 3000
    started = time.perf_counter()
    names = [member_name(code, member_span(code, site.pos)) for site in sites]
    assert time.perf_counter() - started < 2
    assert names[0] == "M0" and names[-1] == "M2999"


def test_namespace_at_block_nested_and_file_scoped():
    text = "namespace A.B { class X { } namespace C { class Y { } } class Z { } }\nnamespace D { class W { } }\n"
    _, code = sanitize(text)
    found = [namespace_at(code, text.index(f"class {n}")) for n in "XYZW"]
    assert found == ["A.B", "A.B.C", "A.B", "D"]
    text = "class G { }\nnamespace F.S;\nclass H { }\n"
    _, code = sanitize(text)
    assert [namespace_at(code, text.index(f"class {n}")) for n in "GH"] == ["", "F.S"]


def _names(text: str, **kwargs) -> list[str]:
    _, code = sanitize(text)
    return [text[site.pos : site.args_span[1] + 1] for site in call_sites(code, ["Run", "RunAsync"], **kwargs)]


def test_call_sites_include_bare_returns_dotted_and_bare_calls_in_source_order():
    text = (
        "class A { void M() {\n"
        "  Run(1); x.Run(2); return RunAsync(3); await RunAsync(4); y = Run<T>(5);\n"
        "  F(a, Run(6)); if (ok) Run(7); z = a > Run(8); w = c ? Run(9) : d ?? Run(10);\n"
        "#region r\n"
        "  Run(11);\n"
        "} Task N() => RunAsync(12); }"
    )
    assert _names(text, include_bare=True) == [
        "Run(1)", "Run(2)", "RunAsync(3)", "RunAsync(4)", "Run<T>(5)", "Run(6)", "Run(7)", "Run(8)",
        "Run(9)", "Run(10)", "Run(11)", "RunAsync(12)",
    ]  # fmt: skip
    assert _names(text) == ["Run(2)"]


def test_call_sites_include_bare_skips_declarations_and_constructions():
    text = (
        "interface I { Task RunAsync(); Task<T> RunAsync<T>(Func<T> f); int[] Run(int a); string? Run(); }\n"
        "abstract class A {\n"
        "  public int Run(string sql, int x) { return 0; }\n"
        "  public abstract Task<List<(int, string)>> RunAsync(string s);\n"
        "  protected override async Task RunAsync(CancellationToken t) => await t;\n"
        "  public (int, string) Run<T>(T t) => default;\n"
        "  void M() { var a = new Run(1); var b = new RunAsync<int>(); MyRun(2); }\n"
        "}"
    )
    assert _names(text, include_bare=True) == []


def test_call_sites_tuple_type_in_generic_args():
    text = (
        'class A { void M() {\n'
        '  c.Run<(int A, Guid B)>("a"); c.Run<Dictionary<string, (int, int)>>("b");\n'
        '  c.Run<((int, int), List<(int, int)>)>("c"); c.RunAsync<(int, int)?, (int, int)[]>("d");\n'
        '} }'
    )
    assert _names(text) == [
        'Run<(int A, Guid B)>("a")', 'Run<Dictionary<string, (int, int)>>("b")',
        'Run<((int, int), List<(int, int)>)>("c")', 'RunAsync<(int, int)?, (int, int)[]>("d")',
    ]  # fmt: skip
    _, code = sanitize('c.Run<(int A, Guid B), string>(sql, p);')
    (site,) = call_sites(code, ["Run"])
    assert site.generic_args == ["(int A, Guid B)", "string"]


def test_parenthesised_comparison_is_not_a_generic_list():
    for text in (
        "F(o.Run < 5, y);",
        "F(o.Run < (b), c > (d));",
        "F(o.Run < (F(x, y)), c > (d));",
        "if (o.Run < (b)) G(c > (d));",
    ):
        assert _names(text) == [], text


def test_bare_call_after_a_comparison_in_a_header():
    text = (
        "class A { void M() {\n"
        "  if (a > 1) Run(1); if (F(x, a < b)) Run(2); while (F(a > b, c)) Run(3);\n"
        "  var d = (Dictionary<string, int>)Run(4);\n"
        "}\n"
        "  (int A, List<int> B) Run(int x) => default;\n"
        "  public (Dictionary<int, int>, string) RunAsync(int x) => default;\n"
        "}"
    )
    assert _names(text, include_bare=True) == ["Run(1)", "Run(2)", "Run(3)", "Run(4)"]
