"""C# source text helpers shared by the C# extractors (pure functions, no build state)."""

from __future__ import annotations

import re
from bisect import bisect_left
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from functools import lru_cache

# String and char literals are matched so that comment markers inside them survive.
_COMMENT_OR_LITERAL = re.compile(
    r'\$*("{3,})[\s\S]*?\1|(?:@\$?|\$@)"(?:[^"]|"")*"|\$?"(?:[^"\\\n]|\\.)*"|\'(?:[^\'\\\n]|\\.)*\''
    r"|//[^\n]*|/\*[\s\S]*?\*/"
)
DECLARATION = re.compile(
    r"\b(?:class|struct|interface|enum|record)\b(?:\s+(?:class|struct)\b)?\s+([A-Za-z_]\w*)\s*"
    r"(?=[{;(:<]|where\b)"
)
_NAMESPACE_OR_BRACE = re.compile(r"\bnamespace\s+([\w.]+)\s*([;{])|[{}]")
_IDENT = re.compile(r"[A-Za-z_]\w*")
# `where T : class where ...` and similar constraint text is not a declaration.
NOT_TYPE_NAMES = frozenset({"where", "new", "struct", "class", "notnull", "unmanaged"})


def _blank(token: str) -> str:
    return re.sub(r"[^\n]", " ", token)


def sanitize(text: str) -> tuple[str, str]:
    """`(no_comments, code_only)`, both exactly `len(text)` with newlines kept.

    `no_comments` blanks `//` and `/* */` comments and keeps literals (route templates live in
    strings). `code_only` also blanks string and char literals. The one literal-aware token
    pattern drives both, so a comment marker inside a literal is never taken for a comment.
    """

    def no_comments(match: re.Match[str]) -> str:
        token = match.group()
        return _blank(token) if token.startswith(("//", "/*")) else token

    return (
        _COMMENT_OR_LITERAL.sub(no_comments, text),
        _COMMENT_OR_LITERAL.sub(lambda m: _blank(m.group()), text),
    )


def declared_namespaces(code: str) -> list[str]:
    """Declared namespaces in order; a block namespace nested in another gets its full dotted name.

    `code` is the `code_only` view from `sanitize`.
    """
    found: list[str] = []
    stack: list[tuple[str, int]] = []  # (full name, brace depth of its block)
    depth = 0
    for match in _NAMESPACE_OR_BRACE.finditer(code):
        if match.group(1):
            if match.group(2) == ";":
                found.append(match.group(1))
                continue
            full = f"{stack[-1][0]}.{match.group(1)}" if stack else match.group(1)
            depth += 1
            stack.append((full, depth))
            found.append(full)
        elif match.group() == "{":
            depth += 1
        else:
            if stack and stack[-1][1] == depth:
                stack.pop()
            depth -= 1
    return list(dict.fromkeys(found))


def namespace_at(code: str, pos: int) -> str:
    """Full dotted name of the namespace around offset `pos` ("" for the global namespace).

    `code` is the `code_only` view from `sanitize`; nested block namespaces get their full name.
    """
    file_scoped = ""
    stack: list[tuple[str, int]] = []  # (full name, brace depth of its block)
    depth = 0
    for match in _NAMESPACE_OR_BRACE.finditer(code, 0, pos):
        if match.group(1):
            if match.group(2) == ";":
                file_scoped = match.group(1)
                continue
            depth += 1
            stack.append((f"{stack[-1][0]}.{match.group(1)}" if stack else match.group(1), depth))
        elif match.group() == "{":
            depth += 1
        else:
            if stack and stack[-1][1] == depth:
                stack.pop()
            depth -= 1
    return stack[-1][0] if stack else file_scoped


def split_type_name(type_text: str) -> tuple[str | None, str | None]:
    """`global::A.B.Repo<T>?` -> (`A.B`, `Repo`); (None, None) when no type name is found."""
    head = type_text.strip().split("<", 1)[0].split("(", 1)[0].rstrip("?[] ")
    parts = [p.strip() for p in head.split("::")[-1].split(".")]
    if not _IDENT.fullmatch(parts[-1]):
        return None, None
    return ".".join(parts[:-1]) or None, parts[-1]


def declared_type_names(stripped: str) -> list[str]:
    names = []
    for match in DECLARATION.finditer(stripped):
        name = match.group(1)
        if name not in NOT_TYPE_NAMES and name not in names:
            names.append(name)
    return names


