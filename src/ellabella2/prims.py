"""The primitives.
"""
import atexit
import contextlib
import ctypes
import ctypes.util
import gc
import hashlib
import json
import math
import os
import pickle
import re
import shutil
import subprocess
import sys
import tempfile
import time
import warnings
from collections.abc import Callable
from typing import Any, NoReturn

from .cgen import (
    C_PRELUDE,
    C_TIMER,
    SIZED,
    SIZED_CTYPES,
    WRAPS,
    CFunction,
    CGen,
    OffshoreError,
    c_name,
)
from .core import check_core, map_items
from .fork import fork_dumps, fork_loads
from .images import image_dumps, image_loads, image_scan
from .interp import I64, Interp, clip, lift_value, truthy
from .placement import VB, Acc, Locus, Slot, canonical, closed_ast, content_key, place
from .printer import flat, show
from .pygen import host_error
from .reader import at, parse, tokenize
from .syntax import (
    CORE_KEYWORDS,
    DEF_SPLICE,
    EFFECTS,
    STDLIB,
    WRITES_STATE,
    GlobalRef,
    Proof,
    Syntax,
    datum,
)
from .values import (
    AND,
    CODE,
    COND,
    DEF,
    DO,
    ELSE,
    FN,
    GROWN,
    LET,
    LETREC,
    OR,
    QUOTE,
    SERIAL,
    SQUARE,
    TRACKED,
    Ast,
    Builder,
    Closure,
    Code,
    Const,
    GSym,
    HNode,
    LangError,
    MapKey,
    Pair,
    Place,
    PMap,
    Prim,
    Record,
    S,
    StageError,
    Sym,
    Value,
    Vector,
    float_of_text,
    from_list,
    hamt_tset,
    key_hash,
    show_float,
    to_list,
)
lazy from .check import UNK, Checker
lazy from .later import (
    GENERATED_EFFECTS,
    LIFTING,
    Key,
    Staged,
    block_call,
    entry_code,
    index,
    lifting,
    make_staged,
    splice_generate,
)
lazy from .memory import (
    code_report,
    record_trace,
    region_reach,
    replay_trace,
    tracked_children,
)

GENLET_NAME = S("t")  # what genlet names its variable, unless R3 names it (43)

# Floats (80): what libm computes, by name -> its C function (runtime/eb.c
# calls the same ones).
LIBM1 = [
    ("sqrt", "sqrt"),
    ("exp", "exp"),
    ("log", "log"),
    ("sin", "sin"),
    ("cos", "cos"),
    ("tan", "tan"),
    ("atan", "atan"),
    ("floor", "floor"),
    ("ceiling", "ceil"),
    ("truncate", "trunc"),
    ("round", "nearbyint"),  # half to even
]
LIBM2 = [("atan2", "atan2"), ("pow", "pow")]
_LIBM = ctypes.CDLL(ctypes.util.find_library("m") or "libm.so.6")


def libm1(name: str, c: str, want: Callable[[str, Value], float]) -> Prim:
    f = getattr(_LIBM, c)
    f.restype, f.argtypes = ctypes.c_double, [ctypes.c_double]
    return lambda x: float(f(want(name, x)))


def libm2(name: str, c: str, want: Callable[[str, Value], float]) -> Prim:
    f = getattr(_LIBM, c)
    f.restype, f.argtypes = ctypes.c_double, [ctypes.c_double, ctypes.c_double]
    return lambda x, y: float(f(want(name, x), want(name, y)))


