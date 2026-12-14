"""Compiling generated code to Python (--compile).
"""
import functools
import math
import re
from collections.abc import Callable
from typing import Any

from .interp import Interp
from .syntax import datum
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
    STAGED_FN,
    UNCHECKED,
    Ast,
    Const,
    GSym,
    LangError,
    S,
    Sym,
    Value,
)

type PyEnv = dict[Sym, str]  # a variable -> its Python name


#
# With --compile, `run` turns the generated code into Python source and execs
# it, instead of interpreting it. So do top-level definitions and closed
# lambdas that contain no brackets: that way an unstaged program and the code
# a generator makes for it are both Python, and wall-clock comparisons between
# them measure staging, not "compiled vs interpreted". Anything the compiler
# does not handle (brackets, run) stays interpreted. Compiled and
# interpreted functions call each other freely: interpreted closures are
# Python callables too.


class Unsupported(Exception):
    pass


_INLINE = {  # primitive -> Python operator, when the primitive is unchanged
    "+": "+",
    "-": "-",
    "*": "*",
    "mod": "%",
    "=": "==",
    "<": "<",
    ">": ">",
    "<=": "<=",
    ">=": ">=",
    "unchecked-add": "+",  # the stream library's loop counters (36)
}
_BOOL = {"=", "<", ">", "<=", ">="}
# Wrapping arithmetic (36), inline too: the stream library's loop counters
# use +%, and a call per step would make fused loops several times slower.
_WRAPPING = {"+%": "+", "-%": "-", "*%": "*"}
_ATOM = re.compile(r"^(?:[A-Za-z_][A-Za-z0-9_]*|-?[0-9.]+|True|False|None)$")
_and_or_n = [0]