_BOUNDARY_CHARS = ";{}"


def line_of(text: str, pos: int) -> int:
    """1-based line number of offset `pos`."""
    return text.count("\n", 0, pos) + 1


class _Frame:
    """Member scan state of one type body (or the file, for the root frame)."""

    __slots__ = ("open", "parent", "start", "depth", "nesting", "assigned", "starts", "ends", "close")

    def __init__(self, open_: int, parent: _Frame | None) -> None:
        self.open = open_
        self.parent = parent
        self.start = open_ + 1
        self.depth = 0  # brace depth inside the body
        self.nesting = 0  # open `(` and `[`
        self.assigned = False  # the member has a top-level `=>` or initializer `=`
        self.starts: list[int] = []  # start of each completed member
        self.ends: list[int] = []  # offset of the `;` or `}` that completed it
        self.close = -1  # offset of the body's closing `}`; -1 while open

    def complete(self, i: int) -> None:
        self.starts.append(self.start)
        self.ends.append(i)
        self.start, self.assigned = i + 1, False


class _MemberIndex:
    """Type bodies of one `code_only` text and the members of each, built in one pass."""

    def __init__(self, code_only: str) -> None:
        length = len(code_only)
        self.root = _Frame(-1, None)
        self.frames: list[_Frame] = []  # type bodies in order of their opening brace
        self.opens: list[int] = []
        scanning = [self.root]
        braces: list[_Frame | None] = []  # open `{`: its frame when it is a type body
        last_boundary = -1
        for i, char in enumerate(code_only):
            for frame in scanning:
                self._step(frame, code_only, i, char)
            if char == "{":
                if DECLARATION.search(code_only, last_boundary + 1, i + 1):
                    frame = _Frame(i, scanning[-1])
                    self.frames.append(frame)
                    self.opens.append(i)
                    scanning.append(frame)
                    braces.append(frame)
                else:
                    braces.append(None)
            elif char == "}" and braces:
                closed = braces.pop()
                if closed is not None:
                    closed.close = i
                    scanning.remove(closed)
            if char in _BOUNDARY_CHARS:
                last_boundary = i
        for frame in (self.root, *self.frames):
            if frame.close < 0:
                frame.close = length

    @staticmethod
    def _step(frame: _Frame, code_only: str, i: int, char: str) -> None:
        if frame.close >= 0 or i <= frame.open:
            return
        if char in "([":
            frame.nesting += 1
        elif char in ")]":
            frame.nesting = max(frame.nesting - 1, 0)
        elif char == "{":
            frame.depth += 1
        elif char == "}":
            if frame.depth == 0:  # the body's closing brace; the caller closes the frame
                return
            frame.depth -= 1
            if (
                frame.depth == 0
                and frame.nesting == 0
                and not frame.assigned
                and not _initializer_follows(code_only, i + 1)
            ):
                frame.complete(i)
        elif char == ";" and frame.depth == 0 and frame.nesting == 0:
            frame.complete(i)
        elif char == "=" and frame.depth == 0 and frame.nesting == 0 and _is_assignment(code_only, i):
            frame.assigned = True

    def innermost(self, pos: int) -> _Frame:
        """The innermost type body around `pos` (open brace before it, not yet closed), else the root."""
        k = bisect_left(self.opens, pos) - 1
        frame: _Frame | None = self.frames[k] if k >= 0 else None
        while frame is not None and frame.close < pos:
            frame = frame.parent if frame.parent is not self.root else None
        return frame or self.root

    def span(self, pos: int) -> tuple[int, int]:
        frame = self.innermost(pos)
        k = bisect_left(frame.ends, pos)
        if k < len(frame.ends):
            return frame.starts[k], frame.ends[k] + 1
        start = frame.ends[-1] + 1 if frame.ends else frame.open + 1
        return start, frame.close


@lru_cache(maxsize=4)
def _member_index(code_only: str) -> _MemberIndex:
    return _MemberIndex(code_only)


def innermost_type_open(code_only: str, pos: int) -> int:
    """Offset of the `{` opening the innermost type body around `pos`, -1 when there is none."""
    return _member_index(code_only).innermost(min(pos, len(code_only))).open


