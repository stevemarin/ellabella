"""The evaluator, the bracket builder and placement in eb (roadmap Plan 5,
S2; experiments 52–54).

`lib/eval.eb` is `Interp.ev` and `Interp.apply` written in eb: every form of
stage-0 Core, closures, and the rules of generation (R2 for a test that is
code, R3 for code bound to a name, R6 for an effect). `lib/bracket.eb` is
`Interp.build`: what a bracket makes of its body. `lib/place.eb` is where a
genlet lands: `placement`'s `Acc`, `place` and `strip_slots` call it
(`placement.EB`), and it is `Interp.guarded`. `install` puts them in
their place, so every program evaluation (top-level forms, splices, the
escapes of a bracket, `run`) and every bracket, the file's included, goes
through them.

What they don't do yet is the prototype's, reached through the primitives
below (syntax.EVAL_PRIMS): `set!`/`while` (kernels only) and `run`'s checks
(`Interp.ev` itself, given that one form); `later`'s genlets and staged
functions; what a name outside every binder means and a splice call
(expansion); and the prototype's data, which eb sees through an
interface it can keep when they become eb data: a form is a vector of its
items (`%items`) built from a frame (`%form`), an environment, a closure
and a code value are opaque.
"""

import os
from collections.abc import Callable
from typing import Any

from . import placement
from .interp import HOST_ERRORS, Interp, clip, lift_value, locate, package_reader
from .later import (
    assigns,
    atomic,
    bind,
    code_andor,
    code_if,
    effect_call,
    ev_do,
    generated_effect,
)
from .placement import Acc, Slot, SlotKey
from .printer import flat, show
from .pygen import host_error
from .reader import Form, Statement, at, where
from .syntax import (
    CORE_KEYWORDS,
    EFFECTS,
    EVAL_PRIMS,
    PRIVILEGED,
    STDLIB,
    GlobalRef,
    Syntax,
    datum,
)
from .values import (
    Ast,
    Builder,
    Closure,
    Code,
    Const,
    Gen,
    GSym,
    LangError,
    Pair,
    S,
    StageError,
    Sym,
    Value,
    Vector,
)

EVAL_EB, BRACKET_EB, PLACE_EB, NAMES_EB = "eval.eb", "bracket.eb", "place.eb", "names.eb"