class PyGen:
    """Compiles closed ASTs (as made by `build`, or stage-0 source without
    brackets) to Python source. Every binder gets a fresh Python name, and each
    name is assigned once per call, so Python's by-reference closures behave
    like the interpreter's by-value environments."""

    def __init__(self, interp: Interp) -> None:
        self.I = interp
        self.out: list[str] = []
        self.consts: dict[str, Value] = {}  # python name -> value
        self.const_ids: dict[int, str] = {}
        self.n = 0
        self.globals_used: set[Sym] = set()

    def tmp(self, base: str) -> str:
        self.n += 1
        return f"{base}_{self.n}"

    def var(self, sym: Sym) -> str:
        """A fresh Python name for a binder, readable in tracebacks."""
        text = sym.base if isinstance(sym, GSym) else sym.name.rstrip("0123456789_")
        return self.tmp(re.sub(r"\W|^(?=\d)", "_", text) or "v")

    def const(self, v: object) -> str:
        key = id(v)
        if key not in self.const_ids:
            name = f"K{len(self.consts)}"
            self.consts[name] = v
            self.const_ids[key] = name
        return self.const_ids[key]

    def emit(self, ind: int, s: str) -> None:
        self.out.append("    " * ind + s)

    def sub[T](self, f: Callable[[], T]) -> tuple[T, list[str]]:
        saved, self.out = self.out, []
        try:
            r = f()
        finally:
            buf, self.out = self.out, saved
        return r, buf

    def prim_ok(self, h: Sym) -> bool:
        return h in self.I.orig and self.I.glob.get(h) is self.I.orig[h]

    def seq(self, es: list[Any], env: PyEnv, ind: int) -> list[str]:
        """Compile es in order. If a later one needs statements, earlier
        results are saved in temporaries first, to keep evaluation order."""
        parts = [self.sub(functools.partial(self.expr, e, env, ind)) for e in es]
        res = []
        for i, ((x, _), buf) in enumerate(parts):
            self.out.extend(buf)
            if not _ATOM.match(x) and any(b for _, b in parts[i + 1 :]):
                t = self.tmp("t")
                self.emit(ind, f"{t} = {x}")
                x = t
            res.append(x)
        return res

    def test(self, e: Ast, env: PyEnv, ind: int) -> str:
        x, isbool = self.expr(e, env, ind)
        if isbool:
            return x
        if not isinstance(e, (list, Sym, Const)):  # a literal: decide now
            return "False" if e is False or e is None else "True"
        if not _ATOM.match(x):
            t = self.tmp("t")
            self.emit(ind, f"{t} = {x}")
            x = t
        return f"({x} is not False and {x} is not None)"

    def fndef(
        self, name: str, params: list[Sym], body: Ast, env: PyEnv, ind: int
    ) -> None:
        env2 = dict(env)
        ps = []
        for p in params:
            env2[p] = self.var(p)
            ps.append(env2[p])
        self.emit(ind, f"def {name}({', '.join(ps)}):")
        x = self.expr(body, env2, ind + 1)[0]
        self.emit(ind + 1, f"return {x}")

    def expr(self, e: Ast, env: PyEnv, ind: int) -> tuple[str, bool]:
        """-> (python expression, whether it is certainly a bool)"""
        if isinstance(e, Sym):
            if e in env:
                return env[e], False
            self.globals_used.add(e)
            if self.prim_ok(e):
                return self.const(self.I.glob[e]), False
            return f"_g[{self.const(e)}]", False
        if isinstance(e, Const):
            return self.const(e.v), False
        if isinstance(e, float) and not math.isfinite(e):  # repr is inf, nan (80)
            return self.const(e), False
        if e is None or isinstance(e, (bool, int, float, str)):
            return repr(e), isinstance(e, bool)
        if not isinstance(e, list) or not e:
            raise Unsupported(repr(e))
        h = e[0]
        if h is QUOTE:
            return self.const(datum(e[1])), False
        if h is FN:
            name = self.tmp("f")
            self.fndef(name, e[1], e[2], env, ind)
            return name, False
        if h is LET:
            py = self.var(e[1])
            if isinstance(e[2], list) and e[2] and e[2][0] is FN:
                self.fndef(py, e[2][1], e[2][2], env, ind)
            else:
                self.emit(ind, f"{py} = {self.expr(e[2], env, ind)[0]}")
            return self.expr(e[3], {**env, e[1]: py}, ind)
        if h is LETREC:
            bs, body = (
                (e[1], e[2]) if isinstance(e[1], list) else ([[e[1], e[2]]], e[3])
            )
            env2 = dict(env)
            for name, _ in bs:
                env2[name] = self.var(name)
            if loopable(bs):
                self.loop_group(bs, env2, ind)
                return self.expr(body, env2, ind)
            for name, rhs in bs:
                if isinstance(rhs, list) and rhs and rhs[0] is FN:
                    self.fndef(env2[name], rhs[1], rhs[2], env2, ind)
                else:
                    self.emit(ind, f"{env2[name]} = {self.expr(rhs, env2, ind)[0]}")
            return self.expr(body, env2, ind)
        if h is IF:
            cond = self.test(e[1], env, ind)
            (b, bb), (c, cb) = [
                self.sub(functools.partial(self.expr, x, env, ind + 1))
                for x in (e[2], e[3] if len(e) > 3 else None)
            ]
            if not bb and not cb:
                return f"({b[0]} if {cond} else {c[0]})", b[1] and c[1]
            r = self.tmp("r")
            self.emit(ind, f"if {cond}:")
            self.out.extend(bb)
            self.emit(ind + 1, f"{r} = {b[0]}")
            self.emit(ind, "else:")
            self.out.extend(cb)
            self.emit(ind + 1, f"{r} = {c[0]}")
            return r, b[1] and c[1]
        if h is COND:
            return self.expr(self.cond_to_if(e[1:]), env, ind)
        if h is AND or h is OR:
            return self.expr(self.andor_to_if(h, e[1:]), env, ind)
        if h is DO:
            if len(e) == 1:
                return "None", False
            for x in e[1:-1]:
                s = self.expr(x, env, ind)[0]
                if not _ATOM.match(s):
                    self.emit(ind, s)
            return self.expr(e[-1], env, ind)
        if h is UNCHECKED:
            return self.expr(e[1], env, ind)
        if h in (CODE, ESC, RUN, DEF, ELSE, STAGED_FN):  # a local staged function (75): interpreted
            raise Unsupported(h.name)
        if (
            isinstance(h, Sym)
            and h not in env
            and h.name in _INLINE
            and self.prim_ok(h)
        ):
            xs = self.seq(e[1:], env, ind)
            op = _INLINE[h.name]
            if len(xs) == 2:
                return f"({xs[0]} {op} {xs[1]})", h.name in _BOOL
            if len(xs) == 1 and h.name == "-":
                return f"(-{xs[0]})", False
        if (
            isinstance(h, Sym)
            and h not in env
            and h.name in _WRAPPING
            and len(e) == 3
            and self.prim_ok(h)
        ):
            x, y = self.seq(e[1:], env, ind)
            wrapped = (  # wraps only when out of range
                f"(_w if -0x8000000000000000 <= (_w := {x} {_WRAPPING[h.name]} {y})"
                " < 0x8000000000000000 else (_w + 0x8000000000000000)"
                " % 0x10000000000000000 - 0x8000000000000000)"
            )
            return wrapped, False
        if h is S("null?") and h not in env and len(e) == 2 and self.prim_ok(h):
            return f"({self.seq(e[1:], env, ind)[0]} is None)", True
        xs = self.seq(e, env, ind)
        return f"{xs[0]}({', '.join(xs[1:])})", False

    # -------- tail calls within a letrec group become a loop
    #
    # Python has no tail calls, so fused code (a state machine of tail calls,
    # 17) would grow the stack by a frame per step. A letrec group whose
    # functions create no closures is compiled to ONE Python function looping
    # over `which function am I in`: a tail call to a member reassigns that
    # member's parameters and continues. (With closures, reassigning would
    # change variables they captured, so such groups are compiled as before.)
    # Each member is still a Python function, entering the loop, for calls
    # that are not tail calls and for use as a value.

    def loop_group(self, bs: list[Any], env: PyEnv, ind: int) -> None:
        k = self.tmp("which")
        grp = self.tmp("loop")
        members = {}
        for i, (name, rhs) in enumerate(bs):
            members[name] = (i, env[name], [self.var(p) for p in rhs[1]])
        allps = [p for _, _, ps in members.values() for p in ps]
        self.emit(ind, f"def {grp}({', '.join([k] + [p + '=None' for p in allps])}):")
        self.emit(ind + 1, "while True:")
        for name, rhs in bs:
            i, _, ps = members[name]
            self.emit(ind + 2, f"{'if' if i == 0 else 'elif'} {k} == {i}:")
            env_i = {**env, **dict(zip(rhs[1], ps))}
            self.tail(rhs[2], env_i, ind + 3, members, k)
        for name, (i, pyname, ps) in members.items():
            kw = ", ".join(f"{p}={p}" for p in ps)
            self.emit(ind, f"def {pyname}({', '.join(ps)}):")
            self.emit(ind + 1, f"return {grp}({i}{', ' if kw else ''}{kw})")

    def tail(
        self,
        e: Ast,
        env: PyEnv,
        ind: int,
        members: dict[Sym, tuple[int, str, list[str]]],
        k: str,
    ) -> None:
        """Compile e in tail position of a loop group member: every path ends
        in `return` or, for a tail call to a member, in `continue`."""
        if isinstance(e, list) and e:
            h = e[0]
            if h is IF:
                cond = self.test(e[1], env, ind)
                self.emit(ind, f"if {cond}:")
                self.tail(e[2], env, ind + 1, members, k)
                self.emit(ind, "else:")
                self.tail(e[3] if len(e) > 3 else None, env, ind + 1, members, k)
                return
            if h is LET:
                py = self.var(e[1])
                self.emit(ind, f"{py} = {self.expr(e[2], env, ind)[0]}")
                self.tail(e[3], {**env, e[1]: py}, ind, members, k)
                return
            if h is COND:
                self.tail(self.cond_to_if(e[1:]), env, ind, members, k)
                return
            if h is AND or h is OR:
                self.tail(self.andor_to_if(h, e[1:]), env, ind, members, k)
                return
            if h is DO and len(e) > 1:
                for x in e[1:-1]:
                    s = self.expr(x, env, ind)[0]
                    if not _ATOM.match(s):
                        self.emit(ind, s)
                self.tail(e[-1], env, ind, members, k)
                return
            if h is UNCHECKED:
                self.tail(e[1], env, ind, members, k)
                return
            m = members.get(h) if isinstance(h, Sym) else None
            if m is not None and env.get(h) == m[1] and len(e) - 1 == len(m[2]):
                xs = self.seq(e[1:], env, ind)
                self.emit(
                    ind, f"{', '.join([*m[2], k])} = {', '.join([*xs, str(m[0])])}"
                )
                self.emit(ind, "continue")
                return
        self.emit(ind, f"return {self.expr(e, env, ind)[0]}")

    def cond_to_if(self, clauses: list[Any]) -> Ast:
        if not clauses:
            return None
        test, body = clauses[0]
        if test is ELSE:
            return body
        return [IF, test, body, self.cond_to_if(clauses[1:])]

    def andor_to_if(self, h: Sym, args: list[Any]) -> Ast:
        if not args:
            return h is AND
        _and_or_n[0] += 1
        t = S(f"%{h.name}{_and_or_n[0]}")
        rest = self.andor_to_if(h, args[1:]) if len(args) > 1 else None
        if h is AND:
            return [LET, t, args[0], [IF, t, rest if len(args) > 1 else t, False]]
        return [LET, t, args[0], [IF, t, t, rest if len(args) > 1 else False]]

    def finish(self, entry: str) -> Any:
        ns = dict(self.consts)
        ns["_g"] = self.I.glob
        exec(compile("\n".join(self.out), "<msp>", "exec"), ns)  # noqa: S102
        return ns[entry]