def enclosing_type_open(code_only: str, type_open: int) -> int:
    """Offset of the `{` of the type body that contains the type body opened at `type_open`, -1 if none."""
    index = _member_index(code_only)
    k = bisect_left(index.opens, type_open)
    if k >= len(index.opens) or index.opens[k] != type_open:
        return -1
    parent = index.frames[k].parent
    return parent.open if parent is not None else -1


def member_span(code_only: str, pos: int) -> tuple[int, int]:
    """`[start, end)` of the member containing `pos` in the innermost enclosing type body.

    Members are delimited by a `;` or `}` at the body's own brace depth, or the body's opening
    `{`; the closing boundary character belongs to the member. Braces nested inside a member
    (lambdas, accessors, initializers) never end it. Member spans are computed once per text.
    """
    return _member_index(code_only).span(min(pos, len(code_only)))


def _is_assignment(code_only: str, i: int) -> bool:
    """`=>` or an initializer `=`, not part of `==`, `!=`, `<=` or `>=`."""
    before = code_only[i - 1] if i > 0 else ""
    after = code_only[i + 1] if i + 1 < len(code_only) else ""
    return before not in "=!<>" and after != "="


def _initializer_follows(code_only: str, i: int) -> bool:
    """True when the next non-blank character starts an initializer (`int P { get; } = 1;`)."""
    while i < len(code_only) and code_only[i].isspace():
        i += 1
    return i < len(code_only) and code_only[i] == "=" and _is_assignment(code_only, i)


def _skip_attributes(code_only: str, start: int, end: int) -> int:
    i = start
    while True:
        while i < end and code_only[i].isspace():
            i += 1
        if i >= end or code_only[i] != "[":
            return i
        depth = 0
        while i < end:
            depth += {"[": 1, "]": -1}.get(code_only[i], 0)
            i += 1
            if depth == 0:
                break


_NAME_BEFORE_PAREN = re.compile(r"([A-Za-z_]\w*)\s*(?:<[^()<>]*(?:<[^()<>]*>[^()<>]*)*>)?\s*$")


_AFTER_TUPLE_TYPE = re.compile(r"[\s?\[\]]*(?:[>,)]|(?!where\b)[A-Za-z_])")


def member_name(code_only: str, span: tuple[int, int]) -> str:
    """Identifier before the parameter list of the member header, `""` when there is none."""
    start = _skip_attributes(code_only, *span)
    header = re.split(r"[{=]", code_only[start : span[1]], maxsplit=1)[0]
    paren = header.find("(")
    # a tuple type of the return type; a parameter list is followed by nothing, `:` or `where`
    while paren >= 0:
        close = _matching_close(header, paren, "(", ")")
        if close < 0 or not _AFTER_TUPLE_TYPE.match(header, close + 1):
            break
        paren = header.find("(", close)
    if paren < 0:
        return ""
    match = _NAME_BEFORE_PAREN.search(header[:paren])
    return match.group(1) if match else ""


@dataclass(frozen=True)
class CallSite:
    name: str
    pos: int  # offset of the method name
    generic_args: list[str]
    args_span: tuple[int, int]  # between the parentheses, both excluded


def _generic_close(code_only: str, open_pos: int, limit: int) -> int:
    """Offset of the `>` closing the `<` at `open_pos`, -1 when it is a comparison instead.

    A `<` opens a generic list only when its matching `>` comes before any `;`, `(`, `)`, `&&`
    or `||` (and before `limit`); `<=` and `<<` never open one. A tuple type inside the list
    is skipped whole.
    """
    if code_only[open_pos + 1 : open_pos + 2] in ("=", "<"):
        return -1
    depth = 0
    i = open_pos
    while i < limit:
        char = code_only[i]
        if char == "<":
            depth += 1
        elif char == ">" and code_only[i - 1] != "=":
            depth -= 1
            if depth == 0:
                return i
        elif char == "(" and code_only[_previous_code(code_only, i)] in "<,":
            i = _tuple_type_close(code_only, i, limit)
            if i < 0:
                return -1
        elif char in ";(){}" or (char in "&|" and code_only[i + 1 : i + 2] == char):
            return -1
        i += 1
    return -1


