"""The evaluator in eb (roadmap Plan 5, S2; experiment 52).

`lib/eval.eb` is `Interp.ev` and `Interp.apply` written in eb: every form of
stage-0 Core, closures, and the rules of generation (R2 for a test that is
code, R3 for code bound to a name, R6 for an effect). `install` puts it in
their place, so every program evaluation (top-level forms, splices, the
escapes of a bracket, `run`) goes through it.

What it doesn't do yet is the prototype's, reached through the primitives
below: building a bracket, an escape outside one, `set!`/`while` (kernels
only), and `run`'s checks (they are `Interp.ev` itself, given that one
form); placing genlets (`later`); and the prototype's data, which eb sees
through an interface it can keep when they become eb data (S2): a form is a
vector of its items (`%items`), an environment and a closure are opaque.
"""

import os
from collections.abc import Callable
from typing import Any

from .interp import HOST_ERRORS, Interp, locate
from .later import assigns, bind, code_andor, code_if, effect_call, ev_do
from .printer import show
from .pygen import host_error
from .syntax import EVAL_PRIMS, STDLIB, GlobalRef, datum
from .values import (
    Builder,
    Closure,
    Code,
    Const,
    Gen,
    LangError,
    S,
    StageError,
    Sym,
    Value,
    Vector,
)

EVAL_EB = "eval.eb"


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
    fns = {}
    for name in ("eb-ev", "eb-apply"):
        _, q = inst.own[S(name)]
        f = I.glob[q]
        if isinstance(f, Closure):  # it would evaluate itself, forever
            raise LangError(f"eval.eb: {name} didn't compile")
        fns[name] = f
    ev, apply = fns["eb-ev"], fns["eb-apply"]
    I.compile_mode = False  # the program is interpreted, by eb
    I.ev = ev  # type: ignore[method-assign]
    installed[0] = lambda f, args: apply(f, Builder("vector", list(args), I.arena))
    I.apply = installed[0]  # type: ignore[method-assign]
