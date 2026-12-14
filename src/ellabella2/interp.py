"""The evaluator: building brackets, running code, modules and the generation
cache.
"""
import contextlib
import ctypes
import hashlib
import os
import pickle
import sys
import time
from collections.abc import Callable, Iterator
from functools import partial
from typing import Any

from .core import check_core, defines
from .placement import (
    Acc,
    Slot,
    SlotKey,
    closed_ast,
    digest,
    first_printed,
    form_namespace,
    printed_name,
)
from .printer import flat, show
from .reader import Form, Statement, at, forms_of, parse, source, tokenize, where
from .syntax import (
    CORE_KEYWORDS,
    DEF_SPLICE,
    DOT,
    EFFECTS,
    EXPORT,
    IMPORT,
    IMPORT_SPLICE,
    LOAD,
    PRIVILEGED,
    QUIET,
    READ_FILE,
    STDLIB,
    WRITES_STATE,
    GlobalRef,
    Syntax,
    base_name,
    body_of,
    datum,
)
from .values import (
    AND,
    CHECK_CORE,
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
    PLACED_NAMES,
    QUOTE,
    RUN,
    SAME_NAME,
    SERIAL,
    SET,
    UNCHECKED,
    WHILE,
    Arena,
    Ast,
    Canon,
    Closure,
    Code,
    Const,
    Env,
    Gen,
    GSym,
    LangError,
    ModCtx,
    Pair,
    Place,
    PMap,
    Prim,
    QSym,
    Record,
    S,
    Scope,
    StageError,
    Sym,
    Value,
    Vector,
    from_list,
    to_list,
)
lazy from .check import CT
lazy from .images import NotImageable, image_dumps, image_loads, prim_names
lazy from .later import (
    assigns,
    atomic,
    bind,
    code_andor,
    code_if,
    code_set,
    code_while,
    effect_call,
    ev_do,
    generated_effect,
    staged_def,
)
lazy from .prims import install_prims
lazy from .pygen import compile_expr, compile_fn, host_error

SPLICE_ARGS = S("splice-args")  # the body of a surface splice's def~ (45)