def _tuple_type_close(code_only: str, open_pos: int, limit: int) -> int:
    """Offset of the `)` closing the tuple type at `open_pos`, -1 when it is not one.

    A tuple type has a comma of its own; a parenthesis inside it must open a nested tuple.
    """
    comma = False
    angles = 0
    i = open_pos + 1
    while i < limit:
        char = code_only[i]
        if char == ")":
            return i if comma else -1
        if char == "(":
            if code_only[_previous_code(code_only, i)] not in "(<,":
                return -1
            i = _tuple_type_close(code_only, i, limit)
            if i < 0:
                return -1
        elif char == "<":
            angles += 1
        elif char == ">":
            angles -= 1
        elif char == ",":
            comma = comma or angles == 0
        elif char in ";{}=&|":
            return -1
        i += 1
    return -1


def _matching_close(code_only: str, open_pos: int, open_char: str, close_char: str) -> int:
    if open_char == "<":
        return _generic_close(code_only, open_pos, len(code_only))
    depth = 0
    for i in range(open_pos, len(code_only)):
        char = code_only[i]
        if char == open_char:
            depth += 1
        elif char == close_char:
            depth -= 1
            if depth == 0:
                return i
    return -1


# Words that can stand right before a receiver-less call; any other word there is a type or a modifier.
_BEFORE_EXPRESSION = frozenset(
    {"return", "await", "throw", "else", "do", "in", "case", "when", "and", "or", "not", "ref"}
    | {"select", "where", "by", "on", "equals", "orderby"}  # query expressions
)
_TRAILING_WORD = re.compile(r"\w+\Z")


def _previous_code(code_only: str, pos: int) -> int:
    """Offset of the last non-blank character before `pos`, preprocessor lines skipped; -1 if none."""
    i = pos - 1
    while i >= 0:
        if code_only[i].isspace():
            i -= 1
            continue
        line_start = code_only.rfind("\n", 0, i) + 1
        if not code_only[line_start : i + 1].lstrip().startswith("#"):
            break
        i = line_start - 1
    return i


def _word_before(code_only: str, end: int) -> str:
    """The word that ends at offset `end` (included), "" when `end` is not a word character."""
    found = _TRAILING_WORD.search(code_only, code_only.rfind("\n", 0, end + 1) + 1, end + 1)
    return found.group() if found else ""


def _closes_generic(code_only: str, close: int) -> bool:
    """True when the `>` at `close` ends a generic type (`Task<T>`), not a comparison."""
    angles = parens = 0
    for i in range(close, -1, -1):
        char = code_only[i]
        if char == ">":
            angles += 1
        elif char == "<":
            angles -= 1
            if angles == 0:
                return i > 0 and (code_only[i - 1].isalnum() or code_only[i - 1] == "_")
        elif char == ")":
            parens += 1
        elif char == "(":
            parens -= 1
            if parens < 0:
                return False
        elif char in ";{}=" or (char in "&|" and code_only[i - 1 : i] == char):
            return False
    return False


def _closes_tuple_type(code_only: str, close: int) -> bool:
    """True when the `)` at `close` ends a tuple return type, not a cast or a statement header."""
    depth = 0
    for i in range(close, -1, -1):
        char = code_only[i]
        if char == ")":
            depth += 1
        elif char == "(":
            depth -= 1
            if depth == 0:
                if _word_before(code_only, _previous_code(code_only, i)) in ("for", "using", "fixed"):
                    return False
                return len(split_top_level_args(code_only, (i + 1, close))) > 1
    return False


def _is_bare_call(code_only: str, pos: int) -> bool:
    """False when the receiver-less name at `pos` is declared or constructed there, not called.

    A declaration is told apart by what precedes the name: its return type or a modifier.
    """
    i = _previous_code(code_only, pos)
    if i < 0:
        return True
    char = code_only[i]
    before = code_only[i - 1] if i else " "
    if char.isalnum() or char == "_":
        return _word_before(code_only, i) in _BEFORE_EXPRESSION
    if char == ">":
        return before == "=" or not _closes_generic(code_only, i)
    if char == "]":  # array return type
        return False
    if char == "?":  # `string? Name(` is a declaration; `x ? Name(` and `?? Name(` are calls
        return not (i < pos - 1 and (before.isalnum() or before in "_>])"))
    if char == ")":
        return not _closes_tuple_type(code_only, i)
    return True