def install_eval_prims(I: Interp, installed: list[Any]) -> None:
    """The primitives lib/eval.eb is written over (syntax.EVAL_PRIMS).
    installed[0] will be the apply install puts in Interp.apply's place."""
    g = I.glob
    views: dict[int, tuple[list[Any], Vector]] = {}  # a form -> its items

    def p(name: str) -> Callable[[Callable[..., Value]], Callable[..., Value]]:
        def deco(f: Callable[..., Value]) -> Callable[..., Value]:
            g[S(name)] = f
            return f

        return deco

    @p("%kind")
    def _kind(e: Value) -> Value:
        if isinstance(e, Sym):
            return S("sym")
        if isinstance(e, Const):
            return S("const")
        if isinstance(e, list):
            return S("form")
        return S("literal")

    @p("%items")
    def _items(e: list[Any]) -> Vector:
        hit = views.get(id(e))
        if hit is None or hit[0] is not e:
            v = Vector.__new__(Vector)  # not Vector(): the meters count those (49)
            v.items = tuple(e)
            hit = views[id(e)] = (e, v)
        return hit[1]

    g[S("%frame")] = lambda: Builder("vector", [], I.arena)
    g[S("%frame-push")] = lambda fr, v: g[S("push!")](fr, v)  # looked up when called
    g[S("%buf")] = lambda: Builder("vector", [], I.arena)  # bracket.eb's and place.eb's (59)

    @p("%var")
    def _var(e: Sym, env: dict[Any, Value]) -> Value:
        if e in env:
            v = env[e]
            if isinstance(v, Gen):
                raise StageError(
                    f"variable {show(e)} is bound at a later stage but used at the current stage"
                )
            return v
        if e in I.glob:
            return I.glob[e]
        raise LangError(f"unbound variable {e.name}")

    g[S("%const-value")] = lambda e: e.v

    @p("%literal")
    def _literal(e: Value) -> Value:
        if isinstance(e, GlobalRef):
            raise LangError(
                f"gen-global: {e.name.name} isn't defined in the module that called the splice"
            )
        return e

    @p("%step!")
    def _step() -> None:
        I.steps += 1

    g[S("%generating?")] = lambda: bool(I.generating)
    g[S("%datum")] = datum

    @p("%ev-py")
    def _ev_py(e: list[Any], env: dict[Any, Value]) -> Value:
        return Interp.ev(I, e, env)  # the prototype's evaluator, one form: it counts its step

    g[S("%closure")] = lambda params, body, env: Closure(params, body, env)
    g[S("%closure?")] = lambda f: isinstance(f, Closure)
    g[S("%closure-params")] = lambda f: f.params
    g[S("%closure-body")] = lambda f: f.body
    g[S("%closure-env")] = lambda f: f.env

    @p("%name!")
    def _name(v: Value, name: Sym) -> None:
        if isinstance(v, Closure):
            v.name = v.name or name.name

    g[S("%env-copy")] = dict

    @p("%env-set!")
    def _env_set(env: dict[Any, Value], x: Sym, v: Value) -> dict[Any, Value]:
        env[x] = v
        return env

    @p("%extend")
    def _extend(env: dict[Any, Value], xs: Value, vs: Builder) -> dict[Any, Value]:
        env2 = dict(env)
        for x, v in zip(xs if isinstance(xs, list) else [xs], vs.data):
            env2[x] = v
        return env2

    g[S("%assigns?")] = lambda body, x: assigns(I, body, x)

    @p("%bind")
    def _bind(xs: Value, vs: Builder, env: dict[Any, Value], body: Value, k: Any) -> Value:
        names = xs if isinstance(xs, list) else [xs]
        return bind(I, list(zip(names, vs.data)), dict(env), k, body)

    g[S("%code-if")] = lambda c, a, b: code_if(I, c, a, b)

    @p("%code-andor")
    def _code_andor(e: list[Any], i: int, v: Code, env: dict[Any, Value]) -> Code:
        return code_andor(I, e[0], v, lambda: I.ev([e[0], *e[i + 1 :]], env))

    g[S("%ev-do")] = lambda e, env: ev_do(I, e[1:], env)
    g[S("%effect?")] = lambda f: id(f) in I.effect_names
    g[S("%effect-call")] = lambda f, args: effect_call(I, f, list(args.data))
    g[S("%hooked?")] = lambda: I.__dict__.get("apply") is not installed[0]
    g[S("%hook-apply")] = lambda f, args: I.apply(f, list(args.data))

    @p("%located")
    def _located(e: list[Any], thunk: Callable[[], Value]) -> Value:
        """thunk(), an application's evaluation: an error in it gets e's
        position if it has none yet, as Interp.ev does."""
        try:
            return thunk()
        except StageError:
            raise
        except LangError as ex:
            raise locate(ex, e) from None
        except HOST_ERRORS as ex:
            raise locate(host_error(ex), e) from ex

    g[S("%callable?")] = callable
    g[S("%call")] = lambda f, args: f(*args.data)
    g[S("%tail-call")] = lambda f, args: False  # a tiered function's body as a tail (72): no tiers here

    @p("%arity-error")
    def _arity(f: Closure, n: int) -> None:
        raise LangError(f"arity: {show(f)} wants {len(f.params)} got {n}")

    @p("%not-a-function")
    def _not_fn(f: Value) -> None:
        raise LangError("not a function: " + show(f))

    # ---- building code (53, lib/bracket.eb)
    g[S("%bound?")] = lambda env, x: x in env
    g[S("%env-ref")] = lambda env, x: env[x]
    g[S("%gen")] = Gen
    g[S("%gen?")] = lambda v: isinstance(v, Gen)
    g[S("%gen-sym")] = lambda v: v.sym
    g[S("%gsym?")] = lambda v: isinstance(v, GSym)
    g[S("%lift")] = lift_value
    g[S("%global-name")] = lambda e, n: I.global_name(e, n)  # names.eb's, once installed
    g[S("%splice?")] = lambda h: isinstance(h, Sym) and h in I.splices
    g[S("%splice-call")] = lambda e, env, n, acc: I.splice_call(e, env, n, acc)
    g[S("%statement-check")] = lambda e, h: I.check_statement(e, h)
    g[S("%src")] = lambda e: clip(flat(e), 60)
    g[S("%fresh")] = lambda x, src: I.fresh(x, src)
    g[S("%form")] = lambda fr: list(fr.data)
    g[S("%form-cat")] = lambda a, b: list(a.data) + list(b.data)
    g[S("%module-build?")] = lambda: bool(I.module_build)
    g[S("%ev")] = lambda e, env: I.ev(e, env)

    @p("%not-code-error")
    def _not_code(c: Value) -> None:
        raise LangError("~ expects a code value, got " + show(c))

    g[S("%check-splice-scope")] = lambda c, e: I.check_scope(c, "splice " + clip(flat(e), 50))
    g[S("%code-ast")] = lambda c: c.ast
    g[S("%acc-new")] = Acc

    @p("%acc-fv!")
    def _acc_fv(acc: Acc, x: GSym) -> None:
        acc.fv.add(x)

    g[S("%acc-add-code!")] = lambda acc, c: acc.add_code(c)

    @p("%acc-join!")
    def _acc_join(acc: Acc, inner: Acc, qs: Builder) -> None:
        acc.fv |= inner.fv.difference(qs.data)
        acc.add_vb(inner.vb, inner.cand)

    @p("%settle")
    def _settle(inner: Acc, r: Ast, qs: Builder) -> Ast:
        """A virtual binding that mentions one of the binders qs can't float
        past them: it lands just inside (Interp.bind_body)."""
        if not inner.vb:
            return r
        bound = set(qs.data)
        return inner.settle(r, lambda b, placed: bool(b.fv & (bound | placed)))

    @p("%in-scope")
    def _in_scope(qs: Builder, thunk: Callable[[], Ast]) -> Ast:
        sc = I.in_scope.local
        sc.extend(qs.data)
        try:
            return thunk()
        finally:
            del sc[len(sc) - len(qs.data) :]

    @p("%guarded")
    def _guarded(acc: Acc, parts: Builder) -> Builder:
        return Builder("vector", I.guarded(acc, list(parts.data)), I.arena)  # place.eb's

    g[S("%slot?")] = lambda a: isinstance(a, Slot)

    @p("%build-located")
    def _build_located(e: Ast, thunk: Callable[[], Ast]) -> Ast:
        """Interp.build's: an unbound name is reported at the innermost form
        that mentions it."""
        try:
            return thunk()
        except LangError as ex:
            if getattr(ex, "unbound", False):
                raise locate(ex, e) from None
            raise

    @p("%positioned")
    def _positioned(r: Ast, e: Ast) -> Ast:
        """What is built from a source form keeps its position, marked as
        generated (unless the file itself is being built)."""
        if type(r) is list and isinstance(e, Form) and e.pos:
            return Form(r, (e.pos[0], e.pos[1], not I.module_build))
        return r

    # ---- placement (54, lib/place.eb)
    @p("%seq")
    def _seq(xs: Any) -> Vector:
        v = Vector.__new__(Vector)  # not Vector(): the meters count those (49)
        v.items = tuple(xs.data if isinstance(xs, Builder) else xs)
        return v

    g[S("%vb-kind")] = lambda r: S(r.kind)
    g[S("%vb-var")] = lambda r: r.var
    g[S("%vb-ast")] = lambda r: r.ast
    g[S("%vb-fv")] = lambda r: r.fv
    g[S("%vb-locus")] = lambda r: r.locus
    g[S("%acc-vb")] = lambda a: a.vb
    g[S("%acc-fv")] = lambda a: a.fv
    g[S("%acc-seen")] = lambda a: a.seen
    g[S("%acc-cand")] = lambda a: a.cand

    @p("%acc-set-vb!")
    def _acc_set_vb(a: Acc, rs: Builder) -> None:
        a.vb = list(rs.data)

    g[S("%list-push!")] = lambda xs, x: xs.append(x)
    g[S("%set-new")] = set
    g[S("%set-copy")] = set
    g[S("%set-has?")] = lambda s, x: x in s
    g[S("%set-empty?")] = lambda s: not s
    g[S("%set-size")] = len
    g[S("%set-meets?")] = lambda a, b: not a.isdisjoint(b)
    g[S("%union")] = lambda a, b: a | b
    g[S("%frozen1")] = lambda x: frozenset([x])

    @p("%set-add!")
    def _set_add(s: set[Any], x: Any) -> set[Any]:
        s.add(x)
        return s

    @p("%set-union!")
    def _set_union(s: set[Any], t: Any) -> set[Any]:
        s |= t
        return s

    @p("%set-minus!")
    def _set_minus(s: set[Any], t: Any) -> set[Any]:
        s -= t
        return s

    @p("%set-keep!")
    def _set_keep(s: set[Any], t: Any) -> set[Any]:
        s &= t
        return s

    g[S("%dict-new")] = dict
    g[S("%dict-get")] = lambda d, k: d.get(k)
    g[S("%dict-has?")] = lambda d, k: k in d
    g[S("%dict-empty?")] = lambda d: not d
    g[S("%dict-pop!")] = lambda d, k: d.pop(k, None)
    g[S("%dict-only")] = lambda d, ks: {k: v for k, v in d.items() if k in ks}

    @p("%dict-set!")
    def _dict_set(d: dict[Any, Any], k: Any, v: Any) -> None:
        d[k] = v

    g[S("%slot-key")] = lambda a: a.key
    g[S("%slot-ast")] = lambda a: a.ast
    g[S("%make-slot")] = Slot
    g[S("%slot-key-new")] = SlotKey
    g[S("%at")] = lambda e, fr: at(e, list(fr.data))
    g[S("%make-code")] = Code
    g[S("%same?")] = lambda a, b: a is b

    # ---- names and splices (55, lib/names.eb)
    states = {"module_build", "ctx", "stage", "splices", "generating", "splice_body"}

    @p("%state")
    def _state(name: Sym) -> Value:
        assert name.name in states
        return getattr(I, name.name)

    @p("%state-set!")
    def _state_set(name: Sym, v: Value) -> None:
        assert name.name in states
        setattr(I, name.name, v)

    @p("%protect")
    def _protect(thunk: Callable[[], Value], after: Callable[[], Value]) -> Value:
        try:
            return thunk()
        finally:
            after()

    g[S("%ctx-splices")] = lambda ctx: ctx.splices
    g[S("%ctx-lookup")] = lambda ctx, stage, e: ctx.scope[stage].get(e)
    g[S("%ctx-stdlib?")] = lambda ctx: ctx.stdlib
    g[S("%ctx-program?")] = lambda ctx: ctx.program
    g[S("%ctx-path")] = lambda ctx: ctx.path
    g[S("%effect-name?")] = lambda e: e in EFFECTS
    g[S("%privileged?")] = lambda e: e in PRIVILEGED
    g[S("%global?")] = lambda e: e in I.glob
    g[S("%defined?")] = lambda e: e in I.defined
    g[S("%keyword?")] = lambda e: e in CORE_KEYWORDS

    @p("%unbound-in-bracket")
    def _unbound(e: Sym) -> None:
        ex = LangError(f"unbound variable {e.name} in a bracket, when its code was built")
        ex.unbound = True
        raise ex

    @p("%stage-error")
    def _stage_error(msg: str) -> None:
        raise StageError(msg)

    @p("%lang-error")
    def _lang_error(msg: str) -> None:
        raise LangError(msg)

    g[S("%package-reader")] = lambda ctx: package_reader(ctx.dir)
    g[S("%generated-effect")] = lambda e, name: generated_effect(I, e, name)
    g[S("%basename")] = os.path.basename
    g[S("%statement?")] = lambda e: type(e) is Statement
    g[S("%clip-flat")] = lambda e, n: clip(flat(e), n)
    g[S("%splice-of")] = lambda h: I.splices[h]
    g[S("%splice-fn")] = lambda sp: sp[0]
    g[S("%splice-fixed")] = lambda sp: sp[1]
    g[S("%here")] = lambda: (I.ctx, I.stage)

    @p("%splice-located")
    def _splice_located(e: list[Any], thunk: Callable[[], Value]) -> Value:
        """A splice's error names the call too (Interp.splice_call)."""
        try:
            return thunk()
        except StageError:
            raise
        except LangError as ex:
            w = where(e)
            if w and getattr(ex, "located", False):
                ex.args = (f"{ex.args[0]}\n  expanding {clip(flat(e), 40)} {w}",)
            raise locate(ex, e) from None

    g[S("%syntax")] = Syntax
    g[S("%syntax-env")] = lambda s: s.env
    g[S("%syntax-datum")] = lambda s: s.datum
    g[S("%syntax-n")] = lambda s: s.n
    g[S("%syntax-module")] = lambda s: s.module
    g[S("%nth")] = lambda t, i: t[i]

    @p("%var-binding?")
    def _var_binding(b: Value) -> bool:
        return (
            isinstance(b, Pair)
            and isinstance(b.car, Sym)
            and isinstance(b.cdr, Code)
            and (isinstance(b.cdr.ast, GSym) or atomic(b.cdr.ast))
        )

    g[S("%acc-code")] = lambda acc, ast: acc.code(ast)
    g[S("%build")] = lambda e, env, n, acc: I.build(e, env, n, acc)

    missing = {S(x) for x in EVAL_PRIMS} - g.keys()
    assert not missing, f"syntax.EVAL_PRIMS names {missing}, which aren't here"


