"""The evaluator and the bracket builder in eb (roadmap Plan 5, S2;
experiments 52 and 53).

`lib/eval.eb` is `Interp.ev` and `Interp.apply` written in eb: every form of
stage-0 Core, closures, and the rules of generation (R2 for a test that is
code, R3 for code bound to a name, R6 for an effect). `lib/bracket.eb` is
`Interp.build`: what a bracket makes of its body. `install` puts them in
their place, so every program evaluation (top-level forms, splices, the
escapes of a bracket, `run`) and every bracket, the file's included, goes
through them.

What they don't do yet is the prototype's, reached through the primitives
below (syntax.EVAL_PRIMS): `set!`/`while` (kernels only) and `run`'s checks
(`Interp.ev` itself, given that one form); placing genlets (`Acc`,
`guarded`, `settle`, `later`); what a name outside every binder means and a
splice call (expansion); and the prototype's data, which eb sees through an
interface it can keep when they become eb data: a form is a vector of its
items (`%items`) built from a frame (`%form`), an environment, a closure
and a code value are opaque.
"""

import os
from collections.abc import Callable
from typing import Any

from .interp import HOST_ERRORS, Interp, clip, lift_value, locate
from .later import assigns, bind, code_andor, code_if, effect_call, ev_do
from .placement import Acc, Slot
from .printer import flat, show
from .pygen import host_error
from .reader import Form
from .syntax import EVAL_PRIMS, STDLIB, GlobalRef, datum
from .values import (
    Ast,
    Builder,
    Closure,
    Code,
    Const,
    Gen,
    GSym,
    LangError,
    S,
    StageError,
    Sym,
    Value,
    Vector,
)

EVAL_EB, BRACKET_EB = "eval.eb", "bracket.eb"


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
    g[S("%global-name")] = I.global_name
    g[S("%splice?")] = lambda h: isinstance(h, Sym) and h in I.splices
    g[S("%splice-call")] = lambda e, env, n, acc: I.splice_call(e, env, n, acc)
    g[S("%statement-check")] = I.check_statement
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
        return Builder("vector", I.guarded(acc, list(parts.data)), I.arena)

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
    for lib, name in ((EVAL_EB, "eb-ev"), (EVAL_EB, "eb-apply"), (BRACKET_EB, "eb-build")):
        if lib == BRACKET_EB and BRACKET_EB not in insts:
            I.compile_mode = True
            path2 = os.path.join(STDLIB, "lib", BRACKET_EB)
            try:
                insts[BRACKET_EB], _ = I.instantiate(path2, -1)
            finally:
                I.compile_mode = saved
            del I.instances[(path2, -1)]
        _, q = insts[lib].own[S(name)]
        f = I.glob[q]
        if isinstance(f, Closure):  # it would evaluate itself, forever
            raise LangError(f"{lib}: {name} didn't compile")
        fns[name] = f
    ev, apply = fns["eb-ev"], fns["eb-apply"]
    I.build = fns["eb-build"]  # type: ignore[method-assign]
    I.compile_mode = False  # the program is interpreted, by eb
    I.ev = ev  # type: ignore[method-assign]
    installed[0] = lambda f, args: apply(f, Builder("vector", list(args), I.arena))
    I.apply = installed[0]  # type: ignore[method-assign]