def call_sites(code_only: str, method_names: Sequence[str], include_bare: bool = False) -> Iterator[CallSite]:
    """`.Name(` and `.Name<...>(` calls, in source order; `code_only` must come from `sanitize`.

    `include_bare` adds the calls without a receiver (`Name(`), but no declaration and no `new Name(`.
    """
    if not method_names:
        return
    names = "|".join(re.escape(name) for name in sorted(method_names, key=len, reverse=True))
    receiver = r"(?:\.\s*|(?<![\w.]))" if include_bare else r"\.\s*"
    for match in re.finditer(rf"{receiver}({names})\b\s*([<(])", code_only):
        if not match.group().startswith(".") and not _is_bare_call(code_only, match.start(1)):
            continue
        generic_args: list[str] = []
        open_paren = match.end() - 1
        if match.group(2) == "<":
            close_angle = _matching_close(code_only, open_paren, "<", ">")
            if close_angle < 0:
                continue
            generic_args = [
                code_only[a:b] for a, b in split_top_level_args(code_only, (open_paren + 1, close_angle))
            ]
            after = re.compile(r"\s*\(").match(code_only, close_angle + 1)
            if not after:
                continue
            open_paren = after.end() - 1
        close_paren = _matching_close(code_only, open_paren, "(", ")")
        if close_paren < 0:
            continue
        yield CallSite(match.group(1), match.start(1), generic_args, (open_paren + 1, close_paren))


def split_top_level_args(
    code_only: str, span: tuple[int, int], trim_view: str | None = None
) -> list[tuple[int, int]]:
    """Spans of the comma-separated items in `span`, whitespace trimmed, nesting respected.

    Trimming and the empty-item check read `trim_view` (the `no_comments` text) when it is given,
    so an item that is only a blanked string literal is kept.
    """
    start, end = span
    pieces: list[tuple[int, int]] = []
    depth = 0
    piece_start = start
    i = start
    while i < end:
        char = code_only[i]
        if char == "<":
            close = _generic_close(code_only, i, end)
            if close >= 0:  # a generic list is one atom: its commas never split
                i = close
        elif char in "([{":
            depth += 1
        elif char in ")]}":
            depth = max(depth - 1, 0)
        elif char == "," and depth == 0:
            pieces.append((piece_start, i))
            piece_start = i + 1
        i += 1
    pieces.append((piece_start, end))
    trimmed = []
    view = code_only if trim_view is None else trim_view
    for a, b in pieces:
        while a < b and view[a].isspace():
            a += 1
        while b > a and view[b - 1].isspace():
            b -= 1
        trimmed.append((a, b))
    return [piece for piece in trimmed if piece[0] < piece[1]]


@dataclass(frozen=True)
class StringLit:
    """A decoded C# string literal.

    `value` is the decoded text; in an interpolated literal each hole stays in it as written,
    braces included. `holes` are `(start, end, expression)` with `[start, end)` the offsets of that
    `{...}` text inside `value`. `kind` is `regular`, `verbatim`, `interpolated` (any `$` form that
    is not raw) or `raw` (`\"\"\"`, interpolated or not). `end` is the offset after the closing quote
    in the scanned text. Raw literals are returned as written: no indentation stripping.
    """

    value: str
    end: int
    holes: list[tuple[int, int, str]]
    kind: str


# An `@` before the quotes makes the literal verbatim: `@"""` is an opening quote plus an escaped one.
_LITERAL_START = re.compile(r'(\$*@\$*)(")|(\$*)("{3,}|")')
_SIMPLE_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "0": "\0", "a": "\a", "b": "\b", "f": "\f", "v": "\v"}
_HEX_DIGITS = frozenset("0123456789abcdefABCDEF")
_ESCAPE_DIGITS = {"u": 4, "U": 8, "x": 4}  # `\x` takes one to four hex digits, the others exactly their count
_CHAR_LITERAL = re.compile(r"'(?:[^'\\\n]|\\.)*'")
_ALIGNMENT = re.compile(r"\s*[-+]?\s*[\w.]+\s*(?::|$)")


def _decode_escape(text: str, i: int) -> tuple[str, int]:
    """Decode the escape whose backslash is at `i`: `(decoded text, offset after it)`."""
    kind = text[i + 1 : i + 2]
    if kind in _ESCAPE_DIGITS:
        limit = _ESCAPE_DIGITS[kind]
        j = i + 2
        while j < len(text) and j - i - 2 < limit and text[j] in _HEX_DIGITS:
            j += 1
        digits = text[i + 2 : j]
        if digits and (kind == "x" or len(digits) == limit):
            try:
                return chr(int(digits, 16)), j
            except ValueError:  # beyond U+10FFFF
                pass
    return _SIMPLE_ESCAPES.get(kind, kind), i + 2


