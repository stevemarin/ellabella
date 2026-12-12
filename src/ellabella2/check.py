"""The level checker: a static pass run over each file before it runs.
"""
from collections.abc import Iterable
from typing import Any

from .printer import flat, show
from .reader import Form
from .syntax import EVAL_PRIMS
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
    STAGED_FN,
    UNCHECKED,
    WHILE,
    Ast,
    S,
    Sym,
)

type CT = str | CodeT  # a level checker type
type CheckEnv = dict[Sym, tuple[int, CT, int]]  # a variable -> (level, type, id)


#
# A static pass run over each file before it is evaluated. The language stays
# dynamically typed: the checker is *gradual*. It infers simple types where it
# can (num, bool, str, sym, code(t)) and uses ? for everything else, and it
# reports only things that are DEFINITELY wrong:
#
#   * a variable used at an earlier stage than the one that binds it
#   * ~ outside a bracket, or ~ applied to something that is definitely not code
#   * run of code that definitely mentions a variable bound by an enclosing
#     bracket (open code): a lightweight stand-in for environment classifiers
#   * unbound variables (at any level)
#   * arithmetic on a value that is definitely code or otherwise non-numeric
#     (typically a forgotten ~)
#
# Code types carry F, the set of enclosing-bracket binders the code is KNOWN to
# mention free. At a stage-0 join (if/cond) F is intersected, since only one
# branch is taken; inside code every part is present, so mentions are unioned.
#
# Not checked: anything that flows through a function parameter (params are ?).

UNK, NUM, BOOL, STR, SYMT = "?", "num", "bool", "str", "sym"
BASE = (NUM, BOOL, STR, SYMT)


class CodeT:
    __slots__ = ("F", "t")

    def __init__(self, t: CT, F: Iterable[int] = frozenset()) -> None:
        self.t, self.F = t, frozenset(F)

    def __repr__(self) -> str:
        return f"code({tshow(self.t)})"


def tshow(t: CT) -> str:
    return repr(t) if isinstance(t, CodeT) else t


def tjoin(a: CT, b: CT) -> CT:
    if isinstance(a, CodeT) and isinstance(b, CodeT):
        return CodeT(tjoin(a.t, b.t), a.F & b.F)
    return a if a == b and not isinstance(a, CodeT) else UNK


_ARITH = {"+", "-", "*", "/", "mod"}
_CMP = {"<", ">", "<=", ">="}
_PRED = {"=", "eq?", "not", "null?", "pair?", "sym?", "num?", "str?", "code?"}
PRIM_RET = {S(x): NUM for x in _ARITH} | {S(x): BOOL for x in _CMP | _PRED}
PRIM_RET |= {
    S("string-length"): NUM,
    S("string-append"): STR,
    S("show"): STR,
    S("string-ref"): NUM,
}
NUMERIC_ARGS = {S(x) for x in _ARITH | _CMP}

E0: frozenset[int] = frozenset()


