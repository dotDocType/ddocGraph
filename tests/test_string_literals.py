from ddocgraph.csharp_text import read_string_literal


def _read(text: str, pos: int = 0):
    return read_string_literal(text, pos)


def test_regular_literal_decodes_escapes():
    lit = _read(r'"a\"b\\c\n" + x')
    assert (lit.value, lit.kind, lit.holes) == ('a"b\\c\n', "regular", [])
    assert lit.end == len(r'"a\"b\\c\n"')


def test_verbatim_literal_doubles_quotes_and_keeps_backslashes():
    lit = _read('@"C:\\x ""q""\nz" tail')
    assert (lit.value, lit.kind) == ('C:\\x "q"\nz', "verbatim")
    assert lit.end == len('@"C:\\x ""q""\nz"')


def test_interpolated_literal_both_prefix_orders():
    for prefix in ("$", "$@", "@$"):
        lit = _read(f'{prefix}"DELETE FROM {{t}} WHERE a = 1"')
        assert lit.kind == "interpolated"
        assert lit.value == "DELETE FROM {t} WHERE a = 1"
        assert lit.holes == [(12, 15, "t")]


def test_raw_literal():
    lit = _read('"""select "x" from t""" + y')
    assert (lit.value, lit.kind, lit.holes) == ('select "x" from t', "raw", [])
    assert lit.end == len('"""select "x" from t"""')


def test_raw_interpolated_literal_uses_dollar_count_for_holes():
    lit = _read('$$"""{ "a": {{x}} }"""')
    assert lit.kind == "raw"
    assert lit.value == "{ \"a\": {{x}} }"
    assert lit.holes == [(7, 12, "x")]


def test_interpolation_holes_offsets_and_escaped_braces():
    text = '$"{{lit}} {a} and {Fn("k")} {{{b}}}" rest'
    lit = _read(text)
    assert lit is not None
    assert lit.value.startswith("{lit} {a} and ")
    for start, end, expr in lit.holes:
        assert lit.value[start] == "{" and lit.value[end - 1] == "}"
        assert lit.value[start + 1 : end - 1].strip() == expr
    assert [h[2] for h in lit.holes] == ["a", 'Fn("k")', "b"]
    assert lit.value.endswith(" {{b}}")
    assert lit.holes[-1][:2] == (len(lit.value) - 4, len(lit.value) - 1)
    assert lit.end == text.index(" rest")


def test_hole_may_contain_a_nested_literal():
    lit = _read('$"x{Pick("}")}y"')
    assert lit.holes[0][2] == 'Pick("}")'
    assert lit.value == 'x{Pick("}")}y'


def test_not_a_literal_or_unterminated():
    assert _read("foo") is None
    assert _read('"never closed') is None
    assert _read('abc "x"', 4).value == "x"


def test_verbatim_starting_with_escaped_quote():
    text = '@"""a"" b" tail'
    lit = _read(text)
    assert (lit.value, lit.kind, lit.holes) == ('"a" b', "verbatim", [])
    assert lit.end == text.index(" tail")
    lit = _read('$@"""{t}"" b"')
    assert (lit.value, lit.kind) == ('"{t}" b', "interpolated")
    assert lit.holes == [(1, 4, "t")]
    # without a preceding `@`, three quotes still open a raw literal
    assert _read('"""a "" b"""').kind == "raw"


def test_regular_unicode_and_hex_escapes():
    assert _read(r'"\u0041"').value == "A"
    assert _read(r'"\U0001F600"').value == "\U0001F600"
    assert _read(r'"\x41"').value == "A"
    assert _read(r'"A\U0001F600\x41\x7e!\'\0\\"').value == "A\U0001F600A~!'\0\\"
    assert _read(r'"\x4Bz"').value == "Kz"  # `\x` takes at most four hex digits, here two before `z`
    assert _read(r'"\x0041b"').value == "Ab"
    assert _read(r'$"A{x}\x42"').value == "A{x}B"
    assert _read(r'@"A \x41"').value == r"A \x41"  # verbatim keeps backslashes
    assert _read(r'"""A"""').value == r"A"  # raw keeps backslashes


def test_hole_expression_excludes_format_and_alignment():
    lit = _read('$"{x,10:N2} {Fn(a, b):D} {y,-5} {z:yyyy-MM-dd} {Pick("a:b")} {(c ? d : e)} {global::Ns.V}"')
    assert [h[2] for h in lit.holes] == ["x", "Fn(a, b)", "y", "z", 'Pick("a:b")', "(c ? d : e)", "global::Ns.V"]
    start, end, _ = lit.holes[0]
    assert lit.value[start:end] == "{x,10:N2}"  # offsets still span the whole hole
    lit = _read('$"{G<A, B>(x)} {x?.Y:F2}"')
    assert [h[2] for h in lit.holes] == ["G<A, B>(x)", "x?.Y"]