def makes_closures(e: Ast) -> bool:
    if not isinstance(e, list) or not e or e[0] is QUOTE:
        return False
    if e[0] is FN or e[0] is LETREC:
        return True
    return any(makes_closures(x) for x in e)


def tail_calls(e: Ast, names: set[Sym]) -> bool:
    """Does e call one of names in tail position?"""
    if not isinstance(e, list) or not e:
        return False
    h = e[0]
    if h is IF:
        return any(tail_calls(x, names) for x in e[2:])
    if h is LET:
        return tail_calls(e[3], names)
    if h is COND:
        return any(tail_calls(c[1], names) for c in e[1:])
    if h is AND or h is OR or h is DO:
        return len(e) > 1 and tail_calls(e[-1], names)
    if h is UNCHECKED:
        return tail_calls(e[1], names)
    return h in names


def loopable(bs: list[Any]) -> bool:
    """Should this letrec group be compiled as one loop? Only if no member
    makes closures and some member makes a tail call to a member: otherwise
    the loop only adds a call per call. (See PyGen.loop_group.)"""
    if not all(
        isinstance(rhs, list) and rhs and rhs[0] is FN and not makes_closures(rhs[2])
        for _, rhs in bs
    ):
        return False
    names = {name for name, _ in bs}
    return any(tail_calls(rhs[2], names) for _, rhs in bs)