def install_prims(I: Interp) -> None:
    g = I.glob

    def p(name: str) -> Callable[[Prim], Prim]:
        def deco(f: Prim) -> Prim:
            g[S(name)] = f
            return f

        return deco

    def num(op: Callable[[tuple[Value, ...]], Value]) -> Prim:
        return lambda *xs: op(xs)

    # Integers are i64 and trap on overflow (24). Compiled code (--compile)
    # doesn't check: PyGen is frozen.
    def i64(r: Value, op: str) -> Value:
        if type(r) is int and not -I64 <= r < I64:
            raise LangError(f"integer overflow in {op}: {r} doesn't fit in 64 bits")
        return r

    # Floats (80) are IEEE doubles: no traps (1.0/0.0 is +inf.0), and never
    # mixed with integers, so (+ 1 1.5) is an error, as in a kernel's C.
    # Arithmetic folds pairwise, as the native program's does, so an error
    # names the same pair.
    def flt(x: Value) -> bool:
        return type(x) is float

    def mixed(op: str, a: Value, b: Value) -> LangError:
        return LangError(
            f"{op} mixes an integer and a float: {show(a)} and {show(b)}"
            " (convert one with int->float or float->int)"
        )

    def arith(op: str, f: Callable[[Any, Any], Any]) -> Callable[[Value, Value], Value]:
        def go(a: Value, b: Value) -> Value:
            if flt(a) or flt(b):
                if flt(a) and flt(b):
                    return f(a, b)
                if type(a) is int or type(b) is int:
                    raise mixed(op, a, b)
            return i64(f(a, b), op)

        return go

    add = arith("+", lambda a, b: a + b)
    sub = arith("-", lambda a, b: a - b)
    mul2 = arith("*", lambda a, b: a * b)

    def fold(f: Callable[[Value, Value], Value], unit: int) -> Prim:
        def go(*xs: Value) -> Value:
            if not xs:
                return unit
            r = xs[0]
            for x in xs[1:]:
                r = f(r, x)
            return r

        return go

    g[S("+")] = fold(add, 0)
    g[S("*")] = fold(mul2, 1)

    def minus(a: Value, *bs: Value) -> Value:
        if not bs:
            return -a if flt(a) else i64(-a, "-")
        for b in bs:
            a = sub(a, b)
        return a

    g[S("-")] = minus

    def fdiv(a: float, b: float) -> float:
        if b == 0.0:  # IEEE: Python raises instead
            if math.isnan(a) or a == 0.0:
                return math.nan
            return math.copysign(math.inf, a) * math.copysign(1.0, b)
        return a / b

    def div(a: Value, b: Value) -> Value:
        if flt(a) or flt(b):
            if flt(a) and flt(b):
                return fdiv(a, b)
            if type(a) is int or type(b) is int:
                raise mixed("/", a, b)
        return i64(a // b, "/")

    g[S("/")] = div

    # Wrapping arithmetic (36): the i64 result modulo 2^64, as C's unsigned
    # arithmetic gives it; never an overflow.
    def wrap(r: int) -> int:
        return (r + I64) % (2 * I64) - I64

    def wrapping(op: str, f: Callable[[int, int], int]) -> Prim:
        def w(a: Value, b: Value) -> int:
            if not (type(a) is int and type(b) is int):
                raise LangError(f"{op} expects integers, got {show(a)} and {show(b)}")
            return wrap(f(a, b))

        return w

    g[S("+%")] = wrapping("+%", lambda a, b: a + b)
    g[S("-%")] = wrapping("-%", lambda a, b: a - b)
    g[S("*%")] = wrapping("*%", lambda a, b: a * b)

    # Sized integers (48): as-t narrows an integer to t or is an error;
    # wrap-t takes it modulo 2^bits, into t's range. Both return an i64, so
    # stage 0 means what a kernel's C does. A u64 is limited to the i64
    # range, so there is no wrap-u64.
    def narrow(t: str) -> Prim:
        lo, hi = SIZED[t][1:]

        def as_t(x: Value) -> int:
            if type(x) is not int:
                raise LangError(f"as-{t} expects an integer, got {show(x)}")
            if not lo <= x <= hi:
                raise LangError(f"as-{t}: {x} is out of {t} range")
            return x

        return as_t

    def wrapper(t: str) -> Prim:
        lo, hi = SIZED[t][1:]

        def wrap_t(x: Value) -> int:
            if type(x) is not int:
                raise LangError(f"wrap-{t} expects an integer, got {show(x)}")
            return (x - lo) % (hi - lo + 1) + lo

        return wrap_t

    for t in SIZED:
        g[S(f"as-{t}")] = narrow(t)
    for t in WRAPS:
        g[S(f"wrap-{t}")] = wrapper(t)
    def mod(a: Value, b: Value) -> Value:
        if flt(a) or flt(b):
            raise LangError("mod expects integers")
        return a % b

    g[S("mod")] = mod

    def compare(op: str, f: Callable[[Any, Any], bool]) -> Prim:
        def go(a: Value, b: Value) -> Value:
            if (flt(a) and type(b) is int) or (flt(b) and type(a) is int):
                raise mixed(op, a, b)
            return f(a, b)

        return go

    g[S("=")] = compare("=", lambda a, b: a == b)
    g[S("<")] = compare("<", lambda a, b: a < b)
    g[S(">")] = compare(">", lambda a, b: a > b)
    g[S("<=")] = compare("<=", lambda a, b: a <= b)
    g[S(">=")] = compare(">=", lambda a, b: a >= b)
    g[S("not")] = lambda a: not truthy(a)
    def same_float(a: float, b: float) -> bool:
        """eq? on floats: the same value, -0.0 apart from 0.0, every NaN one"""
        if math.isnan(a):
            return math.isnan(b)
        return a == b and math.copysign(1.0, a) == math.copysign(1.0, b)

    g[S("eq?")] = lambda a, b: (
        a is b
        or (
            type(a) == type(b)
            and not isinstance(a, (Pair, Closure, Code, Record, Vector, PMap))
            and (same_float(a, b) if type(a) is float else a == b)
        )
    )
    g[S("cons")] = Pair

    def equal(a: Value, b: Value) -> Value:
        """Structural equality (decision 10): atoms as eq?, pairs, records,
        vectors and maps by content. Never on functions or code."""
        if isinstance(a, Pair) and isinstance(b, Pair):
            while isinstance(a, Pair) and isinstance(b, Pair):
                if not equal(a.car, b.car):
                    return False
                a, b = a.cdr, b.cdr
            return equal(a, b)
        if isinstance(a, Record) and isinstance(b, Record):
            return (
                a.tag is b.tag
                and len(a.vals) == len(b.vals)
                and all(map(equal, a.vals, b.vals))
            )
        if isinstance(a, Vector) and isinstance(b, Vector):
            return len(a.items) == len(b.items) and all(map(equal, a.items, b.items))
        if isinstance(a, PMap) and isinstance(b, PMap):
            return a.size == b.size and all(
                b.has(k) and equal(x, b.get(k)) for k, x in a.entries()
            )
        if isinstance(a, (Closure, Code)) or callable(a):
            raise LangError("equal?: functions and code have no equality")
        if isinstance(a, Builder) or isinstance(b, Builder):  # (49)
            raise LangError("equal?: a builder has no equality: freeze it first")
        return g[S("eq?")](a, b)

    g[S("equal?")] = equal
    g[S("apply")] = lambda f, args: I.apply(f, to_list(args))

    def car(x: Value) -> Value:
        if not isinstance(x, Pair):
            raise LangError("car of " + show(x))
        return x.car

    def cdr(x: Value) -> Value:
        if not isinstance(x, Pair):
            raise LangError("cdr of " + show(x))
        return x.cdr

    g[S("car")] = car
    g[S("cdr")] = cdr
    g[S("null?")] = lambda x: x is None
    g[S("pair?")] = lambda x: isinstance(x, Pair)
    g[S("sym?")] = lambda x: isinstance(x, Sym)
    g[S("num?")] = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool)
    g[S("int?")] = lambda x: type(x) is int  # (48)
    g[S("float?")] = flt

    # Floats (80): conversions, and what libm computes, called through
    # ctypes so the prototype gets what runtime/eb.c gets, bit for bit (and
    # IEEE's answers where Python's math raises: (log 0.0) is -inf.0).
    def want_float(who: str, x: Value) -> float:
        if not flt(x):
            raise LangError(f"{who} expects a float, got {show(x)}")
        return float(x)

    def int_float(n: Value) -> float:
        if type(n) is not int:
            raise LangError(f"int->float expects an integer, got {show(n)}")
        return float(n)

    def float_int(x: Value) -> int:
        f = want_float("float->int", x)
        if not -(2.0**63) <= f < 2.0**63:  # NaN fails both
            raise LangError(f"float->int: {show(x)} is out of the integer range")
        return int(f)

    g[S("int->float")] = int_float
    g[S("float->int")] = float_int
    for name, c in LIBM1:
        g[S(name)] = libm1(name, c, want_float)
    for name, c in LIBM2:
        g[S(name)] = libm2(name, c, want_float)

    def float_string(x: Value) -> str:
        return show_float(want_float("float->string", x))

    def string_float(t: Value) -> Value:
        if not isinstance(t, str):
            raise LangError(f"string->float expects a string, got {show(t)}")
        x = float_of_text(t)
        return False if x is None else x

    g[S("float->string")] = float_string
    g[S("string->float")] = string_float
    g[S("str?")] = lambda x: isinstance(x, str)
    g[S("list")] = lambda *xs: from_list(list(xs))

    # Strings are immutable UTF-8 bytes (24): lengths and indices count
    # bytes, and string-ref returns one, an integer. (Python strings stand in;
    # for ASCII, which isascii() tells in O(1), bytes and characters agree.)
    def utf8(s: Value) -> str | bytes:
        if not isinstance(s, str):
            raise LangError("not a string: " + show(s))
        return s if s.isascii() else s.encode()

    def _string_ref(s: Value, i: Value) -> int:
        b = utf8(s)
        if not (type(i) is int and 0 <= i < len(b)):
            raise LangError(
                f"string-ref: index {show(i)} out of range for length {len(b)}"
            )
        return ord(b[i]) if isinstance(b, str) else b[i]

    def _substring(s: Value, a: Value, z: Value) -> str:
        b = utf8(s)
        if not (type(a) is int and type(z) is int and 0 <= a <= z <= len(b)):
            raise LangError(
                f"substring: {show(a)}..{show(z)} out of range for length {len(b)}"
            )
        if isinstance(b, str):
            return b[a:z]
        try:
            return b[a:z].decode()
        except UnicodeDecodeError:
            raise LangError(f"substring: {a}..{z} splits a UTF-8 character") from None

    def _bytes_string(*bs: Value) -> str:
        if not all(type(x) is int and 0 <= x < 256 for x in bs):
            raise LangError(
                "bytes->string: expected bytes (0..255), got " + " ".join(map(show, bs))
            )
        try:
            return bytes(bs).decode()
        except UnicodeDecodeError:
            raise LangError(
                "bytes->string: not UTF-8: " + " ".join(map(show, bs))
            ) from None

    g[S("string-length")] = lambda s: len(utf8(s))
    g[S("string-ref")] = _string_ref
    g[S("string-append")] = lambda *xs: "".join(xs)
    g[S("string-concat")] = lambda xs: "".join(to_list(xs))  # a list of strings, joined (56)
    g[S("substring")] = _substring
    g[S("string")] = _bytes_string  # (string #\a #\b) -> "ab"
    g[S("string->symbol")] = S
    g[S("symbol->string")] = lambda x: x.name

    # ---- let(rec)-insertion without effects (Kiselyov & Yallop; MetaOCaml N111)
    def genlet_named(c: Code, locus: Value, name: Sym) -> Code:
        r = _genlet(c, locus, name)
        assert isinstance(r, Code)
        return r

    I.genlet = genlet_named

    @p("genlet")
    def _genlet(c: Value, locus: Value = None, name: Sym = GENLET_NAME) -> Code:
        """(genlet c [locus]) -> code for a fresh variable t, carrying the
        virtual binding t = c. It lands at the narrowest of: the locus (the
        top of the final code if none is given) and the binder of any variable
        c mentions. Code that is just a variable or a constant is returned as
        it is: binding it would gain nothing."""
        if not isinstance(c, Code):
            raise LangError("genlet expects code, got " + show(c))
        if locus is not None and (not isinstance(locus, Locus) or locus.rec):
            raise LangError("genlet: the locus must come from with-locus")
        if not isinstance(c.ast, list) or not c.ast or c.ast[0] is QUOTE:
            return c
        if c.cand:  # branch-local bindings of c stay inside its branches
            a = Acc()
            a.add_code(c)
            ast = a.settle(
                c.ast, lambda r, placed: r.var in a.cand or bool(r.fv & placed)
            )
            c = a.code(ast)
        # Identical code for the same locus shares one binding (common
        # subexpression elimination): its name comes from its content, so
        # the same request gets the same name, and bindings with the same
        # name are merged as code is combined. Generated variables are
        # unique, so equal ASTs mean the same binders, hence the same value:
        # genlet already assumes the expression is pure when it moves it.
        key = ("let", content_key(c.ast), locus.n if locus else None)
        t = I.content_name(name, key, "genlet " + clip(show(c), 60))
        deps = set(c.fv) | {r.var for r in c.vb}
        vb = VB("let", t, c.ast, frozenset(deps), locus)
        acc = Acc()
        acc.add_vb(c.vb)
        acc.add_vb([vb])
        return acc.code(vb.var)

    @p("with-locus")
    def _with_locus(f: Value) -> Code:
        """(with-locus (fn (l) ...)) -> the code f returns, with the bindings
        genlet made for locus l (and any that depend on them) placed on top."""
        l = Locus(rec=False)
        c = I.apply(f, [l])
        if not isinstance(c, Code):
            raise LangError("with-locus: body must return code, got " + show(c))
        ast, here, rest = place(
            c.vb, c.ast, lambda r, placed: r.locus is l or bool(r.fv & placed), c.cand
        )
        acc = Acc()
        acc.fv |= c.fv
        for r in here:
            acc.fv |= r.fv
        acc.fv -= {r.var for r in here}
        acc.add_vb(rest, c.cand)
        return acc.code(ast)

    @p("mkgenlet")
    def _mkgenlet(locus: Value) -> Callable[[Value, Value], Code]:
        """(mkgenlet l) -> g. (g gen key) is code for the function that
        (gen key) generates, bound in the letrec made by l's with-locus-rec.
        The same key (compared structurally) gives the same function, so
        recursive and mutually recursive calls tie the knot instead of
        generating forever."""
        if not isinstance(locus, Locus) or not locus.rec:
            raise LangError("mkgenlet: the locus must come from with-locus-rec")

        def g(gen: Value, key: Value) -> Code:
            # The request travels up inside the code, like a genlet binding;
            # its name comes from the key, so asking again for the same key
            # gives the same function.
            name = (
                key.name
                if isinstance(key, Sym)
                else f"f{show(key)}"
                if isinstance(key, int)
                else "f"
            )
            var = I.content_name(
                S(name),
                ("rec", content_key(key), locus.n),
                "genletrec for key " + show(key),
            )
            vb = VB("rec", var, None, frozenset(), locus, gen, key)
            return Code(var, (), [vb])

        return g

    @p("with-locus-rec")
    def _with_locus_rec(f: Value) -> Code:
        """(with-locus-rec (fn (l) ...)) -> the code f returns, inside one
        letrec binding every function requested through (mkgenlet l). The
        generators run here, each once, until no new keys appear."""
        l = Locus(rec=True)
        c = I.apply(f, [l])
        if not isinstance(c, Code):
            raise LangError("with-locus-rec: body must return code, got " + show(c))
        acc = Acc()
        acc.add_code(c)
        fns: dict[
            GSym, tuple[Place, Code]
        ] = {}  # var -> (when first requested, the code its generator made)
        while True:  # generating one function may request more
            first: dict[GSym, tuple[Place, VB]] = {}
            for r in acc.vb:
                if r.kind == "rec" and r.locus is l and r.var not in fns:
                    first[r.var] = min(first.get(r.var, (r.n,))[0], r.n), r
            if not first:
                break
            for n, r in sorted(first.values(), key=lambda x: x[0]):
                rhs = I.apply(r.gen, [r.key])
                if not isinstance(rhs, Code):
                    raise LangError(
                        "genletrec generator must return code, got " + show(rhs)
                    )
                fns[r.var] = n, rhs
                acc.add_code(rhs)
        made = {v: rhs for v, (_, rhs) in sorted(fns.items(), key=lambda x: x[1][0])}
        names = set(made)
        rest = [r for r in acc.vb if r.var not in names]
        for r in rest:
            if r.fv & names:
                raise StageError(
                    f"a genlet binding ({r.var.name}) depends on a function "
                    f"made by genletrec and cannot float above its letrec; "
                    f"put a with-locus inside the function"
                )
        out = Acc()
        out.fv |= acc.fv
        out.add_vb(rest, acc.cand)
        if not made:
            return out.code(c.ast)
        return out.code([LETREC, [[v, rhs.ast] for v, rhs in made.items()], c.ast])

    @p("scope-check")
    def _scope_check(mode: Value) -> Sym:
        """(scope-check 'eager | 'off) -> the previous mode"""
        if not isinstance(mode, Sym) or mode.name not in ("eager", "off"):
            raise LangError("scope-check: expected 'eager or 'off")
        old, I.scope_mode = I.scope_mode, mode.name
        return S(old)

    @p("show")
    def _show(v: Value) -> str:
        if isinstance(v, Code):
            I.check_scope(v, "show")
        return show(v)

    @p("print")
    def _print(*xs: Value) -> None:
        if I.quiet:
            return
        for x in xs:
            if isinstance(x, Code):
                I.check_scope(x, "print")
        print(*[x if isinstance(x, str) else show(x) for x in xs], file=I.out)

    @p("error")
    def _error(*xs: Value) -> NoReturn:
        raise LangError(" ".join(x if isinstance(x, str) else show(x) for x in xs))

    @p("lift")
    def _lift(v: Value) -> Code:
        return Code(lift_value(v))

    # ---- computed binders: a parameter list whose length (and name hints)
    # are stage-0 data, and a call with a computed number of arguments.
    def computed_binders(
        names: list[Sym], src: str, f: Value
    ) -> tuple[list[GSym], Acc, Ast]:
        """Bind fresh variables named after names (hints only), pass their
        code to f, and settle the bindings that need them around its body.
        Returns the variables, an Acc for the result, and the body's AST."""
        qs = [I.fresh(x, src) for x in names]
        sc = I.in_scope.local
        sc.extend(qs)
        try:
            c = I.apply(f, [from_list([Code(q, {q}) for q in qs])])
            if not isinstance(c, Code):
                raise LangError(
                    src.split()[0] + ": body must return code, got " + show(c)
                )
            I.check_scope(c, src)
        finally:
            del sc[len(sc) - len(qs) :]
        acc = Acc()
        acc.add_code(c)
        bound = set(qs)
        ast = acc.settle(c.ast, lambda b, placed: bool(b.fv & (bound | placed)))
        acc.fv -= bound
        return qs, acc, ast

    def hint(x: Value, who: str) -> Sym:
        if isinstance(x, str):
            return S(x)
        if not isinstance(x, Sym):
            raise LangError(who + ": expected a name, got " + show(x))
        return x

    # ---- syntax closures: what a splice receives (23)
    def syntax(s: Value, who: str) -> Syntax:
        if not isinstance(s, Syntax):
            raise LangError(
                f"{who}: expected a splice argument (syntax), got {show(s)}"
            )
        return s

    @p("syntax?")
    def _syntaxp(s: Value) -> bool:
        return isinstance(s, Syntax)

    @p("syntax->datum")
    def _syntax_datum(s: Value) -> Value:
        """(syntax->datum s) -> the source of splice argument s, as data"""
        return datum(syntax(s, "syntax->datum").datum)

    @p("syntax-parts")
    def _syntax_parts(s: Value) -> Value:
        """(syntax-parts s) -> the elements of list form s, as syntax closures
        in the same scope"""
        s = syntax(s, "syntax-parts")
        if not isinstance(s.datum, list):
            raise LangError("syntax-parts: not a list form: " + flat(s.datum))
        return from_list([Syntax(x, s.env, s.n, s.module) for x in s.datum])

    @p("code-of")
    def _code_of(s: Value, binds: Value = None) -> Code:
        """(code-of s [binds]) -> code for splice argument s, built in its own
        scope; binds, a list of (name . `var), adds the binders the expansion
        supplies"""
        return I.code_of(syntax(s, "code-of"), to_list(binds))

    @p("code-of-body")
    def _code_of_body(ss: Value, binds: Value = None) -> Code:
        """(code-of-body (list s ...) [binds]) -> code for a body of forms,
        (do s ...) if there is more than one; all from the same scope"""
        ss = [syntax(x, "code-of-body") for x in to_list(ss)]
        if not ss:
            raise LangError("code-of-body: no forms")
        if len(ss) == 1:
            return I.code_of(ss[0], to_list(binds))
        s0 = ss[0]
        if any(x.env is not s0.env or x.n != s0.n for x in ss):
            raise LangError("code-of-body: the forms come from different scopes")
        body = at(s0.datum, [DO, *[x.datum for x in ss]])
        return I.code_of(Syntax(body, s0.env, s0.n, s0.module), to_list(binds))

    @p("gen-cond")
    def _gen_cond(clauses: Value) -> Code:
        """(gen-cond (list (cons `test `body) ... [(cons 'else `body)])) ->
        code for (cond (test body) ...): a cond with a computed number of
        clauses"""
        acc, parts = Acc(), []
        for c in to_list(clauses):
            if not isinstance(c, Pair) or not isinstance(c.cdr, Code):
                raise LangError(
                    "gen-cond: a clause must be (test . code), got " + show(c)
                )
            if c.car is ELSE:
                test = ELSE
            elif isinstance(c.car, Code):
                acc.add_code(c.car)
                test = c.car.ast
            else:
                raise LangError(
                    "gen-cond: a test must be code or 'else, got " + show(c.car)
                )
            acc.add_code(c.cdr)
            parts.append([test, c.cdr.ast])
        return acc.code([COND, *parts])

    # ---- records, vectors and maps (24). record, variant, match and derive-*
    # are splices in prelude.eb; these are what they generate calls to.
    @p("make-record")
    def _make_record(tag: Value, *vals: Value) -> Record:
        """(make-record 'tag v ...) -> a record"""
        if not isinstance(tag, Sym):
            raise LangError("make-record: the tag must be a symbol, got " + show(tag))
        return Record(tag, vals)

    @p("record?")
    def _recordp(v: Value) -> bool:
        return isinstance(v, Record)

    @p("record-of?")
    def _record_of(v: Value, tag: Value) -> bool:
        """(record-of? v 'tag) -> is v a record of type tag?"""
        return isinstance(v, Record) and v.tag is tag

    @p("record-tag")
    def _record_tag(r: Value) -> Sym:
        if not isinstance(r, Record):
            raise LangError("record-tag: not a record: " + show(r))
        return r.tag

    @p("record-fields")
    def _record_fields(r: Value) -> Value:
        """(record-fields r) -> r's fields, in order (46: printing a value)"""
        if not isinstance(r, Record):
            raise LangError("record-fields: not a record: " + show(r))
        return from_list(list(r.vals))

    @p("record-get")
    def _record_get(r: Value, tag: Value, i: Value) -> Value:
        """(record-get r 'tag i) -> field i of r, which must be a tag"""
        if not (isinstance(r, Record) and r.tag is tag):
            raise LangError(f"expected a {tag.name}, got {show(r)}")
        return r.vals[i]

    @p("record-in?")
    def _record_in(v: Value, tags: Value) -> bool:
        """(record-in? v '(tag ...)) -> is v a record of one of these types?"""
        return isinstance(v, Record) and any(v.tag is t for t in to_list(tags))

    @p("symbol-append")
    def _symbol_append(*xs: Value) -> Sym:
        """(symbol-append 'a "-" 'b) -> a-b"""
        return S("".join(x.name if isinstance(x, Sym) else x for x in xs))

    @p("vector")
    def _vector(*xs: Value) -> Vector:
        return Vector(xs)

    @p("vector?")
    def _vectorp(v: Value) -> bool:
        return isinstance(v, Vector)

    def vec(v: Value, who: str) -> tuple[Value, ...]:
        if not isinstance(v, Vector):
            raise LangError(f"{who}: not a vector: {show(v)}")
        return v.items

    @p("vector-length")
    def _vector_length(v: Value) -> int:
        if isinstance(v, Builder) and v.kind == "vector":  # (49)
            return len(v.data)
        return len(vec(v, "vector-length"))

    @p("vector-ref")
    def _vector_ref(v: Value, i: Value) -> Value:
        if isinstance(v, Builder) and v.kind == "vector":  # (49)
            items = v.data
        else:
            items = vec(v, "vector-ref")
        if not (isinstance(i, int) and 0 <= i < len(items)):
            raise LangError(
                f"vector-ref: index {show(i)} out of range for length {len(items)}"
            )
        return items[i]

    @p("vector-set!")
    def _vector_set_bang(v: Value, i: Value, x: Value) -> Value:
        """(vector-set! v i x) writes in place: a kernel's (inout (slice t))
        parameter (36), or at stage 0 a vector builder in the current arena
        (49). Every other stage-0 value is immutable."""
        if not isinstance(v, Builder):
            raise LangError(
                "vector-set! writes in place, which only a kernel may do, to an "
                "(inout (slice t)) parameter, or stage 0 to a builder (transient v): "
                "stage 0 is immutable (use vector-set)"
            )
        items = writable(v, "vector", "vector-set!")
        if not (type(i) is int and 0 <= i < len(items)):
            raise LangError(
                f"vector-set!: index {show(i)} out of range for length {len(items)}"
            )
        items[i] = x
        return x

    @p("vector-set")
    def _vector_set(v: Value, i: Value, x: Value) -> Vector:
        """(vector-set v i x) -> a new vector, with x at i"""
        items = list(vec(v, "vector-set"))
        if not (isinstance(i, int) and 0 <= i < len(items)):
            raise LangError(
                f"vector-set: index {show(i)} out of range for length {len(items)}"
            )
        items[i] = x
        return Vector(items)

    @p("vector->list")
    def _vector_list(v: Value) -> Value:
        return from_list(list(vec(v, "vector->list")))

    @p("list->vector")
    def _list_vector(xs: Value) -> Vector:
        return Vector(to_list(xs))

    def map_key(k: Value, who: str) -> MapKey:
        if not (k is None or isinstance(k, (bool, int, str, Sym))):  # not a float (80)
            raise LangError(
                f"{who}: a key must be an atom (integer, string, symbol), got {show(k)}"
            )
        return (type(k), k)

    def pmap(m: Value, who: str) -> PMap:
        if not isinstance(m, PMap):
            raise LangError(f"{who}: not a map: {show(m)}")
        return m

    g[S("empty-map")] = PMap(HNode(0, ()), 0)

    @p("map?")
    def _mapp(v: Value) -> bool:
        return isinstance(v, PMap)

    @p("map-set")
    def _map_set(m: Value, k: Value, v: Value) -> PMap:
        """(map-set m k v) -> a new map, with k bound to v"""
        return pmap(m, "map-set").set(map_key(k, "map-set"), v)

    def readable_map(m: Value, who: str) -> PMap:
        """A map, or a map builder's map so far (49)."""
        if isinstance(m, Builder) and m.kind == "map":
            return PMap(m.data, m.size)
        return pmap(m, who)

    @p("map-get")
    def _map_get(m: Value, k: Value, default: Value = None) -> Value:
        """(map-get m k [default]) -> k's value, or default (nil)"""
        return readable_map(m, "map-get").get(map_key(k, "map-get"), default)

    @p("map-has?")
    def _map_has(m: Value, k: Value) -> bool:
        return readable_map(m, "map-has?").has(map_key(k, "map-has?"))

    @p("map-remove")
    def _map_remove(m: Value, k: Value) -> PMap:
        return pmap(m, "map-remove").remove(map_key(k, "map-remove"))

    @p("map-size")
    def _map_size(m: Value) -> int:
        return readable_map(m, "map-size").size

    @p("map-keys")
    def _map_keys(m: Value) -> Value:
        """(map-keys m) -> the keys, in content-hash order"""
        pmap(m, "map-keys")
        return from_list([k for k, _ in map_items(m)])

    # ---- transients (49): the one stage-0 write (decision 11)
    #
    #   (transient v)     a builder holding vector, map or string v
    #   (push! b x)       a vector builder: x at the end; a string builder:
    #                     x's bytes, x a byte or a string
    #   (vector-set! b i x) (map-set! b k v) (map-remove! b k)
    #   (freeze! b)       the value built, in O(1); b is dead after it
    #   (with-arena thunk) thunk's value, computed in a new arena
    #
    # A builder may be written only in the arena it was made in: each
    # top-level form is one, and so is with-arena. In the native runtime
    # that is the p >= mark test the arena makes anyway, and it is what
    # keeps every pointer from newer to older: nothing older can be
    # written. vector-ref, vector-length, map-get, map-has? and map-size
    # read a builder as what it holds so far.
    def writable(b: Value, kind: str, who: str) -> Any:
        if not (isinstance(b, Builder) and b.kind == kind):
            raise LangError(f"{who}: not a {kind} builder: {show(b)}")
        if b.edit is None:
            raise LangError(f"{who}: the builder was frozen")
        if b.arena is not I.arena:
            raise LangError(
                f"{who}: the builder was made in another arena ({b.arena.what}; "
                f"this is {I.arena.what}): only the current arena's builders can "
                "be written"
            )
        return b.data

    @p("transient")
    def _transient(v: Value) -> Builder:
        """(transient v) -> a builder starting from vector, map or string v.
        A map's trie is shared, copied a node at a time as it is written."""
        if isinstance(v, Vector):
            return Builder("vector", list(v.items), I.arena)
        if isinstance(v, PMap):
            return Builder("map", v.root, I.arena, v.size)
        if isinstance(v, str):
            return Builder("string", bytearray(v.encode()), I.arena)
        raise LangError(f"transient: expected a vector, map or string, got {show(v)}")

    @p("transient?")
    def _transientp(v: Value) -> bool:
        return isinstance(v, Builder)

    @p("push!")
    def _push(b: Value, x: Value) -> Value:
        """(push! b x) -> b, with x at its end"""
        kind = b.kind if isinstance(b, Builder) and b.kind != "map" else "vector"
        data = writable(b, kind, "push!")
        if kind == "vector" or type(x) is int and 0 <= x < 256:
            data.append(x)
        elif isinstance(x, str):
            data.extend(x.encode())
        else:
            raise LangError(f"push!: a string builder takes a byte or a string, got {show(x)}")
        return b

    @p("map-set!")
    def _map_set_bang(b: Value, k: Value, v: Value) -> Value:
        """(map-set! b k v) -> b, with k bound to v"""
        root = writable(b, "map", "map-set!")
        assert isinstance(b, Builder) and b.edit is not None
        key = map_key(k, "map-set!")
        b.data, added = hamt_tset(root, 0, key_hash(key), key, v, b.edit)
        b.size += added
        return b

    @p("map-remove!")
    def _map_remove_bang(b: Value, k: Value) -> Value:
        """(map-remove! b k) -> b, without k"""
        writable(b, "map", "map-remove!")
        assert isinstance(b, Builder)
        m = PMap(b.data, b.size).remove(map_key(k, "map-remove!"))
        b.data, b.size = m.root, m.size
        return b

    @p("builder-info")
    def _builder_info(b: Value) -> Value:
        """(builder-info b) -> (kind . count) of a live builder, (kind) of a
        frozen one: what show prints of it, for the native printer (61)"""
        if not isinstance(b, Builder):
            raise LangError(f"builder-info: not a builder: {show(b)}")
        if b.edit is None:
            return Pair(S(b.kind), None)
        return Pair(S(b.kind), b.size if b.kind == "map" else len(b.data))

    @p("freeze!")
    def _freeze(b: Value) -> Value:
        """(freeze! b) -> the vector, map or string b built. b is dead after
        it: the value is immutable, so nothing may write it."""
        if not isinstance(b, Builder):
            raise LangError(f"freeze!: not a builder: {show(b)}")
        data = writable(b, b.kind, "freeze!")
        b.edit = None
        if b.kind == "vector":
            return Vector(data)
        if b.kind == "map":
            return PMap(data, b.size)
        try:
            return bytes(data).decode()
        except UnicodeDecodeError:
            raise LangError("freeze!: the string built isn't UTF-8") from None

    @p("with-arena")
    def _with_arena(thunk: Value) -> Value:
        """(with-arena thunk) -> (thunk), run in a new arena: copying its
        result out is invisible, so only a builder can tell (49)."""
        with I.in_arena("a with-arena"):
            return I.apply(thunk, [])

    # ---- generating definitions and n-ary forms (24)
    def gen_seq(head: Sym, codes: list[Value], who: str) -> Code:
        acc = Acc()
        for c in codes:
            if not isinstance(c, Code):
                raise LangError(f"{who} expects code, got {show(c)}")
            acc.add_code(c)
        return acc.code([head, *[c.ast for c in codes]])

    @p("gen-do")
    def _gen_do(codes: Value) -> Value:
        """(gen-do (list `a `b ...)) -> code for (do a b ...)"""
        cs = to_list(codes)
        if not cs:
            raise LangError("gen-do: no code")
        return cs[0] if len(cs) == 1 else gen_seq(DO, cs, "gen-do")

    @p("gen-and")
    def _gen_and(codes: Value) -> Value:
        """(gen-and (list `a ...)) -> code for (and a ...)"""
        cs = to_list(codes)
        return cs[0] if len(cs) == 1 else gen_seq(AND, cs, "gen-and")

    @p("gen-or")
    def _gen_or(codes: Value) -> Value:
        """(gen-or (list `a ...)) -> code for (or a ...)"""
        cs = to_list(codes)
        return cs[0] if len(cs) == 1 else gen_seq(OR, cs, "gen-or")

    def gen_definition(head: Sym, name: Value, c: Value, who: str) -> Code:
        if not isinstance(name, Sym) or isinstance(name, GSym) or name in CORE_KEYWORDS:
            raise LangError(f"{who}: the name must be a symbol, got {show(name)}")
        if not isinstance(c, Code):
            raise LangError(f"{who} expects code, got {show(c)}")
        acc = Acc()
        acc.add_code(c)
        return acc.code([head, name, c.ast])

    @p("gen-def")
    def _gen_def(name: Value, c: Value) -> Code:
        """(gen-def 'name `e) -> code for (def name e): a definition, which a
        top-level splice call or ~ may return"""
        return gen_definition(DEF, name, c, "gen-def")

    @p("gen-def~")
    def _gen_def_splice(name: Value, c: Value) -> Code:
        """(gen-def~ 'name `e) -> code for (def~ name e): a stage -1 value"""
        return gen_definition(DEF_SPLICE, name, c, "gen-def~")

    @p("gen-global")
    def _gen_global(name: Value) -> Code:
        """(gen-global 'name) -> code for a name computed from data (derive-eq
        calls point-eq? for a point field): only a stage-0 definition of the
        module that called the splice, never an import, a primitive or an
        effect (26)"""
        if not isinstance(name, Sym) or isinstance(name, GSym) or name in CORE_KEYWORDS:
            raise LangError("gen-global: expected a name, got " + show(name))
        own = I.ctx.own.get(name) if I.ctx is not None else None
        if own is not None and own[0] == 0:
            return Code(own[1])
        return Code(GlobalRef(name))  # maybe defined by the same splice: see top_forms

    @p("declared")
    def _declared(name: Value) -> Value:
        """(declared 'name) -> name's stage -1 value: the descriptor that
        record or variant bound it to"""
        q = I.ctx.scope[-1].get(name) if I.ctx is not None else None
        if (
            q not in I.glob
        ):  # only stage -1 definitions: no lookup of a binding by name (26)
            raise LangError(f"{show(name)} is not declared")
        return I.glob[q]

    @p("module-instances")
    def _module_instances() -> Value:
        """(module-instances) -> ((file phase) ...): the modules imported so
        far, one instance per phase each is used at"""
        return from_list(
            [from_list([os.path.basename(p), ph]) for p, ph in sorted(I.instances)]
        )

    @p("gen-fn")
    def _gen_fn(spec: Value, f: Value) -> Code:
        """(gen-fn n f) or (gen-fn '(a b ...) f) -> code for (fn (q1 ... qn) body)
        where body = (f (list `q1 ... `qn)). The qi are fresh, as for any
        binder: names given as data are only hints for the printed code."""
        if isinstance(spec, int) and not isinstance(spec, bool):
            names = [S("x")] * spec
        else:
            names = [hint(x, "gen-fn") for x in to_list(spec)]
        qs, acc, ast = computed_binders(names, "gen-fn " + clip(show(spec), 40), f)
        return acc.code([FN, qs, ast])

    @p("gen-let")
    def _gen_let(name: Value, rhs: Value, f: Value) -> Code:
        """(gen-let 'name `rhs f) -> code for (let q rhs body), body = (f `q).
        `(let x ...) fixes the binder's name when the bracket is written;
        here the name is data, and like gen-fn's only a hint: q is fresh."""
        if not isinstance(rhs, Code):
            raise LangError(
                "gen-let expects code for the bound expression, got " + show(rhs)
            )
        x = hint(name, "gen-let")
        (q,), acc, ast = computed_binders(
            [x], "gen-let " + x.name, lambda xs: I.apply(f, [car(xs)])
        )
        acc.add_code(rhs)
        return acc.code([LET, q, rhs.ast, ast])

    @p("gen-app")
    def _gen_app(f: Value, args: Value) -> Code:
        """(gen-app `f (list `a `b ...)) -> code for (f a b ...)"""
        cs = [f] + to_list(args)
        acc = Acc()
        for c in cs:
            if not isinstance(c, Code):
                raise LangError("gen-app expects code, got " + show(c))
            acc.add_code(c)
        return acc.code([c.ast for c in cs])

    # ---- the one thing code may reveal: that it is a constant, and which.
    # A constant mentions no variables, so hygiene and scoping are untouched.
    # What is lost: `3 and `(+ 1 2) can now be told apart.
    def const_of(c: Code) -> tuple[bool, Value]:
        a = c.ast
        if a is None or isinstance(a, (bool, int, float, str)):
            return True, a
        if isinstance(a, list) and len(a) == 2 and a[0] is QUOTE:
            return True, datum(a[1])
        if isinstance(a, Const):
            return True, a.v
        return False, None

    def make_proof(i: Value, a: Value, more: tuple[Value, ...], who: str) -> Proof:
        """(i a), (i a n), (i a lo hi) or (i a lo hi (list p ...)) -> a proof
        that i + k is in bounds for each vector of a, for lo <= k < hi:
        trusted if who is trust-index or a proof it came from is (42)."""
        vs = to_list(a) if isinstance(a, Pair) else [a]
        if not (isinstance(i, Code) and vs and all(isinstance(v, Code) for v in vs)):
            raise LangError(who + " expects code for an index and vectors")
        if len(more) > 3:
            raise LangError(who + ": too many arguments")
        lo, hi = (0, 1) if not more else (0, more[0]) if len(more) == 1 else more[:2]
        if not (
            isinstance(lo, int) and isinstance(hi, int) and not isinstance(lo, bool) and lo < hi
        ):
            raise LangError(f"{who}: offsets must be integers, lo < hi: {show(lo)} {show(hi)}")
        came = to_list(more[2]) if len(more) == 3 else []
        if not all(isinstance(q, Proof) for q in came):
            raise LangError(who + ": what it came from must be proofs")
        trusted = who == "trust-index" or any(q.trusted for q in came)
        return Proof(i, vs[0] if len(vs) == 1 else tuple(vs), lo, hi, trusted)

    @p("index-proof")
    def _index_proof(i: Value, a: Value, *more: Value) -> Proof:
        """(index-proof i a) -> a proof that code i is an index in bounds for
        code a. Privileged: only the standard library, whose loop or test
        guarantees it, may make one (28). (index-proof i (list a ...) n): i +
        k is in bounds for each vector, for 0 <= k < n (40); (index-proof i
        vs lo hi), for lo <= k < hi, and (index-proof i vs lo hi (list p
        ...)) for a lemma's proof derived from proofs p (42)."""
        return make_proof(i, a, more, "index-proof")

    @p("trust-index")
    def _trust_index(i: Value, a: Value, *more: Value) -> Proof:
        """(trust-index i vs [lo hi]) -> a proof, as index-proof makes, that
        nothing checks: the claim of whoever holds this capability, which
        main has and passes on (42). Debug builds check it (-DMSP_CHECK_PROOFS)."""
        return make_proof(i, a, more, "trust-index")

    def the_proof(p: Value, who: str) -> Proof:
        if not isinstance(p, Proof):
            raise LangError(f"{who} expects a proof, got " + show(p))
        return p

    @p("proof-lo")
    def _proof_lo(p: Value) -> int:
        """(proof-lo p) -> the least offset k p covers: i + k is in bounds (42)"""
        return the_proof(p, "proof-lo").lo

    @p("proof-hi")
    def _proof_hi(p: Value) -> int:
        """(proof-hi p) -> one past the greatest offset p covers (42)"""
        return the_proof(p, "proof-hi").hi

    @p("proof-vectors")
    def _proof_vectors(p: Value) -> Value:
        """(proof-vectors p) -> the list of vector code p is about (42)"""
        return from_list(list(the_proof(p, "proof-vectors").vectors()))

    @p("proof-trusted?")
    def _proof_trusted(p: Value) -> bool:
        """(proof-trusted? p) -> was p made with trust-index, or from such a proof? (42)"""
        return the_proof(p, "proof-trusted?").trusted

    @p("proof?")
    def _proofp(x: Value) -> bool:
        return isinstance(x, Proof)

    @p("proof-index")
    def _proof_index(p: Value) -> Code:
        """(proof-index p) -> the code for the index p is about"""
        return the_proof(p, "proof-index").i

    @p("proof-for?")
    def _proof_for(p: Value, a: Value) -> bool:
        """(proof-for? p a) -> is p a proof about vector code a, the same
        variable? (a proof about one vector says nothing about another)"""
        return (
            isinstance(p, Proof)
            and isinstance(a, Code)
            and isinstance(a.ast, GSym)
            and any(v.ast is a.ast for v in p.vectors())
        )

    @p("same-code?")
    def _same_code(a: Value, b: Value) -> bool:
        """(same-code? a b) -> are code a and b the same variable, or
        constants with the same value? What a lemma asks of two proofs'
        indexes before joining them (42)."""
        if not (isinstance(a, Code) and isinstance(b, Code)):
            raise LangError("same-code? expects code")
        if isinstance(a.ast, GSym):
            return a.ast is b.ast
        (ca, va), (cb, vb) = const_of(a), const_of(b)
        return ca and cb and type(va) is type(vb) and va == vb

    @p("unchecked-add")
    def _unchecked_add(a: Value, b: Value) -> Value:
        """(unchecked-add a b): + that C and compiled code emit without an
        overflow check, where the standard library knows the sum fits (36).
        Privileged. At stage 0 it is checked anyway."""
        return i64(a + b, "+")

    @p("unchecked-ref")
    def _unchecked_ref(v: Value, i: Value) -> Value:
        """(unchecked-ref v i): vector-ref that C emits without a bounds
        check. Privileged (28). Here, at stage 0, it is still checked."""
        return g[S("vector-ref")](v, i)

    @p("unchecked-set!")
    def _unchecked_set(v: Value, i: Value, x: Value) -> Value:
        """(unchecked-set! v i x): vector-set! that C emits without a bounds
        check. Privileged (42). Here, at stage 0, it is still checked."""
        return g[S("vector-set!")](v, i, x)

    @p("code-const?")
    def _code_constp(c: Value) -> bool:
        """(code-const? c) -> is c a literal or lifted constant?"""
        if not isinstance(c, Code):
            raise LangError("code-const? expects code, got " + show(c))
        return const_of(c)[0]

    @p("code-value")
    def _code_value(c: Value) -> Value:
        """(code-value c) -> the value of constant code c"""
        if not isinstance(c, Code):
            raise LangError("code-value expects code, got " + show(c))
        ok, v = const_of(c)
        if not ok:
            raise LangError("code-value: not a constant: " + clip(show(c), 60))
        return v

    @p(
        "code?"
    )  # the ONLY question you may ask about code: is this a code value at all?
    def _codep(v: Value) -> bool:
        return isinstance(v, Code)

    @p("try")
    def _try(thunk: Value) -> Pair:
        """(try thunk) -> (#t . result) or (#f . error-message)"""
        try:
            return Pair(True, I.apply(thunk, []))
        except (LangError, StageError) as ex:
            return Pair(False, f"{type(ex).__name__}: {ex}")
        except Exception as ex:  # noqa: BLE001  (from compiled code or a primitive)
            return Pair(False, f"LangError: {host_error(ex)}")

    @p("check")
    def _check(src: Value, file: Value = "check") -> Value:
        """(check "source" ["file"]) -> list of level-check errors (nil if it
        passes); a file name ending .ella reads the surface syntax (45)"""
        if not isinstance(src, str) or not isinstance(file, str):
            raise LangError("check: expected source and a file name, as strings")
        gtypes = dict(getattr(I, "gtypes", {})) or {name: UNK for name in g}
        ctx = I.ctx or I.program or I.program_ctx(os.path.join(I.file_dir, "check"))
        ctx = ctx.child()  # sees the module's names and splices, defines nothing in it
        ctx.own_file = file  # check's source is the program's own: it may not redefine
        forms = I.read_forms(src, file) if file.endswith(".ella") else parse(tokenize(src), file)
        return from_list(Checker(gtypes).check_forms(I.expand_forms(forms, ctx)))

    @p("compiled?")
    def _compiled(f: Value) -> bool:
        """(compiled? f) -> is f, at this moment, compiled code (65)? Here a
        function --compile made Python: what run returns, a definition"""
        code = getattr(f, "__code__", None)
        return hasattr(f, "msp_name") or (code is not None and code.co_filename == "<msp>")

    @p("compiling?")
    def _compilingp() -> bool:
        """(compiling?) -> was msp started with --compile?"""
        return I.compile_mode

    @p("time-per-call")
    def _time_per_call(thunk: Value) -> str:
        """(time-per-call thunk) -> wall-clock time of one call, as a string.
        Calls thunk in batches until a batch takes 0.1s; best of 3. How many
        calls that is depends on the clock, so afterwards the form's counter
        (35) stands where one call left it: what follows doesn't depend on
        the clock (32)."""
        n = 1
        I.apply(thunk, [])
        after = SERIAL.n
        while True:
            t0 = time.perf_counter()
            for _ in range(n):
                I.apply(thunk, [])
            dt = time.perf_counter() - t0
            if dt >= 0.1:
                break
            n *= 2 if dt > 0.01 else 10
        best = dt
        for _ in range(2):
            t0 = time.perf_counter()
            for _ in range(n):
                I.apply(thunk, [])
            best = min(best, time.perf_counter() - t0)
        SERIAL.n = after
        us = best / n * 1e6
        return f"{us:.3g} µs" if us < 1000 else f"{us / 1000:.3g} ms"

    # ---- offshoring: generated code as C (see CGen)
    @p("offshore")
    def _offshore(name: Value, c: Value) -> str:
        """(offshore 'name code) -> C source for code, a (fn (x ...) body),
        as a C function called name. Types are inferred. The source needs
        c-prelude before it (c-load and c-time add it)."""
        if not isinstance(c, Code):
            raise LangError("offshore expects code, got " + show(c))
        I.check_scope(c, "offshore")
        if c.fv:
            raise OffshoreError(
                "offshore needs closed code; free: " + ", ".join(v.name for v in c.fv)
            )
        ast = closed_ast(c)
        check_core(ast, kernel=True)
        gen = CGen(I, name)
        src, args, res = gen.function(canonical(ast)[0])
        I.c_sigs[gen.name] = (args, res)
        return src

    @p("kernel")
    def _kernel(name: Value, sig: Value, result: Value, c: Value) -> Record:
        """(kernel 'name '(type ...) 'type code) -> a c-kernel record: (fn (x
        ...) body) as an exported C function with these parameter and result
        types (i64 bool str (slice t) (struct name fields), and (inout t) for
        a parameter), its C source and header, and a memory report (27).
        Everything inside is inferred."""
        if not isinstance(c, Code):
            raise LangError("kernel expects code, got " + show(c))
        I.check_scope(c, "kernel")
        if c.fv:
            raise OffshoreError(
                "kernel needs closed code; free: " + ", ".join(v.name for v in c.fv)
            )
        ast = closed_ast(c)
        check_core(ast, kernel=True)
        gen = CGen(I, name, lines=True, modules=True)
        src, _, _ = gen.function(canonical(ast)[0], sig, result)
        header = gen.header([gen.proto])
        r = gen.rep
        report = from_list(
            [
                Pair(S("heap"), 0),
                Pair(
                    S("loops"),
                    from_list(
                        [from_list([S(lbl), *map(S, ts)]) for lbl, ts in r["loops"]]
                    ),
                ),
                Pair(S("while-loops"), r["while loops"]),
                Pair(
                    S("static-functions"),
                    from_list([S(f) for f in r["static functions"]]),
                ),
                Pair(S("structs-built"), r["structs built"]),
                Pair(S("bounds-checks"), r["bounds checks"]),
                Pair(S("unchecked"), r["unchecked"]),
                Pair(S("string-constants"), r["string constants"]),
            ]
        )
        # the code too, so c-emit can make one C unit of several kernels (38)
        return Record(
            S("c-kernel"), (S(gen.name), src, header, sig, result, report, c)
        )

    class MspStr(ctypes.Structure):
        _fields_ = [("p", ctypes.c_char_p), ("n", ctypes.c_int64)]

    ctypes_of = {
        "long": ctypes.c_int64,
        "bool": ctypes.c_bool,
        "char": ctypes.c_char,
        "str": MspStr,
        "int": ctypes.c_int,
        "cstr": ctypes.c_char_p,
    }  # the last two for hand-written C
    g[S("c-prelude")] = C_PRELUDE

    def c_build(src: str, shared: bool, head: str = "") -> str:
        """Compile C source with cc -O2; cached by content. head goes before
        the C prelude. -> output path"""
        if I.check_proofs:  # a debug build: proved indexes are checked too (42)
            head = "#define MSP_CHECK_PROOFS 1\n" + head
        return c_compile_text(head + C_PRELUDE + src, shared)

    def c_compile_text(src: str, shared: bool) -> str:
        """Compile C text src as it is with cc -O2; cached by content. -> its path"""
        if I.c_dir is None:
            I.c_dir = tempfile.mkdtemp(prefix="msp-c-")
            atexit.register(shutil.rmtree, I.c_dir, True)
        key = hashlib.sha1((src + str(shared)).encode()).hexdigest()[:16]
        out = os.path.join(I.c_dir, key + (".so" if shared else ""))
        if not os.path.exists(out):
            path = os.path.join(I.c_dir, key + ".c")
            with open(path, "w") as f:
                f.write(src)
            # -Bsymbolic: a call inside the library goes to its own function,
            # even one named as a libc function is (a kernel called div, 36)
            flags = ["-shared", "-fPIC", "-Wl,-Bsymbolic"] if shared else []
            flags += ["-I", I.file_dir]  # headers next to the program (39)
            r = subprocess.run(
                [
                    "cc",
                    "-O2",
                    "-std=c11",
                    "-D_POSIX_C_SOURCE=199309L",
                    "-Wall",
                    *flags,
                    "-o",
                    out,
                    path,
                    "-lm",  # floats (80)
                ],
                check=False,
                capture_output=True,
                text=True,
            )
            if r.returncode != 0:
                raise LangError("C compiler failed:\n" + r.stderr.strip())
        return out

    class KStr(ctypes.Structure):  # msp_str, read back by its length
        _fields_ = [("p", ctypes.c_void_p), ("n", ctypes.c_int64)]

    ktypes: dict[str, Any] = {}

    def kctype(t: Value, env: dict[Sym, Value] | None = None) -> Any:
        """The ctypes type for a kernel type given as data (27). env: the
        variants' layouts, for (variant name) inside one (37)."""
        if isinstance(t, Sym) and t.name in SIZED_CTYPES:  # i64 bool, sized (48)
            return SIZED_CTYPES[t.name]
        if t is S("str"):
            return KStr
        if t is S("cstr"):
            return ctypes.c_char_p
        key = flat(t)
        if key not in ktypes:
            if t.car is S("slice"):
                ktypes[key] = type(
                    "Slice",
                    (ctypes.Structure,),
                    {
                        "_fields_": [
                            ("p", ctypes.POINTER(kctype(t.cdr.car, env))),
                            ("n", ctypes.c_int64),
                        ]
                    },
                )
            elif t.car is S("struct"):
                fs = [
                    (c_name(f.car), kctype(f.cdr.car, env))
                    for f in to_list(t.cdr.cdr.car)
                ]
                ktypes[key] = type(
                    c_name(t.cdr.car), (ctypes.Structure,), {"_fields_": fs}
                )
            elif t.car is S("variant"):
                # a pointer to struct { int64_t tag; union { case ... } u; } (37)
                if not isinstance(t.cdr.cdr, Pair):
                    assert env is not None
                    return kctype(env[t.cdr.car], env)
                node: Any = type(c_name(t.cdr.car), (ctypes.Structure,), {})
                ktypes[key] = ctypes.POINTER(node)  # before its fields: they may point to it
                cases = [
                    (
                        c_name(c.car),
                        type(
                            c_name(c.car),
                            (ctypes.Structure,),
                            {
                                "_fields_": [
                                    (c_name(f.car), kctype(f.cdr.car, env))
                                    for f in to_list(c.cdr.car)
                                ]
                                or [("empty_", ctypes.c_char)]
                            },
                        ),
                    )
                    for c in to_list(t.cdr.cdr.car)
                ]
                union = type("u", (ctypes.Union,), {"_fields_": cases})
                node._fields_ = [("tag", ctypes.c_int64), ("u", union)]
            else:
                raise LangError(f"c-load: not a kernel type: {show(t)}")
        return ktypes[key]

    class KCall:
        """What one call of a kernel converts by: the variants' layouts, the
        C memory to keep alive, and which record each node came from, so a
        node the kernel returns comes back as the record it was (37)."""

        def __init__(self, env: dict[Sym, Value]) -> None:
            self.env = env
            self.keep: list[Any] = []
            self.came: dict[int, Record] = {}

    def to_c(x: Value, t: Value, k: KCall) -> Any:
        keep = k.keep
        if isinstance(t, Sym) and t.name in SIZED:  # what C would truncate (48)
            if type(x) is not int or not SIZED[t.name][1] <= x <= SIZED[t.name][2]:
                raise LangError(f"{show(x)} is out of {t.name} range")
            return x
        if t is S("cstr"):
            b = x.encode()
            keep.append(b)
            return b
        if t is S("str"):
            b = ctypes.create_string_buffer(
                x.encode() if isinstance(x, str) else bytes(x)
            )
            keep.append(b)
            return KStr(ctypes.cast(b, ctypes.c_void_p), len(b) - 1)
        if isinstance(t, Pair) and t.car is S("slice"):
            et = t.cdr.car
            items = vec(x, "a slice argument")
            arr = (kctype(et, k.env) * len(items))(*[to_c(v, et, k) for v in items])
            keep.append(arr)
            return kctype(t, k.env)(
                ctypes.cast(arr, ctypes.POINTER(kctype(et, k.env))), len(items)
            )
        if isinstance(t, Pair) and t.car is S("struct"):
            if not (isinstance(x, Record) and x.tag is t.cdr.car):
                raise LangError(f"expected a {t.cdr.car.name} record, got {show(x)}")
            fs = to_list(t.cdr.cdr.car)
            return kctype(t, k.env)(*[to_c(v, f.cdr.car, k) for v, f in zip(x.vals, fs)])
        if isinstance(t, Pair) and t.car is S("variant"):
            full = k.env[t.cdr.car]
            cases = to_list(full.cdr.cdr.car)
            i = next(
                (i for i, c in enumerate(cases) if isinstance(x, Record) and x.tag is c.car),
                None,
            )
            if i is None:
                raise LangError(f"expected a {t.cdr.car.name}, got {show(x)}")
            ptr = kctype(full, k.env)
            node = ptr._type_()
            node.tag = i
            fs = to_list(cases[i].cdr.car)
            body = getattr(node.u, c_name(cases[i].car))
            for v, f in zip(x.vals, fs):
                setattr(body, c_name(f.car), to_c(v, f.cdr.car, k))
            keep.append(node)
            k.came[ctypes.addressof(node)] = x
            return ptr(node)
        return x

    def from_c(v: Any, t: Value, k: KCall) -> Value:
        if t is S("cstr"):
            return v.decode() if v is not None else None
        if t is S("str"):
            return ctypes.string_at(v.p, v.n).decode()
        if isinstance(t, Pair) and t.car is S("slice"):
            return Vector(from_c(v.p[i], t.cdr.car, k) for i in range(v.n))
        if isinstance(t, Pair) and t.car is S("struct"):
            fs = to_list(t.cdr.cdr.car)
            return Record(
                t.cdr.car,
                tuple(from_c(getattr(v, c_name(f.car)), f.cdr.car, k) for f in fs),
            )
        if isinstance(t, Pair) and t.car is S("variant"):
            # A kernel can't build a node, so it returns one it was given
            return k.came[ctypes.addressof(v.contents)]
        if t is S("u64") and v > SIZED["u64"][2]:
            raise LangError(f"a u64 out of i64 range: {v}")
        return bool(v) if t is S("bool") else v

    def variants_in(t: Value, out: dict[Sym, Value]) -> dict[Sym, Value]:
        """Collect the layouts of the variants in type t, by name (37)."""
        if isinstance(t, Pair) and t.car is S("struct"):
            for f in to_list(t.cdr.cdr.car):
                variants_in(f.cdr.car, out)
        elif isinstance(t, Pair) and t.car is S("variant"):
            if isinstance(t.cdr.cdr, Pair) and t.cdr.car not in out:
                out[t.cdr.car] = t
                for c in to_list(t.cdr.cdr.car):
                    for f in to_list(c.cdr.car):
                        variants_in(f.cdr.car, out)
        elif isinstance(t, Pair):
            variants_in(t.cdr.car, out)
        return out

    # A loaded kernel's traps raise errors instead of stopping the process
    # (36): MSP_TRAP jumps back to a guard around the call, which returns
    # what trapped.
    TRAP_JUMP = (
        "#include <setjmp.h>\n"
        "static jmp_buf *msp_trap_to;\n"
        "static const char *msp_trap_what;\n"
        "#define MSP_TRAP(what) (msp_trap_what = (what), longjmp(*msp_trap_to, 1))\n"
    )

    def guard(proto: str) -> tuple[str, str]:
        """-> (name, C source) of a guard around the kernel with prototype
        proto: it returns NULL and the result through its first argument, or
        what trapped."""
        m = re.fullmatch(r"(.*?)\s*\b(\w+)\((.*)\)", proto.strip())
        if m is None:
            raise LangError(f"c-load: can't read the prototype {proto}")
        rtype, fname, params = m.groups()
        ps = [] if params.strip() in ("", "void") else params.split(",")
        args = ", ".join(re.findall(r"\w+", p)[-1] for p in ps)
        g = "msp_guard_" + fname
        return g, (
            f"const char *{g}({', '.join([f'{rtype} *msp_r', *(p.strip() for p in ps)])}) {{\n"
            "  jmp_buf msp_jb;\n"
            "  msp_trap_to = &msp_jb;\n"
            "  if (setjmp(msp_jb)) return msp_trap_what;\n"
            f"  *msp_r = {fname}({args});\n"
            "  return 0;\n"
            "}\n"
        )

    libc = ctypes.CDLL(None)

    def load_kernel(k: Record, check: bool = False) -> Prim:
        """(c-load kernel) -> a function calling it in C. A struct goes in
        as a record and comes back as one; an inout argument's new value is
        returned after the result: (result new ...). An (inout (slice t))
        is a copy of the vector the kernel may write (36). A trap raises an
        error, as stage 0 does."""
        name, src, header, sig, res = k.vals[:5]
        sig = to_list(sig)
        env: dict[Sym, Value] = {}
        for t in [*sig, res]:
            variants_in(t, env)
        gname, gsrc = guard(header.rstrip().splitlines()[-1].rstrip(";"))
        debug = "#define MSP_CHECK_PROOFS 1\n" if check else ""
        path = c_build(src + "\n" + gsrc, True, debug + TRAP_JUMP)
        if path not in I.c_libs:
            I.c_libs[path] = ctypes.CDLL(path)
        f = getattr(I.c_libs[path], gname)
        inout = [isinstance(t, Pair) and t.car is S("inout") for t in sig]
        base = [t.cdr.car if io else t for t, io in zip(sig, inout)]
        by_ptr = [  # a writable slice is passed by value: it points at the data
            io and not (isinstance(t, Pair) and t.car is S("slice"))
            for t, io in zip(base, inout)
        ]
        f.argtypes = [ctypes.POINTER(kctype(res, env))] + [
            ctypes.POINTER(kctype(t, env)) if p else kctype(t, env)
            for t, p in zip(base, by_ptr)
        ]
        f.restype = ctypes.c_char_p

        def call(*xs: Value) -> Value:
            if len(xs) != len(sig):
                raise LangError(f"arity: {name.name} wants {len(sig)} got {len(xs)}")
            k = KCall(env)
            cs: list[Any] = []
            cells: list[tuple[Any, Value]] = []
            into: list[tuple[int, Builder]] = []  # vector builders, written in place (49)
            for x, t, io, p in zip(xs, base, inout, by_ptr):
                if io and isinstance(x, Builder):
                    into.append((len(cells), x))
                    x = Vector(writable(x, "vector", name.name))
                c = to_c(x, t, k)
                if io:
                    cells.append((c, t))
                cs.append(ctypes.pointer(c) if p else c)
            out = kctype(res, env)()
            # A kernel may write through C's stdio (41): keep the two
            # streams in order around the call.
            I.out.flush()
            what = f(ctypes.byref(out), *cs)
            libc.fflush(None)
            if what is not None:
                raise LangError(f"{name.name}: {what.decode()}")
            r = from_c(out.value if isinstance(out, ctypes._SimpleCData) else out, res, k)
            news = [from_c(c, t, k) for c, t in cells]
            for i, b in into:  # the native runtime passes the builder's own memory (L7)
                b.data[:] = news[i].items
            return from_list([r, *news]) if cells else r

        return call

    @p("c-load")
    def _c_load(src: Value, name: Value = None, *sig: Value) -> Prim:
        """(c-load src 'name) -> a function calling the C function name in
        src, compiled with cc -O2. Its types come from offshore, or are given:
        (c-load src 'name '(long str) 'bool). (c-load kernel) loads a kernel;
        (c-load kernel 'check-proofs) a debug build of it, in which a false
        proof traps (42)."""
        if isinstance(src, Record) and src.tag is S("c-kernel"):
            if name not in (None, S("check-proofs")):
                raise LangError("c-load of a kernel takes only 'check-proofs")
            return load_kernel(src, name is S("check-proofs"))
        cname = c_name(name)
        if sig:
            args, res = [t.name for t in to_list(sig[0])], sig[1].name
        elif cname in I.c_sigs:
            args, res = I.c_sigs[cname]
        else:
            raise LangError(f"c-load: no types known for {cname}; give them")
        path = c_build(src, True)
        if path not in I.c_libs:
            I.c_libs[path] = ctypes.CDLL(path)
        f = getattr(I.c_libs[path], cname)
        f.argtypes = [ctypes_of[t] for t in args]
        f.restype = ctypes_of[res]

        def call(*xs: Value) -> Value:
            if len(xs) != len(args):
                raise LangError(f"arity: {cname} wants {len(args)} got {len(xs)}")
            cs = []
            for x, t in zip(xs, args):
                if t == "str":
                    b = x.encode()
                    cs.append(MspStr(b, len(b)))
                elif t in ("char", "cstr"):
                    cs.append(x.encode())
                else:
                    cs.append(x)
            r = f(*cs)
            return r.decode() if res == "char" else r

        return call

    @p("c-time")
    def _c_time(src: Value, setup: Value, call: Value) -> Pair:
        """(c-time src setup call) -> (result . time per call). Builds a
        program from src, the declarations in setup (make inputs volatile, so
        the C compiler can't specialise on them) and a main that runs the C
        expression call in a loop until it takes 0.1s; best of 3."""
        prog = (
            src
            + "\n#include <stdio.h>\n#include <time.h>\n"
            + setup
            + C_TIMER.replace("CALL", call)
        )
        r = subprocess.run(
            [c_build(prog, False)], capture_output=True, text=True, check=True
        )
        result, secs = r.stdout.split()
        ns = float(secs) * 1e9
        t = (
            f"{ns:.3g} ns"
            if ns < 1000
            else f"{ns / 1000:.3g} µs"
            if ns < 1e6
            else f"{ns / 1e6:.3g} ms"
        )
        return Pair(int(result), t)

    @p("read-file")
    def _read_file(path: Value) -> str:
        """(read-file path) -> the file's text; relative to the file being run"""
        with open(os.path.join(I.file_dir, path)) as f:
            return f.read()

    # ---- for the native evaluator (58), which hosted-exe builds: what
    # runtime/eb.c gives it, here too so that its source runs at stage 0
    @p("command-line")
    def _command_line() -> Value:
        """(command-line) -> the program's arguments: none at stage 0"""
        return None

    ticks = [0]

    @p("tick!")
    def _tick() -> None:
        """(tick!): count one; (ticks) -> how many so far"""
        ticks[0] += 1

    g[S("ticks")] = lambda: ticks[0]

    @p("clock-ns")
    def _clock_ns() -> int:
        """(clock-ns) -> a monotonic clock, in nanoseconds (63): what
        time-per-call reads natively"""
        return time.perf_counter_ns()

    @p("program-state")
    def _program_state() -> Value:
        """(program-state) -> the native program's own state, a vector
        builder (59): the native evaluator keeps its fresh names, scope and
        tables there. Stage 0 keeps them in Interp."""
        raise LangError("program-state is the hosted tier's: stage 0 has no program state")

    @p("steps")
    def _steps(thunk: Value) -> Pair:
        """(steps thunk) -> (result . number-of-evaluator-steps)"""
        before = I.steps
        r = I.apply(thunk, [])
        return Pair(r, I.steps - before)

    @p("allocs")
    def _allocs(thunk: Value) -> Value:
        """(allocs thunk) -> (result pairs closures code-values): what one call
        allocates. Pairs and closures are the object program's heap; msp's own
        environments are Python dicts and don't count. Closures made by code
        compiled with --compile are Python functions and don't count either."""
        made: dict[type[Pair | Closure | Code], int] = {Pair: 0, Closure: 0, Code: 0}
        inits: dict[type[Pair | Closure | Code], Callable[..., None]] = {
            cls: cls.__init__ for cls in made
        }

        def counting(cls: type[Pair | Closure | Code]) -> Callable[..., None]:
            orig = inits[cls]

            def init(self: object, *a: Any, **k: Any) -> None:
                made[cls] += 1
                orig(self, *a, **k)

            return init

        for cls in made:
            cls.__init__ = counting(cls)  # type: ignore[method-assign]
        try:
            r = I.apply(thunk, [])
        finally:
            for cls, init in inits.items():
                cls.__init__ = init  # type: ignore[method-assign]
        return from_list([r, made[Pair], made[Closure], made[Code]])

    @p("words")
    def _words(thunk: Value) -> Value:
        """(words thunk) -> (result . words allocated for vectors and map
        nodes): a vector of n is n words, a trie node one per slot and one
        for its bitmap (49). A vector builder's buffer is counted when it is
        frozen, as the n words it holds, and a slot a map builder adds to a
        node it owns as one word; a write in place allocates nothing."""
        n = [0]
        grown = GROWN[0]
        vinit, hinit = Vector.__init__, HNode.__init__

        def vcount(self: Vector, items: Any) -> None:
            vinit(self, items)
            n[0] += len(self.items)

        def hcount(self: HNode, bitmap: int, slots: tuple[Any, ...]) -> None:
            hinit(self, bitmap, slots)
            n[0] += len(slots) + 1

        Vector.__init__ = vcount  # type: ignore[method-assign]
        HNode.__init__ = hcount  # type: ignore[method-assign]
        try:
            r = I.apply(thunk, [])
        finally:
            Vector.__init__ = vinit  # type: ignore[method-assign]
            HNode.__init__ = hinit  # type: ignore[method-assign]
        return Pair(r, n[0] + GROWN[0] - grown)

    @p("live-peak")
    def _live_peak(thunk: Value) -> Value:
        """(live-peak thunk) -> (result allocated peak): the most pairs,
        closures and code values alive at once during one call, freed as
        soon as nothing refers to them: what an ideal collector would hold.
        Python's cycle collector is off meanwhile, so this is an upper bound."""
        st = {"live": 0, "peak": 0, "made": 0}
        saved = {cls: cls.__init__ for cls in TRACKED}

        def counting(orig: Callable[..., None]) -> Callable[..., None]:
            def init(self: object, *a: Any, **k: Any) -> None:
                st["made"] += 1
                st["live"] += 1
                st["peak"] = max(st["peak"], st["live"])
                orig(self, *a, **k)

            return init

        def dead(self: object) -> None:
            st["live"] -= 1

        gc.collect()
        gc.disable()
        for cls, init in saved.items():
            cls.__init__ = counting(init)  # type: ignore[method-assign]
            cls.__del__ = dead  # type: ignore[union-attr]
        try:
            r = I.apply(thunk, [])
        finally:
            for cls, init in saved.items():
                cls.__init__ = init  # type: ignore[method-assign]
                del cls.__del__  # type: ignore[union-attr]
            gc.enable()
        return from_list([r, st["made"], st["peak"]])

    @p("heap-objects")
    def _heap_objects(v: Value) -> int:
        """(heap-objects v) -> how many objects of the stage-0 heap v reaches
        (pairs, closures, code values, maps and their nodes, as 21's tools
        count them): what copying v out of an arena would copy (34)."""
        return len(region_reach(v, None))

    @p("regions")
    def _regions(thunk: Value, threshold: Value, doubling: Value) -> Value:
        """(regions thunk threshold doubling) -> (result allocated peak
        copied collections escapes): simulate collecting at returns. Each
        closure call opens a region of the pairs, closures and code values it
        allocates. On return, if the region holds more than `threshold`
        objects (and, with `doubling`, at least twice what its callees
        already copied into it), only what the result reaches inside the
        region is kept and passed to the caller: a Cheney copy that stops at
        older objects. Sound only because stage 0 never writes to an older
        object; `escapes` counts dropped objects the result or the globals
        still reach afterwards, which would refute that. threshold #f never
        collects. Interpreted closures only: under --compile, compiled code
        doesn't call through the interpreter."""
        stack: list[list[object]] = [[]]
        surv = [0]
        st = {"made": 0, "total": 0, "peak": 0, "copied": 0, "colls": 0}
        dropped: list[object] = []
        saved = {cls: cls.__init__ for cls in TRACKED}

        def counting(orig: Callable[..., None]) -> Callable[..., None]:
            def init(self: object, *a: Any, **k: Any) -> None:
                orig(self, *a, **k)
                st["made"] += 1
                st["total"] += 1
                st["peak"] = max(st["peak"], st["total"])
                stack[-1].append(self)

            return init

        apply = I.apply

        def region_apply(f: Value, args: list[Value]) -> Value:
            if not isinstance(f, Closure):
                return apply(f, args)
            stack.append([])
            surv.append(0)
            r = None
            try:
                r = apply(f, args)
            finally:
                reg, sv = stack.pop(), surv.pop()
                if (
                    threshold is not False
                    and len(reg) > threshold
                    and (doubling is False or len(reg) >= 2 * sv)
                ):
                    keep = region_reach(r, {id(o) for o in reg})
                    kept = {id(o) for o in keep}
                    dropped.extend(o for o in reg if id(o) not in kept)
                    st["colls"] += 1
                    st["copied"] += len(keep)
                    st["total"] -= len(reg) - len(keep)
                    stack[-1].extend(keep)
                    surv[-1] += len(keep)
                else:
                    stack[-1].extend(reg)
                    surv[-1] += sv
            return r

        for cls, init in saved.items():
            cls.__init__ = counting(init)  # type: ignore[method-assign]
        prev = I.__dict__.get("apply")  # the evaluator in eb's (52), if it is installed
        I.apply = region_apply  # type: ignore[method-assign]  # an instance attribute, over the method
        try:
            r = region_apply(thunk, [])
        finally:
            if prev is None:
                del I.apply
            else:
                I.apply = prev  # type: ignore[method-assign]
            for cls, init in saved.items():
                cls.__init__ = init  # type: ignore[method-assign]
        gone = {id(o) for o in dropped}  # `dropped` keeps the ids unique
        escapes = sum(id(o) in gone for o in region_reach([r, I.glob], None))
        return from_list(
            [r, st["made"], st["peak"], st["copied"], st["colls"], escapes]
        )

    @p("trace-regions")
    def _trace_regions(thunk: Value, threshold: Value, tail: Value) -> Value:
        """(trace-regions thunk threshold tail) -> (result allocated peak
        copied return-collections tail-collections use-after-free). Records
        one call's closure calls, allocations and returns, then replays the
        trace collecting at returns (with the doubling rule) and, with
        `tail`, at tail calls too: the region of a call that ends in a tail
        call keeps only what the callee and its arguments reach, and the
        callee goes on in it. tail 'tenure also tenures what survives a
        collection at a tail call (34; see replay_trace). Replaying afterwards is exact because stage 0
        is immutable: an object's references are fixed when it is made.
        use-after-free counts objects made after an object they refer to was
        dropped. Interpreted closures only, as for regions."""
        events, tails, r = record_trace(I, thunk)
        st = replay_trace(
            events, tails, threshold, tail is not False, tail is S("tenure")
        )
        return from_list(
            [
                r,
                st["made"],
                st["peak"],
                st["copied"],
                st["colls"],
                st["tcolls"],
                st["uaf"],
            ]
        )

    @p("dump-trace")
    def _dump_trace(thunk: Value) -> Value:
        """(dump-trace thunk) -> (path result allocated calls tail-calls):
        record one call as trace-regions does and write the trace to a
        temporary file, for a runtime written in C to replay. Objects are
        numbered in allocation order. One line per event:
          a ID FIELDS K C1..CK   an object with FIELDS words, the first K
                                 pointing to objects C1..CK
          e TAIL K R1..RK        a closure call; R: the closure and its args
          r ID                   a return; ID -1 when the result is no object
        Objects made before the call are static (never collected) and appear
        as non-pointer words, like integers. So do references from an object
        to a later one: the closures of a letrec, which a native runtime
        allocates together."""
        events, tails, r = record_trace(I, thunk)
        num: dict[int, int] = {}
        lines: list[str] = []
        allocs, calls = 0, 0
        for e in events:
            if e[0] == "alloc":
                o = e[1]
                kids = [num[id(c)] for c in tracked_children(o) if id(c) in num]
                extra = max(0, 2 - len(kids)) if isinstance(o, Pair) else 1
                num[id(o)] = allocs
                lines.append(
                    f"a {allocs} {len(kids) + extra} {len(kids)} "
                    + " ".join(map(str, kids))
                )
                allocs += 1
            elif e[0] == "enter":
                roots = [num[id(x)] for x in e[2] if id(x) in num]
                lines.append(
                    f"e {int(e[1] in tails)} {len(roots)} " + " ".join(map(str, roots))
                )
                calls += 1
            else:
                lines.append(f"r {num.get(id(e[2]), -1)}")
        if I.c_dir is None:
            I.c_dir = tempfile.mkdtemp(prefix="msp-c-")
            atexit.register(shutil.rmtree, I.c_dir, True)
        fd, path = tempfile.mkstemp(suffix=".trace", dir=I.c_dir)
        with os.fdopen(fd, "w") as f:
            f.write(f"trace {allocs} {len(lines)}\n" + "\n".join(lines) + "\n")
        return from_list([path, r, allocs, calls, len(tails)])

    @p("c-run")
    def _c_run(path: Value, *args: Value) -> str:
        """(c-run "file.c" arg ...) -> what the C program prints: compile a C
        file (relative to the file being run) with cc -O2 and run it."""
        with open(os.path.join(I.file_dir, path)) as f:
            exe = c_build(f.read(), False)
        r = subprocess.run(
            [exe, *[a if isinstance(a, str) else show(a) for a in args]],
            capture_output=True,
            text=True,
            check=False,
        )
        if r.returncode != 0:
            raise LangError(f"{path} failed:\n{r.stderr.strip()}")
        return r.stdout.rstrip("\n")

    # ---- C files and C programs (29). A header's structs depend on the C
    # dialect (glibc hides tm_gmtoff under -std=c11), so c-import reads
    # headers with the same flags c-exe builds with.
    c_std = "-std=gnu11"

    C_INTS = {
        **dict.fromkeys(["int", "signed int", "signed", "int32_t"], "i32"),
        **dict.fromkeys(["unsigned int", "unsigned", "uint32_t"], "u32"),
        **dict.fromkeys(["short", "short int", "signed short", "int16_t"], "i16"),
        **dict.fromkeys(["unsigned short", "unsigned short int", "uint16_t"], "u16"),
        **dict.fromkeys(["signed char", "char", "int8_t"], "i8"),  # char is signed here
        **dict.fromkeys(["unsigned char", "uint8_t"], "u8"),
        **dict.fromkeys(
            ["long", "long int", "long long", "signed long", "ssize_t", "int64_t", "time_t"],
            "i64",
        ),
        **dict.fromkeys(
            ["unsigned long", "unsigned long int", "unsigned long long", "size_t", "uint64_t"],
            "u64",
        ),
    }

    def c_field(qt: str) -> Value:
        """A C field type, as clang spells it, as data."""
        qt = re.sub(r"\s+", " ", qt.strip())
        m = re.fullmatch(r"(.*?) ?\[(\d+)\]", qt)
        if m:
            elt = (
                S("char")
                if m.group(1) in ("char", "const char")
                else c_field(m.group(1))
            )
            return from_list([S("array"), elt, int(m.group(2))])
        if qt in C_INTS:  # each C integer type as the sized one it is (48)
            return S(C_INTS[qt])
        if qt in ("_Bool", "bool"):
            return S("bool")
        if qt.startswith("enum "):  # an enum is an int in C (39)
            return S("i32")
        if qt in ("const char *", "char *"):
            return S("cstr")
        if qt.startswith("struct "):
            return from_list([S("struct-ref"), S(qt[7:])])
        return from_list([S("c"), qt])

    def enum_constants(n: dict[str, Any]) -> Value:
        """((NAME value) ...) of an EnumDecl: a constant without an
        initialiser is the one before it plus 1."""
        out, v = [], -1
        for c in n.get("inner", []):
            if c["kind"] != "EnumConstantDecl":
                continue
            vals = [x.get("value") for x in c.get("inner", []) if x.get("value") is not None]
            v = int(vals[0]) if vals else v + 1
            out.append(from_list([S(c["name"]), v]))
        return from_list(out)

    def owned_tag(n: Any) -> str | None:
        """The id of the declaration a typedef names, if it names one."""
        if isinstance(n, dict):
            for k in ("ownedTagDecl", "decl"):
                if isinstance(n.get(k), dict) and "id" in n[k]:
                    return str(n[k]["id"])
            for x in n.get("inner", []):
                r = owned_tag(x)
                if r is not None:
                    return r
        return None

    @p("c-import")
    def _c_import(header: Value, *names: Value) -> Value:
        """(c-import "time.h" 'tm ...) -> what a C header declares under these
        names, read with clang's AST:
          a struct       (struct tm ((tm_sec i32) ...) "time.h"). Field types:
                         i32 i64 bool cstr (array t n) (struct-ref name) (c "type")
          an enum        (enum name ((NAME value) ...) "h"), by its tag or a
                         typedef's name (39)
          a function     a C function value, from its prototype (39): called
                         through ctypes at stage 0, and in C in a kernel.
        A header next to the program is read from there, and included by its
        path."""
        local = os.path.exists(os.path.join(I.file_dir, header))
        try:
            r = subprocess.run(
                [
                    "clang",
                    "-x",
                    "c",
                    c_std,
                    "-fsyntax-only",
                    "-I",
                    I.file_dir,
                    "-Xclang",
                    "-ast-dump=json",
                    "-",
                ],
                input=(f'#include "{header}"\n' if local else f"#include <{header}>\n"),
                capture_output=True,
                text=True,
                check=False,
            )
        except FileNotFoundError:
            raise LangError("c-import needs clang") from None
        if r.returncode != 0:
            raise LangError(
                f"c-import: clang failed on {header}:\n{r.stderr.strip()[:300]}"
            )
        wanted = {x.name for x in names}
        found: dict[str, Value] = {}
        decls = json.loads(r.stdout).get("inner", [])
        enums = {str(n["id"]): n for n in decls if n.get("kind") == "EnumDecl"}
        for n in decls:
            kind, name = n.get("kind"), n.get("name")
            if name not in wanted:
                continue
            if (
                kind == "RecordDecl"
                and n.get("tagUsed") == "struct"
                and n.get("completeDefinition")
            ):
                fs = [
                    from_list(
                        [
                            S(f["name"]),
                            c_field(
                                f["type"].get(
                                    "desugaredQualType", f["type"]["qualType"]
                                )
                            ),
                        ]
                    )
                    for f in n.get("inner", [])
                    if f["kind"] == "FieldDecl"
                ]
                found[name] = from_list([S("struct"), S(name), from_list(fs), header])
            elif kind == "EnumDecl" and n.get("inner"):
                found[name] = from_list([S("enum"), S(name), enum_constants(n), header])
            elif kind == "TypedefDecl" and owned_tag(n) in enums:
                e = enums[owned_tag(n) or ""]
                found[name] = from_list([S("enum"), S(name), enum_constants(e), header])
            elif kind == "FunctionDecl" and name not in found:
                qt = n["type"]["qualType"]
                params = [
                    c_field(p["type"].get("desugaredQualType", p["type"]["qualType"]))
                    for p in n.get("inner", [])
                    if p["kind"] == "ParmVarDecl"
                ]
                if qt.endswith("...)"):
                    raise LangError(f"c-import: {name} takes varargs, which a kernel can't pass")
                found[name] = CFunction(name, params, c_field(qt[: qt.index("(")]), header)
        missing = [x.name for x in names if x.name not in found]
        if missing:
            raise LangError(f"c-import: nothing named {', '.join(missing)} in {header}")
        return from_list([found[x.name] for x in names])

    @p("c-emit")
    def _c_emit(path: Value, kernels: Value) -> Value:
        """(c-emit "dir/name" (list k ...)) -> (list "name.h" "name.c"): write the
        kernels as a C header and source a C program can build with, relative
        to the file being run: one C unit, holding each function the kernels
        reach once for each set of types it is used at (38)."""
        base = os.path.join(I.file_dir, path)
        os.makedirs(os.path.dirname(base) or ".", exist_ok=True)
        name = os.path.basename(base)
        guard = "MSP_" + re.sub(r"\W", "_", name).upper() + "_H"
        ks = [k for k in to_list(kernels)]
        if not all(isinstance(k, Record) and k.tag is S("c-kernel") for k in ks):
            raise LangError("c-emit expects a list of kernels")
        # the kernels made from code are one C unit: what they share is in
        # it once (38); others (c-printer's) are text, added as they are
        coded = [k for k in ks if len(k.vals) > 6]
        texts = [k for k in ks if len(k.vals) <= 6]
        unit_h, unit_c = "", ""
        if coded:
            gen = CGen(I, S(name), lines=True, modules=True)
            unit_h, unit_c = gen.units(
                [
                    (k.vals[0], canonical(closed_ast(k.vals[6]))[0], k.vals[3], k.vals[4])
                    for k in coded
                ]
            )
        h = "\n".join(
            [
                f"#ifndef {guard}",
                f"#define {guard}",
                C_PRELUDE,
                *([unit_h] if coded else []),
                *(k.vals[2] for k in texts),
                f"#endif /* {guard} */",
                "",
            ]
        )
        c = "\n".join(
            [f'#include "{name}.h"', "", *([unit_c] if coded else []), *(k.vals[1] for k in texts)]
        )

        for ext, text in ((".h", h), (".c", c)):
            # whole or not at all: another run may be compiling the last one
            tmp = f"{base}{ext}.{os.getpid()}.tmp"
            with open(tmp, "w") as f:
                f.write(text)
            os.replace(tmp, base + ext)
        return from_list([name + ".h", name + ".c"])

    @p("eb-build")
    def _eb_build(path: Value) -> Value:
        """(eb-build "dir/name") -> (list "name.h" "name.c"): the program's
        kernels as one C unit (38), what `ellabella2 build file` writes once
        the file has run (41). Its kernels are the c-kernel values its own
        top-level definitions hold, in order: those it exports, if it has an
        export form, else all of them. Every function they reach is static,
        so the .c exports exactly these."""
        ctx = I.program
        if ctx is None:
            raise LangError("eb-build: no program is running")
        names = ctx.exports if ctx.exports is not None else list(ctx.own)
        ks = []
        for n in names:
            stage, q = ctx.own.get(n, (None, None))
            v = I.glob.get(q) if stage == 0 and q is not None else None
            if isinstance(v, Record) and v.tag is S("c-kernel"):
                ks.append(v)
        if not ks:
            raise LangError("eb-build: the program defines no kernels")
        return _c_emit(path, from_list(ks))

    @p("c-exe")
    def _c_exe(files: Value, flags: Value = None) -> str:
        """(c-exe (list "a.c" ...) [(list "-DX" ...)]) -> an executable built
        from C files with cc -g -O0 and flags (79: a debug build,
        -DMSP_CHECK_PROOFS -fsanitize=address), in the directory of the file
        being run, so that #line paths resolve for a debugger. Cached in a
        temporary directory."""
        extra = to_list(flags)
        if not all(isinstance(x, str) for x in extra):
            raise LangError("c-exe: flags are a list of strings")
        if I.c_dir is None:
            I.c_dir = tempfile.mkdtemp(prefix="msp-c-")
            atexit.register(shutil.rmtree, I.c_dir, True)
        paths = [os.path.join(I.file_dir, f) for f in to_list(files)]
        h = hashlib.sha1()
        for p in paths:
            with open(p, "rb") as f:
                h.update(f.read())
        for x in extra:
            h.update(b"\0" + x.encode())
        key = h.hexdigest()[:16]
        exe = os.path.join(I.c_dir, key + ".exe")
        if not os.path.exists(exe):
            r = subprocess.run(
                ["cc", "-g", "-O0", c_std, "-Wall", "-I.", *extra, "-o", exe, *to_list(files)],
                cwd=I.file_dir,
                capture_output=True,
                text=True,
                check=False,
            )
            if r.returncode != 0:
                raise LangError("C compiler failed:\n" + r.stderr.strip())
        return exe

    @p("c-compile")
    def _c_compile(src: Value, shared: Value = False) -> str | bool:
        """(c-compile src [shared]) -> the program (or library) cc -O2 builds
        from C text src, as it is (62): what the native hosted tier builds
        programs with. (c-compile src 'probe) -> the library's path if it is
        built already, else #f, building nothing (65)"""
        if not isinstance(src, str):
            raise LangError("c-compile: expected C source, as a string")
        if shared == S("probe"):
            key = hashlib.sha1((src + "True").encode()).hexdigest()[:16]
            out = os.path.join(I.c_dir, key + ".so") if I.c_dir else ""
            return out if out and os.path.exists(out) else False
        return c_compile_text(src, truthy(shared))

    def native_runtime(name: str) -> Prim:
        def f(*_: Value) -> Value:
            raise LangError(f"{name} is the native runtime's: stage 0 loads hosted units with ctypes")
        return f

    # what native.eb's hosted-load (62) and c-load (64) call: runtime/eb.c's,
    # here so that its source runs at stage 0, as program-state is
    for name in ("c-hosted-run", "c-hosted-call", "c-hosted-stats", "c-call", "c-write",
                 "trace-floor!", "trace-mark", "trace-id", "trace-reach", "heap-reach",
                 "object-words", "c-temp-path", "builder-arena", "builder-arena!",
                 "c-image-dump", "c-image-load", "c-fork-join", "content-digest",  # and 66's
                 "map-words",  # and 67's
                 "host-fn?"):  # and 68's
        g[S(name)] = native_runtime(name)

    @p("c-exec")
    def _c_exec(exe: Value, args: Value = None) -> str:
        """(c-exec exe [args]) -> what it prints. It runs in the directory of the
        file being run, so a relative path means what read-file takes it to"""
        argv = to_list(args)
        if not isinstance(exe, str) or not all(isinstance(a, str) for a in argv):
            raise LangError("c-exec: expected a program's path, and a list of arguments")
        r = subprocess.run([exe, *argv], capture_output=True, text=True, check=False, cwd=I.file_dir)
        if r.returncode != 0:
            raise LangError(f"the program failed ({r.returncode}):\n{r.stderr.strip()}")
        return r.stdout.rstrip("\n")

    @p("c-debug")
    def _c_debug(exe: Value, fn: Value, steps: Value) -> Value:
        """(c-debug exe 'function n) -> ((file line text) ...): break at
        function in gdb (or lldb), then step n lines with next. Each stop is
        where the debugger says the program is, and the source line it shows."""
        stops = []
        if shutil.which("gdb"):
            cmd = ["gdb", "-batch", "-nx", "-ex", f"break {c_name(fn)}", "-ex", "run"]
            cmd += [x for _ in range(steps) for x in ("-ex", "next")]
            r = subprocess.run(
                [*cmd, exe],
                capture_output=True,
                text=True,
                cwd=I.file_dir,
                check=False,
                timeout=120,
            )
            # gdb prints the stop as "LINE\tTEXT" after a "Breakpoint 1, f (...) at FILE:LINE" line
            file = None
            for line in r.stdout.splitlines():
                m = re.search(r" at (\S+):(\d+)$", line)
                if m:
                    file = os.path.basename(m.group(1))
                    continue
                m = re.match(r"(\d+)\t(.*)$", line)
                if m and file:
                    stops.append(from_list([file, int(m.group(1)), m.group(2).strip()]))
        elif shutil.which("lldb"):
            cmd = ["lldb", "-b", "-o", f"b {c_name(fn)}", "-o", "run"]
            cmd += [x for _ in range(steps) for x in ("-o", "next")]
            r = subprocess.run(
                [*cmd, exe],
                capture_output=True,
                text=True,
                cwd=I.file_dir,
                check=False,
                timeout=120,
            )
            for line in r.stdout.splitlines():
                m = re.search(r"frame #0: .* at (\S+?):(\d+)", line)
                if m:
                    stops.append(
                        from_list([os.path.basename(m.group(1)), int(m.group(2)), ""])
                    )
        else:
            raise LangError("c-debug needs gdb or lldb")
        return from_list(stops)

    @p("code-report")
    def _code_report(c: Value) -> Value:
        """(code-report c) -> what generated code will allocate, read off its
        syntax (a privileged read, like offshore's). See code_report."""
        if not isinstance(c, Code):
            raise LangError("code-report expects code, got " + show(c))
        return code_report(closed_ast(c))

    @p("code-authority")
    def _code_authority(c: Value) -> Value:
        """(code-authority c) -> ((effects name ...) (names name ...) (persisted . n)):
        everything code c can reach besides its own variables (26). Names are
        module-level bindings and primitives, resolved when c was built;
        effects are those of them in the root capability; persisted counts
        the values carried in from the generator, closures included, which
        bring what they themselves can reach."""
        if not isinstance(c, Code):
            raise LangError("code-authority expects code, got " + show(c))
        names, persisted = set(), [0]

        def walk(a: Ast) -> None:
            if isinstance(a, GSym):
                return
            if isinstance(a, Sym):
                if a not in CORE_KEYWORDS:
                    names.add(a)
            elif isinstance(a, Const):
                persisted[0] += 1
            elif isinstance(a, Slot):
                walk(a.ast)
            elif isinstance(a, list) and a and a[0] is not QUOTE:
                for x in a:
                    walk(x)

        walk(closed_ast(c))
        effects = sorted((n for n in names if n in EFFECTS), key=lambda n: n.name)
        others = sorted((n for n in names if n not in EFFECTS), key=lambda n: n.name)
        return from_list(
            [
                from_list([S("effects"), *effects]),
                from_list([S("names"), *others]),
                Pair(S("persisted"), persisted[0]),
            ]
        )

    @p("%quiet")
    def _quiet(on: Value) -> None:
        """(%quiet #t) ... (%quiet #f): around a loaded file's forms, so they
        print nothing (see expand's load)"""
        I.quiet += 1 if on else -1

    # ---- builders (31). Under (with-builder 'eval ...) brackets erase: the
    # code primitives compute values instead (the unstaged program). Under
    # 'datum they build s-expressions. Under the default, with --erase-check,
    # what they make remembers how to erase it.
    I.const_of, I.equal = const_of, equal

    def builders(name: str, ev_fn: Prim, datum_fn: Prim | None = None) -> None:
        code_fn = g[S(name)]

        def f(*args: Value) -> Value:
            b = I.builder
            if (
                b == "eval"
            ):  # code made earlier, held in data (19's prims), is erased too
                return ev_fn(*[I.erased_deep(a) for a in args])
            if b == "datum":
                if datum_fn is None:
                    raise LangError(f"{name}: the datum builder has no meaning for it")
                return datum_fn(*args)
            c = code_fn(*args)
            if I.erase_check is not None and isinstance(c, Code) and c.erase is None:
                c.erase = (ev_fn, args)
            return c

        f.__doc__ = code_fn.__doc__
        g[S(name)] = f

    def first_true(clauses: Value) -> Value:
        for c in to_list(clauses):
            if c.car is ELSE or truthy(c.car):
                return c.cdr
        return None

    def seq(vs: Value, op: str) -> Value:
        v = op == "and"
        for v in to_list(vs):
            if (op == "and") != truthy(v):
                return v
        return v

    def eval_fn(spec: Value, f: Value) -> Prim:
        def fn(*xs: Value) -> Value:
            return I.erased(I.apply(f, [from_list(list(xs))]))

        fn.msp_name = "gen-fn"  # type: ignore[attr-defined]
        return fn

    def eval_g(gen: Value, key: Value) -> Value:
        return I.erased(I.apply(gen, [key]))

    builders("genlet", lambda v, locus=None: v, lambda d, locus=None: d)
    builders("with-locus", lambda f: I.erased(I.apply(f, [Locus(rec=False)])))
    builders("with-locus-rec", lambda f: I.erased(I.apply(f, [Locus(rec=True)])))
    mk_code = g[S("mkgenlet")]

    def mkgenlet(locus: Value) -> Prim:
        if I.builder == "eval":
            return eval_g
        code_g = mk_code(locus)

        def gl(gen: Value, key: Value) -> Value:
            if I.builder == "eval":
                return eval_g(gen, key)
            c = code_g(gen, key)
            if I.erase_check is not None:
                c.erase = (eval_g, (gen, key))
            return c

        return gl

    g[S("mkgenlet")] = mkgenlet
    builders(
        "lift",
        lambda v: v,
        lambda v: (
            v
            if v is None or isinstance(v, (bool, int, float, str))
            else from_list([QUOTE, v])
        ),
    )
    builders("gen-cond", first_true)
    builders("gen-do", lambda vs: to_list(vs)[-1])
    builders("gen-and", lambda vs: seq(vs, "and"))
    builders("gen-or", lambda vs: seq(vs, "or"))
    builders("gen-fn", eval_fn)
    builders("gen-let", lambda name, rhs, f: I.erased(I.apply(f, [rhs])))
    builders(
        "gen-app",
        lambda f, args: I.apply(f, to_list(args)),
        lambda f, args: Pair(f, args),
    )
    builders("code-const?", lambda v: False, lambda v: False)
    builders("code?", lambda v: False, lambda v: False)
    # 28's proofs, erased: about the index and the vector themselves
    def erased_proof(trust: bool) -> Prim:
        def make(i: Value, a: Value, *more: Value) -> Proof:
            vs = to_list(a) if isinstance(a, Pair) else [a]
            lo, hi = (0, 1) if not more else (0, more[0]) if len(more) == 1 else more[:2]
            came = to_list(more[2]) if len(more) == 3 else []
            trusted = trust or any(isinstance(q, Proof) and q.trusted for q in came)
            return Proof(i, vs[0] if len(vs) == 1 else tuple(vs), lo, hi, trusted)

        return make

    builders("index-proof", erased_proof(False))
    builders("trust-index", erased_proof(True))
    builders("same-code?", lambda a, b: type(a) is type(b) and a == b)
    builders(
        "proof-for?", lambda p, a: isinstance(p, Proof) and any(v is a for v in p.vectors())
    )

    @p("with-builder")
    def _with_builder(b: Value, thunk: Value) -> Value:
        """(with-builder 'eval thunk) or (with-builder 'datum thunk) -> what
        thunk returns when brackets build with that builder (31): 'eval erases
        them, giving the unstaged program's value; 'datum builds data, an
        s-expression. 'code is the default. Code values stay opaque: what a
        builder reads is a generator you run yourself."""
        if not (isinstance(b, Sym) and b.name in ("code", "eval", "datum")):
            raise LangError(
                "with-builder: expected 'code, 'eval or 'datum, got " + show(b)
            )
        saved, I.builder = I.builder, b.name
        try:
            v = I.apply(thunk, [])
            return under_eval(I.erased(v)) if b.name == "eval" else v
        finally:
            I.builder = saved

    def under_eval(v: Value) -> Value:
        """An erased function, as a value outside with-builder: a call to it
        still runs under the eval builder (its body may hold escapes)."""
        if not callable(v):
            return v

        def fn(*xs: Value) -> Value:
            saved, I.builder = I.builder, "eval"
            try:
                return under_eval(I.erased(I.apply(v, list(xs))))
            finally:
                I.builder = saved

        fn.msp_name = getattr(v, "msp_name", "erased")  # type: ignore[attr-defined]
        return fn

    # ---- images (32)
    @p("image-info")
    def _image_info(v: Value) -> Value:
        """(image-info v) -> what an image of v holds, as an association
        list: objects copied, bytes, and the references that leave it
        (symbols, module-level names, primitives) and generated names."""
        sc = image_scan(I, v)
        size = len(image_dumps(I, v))
        return from_list(
            [
                Pair(S(k), x)
                for k, x in (
                    ("objects", sc["objects"]),
                    ("bytes", size),
                    ("symbols", len(sc["symbols"])),
                    ("module-names", len(sc["names"])),
                    ("primitives", len(sc["primitives"])),
                    ("generated-names", len(sc["gens"])),
                )
            ]
        )

    @p("content-hash")
    def _content_hash(v: Value) -> str:
        """(content-hash v) -> a hash of v's content, as the generation cache
        computes it: code by its Core, up to the names of its binders."""
        flags: set[str] = set()
        c = I.value_canon(v, set(), flags)
        if flags:
            raise LangError(f"content-hash: {show(v)} has no content to hash")
        return hashlib.blake2b(repr(c).encode(), digest_size=6).hexdigest()

    @p("image-save")
    def _image_save(v: Value, path: Value) -> int:
        """(image-save v "dir/name.img") -> the number of bytes written: v as
        an image, relative to the file being run."""
        data = image_dumps(I, v)
        full = os.path.join(I.file_dir, path)
        os.makedirs(os.path.dirname(full) or ".", exist_ok=True)
        with open(full, "wb") as f:
            f.write(data)
        return len(data)

    @p("image-load")
    def _image_load(path: Value) -> Value:
        """(image-load "dir/name.img") -> the value saved there. Its generated
        names are made anew, so it can't capture a name of this process."""
        with open(os.path.join(I.file_dir, path), "rb") as f:
            return image_loads(I, f.read())

    # ---- fork-join (33)
    @p("par-map")
    def _par_map(f: Value, xs: Value, workers: Value = None) -> Value:
        """(par-map f xs [workers]) -> (map f xs), computed by worker
        processes, each over a run of xs, joined in order. Item i is numbered
        under (the number the call takes, i) (35), so the result is the same,
        generated names included, for any number of workers. A task has no
        effects."""
        items = to_list(xs)
        w = min(
            len(items), int(workers) if workers is not None else os.cpu_count() or 1
        )
        place = next(SERIAL)

        def task(i: int, x: Value) -> Value:
            with SERIAL.within((*place, i)):
                return I.apply(f, [x])

        if w <= 1:
            return from_list([task(i, x) for i, x in enumerate(items)])
        size, extra = divmod(len(items), w)
        chunks, at = [], 0
        for i in range(w):
            n = size + (i < extra)
            chunks.append(list(enumerate(items[at : at + n], at)))
            at += n
        sys.stdout.flush()
        sys.stderr.flush()
        tmp = tempfile.mkdtemp(prefix="msp-par-")
        jobs = []
        try:
            for i, chunk in enumerate(chunks):
                path = os.path.join(tmp, f"{i}.img")
                with (
                    warnings.catch_warnings()
                ):  # fork in a threaded process: the child runs only this thread
                    warnings.simplefilter("ignore", DeprecationWarning)
                    pid = os.fork()
                if pid == 0:  # the worker: whatever happens, it ends here
                    try:
                        try:
                            for e in EFFECTS | WRITES_STATE:
                                if e in I.glob:
                                    I.glob[e] = no_effect(e)
                            data = fork_dumps(
                                I, from_list([task(k, x) for k, x in chunk]), place
                            )
                        except BaseException as ex:  # noqa: BLE001 - reported at the join
                            data = pickle.dumps(
                                (
                                    "error",
                                    f"par-map: a task failed: {type(ex).__name__}: {ex}",
                                )
                            )
                        with open(path, "wb") as fh:
                            fh.write(data)
                    finally:
                        os._exit(0)
                jobs.append((pid, path))
            out, copied = [], 0
            for pid, path in jobs:
                os.waitpid(pid, 0)
                with open(path, "rb") as fr:
                    v, size = fork_loads(I, fr.read())
                copied += size
                out.extend(to_list(v))
            I.par_stats = {"workers": w, "bytes": copied}
            return from_list(out)
        finally:
            for pid, _ in jobs:
                with contextlib.suppress(ChildProcessError):
                    os.waitpid(pid, os.WNOHANG)
            shutil.rmtree(tmp, True)

    def no_effect(e: Sym) -> Prim:
        def f(*_: Value) -> NoReturn:
            raise LangError(f"{e.name} is an effect, and a par-map task has none")

        return f

    @p("par-stats")
    def _par_stats() -> Value:
        """(par-stats) -> ((workers . n) (bytes . n)): the last par-map's
        workers, and the bytes its joins copied into this process."""
        st = getattr(I, "par_stats", None) or {"workers": 0, "bytes": 0}
        return from_list([Pair(S(k), x) for k, x in st.items()])

    @p("wall-time")
    def _wall_time(thunk: Value) -> Pair:
        """(wall-time thunk) -> (value . "time"): one call, timed."""
        t0 = time.perf_counter()
        v = I.apply(thunk, [])
        dt = time.perf_counter() - t0
        return Pair(v, f"{dt * 1000:.3g} ms" if dt < 1 else f"{dt:.3g} s")

    # ---- code values as later values (43, later.py)
    for name in LIFTING:  # R1
        if S(name) in g:
            g[S(name)] = lifting(I, name, g[S(name)])
    g[SQUARE] = lambda *xs: Key(list(xs))

    @p("staged-fn")
    def _staged_fn(name: Value, mask: Value, f: Value) -> Value:
        """What (def (name [k ...] x ...) body) defines (43)."""
        return make_staged(I, name, mask, f)

    @p("index")
    def _index(x: Value, *ks: Value) -> Value:
        """(index x k): x[k] in the surface syntax (44)."""
        return index(I, x, *ks)

    @p("surface-show")
    def _surface_show(v: Value) -> str:
        """(surface-show v) -> v in the surface syntax (46): code as the
        reader reads it, a value as an expression that makes it. Only text
        comes back: code stays opaque."""
        if not isinstance(v, Code):
            return str(I.call_stdlib("surface-print.eb", "show-data", [v]))
        ast, names = canonical(closed_ast(v))
        gens = from_list([Pair(h, S(gsym.base)) for gsym, h in names.items()])
        out = I.call_stdlib("surface-print.eb", "show-code", [ast_datum(ast), gens])
        assert isinstance(out, str)
        return out

    # ---- the hosted tier (50): Core with a heap, as C over runtime/eb.c
    def hosted_source(c: Value, who: str, links: Value = None) -> str:
        """links: ((name . to) ...), each name compiled as the module-level
        function to: an interface linked to an implementation (58: eval.eb's
        % primitives, to lib/core.eb's functions on eb data)."""
        link = {}
        for pr in to_list(links):
            if not (isinstance(pr, Pair) and isinstance(pr.car, Sym) and isinstance(pr.cdr, Sym)):
                raise LangError(f"{who}: a link is (name . to), got {show(pr)}")
            to = [k for k in I.fn_asts if k is pr.cdr or k.name == pr.cdr.name]  # a module's
            if len(to) > 1:  # the implementation's own (--eval=eb, at phase -1) aren't the program's (62)
                to = [k for k in to if getattr(k, "phase", 0) >= 0]
            if len(to) != 1:
                raise LangError(
                    f"{who}: {pr.cdr.name}, linked to, isn't one module-level function"
                )
            link[pr.car] = to[0]
        if not isinstance(c, Code):
            raise LangError(f"{who} expects code, got {show(c)}")
        I.check_scope(c, who)
        if c.fv:
            raise LangError(f"{who} needs closed code; free: " + ", ".join(v.name for v in c.fv))
        ast, _ = canonical(closed_ast(c))

        def global_(name: Value) -> Value:
            """What module-level name is, for hosted.eb (51): (fn . its
            Core), (value . v), or #f for a primitive or an unbound name."""
            if isinstance(name, Sym) and name in link:
                name = link[name]
            if not isinstance(name, Sym) or name not in I.glob:
                return False
            v = I.glob[name]
            if v is I.orig.get(name):
                return False
            if name in I.fn_asts:
                return Pair(S("fn"), ast_datum(canonical(I.fn_asts[name])[0], True))
            return Pair(S("value"), v)

        out = I.call_stdlib("hosted.eb", "hosted-unit", [ast_datum(ast, True), global_])
        assert isinstance(out, str)
        return out

    def runtime_c() -> str:
        with open(os.path.join(STDLIB, "runtime", "eb.c")) as f:
            return f.read()

    @p("hosted-c")
    def _hosted_c(c: Value, links: Value = None) -> str:
        """(hosted-c code [links]) -> the C of code as a hosted unit (50):
        every function lifted to a C function, values on runtime/eb.c's
        heap; links as hosted-exe takes them (62)"""
        return hosted_source(c, "hosted-c", links)

    @p("hosted-load")
    def _hosted_load(c: Value, check: Value = None) -> Value:
        """(hosted-load code) -> what code evaluates to, computed by its
        hosted C (50). A function in it comes back as a stage-0 function
        that calls the C; data comes back as data. (hosted-load code
        'check-proofs): a debug build, in which a false proof traps (73)."""
        if check not in (None, S("check-proofs")):
            raise LangError("hosted-load takes only 'check-proofs")
        unit = hosted_source(c, "hosted-load")
        debug = "#define MSP_CHECK_PROOFS 1\n" if check is not None else ""
        path = c_build(runtime_c() + "\n" + unit, True, "#define _DEFAULT_SOURCE 1\n" + debug)
        h = Hosted(path)
        out = h.V()
        with in_file_dir():
            what = h.lib.eb_host_run(ctypes.byref(out))
        if what is not None:
            raise LangError(f"hosted: {what.decode()}")
        return h.from_host(out.value)

    @contextlib.contextmanager
    def in_file_dir() -> Any:
        """Hosted code runs in the directory of the file being run, so its
        read-file resolves a relative path as stage 0's does (57)."""
        here = os.getcwd()
        os.chdir(I.file_dir)
        try:
            yield
        finally:
            os.chdir(here)

    class Hosted:
        """A loaded unit: its library, with a heap of its own, and the
        conversions between its values and stage 0's."""

        V = ctypes.c_uint64

        def __init__(self, path: str) -> None:
            if path not in I.c_libs:
                I.c_libs[path] = ctypes.CDLL(path)
            lib = self.lib = I.c_libs[path]
            V = self.V
            for name, args, res in [
                ("eb_host_run", [ctypes.POINTER(V)], ctypes.c_char_p),
                ("eb_host_call", [V, ctypes.c_long, ctypes.POINTER(V), ctypes.POINTER(V)], ctypes.c_char_p),
                ("eb_tag", [V], ctypes.c_long),
                ("eb_host_int", [V], ctypes.c_long),
                ("eb_host_mkint", [ctypes.c_long], V),
                ("eb_host_flt", [V], ctypes.c_double),
                ("eb_host_mkflt", [ctypes.c_double], V),
                ("eb_host_cons", [V, V], V),
                ("eb_host_car", [V], V),
                ("eb_host_cdr", [V], V),
                ("eb_host_intern", [ctypes.c_char_p], V),
                ("eb_host_sym_name", [V], ctypes.c_char_p),
                ("eb_host_string", [ctypes.c_char_p, ctypes.c_long], V),
                ("eb_host_str_len", [V], ctypes.c_long),
                ("eb_host_str_bytes", [V], ctypes.c_void_p),
                ("eb_host_vector", [ctypes.c_long, ctypes.POINTER(V)], V),
                ("eb_host_vec_len", [V], ctypes.c_long),
                ("eb_host_vec_ref", [V, ctypes.c_long], V),
                ("eb_host_record", [ctypes.c_long, ctypes.POINTER(V)], V),
                ("eb_host_empty_map", [], V),
                ("eb_host_map_set", [V, V, V], V),
                ("eb_host_map_size", [V], ctypes.c_long),
                ("eb_host_map_fill", [V, ctypes.POINTER(V)], None),
                ("eb_host_top", [], ctypes.c_void_p),
                ("eb_host_reset", [ctypes.c_void_p], None),
                ("eb_host_stats", [ctypes.POINTER(ctypes.c_long)], None),
            ]:
                f = getattr(lib, name)
                f.argtypes, f.restype = args, res

        def to_host(self, x: Value) -> int:
            lib = self.lib
            if x is None:
                return 0x02
            if x is True or x is False:
                return 0x12 if x else 0x0A
            if type(x) is int:
                return int(lib.eb_host_mkint(x))
            if type(x) is float:  # (80)
                return int(lib.eb_host_mkflt(x))
            if isinstance(x, Sym) and not isinstance(x, GSym):
                return int(lib.eb_host_intern(x.name.encode()))
            if isinstance(x, str):
                b = x.encode()
                return int(lib.eb_host_string(b, len(b)))
            if isinstance(x, Pair):
                items, tail = [], x
                while isinstance(tail, Pair):
                    items.append(self.to_host(tail.car))
                    tail = tail.cdr
                r = self.to_host(tail)
                for v in reversed(items):
                    r = int(lib.eb_host_cons(v, r))
                return r
            if isinstance(x, Vector):
                vs = (self.V * len(x.items))(*[self.to_host(y) for y in x.items])
                return int(lib.eb_host_vector(len(x.items), vs))
            if isinstance(x, Record):  # (51)
                fs = [self.to_host(x.tag), *(self.to_host(y) for y in x.vals)]
                return int(lib.eb_host_record(len(fs), (self.V * len(fs))(*fs)))
            if isinstance(x, PMap):  # (57)
                m = int(lib.eb_host_empty_map())
                for k, y in map_items(x):
                    m = int(lib.eb_host_map_set(m, self.to_host(k), self.to_host(y)))
                return m
            if isinstance(x, HostedFn) and x.unit is self:
                return x.v
            raise LangError(f"hosted: can't pass {show(x)} to hosted code")

        def from_host(self, v: int, made: list[bool] | None = None) -> Value:
            lib = self.lib
            tag = lib.eb_tag(v)
            if tag == 0:
                return None
            if tag == 1:
                return v == 0x12
            if tag == 2:
                return int(lib.eb_host_int(v))
            if tag == 3:
                return S(lib.eb_host_sym_name(v).decode())
            if tag == 13:  # a float (80)
                return float(lib.eb_host_flt(v))
            if tag == 4:
                items = []
                while lib.eb_tag(v) == 4:
                    items.append(self.from_host(lib.eb_host_car(v), made))
                    v = lib.eb_host_cdr(v)
                r = self.from_host(v, made)
                for y in reversed(items):
                    r = Pair(y, r)
                return r
            if tag == 6:
                n = lib.eb_host_str_len(v)
                return ctypes.string_at(lib.eb_host_str_bytes(v), n).decode()
            if tag == 7:
                if made is not None:
                    made.append(True)
                return HostedFn(self, v)
            if tag in (8, 9):  # a record's fields are its tag, then its values
                xs = [
                    self.from_host(lib.eb_host_vec_ref(v, i), made)
                    for i in range(lib.eb_host_vec_len(v))
                ]
                return Vector(xs) if tag == 8 else Record(xs[0], tuple(xs[1:]))
            if tag == 11:  # a map (57): its keys and values, alternating (67)
                m = PMap(HNode(0, ()), 0)
                kv = (self.V * (2 * lib.eb_host_map_size(v) + 1))()
                lib.eb_host_map_fill(v, kv)
                for i in range(lib.eb_host_map_size(v)):
                    key = self.from_host(kv[2 * i], made)
                    m = m.set(map_key(key, "hosted"), self.from_host(kv[2 * i + 1], made))
                return m
            if tag == 10:
                raise LangError("hosted: a builder can't leave hosted code: freeze! it")
            raise LangError(f"hosted: a value of unknown kind {tag}")

    class HostedFn:
        """A hosted closure, called from stage 0: the arguments are made
        on its unit's heap, and what one call made is dropped once its
        result is read back, unless the result holds a hosted function."""

        msp_name = "hosted"

        def __init__(self, unit: Hosted, v: int) -> None:
            self.unit, self.v = unit, v

        def __call__(self, *xs: Value) -> Value:
            u, lib = self.unit, self.unit.lib
            mark = lib.eb_host_top()
            args = (u.V * max(1, len(xs)))(*[u.to_host(x) for x in xs])
            out = u.V()
            I.out.flush()
            with in_file_dir():
                what = lib.eb_host_call(self.v, len(xs), args, ctypes.byref(out))
            if what is not None:
                lib.eb_host_reset(mark)
                raise LangError(f"hosted: {what.decode()}")
            made: list[bool] = []
            r = u.from_host(out.value, made)
            if not made:
                lib.eb_host_reset(mark)
            return r

    @p("hosted-exe")
    def _hosted_exe(c: Value, links: Value = None) -> str:
        """(hosted-exe code [links]) -> a native program, built with cc -O2,
        that evaluates code and prints its value, as print would (51). Only
        C: no Python, no library but libc. c-exec runs it. links, as
        hosted_source takes them (58); (command-line) is its arguments."""
        main = (
            "int main(int argc, char **argv) {\n  eb_big_stack(argv);\n  eb_argc = argc, eb_argv = argv;\n"
            "  eb_init_arena();\n  eb_state_init();\n  eb_unit_init();\n"
            "  V r = eb_unit_main();\n  if (r != EB_NIL) eb_print(1, &r);\n  return 0;\n}\n"
        )
        return c_build(
            runtime_c() + "\n" + hosted_source(c, "hosted-exe", links) + "\n" + main,
            False,
            "#define _DEFAULT_SOURCE 1\n",
        )

    @p("hosted-heap")
    def _hosted_heap(f: Value) -> Value:
        """(hosted-heap f) -> what f's unit's heap did since the last ask:
        ((allocated . words) (collections . n) (copied . words) (peak . words)
        (builders . n)): builders is how many are live now (57)"""
        if not isinstance(f, HostedFn):
            raise LangError(f"hosted-heap expects a hosted function, got {show(f)}")
        out = (ctypes.c_long * 5)()
        f.unit.lib.eb_host_stats(out)
        names = ("allocated", "collections", "copied", "peak", "builders")
        return from_list([Pair(S(n), int(x)) for n, x in zip(names, out)])

    @p("source-code")
    def _source_code(src: Value, file: Value = "source.ella") -> Code:
        """(source-code "e" ["file"]) -> the code of expression e, as a
        bracket in this module would build it; .ella source is the surface
        syntax (46: reading printed code back)"""
        if not isinstance(src, str) or not isinstance(file, str):
            raise LangError("source-code: expected source and a file name, as strings")
        forms = I.read_forms(src, file) if file.endswith(".ella") else parse(tokenize(src), file)
        if len(forms) != 1:
            raise LangError(f"source-code: expected one expression, got {len(forms)} forms")
        ctx = I.ctx or I.program or I.program_ctx(os.path.join(I.file_dir, "check"))
        (core,) = I.expand_forms([[CODE, forms[0]]], ctx.child())
        c = I.ev(core, {})
        assert isinstance(c, Code)
        return c

    @p("splice-generate")
    def _splice_generate(f: Value, args: Value) -> Code:
        """(splice-generate f args) -> a surface splice's body f applied to
        args while generating (43), as code; what splice in the surface
        syntax defines (45)"""
        return splice_generate(I, f, args)

    @p("block-fn")
    def _block_fn(s: Value, names: Value) -> Value:
        """(block-fn s '(x ...)) -> a block(x ...) parameter: a function from
        code to the code of syntax s with each x bound to it (45)"""
        syn = syntax(s, "block-fn")
        ns = to_list(names)
        if not all(isinstance(n, Sym) for n in ns):
            raise LangError("block-fn: expected names, got " + show(names))

        def call(*vs: Value) -> Code:
            return block_call(I, syn, ns, list(vs))

        return call

    @p("generated")
    def _generated(f: Value, *key: Value) -> Code:
        """(generated f k ...) -> the code of f[k ...]: (f [k ...]) is it, run."""
        if not isinstance(f, Staged):
            raise LangError("generated: expected a function with [] parameters")
        return entry_code(I, f, list(key))

    for e in GENERATED_EFFECTS:  # R6
        if e in g:
            I.effect_names[id(g[e])] = e

    I.orig = dict(g)  # the primitives as installed, for the compiler to inline


def ast_datum(a: Ast, quoted: bool = False) -> Value:
    """Canonical code as eb data, for surface-print.eb: a list is a list, a
    persisted value (%const v). With quoted, quoted data is the data it reads
    as (a dotted list a pair), as the hosted tier needs; surface-print.eb
    prints the text, dots and all."""
    if quoted and isinstance(a, list) and len(a) == 2 and a[0] is QUOTE:
        return from_list([QUOTE, datum(a[1])])
    if isinstance(a, list):
        return from_list([ast_datum(x, quoted) for x in a])
    if isinstance(a, Const):
        return from_list([S("%const"), a.v])
    return a