def install(I: Interp) -> None:
    """Evaluate with lib/eval.eb from now on. Its own functions run compiled
    (PyGen), as the surface reader does (call_stdlib), so evaluating them
    never comes back here; the program's run on it, interpreted."""
    installed: list[Any] = [None]
    install_eval_prims(I, installed)
    saved = I.compile_mode
    I.compile_mode = True
    path = os.path.join(STDLIB, "lib", EVAL_EB)
    try:
        inst, _ = I.instantiate(path, -1)
    finally:
        I.compile_mode = saved
    del I.instances[(path, -1)]  # the implementation's, not the program's (25 lists them)
    insts = {EVAL_EB: inst}
    fns = {}
    names = {EVAL_EB: ("eb-ev", "eb-apply"), BRACKET_EB: ("eb-build",),
             PLACE_EB: ("add-vb!", "settle!", "acc-code", "place", "strip-slots", "guarded"),
             NAMES_EB: ("global-name", "effect", "check-statement", "splice-call", "code-of",
                        "in-module")}  # fmt: skip
    for lib, wanted in names.items():
        if lib not in insts:
            I.compile_mode = True
            path2 = os.path.join(STDLIB, "lib", lib)
            try:
                insts[lib], _ = I.instantiate(path2, -1)
            finally:
                I.compile_mode = saved
            del I.instances[(path2, -1)]
        for name in wanted:
            _, q = insts[lib].own[S(name)]
            f = I.glob[q]
            if isinstance(f, Closure):  # it would evaluate itself, forever
                raise LangError(f"{lib}: {name} didn't compile")
            fns[name] = f
    ev, apply = fns["eb-ev"], fns["eb-apply"]
    I.build = fns["eb-build"]  # type: ignore[method-assign]
    for name in names[PLACE_EB]:
        placement.EB[name] = fns[name]
    for name in names[NAMES_EB]:  # Interp.global_name ... in_module
        setattr(I, name.replace("-", "_"), fns[name])
    guarded = fns["guarded"]
    I.guarded = lambda acc, parts: list(  # type: ignore[method-assign,assignment]
        guarded(acc, Builder("vector", list(parts), I.arena)).data
    )
    I.compile_mode = False  # the program is interpreted, by eb
    I.ev = ev  # type: ignore[method-assign]
    installed[0] = lambda f, args: apply(f, Builder("vector", list(args), I.arena))
    I.apply = installed[0]  # type: ignore[method-assign]
