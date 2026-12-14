"""The reader: tokens and forms, with source positions.
"""
import os
from collections.abc import Iterable
from typing import Any

from .values import (
    CODE,
    ESC,
    QUOTE,
    SQUARE,
    Ast,
    LangError,
    Pair,
    Pos,
    S,
    float_of_text,
    to_list,
)

SOURCES: dict[
    str, str
] = {}  # a source file's base name, as positions give it -> its absolute path (29)


def source(path: str) -> str:
    """The base name a file's positions carry, remembering where it is."""
    SOURCES[os.path.basename(path)] = os.path.abspath(path)
    return os.path.basename(path)


class Form(list[Any]):
    """A list form that knows where it came from: pos is (file, line,
    generated). The reader makes them and build keeps the position. What a
    bracket builds is marked as generated, so an error in generated code can
    name the bracket that produced it; what expand builds from the file
    itself is not. Everything else treats a Form
    as the list it is."""

    __slots__ = ("pos",)

    def __init__(self, items: Iterable[Any] = (), pos: Pos | None = None) -> None:
        super().__init__(items)
        self.pos = pos


class Statement(Form):
    """A form the surface syntax wrote as a statement, h a b (44): h must
    be a splice or a Core form, since juxtaposition never means a call."""

    __slots__ = ()


def at(e: Ast, items: list[Any]) -> list[Any]:
    """items as a Form with e's position, if e has one."""
    return Form(items, e.pos) if isinstance(e, Form) and e.pos else items


def where(e: Ast) -> str:
    """Where form e came from, for an error message; "" if unknown."""
    if not (isinstance(e, Form) and e.pos):
        return ""
    file, line, gen = e.pos
    return f"in code generated at {file}:{line}" if gen else f"at {file}:{line}"


class Toks(list[Any]):
    __slots__ = ("lines",)
    lines: list[int]


def tokenize(src: str) -> Toks:
    """The tokens of src; toks.lines[i] is the line token i starts on."""
    toks, i, n, line = Toks(), 0, len(src), 1
    toks.lines = []

    def add(t: str | tuple[str, Any]) -> None:
        toks.append(t)
        toks.lines.append(line)

    while i < n:
        c = src[i]
        if c.isspace():
            line += c == "\n"
            i += 1
        elif c == ";":
            while i < n and src[i] != "\n":
                i += 1
        elif c in "()[]`~'":
            add(c)
            i += 1
        elif src.startswith("#\\", i):  # #\a is the byte 97; #\space, #\newline, #\tab
            j = i + 3
            while j < n and src[j].isalpha() and src[i + 2].isalpha():
                j += 1
            text = src[i + 2 : j]
            named = {"space": " ", "newline": "\n", "tab": "\t", "nul": "\0"}
            if len(text) > 1 and text not in named:
                raise LangError(f"unknown character name #\\{text} (line {line})")
            b = named.get(text, text).encode()
            if len(b) != 1:
                raise LangError(
                    f"#\\{text} is not one byte (line {line}): use a string"
                )
            add(("byte", b[0]))
            i = j
        elif c == '"':
            j = i + 1
            buf = []
            while src[j] != '"':
                if src[j] == "\\":
                    j += 1
                    buf.append({"n": "\n", "t": "\t"}.get(src[j], src[j]))
                else:
                    buf.append(src[j])
                j += 1
            add(("str", "".join(buf)))
            line += src.count("\n", i, j)
            i = j + 1
        else:
            j = i
            # ~ starts an escape, but inside a name it is a letter (def~)
            while j < n and not src[j].isspace() and src[j] not in "()[]`';\"":
                j += 1
            add(src[i:j])
            i = j
    return toks


def parse(toks: list[Any], file: str = "?") -> list[Any]:
    """The forms in toks. List forms are Forms carrying their file and
    line."""
    pos = 0
    lines = getattr(toks, "lines", None)

    def read() -> Any:
        nonlocal pos
        t = toks[pos]
        here = (file, lines[pos], False) if lines else None
        pos += 1
        if t == "(":
            xs = Form(pos=here)
            while toks[pos] != ")":
                xs.append(read())
            pos += 1
            return xs
        if t == "[":  # [a b] reads as ([] a b): [] parameters and keys (43)
            xs = Form([SQUARE], pos=here)
            while toks[pos] != "]":
                xs.append(read())
            pos += 1
            return xs
        if t == "`":
            return Form([CODE, read()], here)
        if t == "~":
            return Form([ESC, read()], here)
        if t == "'":
            return Form([QUOTE, read()], here)
        if isinstance(t, tuple):  # a string, or a byte from #\a
            return t[1]
        if t == "#t":
            return True
        if t == "#f":
            return False
        if t == "nil":
            return None
        try:
            return int(t)
        except ValueError:
            pass
        x = float_of_text(t)
        return S(t) if x is None else x

    out = []
    while pos < len(toks):
        out.append(read())
    return out


AT, STMT = S("%at"), S("%stmt")


def forms_of(d: Any, file: str) -> Any:
    """The surface reader's data (lib/surface.eb, 44) as forms: each list
    (%at line item ...) is a form at that line; any other list is data."""
    if isinstance(d, Pair):
        xs = to_list(d)
        if xs and (xs[0] is AT or xs[0] is STMT):
            kind = Form if xs[0] is AT else Statement
            return kind([forms_of(x, file) for x in xs[2:]], (file, xs[1], False))
        return [forms_of(x, file) for x in xs]
    return d