class Interp:
    # Set by install_prims and main:
    const_of: Callable[[Code], tuple[bool, Value]]
    equal: Callable[[Value, Value], Value]
    orig: dict[Sym, Value]  # the primitives as installed
    genlet: Callable[[Code, Any, Sym], Code]  # (genlet c locus), named (R3)
    gtypes: dict[Sym, CT]  # the level checker's types of the globals
    par_stats: dict[str, int]  # the last par-map's
    _prim_names: dict[int, str]

    def __init__(self) -> None:
        self.glob: dict[Sym, Value] = {}
        self.steps = 0
        self.in_scope = Scope()
        self.splices: dict[
            Sym, tuple[Value, int | None]
        ] = {}  # name -> stage -1 function, from def~ (23): the current module's
        self.module_build = False  # building a file's forms (stage -1)?
        self.ctx: ModCtx | None = None  # the module whose forms are being built (25)
        self.stage = 0  # ...and whether its stage-0 code or its stage -1 code
        self.instances: dict[
            tuple[str, int], ModCtx
        ] = {}  # (path, phase) -> ModCtx of an instantiated module
        self.loading: set[tuple[str, int]] = (
            set()
        )  # modules being instantiated, to report cycles
        # Scope check: "eager" (default, as BER MetaOCaml) or "off".
        self.scope_mode = "eager"
        # Where each expanded top-level form runs, by id, until it runs (35).
        self.form_place: dict[int, Place] = {}
        self.out = sys.stdout
        self.quiet = 0  # > 0 while load runs a file's forms silently
        self.compile_mode = False  # --compile: run (and closed fns) via Python
        self.builder = (
            "code"  # what brackets build: code, or with-builder's eval or datum (31)
        )
        self.check_proofs = False  # --check-proofs: C built with MSP_CHECK_PROOFS (42)
        self.erase_check: dict[str, Any] | None = (
            None  # --erase-check: counts, and what went wrong (31)
        )
        self.comparing = False  # --erase-check: inside a compared call (31)
        self.cache: dict[str, Any] | None = (
            None  # --cache DIR: the generation cache, {dir, stats} (32)
        )
        self.def_core: dict[
            Sym, Ast
        ] = {}  # with the cache: each module-level name -> its def form
        self._def_node: dict[
            Sym, tuple[Ast, tuple[Canon, list[Sym], tuple[Any, ...], set[str]]]
        ] = {}
        self._def_hash: dict[Sym, tuple[str, bool]] = {}
        self.c_sigs: dict[
            str, tuple[Any, Any]
        ] = {}  # offshored C function -> (argument types, result type)
        self.c_dir: str | None = None  # where compiled C goes (a temporary directory)
        self.c_libs: dict[str, ctypes.CDLL] = {}  # .so path -> loaded library
        self.file_dir = "."  # directory of the file being run (read-file)
        self.fn_cache: dict[
            int, tuple[Ast, Prim | None, set[Sym] | None]
        ] = {}  # id(fn form) -> (form, python fn or None, free names)
        self.prelude_splices: dict[Sym, Any] = {}
        self.defined: set[Sym] = (
            set()
        )  # every module-level name expansion has seen (26)
        self.fn_asts: dict[
            Sym, Ast
        ] = {}  # module-level function name -> its (fn ...) Core, for kernels (27)
        self.program: ModCtx | None = None
        # Code values as later values (43, later.py):
        self.generating = 0  # > 0 inside a staged call or a branch on code
        self.branch_depth = 0  # branches on code being generated, nested
        self.splice_body = False  # building a surface splice's body (45)
        self.splices_running = 0  # surface splices' bodies running (45): the branch limit's message
        self.erasing = 0  # > 0 inside a staged function's erasure (47)
        self.arena = Arena("the setup")  # where builders may be written (49)
        self.staging: dict[Any, Any] = {}  # key being generated -> its Frame (R4)
        self.mutable: set[GSym] = set()  # a kernel's variables (set! assigns them)
        self.assigns_cache: dict[tuple[int, Sym], bool] = {}
        self.fn_src: dict[int, Ast] = {}  # --compile: id(compiled fn) -> its fn form
        self.effect_names: dict[int, Sym] = {}  # id(effect primitive) -> its name (R6)
        Closure.interp = self
        install_prims(self)

    def fresh(self, s: Sym, binder: str | None = None) -> GSym:
        """A new generated name for a binder of source name s."""
        if s in self.splices:
            raise StageError(
                f"{s.name} is a splice, so it can't be bound as a variable: rename the variable"
                + (f"\n    {binder}" if binder else "")
            )
        key = next(SERIAL)
        g = PLACED_NAMES[key] = GSym(base_name(s), key, binder)
        return g

    def content_name(self, s: Sym, key: object, binder: str | None = None) -> GSym:
        """The generated name for a genlet or genletrec request whose
        content is key: the same request always gets the same name."""
        base, k = base_name(s), digest(key)
        g = SAME_NAME.get((base, k))
        if g is None:
            g = SAME_NAME[base, k] = GSym(base, k, binder)
        return g

    # -------- scope-extrusion check (dynamic, as in BER MetaOCaml)
    def check_scope(self, c: Code, where: str) -> None:
        """Every generated variable free in code c must be in scope here."""
        if not c.fv or self.scope_mode == "off":
            return
        out = [v for v in c.fv if v not in self.in_scope]
        if out:
            v = first_printed(c, out)
            raise StageError(
                f"scope extrusion at {where}: the code\n"
                f"    {clip(show(c))}\n"
                f"  mentions {printed_name(c, v)}, bound by\n"
                f"    {clip(getattr(v, 'binder', None) or '?')}\n"
                f"  but that binder's body is no longer being built here"
            )

    def check_closed(self, c: Code) -> None:
        if c.fv:
            v = first_printed(c, c.fv)
            raise StageError(
                f"run of open code: {printed_name(c, v)} is free in\n"
                f"    {clip(show(c))}\n"
                f"  (bound by {clip(getattr(v, 'binder', None) or '?')})"
            )

    # -------- stage 0 evaluation
    def ev(self, e: Ast, env: Env) -> Value:
        self.steps += 1
        if isinstance(e, Sym):
            if e in env:
                v = env[e]
                if isinstance(v, Gen):
                    raise StageError(
                        f"variable {show(e)} is bound at a later stage "
                        f"but used at the current stage"
                    )
                return v
            if e in self.glob:
                return self.glob[e]
            raise LangError(f"unbound variable {e.name}")
        if isinstance(e, Const):
            return e.v
        if not isinstance(e, list):
            if isinstance(e, GlobalRef):
                raise LangError(
                    f"gen-global: {e.name.name} isn't defined in the module that called the splice"
                )
            return e
        if not e:
            raise LangError("empty application")
        h = e[0]
        if h is IF:
            c = self.ev(e[1], env)
            if c.__class__ is Code:  # R2: both branches
                return code_if(
                    self, c, lambda: self.ev(e[2], env), lambda: self.ev(e[3], env)
                )
            return self.ev(e[2] if c is not False and c is not None else e[3], env)
        if h is FN:
            if self.compile_mode:
                f = self.compiled_fn(e, env)
                if f is not None:
                    return f
            return Closure(e[1], e[2], env)
        if h is LET:
            env2 = dict(env)
            v = self.ev(e[2], env)
            if self.generating and (v.__class__ is Code or assigns(self, e[3], e[1])):
                return bind(self, [(e[1], v)], env2, lambda en: self.ev(e[3], en), e[3])
            env2[e[1]] = v
            return self.ev(e[3], env2)
        if h is LETREC and isinstance(e[1], list):  # (letrec ((f e) ...) body)
            env2 = dict(env)
            if self.compile_mode:  # the rhs closures are not closed: keep them
                env2.update((name, None) for name, _ in e[1])
            for name, rhs in e[1]:
                v = self.ev(rhs, env2)  # closures capture env2 (mutated here)
                if isinstance(v, Closure):
                    v.name = v.name or name.name
                env2[name] = v
            return self.ev(e[2], env2)
        if h is LETREC:
            env2 = dict(env)
            if self.compile_mode:
                env2[e[1]] = None
            v = self.ev(e[2], env2)  # closure captures env2 (mutated below)
            if isinstance(v, Closure):
                v.name = v.name or e[1].name
            env2[e[1]] = v
            return self.ev(e[3], env2)
        if h is QUOTE:
            return datum(e[1])
        if h is CODE:
            if self.builder == "eval":  # erasure: the bracket is just its body
                return self.ev(e[1], env)
            if self.builder == "datum":
                return self.datum_of(e[1], env)
            acc = Acc()
            c = acc.code(self.build(e[1], env, 1, acc))
            self.check_scope(c, "bracket " + clip(flat(e), 50))
            if CHECK_CORE:
                check_core(c.ast, kernel=True, top=True, inner=True)
            if self.erase_check is not None:
                c.erase = (e[1], env)
            return c
        if h is ESC:
            if self.builder == "eval":
                return self.erased(self.ev(e[1], env))
            raise StageError("escape (~) outside of any bracket")
        if h is SET and self.generating and e[1] in env:
            var = env[e[1]]
            if var.__class__ is Code and var.ast in self.mutable:
                return code_set(self, var, self.ev(e[2], env))
        if h is WHILE and self.generating:
            t = self.ev(e[1], env)
            if t.__class__ is Code:
                return code_while(self, t, e[2:], env)
        if h is SET or h is WHILE:
            raise StageError(
                f"{h.name} is only for kernels (code that is offshored): stage 0 is immutable"
            )
        if h is UNCHECKED:
            return self.ev(e[1], env)
        if h is RUN:
            c = self.ev(e[1], env)
            if self.builder == "eval":  # erased code is already its value
                return self.erased(c)
            if not isinstance(c, Code):
                raise LangError("run: not a code value: " + show(c))
            if self.erase_check is not None:
                return self.check_erasure(c, self.run_code(c))
            return self.run_code(c)
        if h is DO:
            if self.generating:  # R6: code before the last is a statement
                return ev_do(self, e[1:], env)
            v = None
            for x in e[1:]:
                v = self.ev(x, env)
            return v
        if h is AND or h is OR:
            v = h is AND
            for i in range(1, len(e)):
                v = self.ev(e[i], env)
                if v.__class__ is Code and i < len(e) - 1:  # R2: the rest
                    return code_andor(self, h, v, partial(self.ev, [h, *e[i + 1 :]], env))
                if (v is False or v is None) == (h is AND):
                    return False if h is AND else v
            return v if h is AND else False
        if h is COND:
            return self.ev_cond(e, 1, env)
        try:
            f = self.ev(h, env)
            args = [self.ev(x, env) for x in e[1:]]
            if self.generating and id(f) in self.effect_names:
                return effect_call(self, f, args)  # R6
            return self.apply(f, args)
        except StageError:
            raise
        except LangError as ex:
            raise locate(ex, e) from None
        except HOST_ERRORS as ex:
            raise locate(host_error(ex), e) from ex

    def ev_cond(self, e: Ast, i: int, env: Env) -> Value:
        """(cond clause ...) from clause i: R2 for a test that is code."""
        for j in range(i, len(e)):
            clause = e[j]
            if clause[0] is ELSE:
                return self.ev(clause[1], env)
            t = self.ev(clause[0], env)
            if t.__class__ is Code:
                return code_if(
                    self, t, partial(self.ev, clause[1], env), partial(self.ev_cond, e, j + 1, env)
                )
            if t is not False and t is not None:
                return self.ev(clause[1], env)
        return None

    def compiled_fn(
        self, e: Ast, env: Env, name: str | None = None
    ) -> Callable[..., Value] | None:
        """The compiled Python function for the fn form e, if it has one and
        none of its free names is a local variable here."""
        hit = self.fn_cache.get(id(e))
        if hit is None:
            f, free = compile_fn(self, e[1], e[2], name)
            hit = self.fn_cache[id(e)] = (e, f, free)
            if f is not None:
                self.fn_src[id(f)] = e
        _, f, free = hit
        if f is None or free is None or any(v in env for v in free):
            return None
        return f

    def apply(self, f: Value, args: list[Value]) -> Value:
        if isinstance(f, Closure):
            if len(args) != len(f.params):
                raise LangError(
                    f"arity: {show(f)} wants {len(f.params)} got {len(args)}"
                )
            env2 = dict(f.env)
            if self.generating and any(a.__class__ is Code for a in args):
                body = f.body  # R3: a parameter bound to code is a genlet
                return bind(
                    self, list(zip(f.params, args)), env2, lambda en: self.ev(body, en)
                )
            for p, a in zip(f.params, args):
                env2[p] = a
            return self.ev(f.body, env2)
        if callable(f):
            # Compiled by --compile: given code, or while generating, it
            # runs interpreted, where the rules of 43 apply.
            if (
                self.compile_mode
                and id(f) in self.fn_src
                and (self.generating or any(a.__class__ is Code for a in args))
            ):
                src = self.fn_src[id(f)]
                return self.apply(Closure(src[1], src[2], {}), args)
            return f(*args)
        raise LangError("not a function: " + show(f))

    # -------- building code at stage n >= 1
    #
    # acc collects the generated variables free in the result and its virtual
    # bindings. Each binder enters the current Scope while its body is built,
    # and leaves it after.
    def bind_body(self, qs: list[GSym], e: Ast, env: Env, n: int, acc: Acc) -> Ast:
        sc = self.in_scope.local
        sc.extend(qs)
        inner = Acc()
        try:
            r = self.build(e, env, n, inner)
        finally:
            del sc[len(sc) - len(qs) :]
        if n == 1 and inner.vb:
            # A virtual binding that mentions one of these binders cannot float
            # past them: it lands here, just inside the binder. (MetaOCaml's
            # rule: the explicit locus or the binder dominating all the free
            # variables, whichever is narrower -- so genlet never extrudes.)
            bound = set(qs)
            r = inner.settle(r, lambda b, placed: bool(b.fv & (bound | placed)))
        acc.fv |= inner.fv.difference(qs)
        acc.add_vb(inner.vb, inner.cand)
        return r

    def guarded(self, acc: Acc, builders: list[Callable[[Acc], Ast]]) -> list[Ast]:
        """Build the parts of a form that run only conditionally (the branches
        of an if, the rest of a cond, and or or), each into its own Acc.

        A genlet binding with no explicit locus that a part uses becomes a
        *candidate* for a Slot around that part, and so do bindings that
        depend on one. It is not placed yet: a use built later (after the if,
        or in an enclosing test) may still turn up. When it lands (place):
        - if some use is outside every slot, it runs whenever the code does,
          so it lands where it would have without branches (once);
        - otherwise it goes into each slot that uses it, so it is never
          computed before the test that guards it.
        A binding that every part uses directly, such as both branches of an
        if, runs on every path, so it is not a candidate either."""
        parts = []
        for b in builders:
            a = Acc()
            parts.append((a, b(a)))
        direct = [{r.var for r in a.vb if r.var not in a.cand} for a, _ in parts]
        everywhere = set.intersection(*direct) if len(parts) > 1 else set()
        out = []
        for a, ast in parts:
            key: SlotKey | None = None
            mine: set[GSym] = set()
            for r in a.vb:
                if r.kind != "let" or r.var in a.cand or r.var in everywhere:
                    continue
                if r.locus is None or r.fv & mine:
                    key = key or SlotKey()
                    a.cand[r.var] = frozenset([key])
                    mine.add(r.var)
            acc.fv |= a.fv
            acc.add_vb(a.vb, a.cand)
            out.append(Slot(key, ast) if key else ast)
        return out

    def build_into(self, e: Ast, env: Env, n: int) -> Callable[[Acc], Ast]:
        """A part for guarded: code for e, built into the Acc it is given."""
        return lambda a: self.build(e, env, n, a)

    def build_cond(self, clauses: list[Any], env: Env, n: int, acc: Acc) -> list[Any]:
        """The clauses of a cond at stage 1, with branch-local bindings placed:
        each clause's body is guarded by its test, and the clauses after it by
        the test failing. Bindings local to those later clauses go around a
        nested cond in an else clause."""
        test, body = clauses[0]
        if test is ELSE:
            return [[ELSE, self.build(body, env, n, acc)]]
        t = self.build(test, env, n, acc)
        rest = clauses[1:]
        if not rest:
            (b,) = self.guarded(acc, [lambda a: self.build(body, env, n, a)])
            return [[t, b]]
        if len(rest) == 1 and rest[0][0] is ELSE:
            b, r = self.guarded(
                acc,
                [self.build_into(x, env, n) for x in (body, rest[0][1])],
            )
            return [[t, b], [ELSE, r]]
        rest_ast: list[Ast] = [None]

        def build_rest(a: Acc) -> Ast:
            rest_ast[0] = [COND] + self.build_cond(rest, env, n, a)
            return rest_ast[0]

        b, r = self.guarded(acc, [lambda a: self.build(body, env, n, a), build_rest])
        return [[t, b]] + (r[1:] if r is rest_ast[0] else [[ELSE, r]])

    def build_andor(
        self, h: Sym, args: list[Any], env: Env, n: int, acc: Acc
    ) -> list[Any]:
        """(and a b ...) / (or a b ...) at stage 1: everything after a runs only
        depending on a's value, so it is guarded like an if branch."""
        first = self.build(args[0], env, n, acc)
        if len(args) == 1:
            return [h, first]
        if len(args) == 2:
            (r,) = self.guarded(acc, [lambda a: self.build(args[1], env, n, a)])
            return [h, first, r]
        rest_ast: list[Ast] = [None]

        def build_rest(a: Acc) -> Ast:
            rest_ast[0] = self.build_andor(h, args[1:], env, n, a)
            return rest_ast[0]

        (r,) = self.guarded(acc, [build_rest])
        return [h, first] + (r[1:] if r is rest_ast[0] else [r])

    def build(self, e: Ast, env: Env, n: int, acc: Acc) -> Ast:
        """Code for e at stage n (see _build). What it makes from a source
        form keeps that form's position, marked as generated."""
        try:
            r = self._build(e, env, n, acc)
        except LangError as ex:
            if getattr(
                ex, "unbound", False
            ):  # name the innermost form that mentions it
                raise locate(ex, e) from None
            raise
        if type(r) is list and isinstance(e, Form) and e.pos:
            r = Form(r, (e.pos[0], e.pos[1], not self.module_build))
        return r

    def _build(self, e: Ast, env: Env, n: int, acc: Acc) -> Ast:
        self.steps += 1
        if isinstance(e, Sym):
            if e in env:
                v = env[e]
                if isinstance(v, Gen):
                    if isinstance(v.sym, GSym):
                        acc.fv.add(v.sym)
                    return v.sym  # a variable, or a constant a block binds (45)
                return lift_value(v)  # cross-stage persistence
            return self.global_name(e, n)
        if not isinstance(e, list) or not e:
            return e
        h = e[0]
        if isinstance(h, Sym) and h in self.splices:
            return self.splice_call(e, env, n, acc)
        self.check_statement(e, h)
        if h in (FN, LET, LETREC):
            src = clip(flat(e), 60)
        if h is FN:
            env2 = dict(env)
            ps = []
            for p in e[1]:
                q = self.fresh(p, src)
                env2[p] = Gen(q)
                ps.append(q)
            return [FN, ps, self.bind_body(ps, e[2], env2, n, acc)]
        if h is LET:
            q = self.fresh(e[1], src)
            env2 = dict(env)
            env2[e[1]] = Gen(q)
            rhs = self.build(e[2], env, n, acc)
            return [LET, q, rhs, self.bind_body([q], e[3], env2, n, acc)]
        if h is LETREC and isinstance(e[1], list):
            env2 = dict(env)
            qs = []
            for name, _ in e[1]:
                q = self.fresh(name, src)
                env2[name] = Gen(q)
                qs.append(q)
            bs = [
                [q, self.bind_body(qs, rhs, env2, n, acc)]
                for q, (_, rhs) in zip(qs, e[1])
            ]
            return [LETREC, bs, self.bind_body(qs, e[2], env2, n, acc)]
        if h is LETREC:
            q = self.fresh(e[1], src)
            env2 = dict(env)
            env2[e[1]] = Gen(q)
            rhs = self.bind_body([q], e[2], env2, n, acc)
            return [LETREC, q, rhs, self.bind_body([q], e[3], env2, n, acc)]
        if h is UNCHECKED:
            if self.module_build:  # kept for the level checker, which skips it
                return [UNCHECKED, self.build(e[1], env, n, acc)]
            return self.build(e[1], env, n, acc)
        if h is QUOTE:
            return e
        if h is DEF and not self.module_build and len(e) == 3 and isinstance(e[1], Sym):
            return [DEF, e[1], self.build(e[2], env, n, acc)]  # a name being defined
        if h is CODE:
            return [CODE, self.build(e[1], env, n + 1, acc)]
        if h is ESC:
            if n == 1 and self.module_build:
                # ~ in stage-0 code, outside any bracket: an error when it
                # runs (a top-level ~ form is expand's, not this).
                return e
            if n == 1:
                c = self.ev(e[1], env)
                if not isinstance(c, Code):
                    raise LangError("~ expects a code value, got " + show(c))
                self.check_scope(c, "splice " + clip(flat(e), 50))
                acc.add_code(c)
                return c.ast
            return [ESC, self.build(e[1], env, n - 1, acc)]
        if n == 1 and h is IF:
            t = self.build(e[1], env, n, acc)
            return [IF, t] + self.guarded(
                acc, [self.build_into(x, env, n) for x in e[2:]]
            )
        if n == 1 and h is COND and len(e) > 1:
            return [COND] + self.build_cond(e[1:], env, n, acc)
        if n == 1 and h in (AND, OR) and len(e) > 1:
            return self.build_andor(h, e[1:], env, n, acc)
        if h is COND:
            return [COND] + [
                [
                    ELSE if c[0] is ELSE else self.build(c[0], env, n, acc),
                    self.build(c[1], env, n, acc),
                ]
                for c in e[1:]
            ]
        return [self.build(x, env, n, acc) for x in e]

    def global_name(self, e: Sym, n: int) -> Ast:
        """Code for name e at stage n, bound by no binder around it: a
        module's own or imported name, an effect, or a module-level name."""
        if self.module_build and self.ctx is not None:  # a module's own or imported name
            q = self.ctx.scope[self.stage].get(e)
            if q is not None:
                return q
            if e in EFFECTS:
                return self.effect(e, self.stage + n - 1)
            if e in PRIVILEGED and not self.ctx.stdlib:
                raise StageError(
                    f"{e.name} is privileged: only the standard library (lib/) may use it. "
                    "Index with at, which drops the check given an index proof"
                )
            return e
        if (
            not self.module_build
            and e not in self.glob
            and e not in self.defined
            and e not in CORE_KEYWORDS
        ):
            ex = LangError(f"unbound variable {e.name} in a bracket, when its code was built")
            ex.unbound = True
            raise ex
        return e  # a module-level name: its binding, read when the code runs

    def check_statement(self, e: Ast, h: Ast) -> None:
        """A statement (44) must start with a splice or a Core form."""
        if type(e) is Statement and h not in CORE_KEYWORDS:
            name = h.name if isinstance(h, Sym) else flat(h)
            raise StageError(
                f"{name} isn't a splice, so `{clip(flat(e), 40)}` isn't a statement: "
                f"a call is written {name}(...)"
            )

    # -------- splices (23)
    def splice_call(self, e: Ast, env: Env, n: int, acc: Acc) -> Ast:
        """(name arg ...), name a splice: call it on syntax closures of the
        arguments, at stage n-1, and put the code it returns in place."""
        f, fixed = self.splices[e[0]]
        here = (self.ctx, self.stage) if self.module_build else None
        args = [Syntax(x, env, n, here) for x in e[1:]]
        if fixed is not None:  # (def~ (name a ... . rest) ...)
            if len(args) < fixed:
                raise LangError(f"splice {e[0].name} needs at least {fixed} arguments")
            args = args[:fixed] + [from_list(args[fixed:])]
        saved, self.module_build = self.module_build, False
        try:
            c = self.apply(f, args)
        except StageError:
            raise
        except LangError as ex:
            w = where(e)
            if w and getattr(ex, "located", False):  # name the call too
                ex.args = (f"{ex.args[0]}\n  expanding {clip(flat(e), 40)} {w}",)
            raise locate(ex, e) from None
        finally:
            self.module_build = saved
        if not isinstance(c, Code):
            raise LangError(f"splice {e[0].name} must return code, got {show(c)}")
        self.check_scope(c, "splice " + clip(flat(e), 50))
        acc.add_code(c)
        return c.ast

    def run_code(self, c: Code) -> Value:
        """(run c), for code c built by brackets."""
        self.check_closed(c)
        for r in c.vb:
            if r.kind == "rec":
                raise StageError(
                    f"run: {r.var.name} was made by genletrec but its "
                    f"with-locus-rec has not placed it"
                )
        ast = closed_ast(c)
        check_core(ast, kernel=False)
        if self.compile_mode:
            thunk = compile_expr(self, ast)
            if thunk is not None:
                return thunk()
        return self.ev(ast, {})

    # ---- builders (31): what brackets build
    def erased(self, v: Value) -> Value:
        """v's erasure: v itself, unless it is a code value built earlier,
        whose erasure is recomputed from how it was made."""
        if not isinstance(v, Code):
            return v
        ok, k = self.const_of(v)
        if ok:
            return k
        how = v.erase
        if how is None:
            raise LangError(
                "not erasable: code built without --erase-check, or open code: "
                + clip(show(v), 50)
            )
        saved, self.builder = self.builder, "eval"
        try:
            if isinstance(how, tuple) and len(how) == 2 and isinstance(how[1], dict):
                return self.erased(
                    self.ev(how[0], how[1])
                )  # a bracket's body, in its environment
            f, args = how  # a primitive's eval meaning, on its arguments' erasures
            return self.erased(f(*[self.erased_deep(a) for a in args]))
        finally:
            self.builder = saved

    def erased_deep(self, v: Value) -> Value:
        if isinstance(v, Pair):
            return Pair(self.erased_deep(v.car), self.erased_deep(v.cdr))
        return self.erased(v)

    def check_erasure(self, c: Code, staged: Value) -> Value:
        """--erase-check: compare what run made of c with c's erasure, the
        unstaged program. A function is compared on every call."""
        st = self.erase_check
        assert st is not None
        self.quiet += 1
        try:
            erased = self.erased(c)
        except (LangError, StageError) as ex:
            st["not erasable"].append(str(ex).split("\n")[0][:100])
            return staged
        finally:
            self.quiet -= 1
        st["runs"] += 1
        return self.compare_erased(staged, erased, "run " + clip(show(c), 50))

    def compare_erased(self, staged: Value, erased: Value, what: str) -> Value:
        st = self.erase_check
        assert st is not None
        if callable(staged) and callable(erased):

            def both(*xs: Value) -> Value:
                if self.comparing:  # a call made while comparing: one run is enough,
                    return self.apply(
                        staged, list(xs)
                    )  # else recursion through a table doubles per level
                self.comparing = True
                try:
                    return compare_call(xs)
                finally:
                    self.comparing = False

            def compare_call(xs: tuple[Value, ...]) -> Value:
                a_err: LangError | StageError | None
                b_err: LangError | StageError | None
                try:
                    a = self.apply(staged, list(xs))
                except (LangError, StageError) as ex:
                    a_err = ex
                else:
                    a_err = None
                saved, self.builder = self.builder, "eval"
                self.quiet += 1
                try:
                    b = self.apply(erased, list(xs))
                    b_err = None
                except (LangError, StageError) as ex:
                    b, b_err = None, ex
                finally:
                    self.builder = saved
                    self.quiet -= 1
                st["calls"] += 1
                args = " ".join(clip(show(x), 20) for x in xs)
                if a_err or b_err:
                    if isinstance(a_err, StageError) and not b_err:
                        # ill-staged, which erasure can't be: not a mismatch
                        st["staging errors"] += 1
                    elif not (a_err and b_err):
                        st["mismatches"].append(
                            f"{what} ({args}): staged "
                            + (f"failed: {a_err}" if a_err else "ran")
                            + ", erased "
                            + (f"failed: {b_err}" if b_err else "ran")
                        )
                    if a_err:
                        raise a_err
                    return a
                return self.compare_erased(a, b, f"{what} ({args})")

            return both
        if not callable(staged) and not callable(erased):
            try:
                same = self.equal(staged, erased)
            except LangError:
                same = True  # code or functions inside: not comparable
            if not same:
                st["mismatches"].append(
                    f"{what}: staged {clip(show(staged), 40)}, erased {clip(show(erased), 40)}"
                )
        return staged

    def datum_of(self, body: Ast, env: Env) -> Value:
        """A bracket under the datum builder: its body as data, with each
        escape's value (data too) in its place. Names are plain symbols."""

        def walk(a: Ast) -> Value:
            if isinstance(a, Sym):
                return S(a.name)
            if isinstance(a, Const):
                return a.v
            if isinstance(a, list) and a:
                if a[0] is ESC:
                    v = self.ev(a[1], env)
                    if isinstance(v, Code):
                        raise LangError(
                            "datum builder: an escape returned code, not data"
                        )
                    return v
                if a[0] is QUOTE:
                    return from_list([QUOTE, datum(a[1])])
                if a[0] is CODE:
                    raise LangError("datum builder: nested brackets aren't supported")
                return from_list([walk(x) for x in a])
            return a

        return walk(body)

    def effect(self, e: Sym, stage: int) -> Ast:
        """An effect named in a module's source, in code that runs at stage."""
        ctx = self.ctx
        assert ctx is not None  # only a module's source names effects
        if ctx.program and stage >= 0:
            return e  # main's own code, or code it generates
        if stage < 0 and e is READ_FILE:  # a build may read its own package
            return lift_value(package_reader(ctx.dir))
        if stage < 0 and self.splice_body:
            # A surface splice's body runs while generating, where an effect
            # is generated, not performed (R6): the module needs the
            # authority to name it in the code it generates.
            return lift_value(generated_effect(self, e, self.effect(e, 0)))
        if stage < 0:
            raise StageError(
                f"{e.name} is an effect, and stage -1 code has none: "
                "a build must be deterministic (read-file reads only the package)"
            )
        raise StageError(
            f"{e.name} is an effect, and only the program has it: "
            f"{os.path.basename(ctx.path)} must take it as an argument"
        )

    def in_module[T](self, ctx: ModCtx | None, stage: int, f: Callable[[], T]) -> T:
        """f() with ctx's names and splices in scope at stage."""
        saved = self.module_build, self.ctx, self.stage, self.splices
        self.module_build, self.ctx, self.stage = True, ctx, stage
        if ctx is not None:
            self.splices = ctx.splices
        try:
            return f()
        finally:
            self.module_build, self.ctx, self.stage, self.splices = saved

    def code_of(self, s: Syntax, binds: list[Value]) -> Code:
        """Build syntax closure s in its own scope, plus binds: a list of
        (name . code of a variable) the expansion supplies."""
        env = dict(s.env)
        for b in reversed(binds):  # the first binding of a name wins
            if not (
                isinstance(b, Pair)
                and isinstance(b.car, Sym)
                and isinstance(b.cdr, Code)
                and (isinstance(b.cdr.ast, GSym) or atomic(b.cdr.ast))
            ):
                raise LangError(
                    "code-of: binds must be (name . code of a variable or a constant) "
                    "pairs, got " + show(b)
                )
            env[b.car] = Gen(b.cdr.ast)
        acc = Acc()
        # Building is never generating (43): a splice the syntax calls, or a
        # ~ in it, runs as it does anywhere else, even when a surface
        # splice's body (45) asked for the code.
        saved_gen, self.generating = self.generating, 0
        try:
            if s.module is None:
                saved, self.module_build = self.module_build, False
                try:
                    ast = self.build(s.datum, env, s.n, acc)
                finally:
                    self.module_build = saved
            else:
                ast = self.in_module(*s.module, lambda: self.build(s.datum, env, s.n, acc))
        finally:
            self.generating = saved_gen
        return acc.code(ast)

    def build_module(self, e: Ast, stage: int = 0) -> Ast:
        """Build a form of the current module as code at level 1 (the file
        is a bracket): its stage-0 code, or with stage -1 a def~ body or the
        expression of a top-level ~."""

        def go() -> Code:
            acc = Acc()
            return acc.code(self.build(e, {}, 1, acc))

        return closed_ast(self.in_module(self.ctx, stage, go))

    def expand(self, form: Ast) -> list[Any]:
        """A top-level form as a list of Core forms (none if it only acts at
        stage -1): (def~ ...) defines at stage -1, and ~e runs e now and puts
        the code it returns in its place. That code, and the code a top-level
        splice call returns, may be definitions (top_forms). (import ...)
        makes another module's names visible (25)."""
        ctx = self.ctx
        if not (isinstance(form, list) and form):
            return [form]
        h = form[0]
        if h is DEF_SPLICE:
            if isinstance(form[1], list):  # (def~ (name . params) body ...): a splice
                name, params, fixed = form[1][0], form[1][1:], None
                self.check_splice_name(name, form)
                if DOT in params:  # a rest parameter gets the remaining arguments
                    fixed = params.index(DOT)
                    params = params[:fixed] + params[fixed + 1 :]
                body = body_of(form[2:])
                surface = isinstance(body, list) and bool(body) and body[0] is SPLICE_ARGS
                saved_sb, self.splice_body = self.splice_body, surface
                try:
                    fn = self.build_module([FN, params, body], -1)
                finally:
                    self.splice_body = saved_sb
                # A surface splice's body is interpreted while generating:
                # its fn must have its source, so the def~ isn't compiled
                # around it (--compile).
                saved_cm, self.compile_mode = self.compile_mode, self.compile_mode and not surface
                try:
                    f = self.ev(fn, {})
                finally:
                    self.compile_mode = saved_cm
                f.name = name.name
                self.splices[name] = (f, fixed)
                if ctx is not None:
                    ctx.own_splices.add(name)
            else:  # (def~ name e): a stage -1 value, for splices to use
                q = self.define_here(form[1], -1, form)
                self.glob[q] = self.ev(self.build_module(form[2], -1), {})
            return []
        if h is IMPORT or h is IMPORT_SPLICE:
            return self.import_module(form, 0 if h is IMPORT else -1)
        if h is LOAD:
            return self.include(form)
        if h is EXPORT:
            if ctx is None or not all(isinstance(x, Sym) for x in form[1:]):
                raise LangError("export: expected (export name ...) in a module")
            ctx.exports = (ctx.exports or []) + list(form[1:])
            return []
        if h is ESC:
            c = self.ev(self.build_module(form[1], -1), {})
            if not isinstance(c, Code):
                raise LangError("a top-level ~ must return code, got " + show(c))
            self.check_closed(c)
            ast = closed_ast(c)
            return self.top_forms(at(form, ast) if isinstance(ast, list) else ast)
        if h is DEF:
            name = form[1][0] if isinstance(form[1], list) and form[1] else form[1]
            if isinstance(name, Sym) and name in self.splices:
                raise StageError(
                    f"{show(name)} is a splice, so it can't be defined with def: rename it"
                )
        if h is DEF and isinstance(form[1], list):  # (def (f x ...) body ...)
            q = self.define_here(form[1][0], 0, form)
            sd = staged_def(form[1][0], form[1][1:], body_of(form[2:]))
            if sd is not None:  # (def (f [k] x) ...): a staged function (43)
                return [at(form, [DEF, q, self.build_module(at(form, sd))])]
            fn = self.build_module(at(form, [FN, form[1][1:], body_of(form[2:])]))
            return [at(form, [DEF, [q, *fn[1]], fn[2]])]
        if h is DEF and len(form) == 3 and isinstance(form[1], Sym):
            q = self.define_here(form[1], 0, form)
            return [at(form, [DEF, q, self.build_module(form[2])])]
        if h is DEF:
            return [form]  # malformed: the checker reports it
        if isinstance(h, Sym) and h in self.splices:  # may expand to definitions
            return self.top_forms(self.build_module(form))
        return [self.build_module(form)]

    def define_here(self, name: Sym, stage: int, form: Ast) -> Sym:
        """Define name in the current module, once: a second definition of
        a name at one stage is an error, not a silent redefinition. One
        exception: an experiment a program loads may redefine what an earlier
        load defined, since each is a whole program, run to reuse it (21
        loads 02 and then 19, which both define prog)."""
        ctx = self.ctx
        if ctx is None:
            return name
        file = form.pos[0] if isinstance(form, Form) and form.pos else ""
        prev = ctx.made.get((name, stage))
        if prev is not None:
            own = ctx.own_file or source(ctx.path)
            loads = prev[0] not in ("", own) and file not in ("", own) and prev[0] != file
            if not loads:
                first = f" (first {prev[1]})" if prev[1] else ""
                raise StageError(f"{name.name} is defined twice{first}: rename one of them")
        ctx.made[(name, stage)] = (file, where(form))
        return ctx.define(name, stage)

    def check_splice_name(self, name: Sym, form: Ast) -> None:
        """A splice can't take the name of a function the module can see: a
        call of it would silently become a splice call."""
        ctx = self.ctx
        if ctx is None or ctx.stdlib:
            return
        if name in ctx.own or name in ctx.scope[0] or (name in self.glob and name not in self.splices):
            what = "defined here" if name in ctx.own else "a function here"
            raise StageError(
                f"{name.name} is {what}, so a splice can't take its name: rename the splice"
            )

    def top_forms(self, ast: Ast) -> list[Any]:
        """Code that a top-level splice call or ~ returned, as top-level
        forms: a do whose parts include definitions is split up, and a
        (def~ name e) takes effect at once. The names it defines become the
        module's, and the names it mentions are resolved in the module (a
        derive-* names functions it computed, with gen-global)."""
        ctx = self.ctx
        if isinstance(ast, list) and ast and ast[0] is DEF_SPLICE:
            q = self.define_here(ast[1], -1, ast)
            self.glob[q] = self.ev(ast[2], {})
            return []
        if (
            isinstance(ast, list)
            and ast
            and ast[0] is DO
            and any(defines(x) for x in ast[1:])
        ):
            for x in ast[1:]:  # letrec*: they may refer to each other
                if isinstance(x, list) and x and x[0] is DEF and ctx is not None:
                    ctx.define(x[1], 0)
            return [f for x in ast[1:] for f in self.top_forms(x)]
        if isinstance(ast, list) and ast and ast[0] is DEF:
            q = self.define_here(ast[1], 0, ast)
            return [at(ast, [DEF, q, self.resolve_names(ast[2])])]
        return [self.resolve_names(ast)]

    def resolve_names(self, a: Ast) -> Ast:
        """a with the names gen-global computed resolved: each must be a
        stage-0 definition of the module the splice was called from."""
        if isinstance(a, GlobalRef):
            own = self.ctx.own.get(a.name) if self.ctx is not None else None
            if own is None or own[0] != 0:
                raise StageError(
                    f"gen-global: {a.name.name} isn't defined in this module, and a splice "
                    "can name only the calling module's own definitions"
                )
            return own[1]
        if isinstance(a, Slot):
            return Slot(a.key, self.resolve_names(a.ast))
        if not isinstance(a, list) or not a or a[0] is QUOTE:
            return a
        return at(a, [self.resolve_names(x) for x in a])

    def expand_forms(self, forms: list[Any], ctx: ModCtx | None = None) -> list[Any]:
        """Expand a file's forms in module ctx (the prelude's if None)."""
        saved = self.ctx, self.splices
        if ctx is not None:
            self.ctx, self.splices = ctx, ctx.splices
            for f in forms:  # module scope is letrec*: forward references are fine
                if isinstance(f, list) and len(f) >= 3 and f[0] is DEF:
                    name = f[1][0] if isinstance(f[1], list) and f[1] else f[1]
                    if isinstance(name, Sym):
                        ctx.define(name, 0)
                elif (
                    isinstance(f, list)
                    and len(f) == 3
                    and f[0] is DEF_SPLICE
                    and isinstance(f[1], Sym)
                ):
                    ctx.define(f[1], -1)
        else:
            self.ctx = None
        out = []
        module = (ctx.path, ctx.base) if ctx is not None else ("<prelude>", 0)
        seen: dict[str, int] = {}
        try:
            for f in forms:
                ns = form_namespace(module, f, seen)
                try:
                    with SERIAL.within((ns,)), self.in_arena(f"the top-level form {where(f)}"):
                        made = self.expand(f)
                except (LangError, StageError) as ex:
                    raise locate(ex, f) from None
                for j, g in enumerate(made, 1):
                    if isinstance(g, list):
                        self.form_place[id(g)] = (ns, 0, j)
                out.extend(made)
        finally:
            self.ctx, self.splices = saved
            if ctx is not None:
                self.defined.update(q for _, q in ctx.own.values())
        return out

    def include(self, form: Ast) -> list[Any]:
        """(load "file") at the top of a program: the file's forms, expanded
        in the program's own scope as if written here, and run silently. So a
        program can reuse another program's definitions (21 measures 02, 17,
        18 and 19). Not for libraries: they are imported."""
        ctx = self.ctx
        if ctx is None or not ctx.program:
            raise StageError(
                "load is an effect, and only the program has it: import a library instead"
            )
        if len(form) != 2 or not isinstance(form[1], str):
            raise LangError('load: expected (load "file")')
        path = os.path.normpath(os.path.join(ctx.dir, form[1]))
        with open(path) as f:
            forms = self.read_forms(f.read(), path)
        return [[QUIET, True], *self.expand_forms(forms, ctx), [QUIET, False]]

    def program_ctx(self, path: str) -> ModCtx:
        """The scope of a program file (or one run with load): its stage -1
        definitions are its own, its stage-0 ones plain globals."""
        return ModCtx(
            os.path.abspath(path), 0, {0, -1}, self.prelude_splices, program=True
        )

    # -------- modules (25)
    def import_module(self, form: Ast, stage: int) -> list[Any]:
        """(import "file" spec ...) or (import~ ...): instantiate the module
        for the phase that the importer's stage-`stage` code runs at, and make
        its exports visible to that code. A spec is a name, or (name new) to
        rename it; with none, everything it exports. -> the forms to run: an
        instance's own forms the first time it is made, if they run with the
        importer's (phase 0); a phase below 0 has run already."""
        ctx = self.ctx
        if ctx is None or len(form) < 2 or not isinstance(form[1], str):
            raise LangError(
                f'{form[0].name}: expected ({form[0].name} "file" name ...)'
            )
        path = os.path.normpath(os.path.join(ctx.dir, form[1]))
        inst, forms = self.instantiate(path, ctx.base + stage)
        exported = (
            inst.exports if inst.exports is not None else [*inst.own, *inst.own_splices]
        )
        specs = form[2:] or exported
        for spec in specs:
            old, new = (
                (spec[0], spec[1])
                if isinstance(spec, list) and len(spec) == 2
                else (spec, spec)
            )
            if not (isinstance(old, Sym) and isinstance(new, Sym)):
                raise LangError(f"{form[0].name}: bad spec {flat(spec)}")
            if old not in exported:
                raise LangError(f"{form[1]} doesn't export {old.name}")
            if old in inst.splices and old not in inst.own:  # a splice
                if stage != 0:
                    continue  # import~ brings values for stage -1 code, not splices
                if new in ctx.splices and ctx.splices[new] is not inst.splices[old]:
                    raise StageError(
                        f"{new.name} is already a splice here: rename it on import, ({old.name} other)"
                    )
                ctx.splices[new] = inst.splices[old]
                continue
            st, q = (
                inst.own[old] if old in inst.own else (0, inst.scope[0].get(old, old))
            )
            to = (
                stage + st
            )  # its stage-0 names to the importing stage; its -1 names one below
            if to not in ctx.scope:
                continue  # nothing in this module runs at that stage
            prev = ctx.scope[to].get(new)
            if prev is not None and prev is not q:
                raise StageError(
                    f"{new.name} is imported twice: rename one, ({old.name} other)"
                )
            if to == 0 and new in ctx.own and ctx.own[new][0] == 0:
                raise StageError(
                    f"{new.name} is defined here and imported from {form[1]}: rename the import"
                )
            ctx.scope[to][new] = q
        return forms

    def instantiate(self, path: str, phase: int) -> tuple[ModCtx, list[Any]]:
        """The instance of module path for phase, made the first time: its
        forms are expanded in a scope of its own, so its names are its own.
        -> (ModCtx, forms still to run)."""
        key = (path, phase)
        if key in self.instances:
            return self.instances[key], []
        if key in self.loading:
            raise LangError(f"import cycle through {os.path.basename(path)}")
        if not os.path.exists(path):
            raise LangError(f"import: no module {path}")
        self.loading.add(key)
        try:
            with open(path) as f:
                src = f.read()
            ctx = ModCtx(path, phase, {0, -1}, self.prelude_splices)
            forms = self.expand_forms(self.read_forms(src, path), ctx)
        finally:
            self.loading.discard(key)
        self.instances[key] = ctx
        if phase < 0:  # needed while the importer is built: run it now
            self.run_forms(forms)
            return ctx, []
        return ctx, forms

    # -------- reading
    def read_forms(self, src: str, path: str) -> list[Any]:
        """A file's forms: a .ella file in the surface syntax, read by
        lib/surface.eb (44), anything else as S-expressions."""
        if not path.endswith(".ella"):
            return parse(tokenize(src), source(path))
        try:
            d = self.call_stdlib("surface.eb", "surface-read", [src])
        except LangError as ex:
            raise LangError(f"{os.path.basename(path)}: {ex}") from None
        return [forms_of(x, source(path)) for x in to_list(d)]

    def call_stdlib(self, lib: str, name: str, args: list[Value]) -> Value:
        """Call function name of lib/<lib>, an eb module the implementation
        itself uses (the surface syntax's reader and printer, 44, 46)."""
        # The reader and printer are data in, data out: they run compiled
        # (PyGen) whatever the program's mode, 4x faster interpreted (47).
        saved_cm, self.compile_mode = self.compile_mode, True
        try:
            inst, _ = self.instantiate(os.path.join(STDLIB, "lib", lib), -1)
        finally:
            self.compile_mode = saved_cm
        _, q = inst.own[S(name)]
        saved = self.ctx, self.splices, self.module_build, self.generating
        self.generating = 0
        try:
            return self.apply(self.glob[q], args)
        finally:
            self.ctx, self.splices, self.module_build, self.generating = saved

    # -------- top level
    def run_src(self, src: str, file: str = "prelude") -> Value:
        return self.run_forms(self.expand_forms(parse(tokenize(src), file)))

    # -------- the generation cache (32)
    # A def whose value is computed is generation, a pure function of the
    # content of its definition and of every definition it reaches (§7.10),
    # as compiled definitions are in Unison. Its key hashes those, by strongly
    # connected components of the definitions (so recursion is fine and the
    # order of definitions isn't) and the implementation itself; not where any
    # counter stands, since a form numbers what it makes by place (35). Its
    # entry is an image
    # of the value. A def that reaches an effect, or a stage-0 set!, is
    # evaluated every time; so is one whose value is a resource.
    def core_canon(
        self,
        a: Ast,
        gm: dict[GSym, int],
        deps: set[Sym],
        flags: set[str],
        level: int = 0,
    ) -> Canon:
        """Core a as a hashable tuple: binders numbered by first occurrence,
        positions kept (code built from a form carries them). Collects the
        module-level names a mentions in deps, and in flags why it isn't
        pure."""
        if isinstance(a, GSym):
            if isinstance(a.key, tuple):  # a binder: by first occurrence
                return ("g", gm.setdefault(a, len(gm)))
            return ("c", a.base, a.key)
        if isinstance(a, Sym):
            if a in EFFECTS or a in WRITES_STATE:
                flags.add("effect")
            deps.add(a)
            return sym_canon(a)
        if isinstance(a, Const):
            return ("k", self.value_canon(a.v, deps, flags))
        if isinstance(a, list):
            if a and a[0] is QUOTE:
                return (
                    "quote",
                    self.value_canon(datum(a[1]) if len(a) > 1 else None, set(), flags),
                )
            if a and a[0] is SET and level == 0:
                flags.add("set!")
            lv = (
                level + 1
                if a and a[0] is CODE
                else level - 1
                if a and a[0] is ESC
                else level
            )
            pos = a.pos if isinstance(a, Form) else None
            return ("(", pos, tuple(self.core_canon(x, gm, deps, flags, lv) for x in a))
        if isinstance(a, Slot):
            return ("slot", self.core_canon(a.ast, gm, deps, flags, level))
        return self.value_canon(a, deps, flags)

    def value_canon(
        self, v: Value, deps: set[Sym], flags: set[str], seen: set[int] | None = None
    ) -> Canon:
        """A stage-0 value as a hashable tuple, by content."""
        if v is None or isinstance(v, (bool, int, float, str, bytes)):
            return (type(v).__name__, v)
        if isinstance(v, GSym):
            return ("gsym", v.base, v.key)
        if isinstance(v, Sym):
            return sym_canon(v)
        seen = seen or set()
        if id(v) in seen:
            return ("cycle",)
        seen = seen | {id(v)}
        if isinstance(v, Pair):
            items = []
            while isinstance(v, Pair):
                items.append(self.value_canon(v.car, deps, flags, seen))
                v = v.cdr
            return ("list", tuple(items), self.value_canon(v, deps, flags, seen))
        if isinstance(v, (list, tuple)):
            return ("tuple", tuple(self.value_canon(x, deps, flags, seen) for x in v))
        if isinstance(v, Record):
            return (
                "record",
                sym_canon(v.tag),
                self.value_canon(tuple(v.vals), deps, flags, seen),
            )
        if isinstance(v, Vector):
            return ("vector", self.value_canon(v.items, deps, flags, seen))
        if isinstance(v, PMap):
            return (
                "map",
                tuple(
                    sorted(
                        (
                            repr(self.value_canon(k, deps, flags, seen)),
                            self.value_canon(x, deps, flags, seen),
                        )
                        for k, x in v.entries()
                    )
                ),
            )
        if isinstance(v, Closure):
            fn = self.core_canon([FN, v.params, v.body], {}, deps, flags)
            env = tuple(
                sorted(
                    (k.name, self.value_canon(x, deps, flags, seen))
                    for k, x in v.env.items()
                )
            )
            return ("closure", fn, env)
        if isinstance(v, Code):
            return ("code", self.core_canon(closed_ast(v), {}, deps, flags))
        if callable(v) and id(v) in prim_names(self):
            return ("prim", prim_names(self)[id(v)])
        flags.add("unhashable")
        return ("?",)

    def def_node(self, name: Sym) -> tuple[Canon, list[Sym], tuple[Any, ...], set[str]]:
        """(canon, the definitions it mentions, leaves, flags) for a def."""
        form = self.def_core[name]
        memo = self._def_node.get(name)
        if memo is not None and memo[0] is form:
            return memo[1]
        deps: set[Sym] = set()
        flags: set[str] = set()
        canon = self.core_canon(form, {}, deps, flags)
        defs, leaves = [], []
        for d in sorted(deps, key=lambda d: repr(sym_canon(d))):
            if d in self.def_core:
                defs.append(d)
            elif d in self.glob:
                leaves.append(
                    (sym_canon(d), self.value_canon(self.glob[d], set(), flags))
                )
        r = canon, defs, tuple(leaves), flags
        self._def_node[name] = (form, r)
        return r

    def def_hash(self, name: Sym) -> tuple[str, bool]:
        """-> (hash of name's definition and all it reaches, impure?)"""
        memo = self._def_hash
        if name in memo:
            return memo[name]
        index: dict[Sym, int] = {}
        low: dict[Sym, int] = {}
        stack: list[Sym] = []
        on: set[Sym] = set()

        def strong(v: Sym) -> None:  # Tarjan
            index[v] = low[v] = len(index)
            stack.append(v)
            on.add(v)
            for w in self.def_node(v)[1]:
                if w in memo:
                    continue
                if w not in index:
                    strong(w)
                    low[v] = min(low[v], low[w])
                elif w in on:
                    low[v] = min(low[v], index[w])
            if low[v] == index[v]:
                comp = []
                while True:
                    w = stack.pop()
                    on.discard(w)
                    comp.append(w)
                    if w is v:
                        break
                parts, ext, impure = [], set(), False
                for m in comp:
                    canon, defs, leaves, flags = self.def_node(m)
                    parts.append(repr((sym_canon(m), canon, leaves)))
                    impure |= bool(flags)
                    for d in defs:
                        if d not in comp:
                            h, imp = memo[d]
                            ext.add(h)
                            impure |= imp
                h = hashlib.blake2b(
                    repr((sorted(parts), sorted(ext))).encode(), digest_size=16
                ).hexdigest()
                for m in comp:
                    memo[m] = (
                        hashlib.blake2b(
                            f"{h} {sym_canon(m)!r}".encode(), digest_size=16
                        ).hexdigest(),
                        impure,
                    )

        strong(name)
        return memo[name]

    def cached_def(self, name: Sym, rhs: Ast) -> Value:
        """The value of (def name rhs), from the cache if it is there."""
        assert self.cache is not None
        st = self.cache["stats"]
        h, impure = self.def_hash(name)
        trace = self.cache["trace"]
        if impure:
            st["effects"] += 1
            trace and print(f"cache: {name.name}: effects", file=sys.stderr)
            return self.ev(rhs, {})
        key = hashlib.blake2b(
            repr(
                (msp_version(), self.compile_mode, h)
            ).encode(),
            digest_size=16,
        ).hexdigest()
        path = os.path.join(self.cache["dir"], key + ".img")
        if os.path.exists(path):
            t0 = time.perf_counter()
            with open(path, "rb") as f:
                data = f.read()
            v = image_loads(self, data, cache=True)
            st["hits"] += 1
            st["loading"] += time.perf_counter() - t0
            st["saved"] += pickle.loads(data)[0]["seconds"]
            trace and print(f"cache: {name.name}: hit", file=sys.stderr)
            return v
        t0 = time.perf_counter()
        v = self.ev(rhs, {})
        t = time.perf_counter() - t0
        try:
            data = image_dumps(
                self,
                v,
                {"seconds": t},
            )
        except NotImageable:
            st["not imageable"] += 1
            trace and print(f"cache: {name.name}: not imageable", file=sys.stderr)
            return v
        tmp = path + f".{os.getpid()}.tmp"
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
        st["stored"] += 1
        trace and print(f"cache: {name.name}: stored", file=sys.stderr)
        return v

    @contextlib.contextmanager
    def in_arena(self, what: str) -> Iterator[None]:
        """Run in a new arena (49): each top-level form, and with-arena."""
        saved, self.arena = self.arena, Arena(what)
        try:
            yield
        finally:
            self.arena = saved

    def run_forms(self, forms: list[Any]) -> Value:
        """Run forms that expand made."""
        result = None
        if self.cache is not None:  # module scope is letrec*: forward references
            for form in forms:
                if isinstance(form, list) and len(form) >= 3 and form[0] is DEF:
                    name = form[1][0] if isinstance(form[1], list) else form[1]
                    if name not in self.def_core:
                        self.def_core[name] = form
                        self._def_hash.clear()
        for form in forms:
            place = self.form_place.pop(id(form), None)
            with (
                SERIAL.within(place) if place else contextlib.nullcontext(),
                self.in_arena(f"the top-level form {where(form)}"),
            ):
                if isinstance(form, list) and form and form[0] is DEF:
                    if self.cache is not None:
                        name = form[1][0] if isinstance(form[1], list) else form[1]
                        if self.def_core.get(name) is not form:  # defined again
                            self.def_core[name] = form
                            self._def_hash.clear()
                    if isinstance(form[1], list):  # (def (f x y) body)
                        name, params = form[1][0], form[1][1:]
                        body = form[2] if len(form) == 3 else [DO] + form[2:]
                        v = None
                        self.fn_asts[name] = [FN, params, body]
                        if self.compile_mode:
                            v = self.compiled_fn([FN, params, body], {}, name.name)
                        if v is None:
                            v = Closure(params, body, {}, name.name)
                    else:
                        name = form[1]
                        if isinstance(form[2], list) and form[2] and form[2][0] is FN:
                            self.fn_asts[name] = form[2]
                        else:
                            self.fn_asts.pop(name, None)
                        if (
                            self.cache is not None
                            and isinstance(form[2], list)
                            and form[2]
                            and form[2][0] is not QUOTE
                        ):
                            v = self.cached_def(name, form[2])
                        else:
                            v = self.ev(form[2], {})
                        if isinstance(v, Closure) and not v.name:
                            v.name = name.name
                        elif getattr(v, "msp_name", None) == "":
                            v.msp_name = name.name
                    self.glob[name] = v
                else:
                    result = self.ev(form, {})
        return result