class Checker:
    def __init__(self, gtypes: dict[Sym, CT], file_dir: str = ".") -> None:
        self.g = gtypes  # global name -> type
        self.file_dir = file_dir
        self.errors: list[str] = []
        self.ctx = ""
        self.n_ids = 0
        self.names: dict[int, str] = {}
        self.staged = 0  # > 0 in a function with [] parameters: a kernel's set! is code (43)

    def err(self, msg: str, e: Ast) -> None:
        where = flat(e)
        if len(where) > 90:
            where = where[:87] + "..."
        self.errors.append(f"{self.ctx}: {msg}\n      in: {where}")

    def bind(
        self, env: CheckEnv, name: Sym, n: int, t: CT = UNK
    ) -> tuple[CheckEnv, int]:
        self.n_ids += 1
        self.names[self.n_ids] = show(name)
        env2 = dict(env)
        env2[name] = (n, t, self.n_ids)
        return env2, self.n_ids

    def check_forms(self, forms: list[Any], src_defs: bool = True) -> list[str]:
        for f in forms:  # forward references between top-level defs are fine
            if isinstance(f, list) and f and f[0] is DEF:
                name = f[1][0] if isinstance(f[1], list) else f[1]
                self.g.setdefault(name, UNK)
        for i, f in enumerate(forms):
            if isinstance(f, list) and f and f[0] is DEF:
                line = (
                    f"line {f.pos[1]}: "
                    if isinstance(f, Form) and f.pos and f.pos[0] != "check"
                    else ""
                )
                if isinstance(f[1], list):
                    name, params = f[1][0], f[1][1:]
                    self.ctx = f"{line}def {name.name}"
                    self.chk([FN, params, f[2] if len(f) == 3 else [DO] + f[2:]], {}, 0)
                else:
                    self.ctx = f"{line}def {f[1].name}"
                    self.g[f[1]] = self.chk(f[2], {}, 0)[0]
            else:
                line = (
                    f"line {f.pos[1]}: "
                    if isinstance(f, Form) and f.pos and f.pos[0] != "check"
                    else ""
                )
                self.ctx = f"{line}top-level form {i + 1}"
                self.chk(f, {}, 0)
        return self.errors

    def chk(self, e: Ast, env: CheckEnv, n: int) -> tuple[CT, frozenset[int]]:
        """-> (type, M): M = ids of bracket-bound variables e mentions free."""
        if isinstance(e, Sym):
            if e in env:
                m, t, i = env[e]
                if m > n:
                    self.err(
                        f"{show(e)} is bound at level {m} but used at level {n}: "
                        f"it does not exist yet at this stage",
                        e,
                    )
                    return UNK, E0
                return t, (frozenset([i]) if m >= 1 else E0)
            if e in self.g:
                return self.g[e], E0
            if e.name in EVAL_PRIMS:  # the eb implementation's interface: linked natively (58-62)
                return UNK, E0
            self.err(f"unbound variable {e.name}", e)
            return UNK, E0
        if isinstance(e, bool):
            return BOOL, E0
        if isinstance(e, (int, float)):
            return NUM, E0
        if isinstance(e, str):
            return STR, E0
        if not isinstance(e, list) or not e:
            return UNK, E0
        h = e[0]
        if h is QUOTE:
            return (SYMT if isinstance(e[1], Sym) else UNK), E0
        if h is UNCHECKED:
            return UNK, E0
        if h is FN:
            env2, ids = env, set()
            for p in e[1]:
                env2, i = self.bind(env2, p, n)
                ids.add(i)
            _, M = self.chk(e[2], env2, n)
            return UNK, M - ids
        if h is LET:
            t1, M1 = self.chk(e[2], env, n)
            env2, i = self.bind(env, e[1], n, t1)
            t2, M2 = self.chk(e[3], env2, n)
            return t2, M1 | (M2 - {i})
        if h is LETREC and isinstance(e[1], list):
            env2, ids = env, set()
            for name, _ in e[1]:
                env2, i = self.bind(env2, name, n)
                ids.add(i)
            M = E0
            for _, rhs in e[1]:
                M |= self.chk(rhs, env2, n)[1]
            t2, M2 = self.chk(e[2], env2, n)
            return t2, frozenset((M | M2) - ids)
        if h is LETREC:
            env2, i = self.bind(env, e[1], n)
            _, M1 = self.chk(e[2], env2, n)
            t2, M2 = self.chk(e[3], env2, n)
            return t2, (M1 | M2) - {i}
        if h is CODE:
            t, M = self.chk(e[1], env, n + 1)
            return CodeT(t, M), (M if n >= 1 else E0)
        if h is ESC:
            if n == 0:
                self.err("~ outside of any bracket", e)
                return UNK, E0
            t, M = self.chk(e[1], env, n - 1)
            if isinstance(t, CodeT):
                return t.t, M | t.F
            if t in BASE:
                self.err(f"~ expects code, but this expression has type {tshow(t)}", e)
            return UNK, M
        if h is RUN:
            t, M = self.chk(e[1], env, n)
            if isinstance(t, CodeT):
                if t.F:
                    vs = ", ".join(sorted(self.names[i] for i in t.F))
                    self.err(
                        f"run of open code: it mentions {vs}, bound by an enclosing "
                        f"bracket, which run cannot supply",
                        e,
                    )
                return t.t, M
            if t in BASE:
                self.err(
                    f"run expects code, but this expression has type {tshow(t)}", e
                )
            return UNK, M
        if h is IF:
            _, Mc = self.chk(e[1], env, n)
            ta, Ma = self.chk(e[2], env, n)
            tb, Mb = self.chk(e[3], env, n)
            return tjoin(ta, tb), Mc | Ma | Mb
        if h is COND:
            tj: CT | None = None
            M = E0
            for c in e[1:]:
                if c[0] is not ELSE:
                    M |= self.chk(c[0], env, n)[1]
                tc, Mc = self.chk(c[1], env, n)
                tj = tc if tj is None else tjoin(tj, tc)
                M |= Mc
            return (tj or UNK), M
        if h is SET or h is WHILE:
            if n == 0 and not self.staged:
                self.err(
                    f"{h.name} is only for kernels (code that is offshored): stage 0 is immutable",
                    e,
                )
            t, M = UNK, E0
            for x in e[1:]:
                t, Mx = self.chk(x, env, n)
                M |= Mx
            return UNK, M
        if h in (DO, AND, OR):
            t, M = UNK, E0
            for x in e[1:]:
                t, Mx = self.chk(x, env, n)
                M |= Mx
            return (t if h is DO else UNK), M
        if h is DEF:
            self.err("def is only allowed at top level", e)
            return UNK, E0
        # application
        ts, M = [], E0
        staged = h is STAGED_FN
        self.staged += staged
        try:
            for x in e:
                t, Mx = self.chk(x, env, n)
                ts.append(t)
                M |= Mx
        finally:
            self.staged -= staged
        if isinstance(h, Sym) and h not in env:
            if h in NUMERIC_ARGS:
                for x, t in zip(e[1:], ts[1:]):
                    if t != UNK and t != NUM:
                        hint = " (forgot a ~ ?)" if isinstance(t, CodeT) else ""
                        self.err(
                            f"{h.name} expects numbers, but an argument has type "
                            f"{tshow(t)}{hint}",
                            x,
                        )
            if h is S("lift") and len(ts) == 2:
                return CodeT(ts[1]), M
            if h in PRIM_RET:
                return PRIM_RET[h], M
        return UNK, M