def compile_expr(interp: Interp, ast: Ast) -> Callable[[], Value] | None:
    """A Python thunk computing the closed expression ast, or None."""
    gen = PyGen(interp)
    try:
        gen.emit(0, "def _main():")
        x = gen.expr(ast, {}, 1)[0]
        gen.emit(1, f"return {x}")
        thunk: Callable[[], Value] = gen.finish("_main")
        return thunk
    except Unsupported, SyntaxError, RecursionError, MemoryError:
        return None


def compile_fn(
    interp: Interp, params: list[Sym], body: Ast, name: str | None = None
) -> tuple[Callable[..., Value], set[Sym]] | tuple[None, None]:
    """A Python function for (fn params body) with no free local variables,
    and the set of free names it treats as globals; or (None, None)."""
    gen = PyGen(interp)
    try:
        gen.fndef("_fn", params, body, {}, 0)
        f = gen.finish("_fn")
    except Unsupported, SyntaxError, RecursionError, MemoryError:
        return None, None
    f.msp_name = name or ""
    if name:
        f.__name__ = f.__qualname__ = name
    return f, gen.globals_used


def host_error(ex: BaseException) -> LangError:
    """A Python exception escaping compiled code (or a primitive), as a
    language error."""
    if isinstance(ex, KeyError) and ex.args and isinstance(ex.args[0], Sym):
        return LangError(f"unbound variable {ex.args[0].name}")
    return LangError(f"{type(ex).__name__}: {ex}")