# Python errors that mean a mistake in the program, not in msp: they become
# language errors, with a position.
HOST_ERRORS = (
    TypeError,
    ValueError,
    ZeroDivisionError,
    IndexError,
    KeyError,
    OverflowError,
    RecursionError,
)


def locate[E: LangError | StageError](ex: E, e: Ast) -> E:
    """ex, with the position of form e added if it has none yet: the
    innermost form with a known position names where the error happened."""
    w = where(e)
    if w and not getattr(ex, "located", False):
        ex.args = (f"{ex.args[0] if ex.args else ''}\n  {w}",)
        ex.located = True
    return ex


def truthy(v: Value) -> bool:
    return v is not False and v is not None


INF = float("inf")


def equal(a: Value, b: Value) -> bool:
    """Structural equality on stage-0 data (memo keys)."""
    if isinstance(a, Pair) and isinstance(b, Pair):
        return equal(a.car, b.car) and equal(a.cdr, b.cdr)
    if isinstance(a, (Closure, Code)) or callable(a):
        return a is b
    return type(a) == type(b) and a == b


def clip(s: str, n: int = 200) -> str:
    s = " ".join(s.split())
    return s if len(s) <= n else s[: n - 1] + "…"


I64 = 1 << 63


def package_reader(d: str) -> Callable[[str], str]:
    """read-file for stage -1 code: files under d (the module's directory)
    only, so a build reads nothing but its own package (26)."""
    root = os.path.realpath(d)

    def read_file(path: str) -> str:
        full = os.path.realpath(os.path.join(root, path))
        if os.path.commonpath([root, full]) != root:
            raise LangError(f"read-file at stage -1: {path} is outside the package")
        with open(full) as f:
            return f.read()

    return read_file


def sym_canon(s: Sym) -> Canon:
    """A module-level name, by content: a module's names by module and phase."""
    if isinstance(s, QSym):
        return ("q", s.name, s.path, s.phase)
    return ("s", s.name)


_MSP_VERSION: list[str] = []


def msp_version() -> str:
    """A hash of this implementation, every module of the package: a cache
    entry is made by it."""
    if not _MSP_VERSION:
        h = hashlib.blake2b(digest_size=16)
        here = os.path.dirname(os.path.abspath(__file__))
        for name in sorted(os.listdir(here)):
            if name.endswith(".py"):
                with open(os.path.join(here, name), "rb") as f:
                    h.update(name.encode() + b"\0" + f.read())
        _MSP_VERSION.append(h.hexdigest())
    return _MSP_VERSION[0]


def lift_value(v: Value) -> Ast:
    if v is None or isinstance(v, (bool, int, float, str)):
        return v
    if isinstance(v, Sym):
        return [QUOTE, v]
    if isinstance(v, Code):
        # A code value persisted into a later stage stays a code value there.
        return Const(v)
    return Const(v)