def _hole_expression(body: str) -> str:
    """A hole's expression text, without a top-level `,alignment` or `:format` suffix."""
    depth = 0
    i = 0
    while i < len(body):
        char = body[i]
        if char == '"' or (char in "$@" and _LITERAL_START.match(body, i)):
            inner = read_string_literal(body, i)
            i = inner.end if inner else i + 1
            continue
        if char == "'":
            quoted = _CHAR_LITERAL.match(body, i)
            i = quoted.end() if quoted else i + 1
            continue
        if char in "([{":
            depth += 1
        elif char in ")]}":
            depth -= 1
        elif depth == 0:
            if char == ":":
                if body[i + 1 : i + 2] != ":":
                    return body[:i].strip()
                i += 1  # `::` is an alias qualifier, not a format
            elif char == "," and _ALIGNMENT.match(body, i + 1):
                return body[:i].strip()
        i += 1
    return body.strip()


def _hole_end(text: str, open_pos: int) -> int:
    """Offset of the `}` closing the interpolation hole whose `{` is at `open_pos`, -1 when unclosed."""
    depth = 0
    i = open_pos
    while i < len(text):
        char = text[i]
        if char == '"' or (char in "$@" and _LITERAL_START.match(text, i)):
            inner = read_string_literal(text, i)
            i = inner.end if inner else i + 1
            continue
        if char in "({[":
            depth += 1
        elif char in ")}]":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


def read_string_literal(no_comments: str, pos: int) -> StringLit | None:
    """Read the string literal that starts at `pos` (`$`, `@`, `"` or `\"\"\"`), None when there is none
    or it is unterminated. `no_comments` is the comment-blanked view from `sanitize`."""
    start = _LITERAL_START.match(no_comments, pos)
    if start is None:
        return None
    prefix, quotes = (start.group(1), start.group(2)) if start.group(2) else (start.group(3), start.group(4))
    dollars, verbatim = prefix.count("$"), "@" in prefix
    text, i = no_comments, start.end()
    out: list[str] = []
    holes: list[tuple[int, int, str]] = []
    raw = len(quotes) >= 3
    size = len(text)
    # Raw interpolation opens a hole with `dollars` braces; regular interpolation with one.
    hole_braces = dollars if raw else 1
    interpolated = dollars > 0
    while i < size:
        char = text[i]
        if raw:
            if text.startswith(quotes, i):
                return StringLit("".join(out), i + len(quotes), holes, "raw")
        elif char == '"':
            if verbatim and text[i + 1 : i + 2] == '"':
                out.append('"')
                i += 2
                continue
            kind = "interpolated" if interpolated else "verbatim" if verbatim else "regular"
            return StringLit("".join(out), i + 1, holes, kind)
        elif char == "\\" and not verbatim:
            decoded, i = _decode_escape(text, i)
            out.append(decoded)
            continue
        if interpolated and char == "{":
            run = 1
            while text[i + run : i + run + 1] == "{":
                run += 1
            if not raw and run % 2 == 0:  # `{{` pairs are literal braces
                out.append("{" * (run // 2))
                i += run
                continue
            literal = run - hole_braces if raw else (run - 1) // 2
            if literal < 0:  # raw: fewer braces than the interpolation level are text
                out.append("{" * run)
                i += run
                continue
            out.append("{" * literal)
            braces = hole_braces if raw else 1
            open_pos = i + (literal if raw else 2 * literal)
            close = _hole_end(text, open_pos + braces - 1)
            if close < 0:
                return None
            hole_end = close + braces  # a raw hole closes with as many braces as it opened with
            begin = sum(map(len, out))
            out.append(text[open_pos:hole_end])
            holes.append((begin, begin + hole_end - open_pos, _hole_expression(text[open_pos + braces : close])))
            i = hole_end
            continue
        if interpolated and not raw and char == "}" and text[i + 1 : i + 2] == "}":
            out.append("}")
            i += 2
            continue
        out.append(char)
        i += 1
    return None
