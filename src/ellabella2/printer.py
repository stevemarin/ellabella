"""Printing values and code.
"""

from .core import map_items
from .placement import canonical, closed_ast
from .syntax import DEF_SPLICE, Proof, datum
from .values import (
    CODE,
    DEF,
    ESC,
    FN,
    IF,
    LET,
    LETREC,
    QUOTE,
    Ast,
    Builder,
    Closure,
    Code,
    Const,
    GSym,
    Pair,
    PMap,
    Record,
    Sym,
    Value,
    Vector,
    show_float,
)


def show(v: Value) -> str:
    if v is None:
        return "nil"
    if v is True:
        return "#t"
    if v is False:
        return "#f"
    if isinstance(v, str):
        return show_str(v)
    if isinstance(v, float):
        return show_float(v)
    if isinstance(v, GSym):  # in messages: printed code is canonical first
        return v.base
    if isinstance(v, Sym):
        return v.name
    if isinstance(v, Pair):
        items = []
        while isinstance(v, Pair):
            items.append(show(v.car))
            v = v.cdr
        if v is not None:
            items += [".", show(v)]
        return "(" + " ".join(items) + ")"
    if isinstance(v, Record):
        return "#<" + " ".join([v.tag.name, *map(show, v.vals)]) + ">"
    if isinstance(v, Vector):
        return "#(" + " ".join(map(show, v.items)) + ")"
    if isinstance(v, PMap):
        return "#{" + ", ".join(f"{show(k)} {show(x)}" for k, x in map_items(v)) + "}"
    if isinstance(v, Builder):  # (49)
        if v.edit is None:
            return f"#<frozen {v.kind} builder>"
        n = v.size if v.kind == "map" else len(v.data)
        return f"#<{v.kind} builder, {n} so far>"
    if isinstance(v, Proof):
        vs = " ".join(flat(closed_ast(a)) for a in v.vectors())
        at = "" if (v.lo, v.hi) == (0, 1) else f" {v.lo:+}..{v.hi - 1:+}"
        how = "trusted proof" if v.trusted else "proof"
        return f"#<{how} {flat(closed_ast(v.i))}{at} in {vs}>"
    if isinstance(v, Closure):
        return f"#<fn {v.name}>" if v.name else "#<fn>"
    if hasattr(v, "msp_name"):  # compiled with --compile
        return f"#<fn {v.msp_name}>" if v.msp_name else "#<fn>"
    if hasattr(v, "c_signature"):  # a C function, from c-import (39)
        return f"#<c-function {v.name}>"
    if callable(v):
        return "#<prim>"
    if isinstance(v, Code):
        return pretty(canonical(closed_ast(v))[0], prefix="`")
    return str(v)


_ESCAPES = {"\\": "\\\\", '"': '\\"', "\n": "\\n", "\t": "\\t", "\r": "\\r"}


def show_str(s: str) -> str:
    """A string as the reader reads it: in double quotes, with \\ \\" \\n \\t
    escaped (\\r and other control bytes as \\r and \\xNN, which no reader
    reads back)."""
    out = ['"']
    for ch in s:
        if ch in _ESCAPES:
            out.append(_ESCAPES[ch])
        elif ord(ch) < 32 or ord(ch) == 127:
            out.append(f"\\x{ord(ch):02x}")
        else:
            out.append(ch)
    out.append('"')
    return "".join(out)


def flat(a: Ast) -> str:
    if isinstance(a, list):
        if len(a) == 2 and a[0] is CODE:
            return "`" + flat(a[1])
        if len(a) == 2 and a[0] is ESC:
            return "~" + flat(a[1])
        if len(a) == 2 and a[0] is QUOTE:
            return "'" + show(datum(a[1]))
        return "(" + " ".join(flat(x) for x in a) + ")"
    if isinstance(a, Const):
        return "(% " + show(a.v) + ")"
    return show(a)


def pretty(a: Ast, indent: int = 0, prefix: str = "", width: int = 78) -> str:
    s = prefix + flat(a)
    if len(s) + indent <= width or not isinstance(a, list) or len(a) < 2:
        return s
    if a[0] is CODE:
        return pretty(a[1], indent, prefix + "`", width)
    if a[0] is ESC:
        return pretty(a[1], indent, prefix + "~", width)
    pad = " " * (indent + len(prefix) + 2)
    if a[0] is LETREC and len(a) == 3 and isinstance(a[1], list):
        ind = indent + len(prefix) + len("(letrec (")
        bs = [pretty(b, ind, "", width) for b in a[1]]
        head = prefix + "(letrec (" + ("\n" + " " * ind).join(bs) + ")"
        return (
            head + "\n" + pad + pretty(a[2], indent + len(prefix) + 2, "", width) + ")"
        )
    head = prefix + "(" + flat(a[0])
    rest = a[1:]
    # keep binder lists / short args on the head line
    if a[0] in (FN, LET, LETREC, DEF, DEF_SPLICE) and rest:
        head += " " + flat(rest[0])
        rest = rest[1:]
        if (
            a[0] in (LET, LETREC)
            and rest
            and len(head) + len(flat(rest[0])) + indent < width - 4
        ):
            head += " " + flat(rest[0])
            rest = rest[1:]
    elif a[0] is IF and rest:
        head += " " + flat(rest[0])
        rest = rest[1:]
    lines = [head] + [
        pad + pretty(x, indent + len(prefix) + 2, "", width).lstrip() for x in rest
    ]
    return "\n".join(lines) + ")"
