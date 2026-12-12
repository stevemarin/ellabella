"""Core: the grammar of what `build` produces (docs/core.md), checked by
every consumer of code.
"""
from typing import Any

from .placement import Slot
from .values import (
    AND,
    CODE,
    COND,
    DEF,
    DO,
    ELSE,
    ESC,
    FN,
    IF,
    LET,
    LETREC,
    OR,
    QUOTE,
    RUN,
    SET,
    WHILE,
    Ast,
    Const,
    GSym,
    PMap,
    StageError,
    Sym,
    Value,
)
lazy from .interp import clip
lazy from .printer import flat
lazy from .reader import where
lazy from .syntax import CORE_KEYWORDS, DEF_SPLICE, GlobalRef


def check_core(
    a: Ast, kernel: bool, level: int = 1, top: bool = False, inner: bool = False
) -> None:
    """Raise StageError unless a is Core at the given level. kernel: may it
    use the forms only kernels accept (set!, while)? top: may it be
    definitions, (def x e), (def~ x e) or a do of them, as code that becomes
    top-level forms (a splice call or ~ at top level) may? inner: may an
    escape be left at level 1 (47b)? A bracket evaluates its own escapes, so
    one is left only in code built from a syntax closure inside a user's
    bracket, by a splice the bracket calls, which is the inside of that
    bracket: a bracket's result is checked so, and code that runs, never."""
    if isinstance(a, Sym):
        if a in CORE_KEYWORDS:
            raise core_error(f"{a.name} is a keyword, not a variable", a)
        return
    if a is None or isinstance(a, (bool, int, float, str, Const, GlobalRef)) or a == []:
        return
    if isinstance(a, Slot):  # a branch not yet placed: only inside a bracket
        return check_core(a.ast, kernel, level, inner=inner)
    if not isinstance(a, list):
        raise core_error(f"{clip(flat(a), 40)} is not a Core expression", a)
    h, n = a[0], len(a)

    def binder(x: Ast) -> None:
        if not isinstance(x, GSym):
            raise core_error(
                f"{h.name} binds {clip(flat(x), 30)}, not a generated variable", a
            )

    def sub(*xs: Ast, lv: int = level) -> None:
        for x in xs:
            check_core(x, kernel, lv, inner=inner)

    if h is QUOTE:
        if n != 2:
            raise core_error("quote takes one datum", a)
    elif h is FN:
        if n != 3 or not isinstance(a[1], list):
            raise core_error("expected (fn (x ...) e)", a)
        for x in a[1]:
            binder(x)
        if len(set(a[1])) != len(a[1]):
            raise core_error("fn binds a variable twice", a)
        sub(a[2])
    elif h is LET:
        if n != 4:
            raise core_error("expected (let x e e)", a)
        binder(a[1])
        sub(a[2], a[3])
    elif h is LETREC and n == 3:
        if not isinstance(a[1], list):
            raise core_error("expected (letrec ((x e) ...) e)", a)
        for b in a[1]:
            if not (isinstance(b, list) and len(b) == 2):
                raise core_error("expected (letrec ((x e) ...) e)", a)
            binder(b[0])
            sub(b[1])
        sub(a[2])
    elif h is LETREC:
        if n != 4:
            raise core_error("expected (letrec x e e) or (letrec ((x e) ...) e)", a)
        binder(a[1])
        sub(a[2], a[3])
    elif h is IF:
        if n not in (3, 4):
            raise core_error("expected (if e e) or (if e e e)", a)
        sub(*a[1:])
    elif h is COND:
        for i, c in enumerate(a[1:], 1):
            if not (isinstance(c, list) and len(c) == 2):
                raise core_error("expected (cond (e e) ... [(else e)])", a)
            if c[0] is ELSE:
                if i != n - 1:
                    raise core_error("else must be the last cond clause", a)
            else:
                sub(c[0])
            sub(c[1])
    elif h is AND or h is OR:
        sub(*a[1:])
    elif h is DO:
        if n < 2:
            raise core_error("(do) needs at least one expression", a)
        for x in a[1:]:
            check_core(x, kernel, level, top, inner)
    elif (h is DEF or h is DEF_SPLICE) and top:
        if n != 3 or not isinstance(a[1], Sym) or isinstance(a[1], GSym):
            raise core_error(f"expected ({h.name} name e)", a)
        sub(a[2])
    elif h is SET or h is WHILE:
        if not kernel:
            raise core_error(
                f"run refuses {h.name}: it is for kernels, which offshore accepts; "
                f"code that is run is immutable",
                a,
                "",
            )
        if h is SET:
            if n != 3:
                raise core_error("expected (set! x e)", a)
            binder(a[1])
            sub(a[2])
        else:
            if n < 3:
                raise core_error("expected (while test e ...)", a)
            sub(*a[1:])
    elif h is RUN:
        if n != 2:
            raise core_error("expected (run e)", a)
        sub(a[1])
    elif h is CODE:
        if n != 2:
            raise core_error("expected (code e)", a)
        sub(a[1], lv=level + 1)
    elif h is ESC:
        if n != 2 or (level < 2 and not inner):
            raise core_error("an escape (~) left in Core", a)
        sub(a[1], lv=max(level - 1, 1))
    elif isinstance(h, Sym) and h in CORE_KEYWORDS:
        raise core_error(f"{h.name} is not a Core form", a)
    else:
        sub(*a)  # application


def defines(a: Ast) -> bool:
    """Is a a definition, or a do containing one?"""
    return (
        isinstance(a, list)
        and bool(a)
        and (
            a[0] is DEF
            or a[0] is DEF_SPLICE
            or (a[0] is DO and any(defines(x) for x in a[1:]))
        )
    )


def map_items(m: PMap) -> list[tuple[Value, Value]]:
    """A persistent map's entries, in the order of their keys' content
    hashes: the same on every run."""
    return [(k[1], v) for k, v in m.entries()]


def map_key_content(k: Value) -> tuple[str, Any]:
    return (type(k).__name__, k.name if isinstance(k, Sym) else k)


def core_error(msg: str, a: Ast, prefix: str = "not Core: ") -> StageError:
    w = where(a)
    return StageError(
        f"{prefix}{msg}\n    {clip(flat(a), 70)}" + (f"\n  {w}" if w else "")
    )
