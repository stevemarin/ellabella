"""Code values as later values (43): roadmap idea I, docs/surface-syntax.md §2.

A code value stands for a value known later, and the evaluator acts on it:

  R1  a pure primitive given code builds code (prims wraps them: lifting)
  R2  if, cond, and, or on code generate every branch (code_if, code_andor)
  R3  a name bound to code while generating is a genlet, or a let where
      it is (bind): when the code has an effect, reads a kernel's
      variable, or the variable is assigned (a kernel's var)
  R4  a call of a function with [] parameters, given code, is staged:
      the generated function for its key, made where it is first met;
      met again inside its own generation, it is recursion (Staged)
  R5  values made code (to_code)
  R6  while generating, an effect is generated, not performed (effect_call)

A splice written in the surface syntax (45) runs its body while generating,
with its parameters bound to its arguments' code as they are: never a
genlet, which would move an argument out of the branch that uses it
(splice_generate). A block(x) parameter is a function from code to code
(block_call).

"Generating" means inside a staged call's body or a branch on code
(Interp.generating > 0). R1 and R2 apply everywhere; R3 and R6 only while
generating, so a generator written with brackets keeps its meaning.
"""
from collections.abc import Callable, Iterable
from typing import Any

from .interp import Interp, clip, lift_value
from .placement import Acc, Slot, SlotKey, content_key
from .printer import show
from .syntax import EFFECTS, Syntax
from .values import (
    DO,
    FN,
    IF,
    LET,
    LETREC,
    QUOTE,
    SERIAL,
    SET,
    SQUARE,
    STAGED_FN,
    WHILE,
    Ast,
    Closure,
    Code,
    Const,
    GSym,
    LangError,
    Pair,
    S,
    StageError,
    Sym,
    Value,
    Vector,
    to_list,
)

# A recursion through branches on code deeper than this does not end: a
# function that recurses on a later value needs [] parameters (R4).
BRANCH_LIMIT = 150

GENERATED_EFFECTS = frozenset(EFFECTS | {S("error")})


class Key:
    """([] k ...): the [] arguments of a call, f[k] (R4's entry point)."""

    __slots__ = ("vals",)

    def __init__(self, vals: list[Value]) -> None:
        self.vals = vals

    def __repr__(self) -> str:
        return "[" + " ".join(show(v) for v in self.vals) + "]"


class Staged:
    """A function with [] parameters: (def (f [k ...] x ...) body). Called
    with values, it is the function (the erasure). Called with code in a ()
    parameter, the call is staged (R4). Called with a Key alone, f[k], it is
    the generated function for k, compiled and memoised."""

    __slots__ = ("body", "codes", "entries", "env", "mask", "msp_name", "params", "uid")

    def __init__(
        self, name: str, mask: list[bool], params: list[GSym], body: Ast, env: dict[Any, Value]
    ) -> None:
        self.msp_name, self.mask, self.params, self.body, self.env = name, mask, params, body, env
        self.entries: dict[Any, Value] = {}  # key -> compiled function
        self.codes: dict[Any, Code] = {}  # key -> its code
        self.uid = next(SERIAL)

    def __call__(self, *args: Value) -> Value:
        return staged_apply(Closure.interp, self, list(args))

    def __getstate__(self) -> dict[str, Any]:  # an image keeps no compiled entries
        return {s: getattr(self, s) for s in self.__slots__ if s not in ("entries", "codes")}

    def __setstate__(self, st: dict[str, Any]) -> None:
        for k, v in st.items():
            setattr(self, k, v)
        self.entries, self.codes = {}, {}


class Frame:
    """A key being generated (R4): its function's variable, and whether the
    generation met the key again (then the function is recursive)."""

    __slots__ = ("recursive", "var")

    def __init__(self, var: GSym) -> None:
        self.var, self.recursive = var, False


# ------------------------------------------------------------------ R5
def has_code(v: Value) -> bool:
    if type(v) is Code:
        return True
    if isinstance(v, Pair):
        while isinstance(v, Pair):
            if has_code(v.car):
                return True
            v = v.cdr
        return has_code(v)
    if isinstance(v, Vector):
        return any(has_code(x) for x in v.items)
    return False


def to_code(I: Interp, v: Value) -> Code:
    """R5: v as code. Data holding code is rebuilt element by element; a
    function that captures code can't be made code yet; anything else is
    lifted (persisted, if it has no literal)."""
    if type(v) is Code:
        return v
    if isinstance(v, Pair) and has_code(v):  # (list a b), or (cons a tail)
        items: list[Value] = []
        while isinstance(v, Pair):
            items.append(v.car)
            v = v.cdr
        if v is None:
            return build(I, S("list"), items)
        c = to_code(I, v)
        for x in reversed(items):
            c = build(I, S("cons"), [x, c])
        return c
    if isinstance(v, Vector) and has_code(v):
        return build(I, S("vector"), list(v.items))
    if isinstance(v, Closure) and any(has_code(x) for x in v.env.values()):
        raise StageError(
            f"{show(v)} captures code, and making such a function code (R5) is "
            "not implemented: call it instead, or pass it as a [] argument"
        )
    return Code(lift_value(v))


def build(I: Interp, head: Ast, args: Iterable[Value]) -> Code:
    """Code for (head arg ...), each argument made code (R5)."""
    acc = Acc()
    asts: list[Ast] = [head]
    for a in args:
        c = to_code(I, a)
        acc.add_code(c)
        asts.append(c.ast)
    return acc.code(asts)


# ------------------------------------------------------------------ R1
LIFTING = [  # R1's primitives
    *("+", "-", "*", "/", "mod", "+%", "-%", "*%"),
    *("=", "<", ">", "<=", ">=", "not", "eq?", "equal?"),
    *("null?", "pair?", "sym?", "num?", "str?", "car", "cdr"),
    *("vector-ref", "vector-length", "vector-set!"),
    *("string-length", "string-ref", "string-append"),
]


def lifting(I: Interp, name: str, f: Callable[..., Value]) -> Callable[..., Value]:
    """R1: primitive f, building code (name arg ...) when given code."""
    h = S(name)

    def w(*xs: Value) -> Value:
        for x in xs:
            if type(x) is Code:
                c = build(I, h, xs)
                if I.erase_check is not None:
                    c.erase = (f, list(xs))
                return c
        return f(*xs)

    w.__doc__ = f.__doc__
    w.__name__ = getattr(f, "__name__", name)
    return w


# ------------------------------------------------------------------ R2
def branch_limit_advice(I: Interp) -> str:
    """What to do when generation nests too deep: a splice's parameters are
    code, so a loop on one can't run while the file is built (45)."""
    if I.splices_running:
        return (
            "a splice that loops on its argument, which is known only when the code runs, "
            "doesn't end: return the loop as code, quote: def go(k): ... $n ..., instead"
        )
    return (
        "a function that recurses on a later value doesn't end "
        "unless it has [] parameters (R4), (def (f [k] x) ...)"
    )


def branches(I: Interp, acc: Acc, thunks: list[Callable[[], Value]]) -> list[Ast]:
    """The code of each thunk's value, built as conditional parts (guarded),
    so a binding only one branch uses is placed in that branch."""

    def part(th: Callable[[], Value]) -> Callable[[Acc], Ast]:
        def b(a: Acc) -> Ast:
            I.generating += 1
            I.branch_depth += 1
            try:
                if I.branch_depth > BRANCH_LIMIT:
                    raise StageError(
                        f"generation nests more than {BRANCH_LIMIT} branches on code: "
                        + branch_limit_advice(I)
                    )
                c = to_code(I, th())
            finally:
                I.generating -= 1
                I.branch_depth -= 1
            a.add_code(c)
            return c.ast

        return b

    return I.guarded(acc, [part(t) for t in thunks])


def code_if(
    I: Interp, test: Code, then: Callable[[], Value], else_: Callable[[], Value]
) -> Code:
    acc = Acc()
    acc.add_code(test)
    b1, b2 = branches(I, acc, [then, else_])
    return acc.code([IF, test.ast, b1, b2])


def code_andor(I: Interp, h: Sym, first: Code, rest: Callable[[], Value]) -> Code:
    acc = Acc()
    acc.add_code(first)
    (r,) = branches(I, acc, [rest])
    return acc.code([h, first.ast, r])


# ------------------------------------------------------------------ R3
def mentions(a: Ast, names: frozenset[Sym] | set[Sym]) -> bool:
    if isinstance(a, Sym):
        return a in names
    if isinstance(a, Slot):
        return mentions(a.ast, names)
    if isinstance(a, list):
        return any(mentions(x, names) for x in a)
    return False


def needs_let(I: Interp, c: Code) -> bool:
    """Must code bound to a name be evaluated where it is bound? Yes if it
    has an effect, or reads a kernel's variable: a genlet would move it."""
    return bool(c.fv & I.mutable) or mentions(c.ast, GENERATED_EFFECTS)


def assigns(I: Interp, body: Ast, name: Sym) -> bool:
    """Does body (set! name ...)? Then name is a kernel's variable."""
    k = (id(body), name)
    r = I.assigns_cache.get(k)
    if r is None:

        def walk(a: Ast) -> bool:
            if isinstance(a, list) and a:
                if a[0] is SET and len(a) > 1 and a[1] is name:
                    return True
                return any(walk(x) for x in a)
            return False

        r = I.assigns_cache[k] = walk(body)
    return r


def bind(
    I: Interp,
    pairs: list[tuple[Sym, Value]],
    env: dict[Any, Value],
    k: Callable[[dict[Any, Value]], Value],
    body: Ast | None = None,
) -> Value:
    """R3, while generating: bind each name to its value in env, then k(env).
    Code becomes a genlet named after its name, or a let where it is (see
    needs_let); so does any value the body assigns (a kernel's var)."""
    if not pairs:
        return k(env)
    (p, v), rest = pairs[0], pairs[1:]
    mutable = body is not None and assigns(I, body, p)
    if type(v) is Code or mutable:
        c = to_code(I, v)
        if mutable or needs_let(I, c):
            return let_here(I, p, c, mutable, lambda e2: bind(I, rest, e2, k, body), env)
        v = I.genlet(c, None, p)
    env[p] = v
    return bind(I, rest, env, k, body)


def let_here(
    I: Interp,
    name: Sym,
    rhs: Code,
    mutable: bool,
    k: Callable[[dict[Any, Value]], Value],
    env: dict[Any, Value],
) -> Code:
    """Code for (let q rhs body), body the code k makes with name bound to q."""
    q = I.fresh(name, "let " + clip(show(rhs), 40))
    env2 = dict(env)
    env2[name] = Code(q, {q})
    if mutable:
        I.mutable.add(q)
    sc = I.in_scope.local
    sc.append(q)
    try:
        bc = to_code(I, k(env2))
    finally:
        sc.pop()
    inner = Acc()
    inner.add_code(bc)
    ast = inner.settle(bc.ast, lambda b, placed: bool(b.fv & ({q} | placed)))
    inner.fv.discard(q)
    acc = Acc()
    acc.add_code(rhs)
    acc.fv |= inner.fv
    acc.add_vb(inner.vb, inner.cand)
    return acc.code([LET, q, rhs.ast, ast])


# ------------------------------------------------------------------ kernels
def code_set(I: Interp, var: Code, v: Value) -> Code:
    c = to_code(I, v)
    acc = Acc()
    acc.add_code(var)
    acc.add_code(c)
    return acc.code([SET, var.ast, c.ast])


def code_while(I: Interp, test: Code, body: list[Ast], env: dict[Any, Value]) -> Code:
    acc = Acc()
    acc.add_code(test)
    parts = branches(I, acc, [lambda: ev_do(I, body, env, force=True)])
    return acc.code([WHILE, test.ast, *flat_do(parts[0])])


def flat_do(a: Ast) -> list[Ast]:
    """The statements of a, with nested (do ...) spliced in."""
    if isinstance(a, list) and a and a[0] is DO:
        return [s for x in a[1:] for s in flat_do(x)]
    return [a]


def ev_do(I: Interp, xs: list[Ast], env: dict[Any, Value], force: bool = False) -> Value:
    """(do x ...) while generating: code values before the last are
    statements of the generated code (an effect, a set!), kept in order."""
    stmts: list[Code] = []
    v: Value = None
    for x in xs:
        v = I.ev(x, env)
        if type(v) is Code:
            stmts.append(v)
    if stmts and stmts[-1] is v:
        stmts.pop()
    if not stmts and not force:
        return v
    acc = Acc()
    asts: list[Ast] = [DO]
    for c in [*stmts, to_code(I, v)]:
        acc.add_code(c)
        asts.extend(flat_do(c.ast))  # (do a (do b c)) is (do a b c)
    return acc.code(asts)


# ------------------------------------------------------------------ R6
def effect_call(I: Interp, f: Value, args: list[Value]) -> Code:
    return build(I, I.effect_names[id(f)], args)


# ------------------------------------------------------------------ R4
def staged_apply(I: Interp, st: Staged, args: list[Value]) -> Value:
    if args and isinstance(args[0], Key):
        key, rest = args[0].vals, args[1:]
        if not rest:
            return entry(I, st, key)
        if not (I.generating or I.erasing or any(has_code(a) for a in rest)):
            # f[k](x) calls f[k], compiled; inside an erasure it stays one
            return I.apply(entry(I, st, key), list(rest))
        it_k, it_r = iter(key), iter(rest)
        try:
            args = [next(it_k) if m else next(it_r) for m in st.mask]
        except StopIteration:
            raise LangError(f"arity: {st.msp_name} wants {len(st.mask)} arguments") from None
    if len(args) != len(st.mask):
        raise LangError(f"arity: {st.msp_name} wants {len(st.mask)} got {len(args)}")
    static = [a for a, m in zip(args, st.mask) if m]
    dyn = [a for a, m in zip(args, st.mask) if not m]
    if not any(has_code(a) for a in dyn) and not any(type(a) is Code for a in static):
        # the erasure: an ordinary call
        env = dict(st.env)
        env.update(zip(st.params, args))
        I.erasing += 1
        try:
            return I.ev(st.body, env)
        finally:
            I.erasing -= 1
    return staged_call(I, st, static, dyn)


def staged_call(I: Interp, st: Staged, static: list[Value], dyn: list[Value]) -> Code:
    """R4: code for the call, using the generated function for (st, static)."""
    names = (p for p, m in zip(st.params, st.mask) if m)
    for p, a in zip(names, static):
        if type(a) is Code:
            raise StageError(
                f"{st.msp_name}: {p.base if isinstance(p, GSym) else show(p)} must be "
                f"known now, but it is code: {clip(show(a), 40)}"
            )
    key = (st.uid, content_key(static))
    args = [to_code(I, a) for a in dyn]
    acc = Acc()
    for c in args:
        acc.add_code(c)
    frame = I.staging.get(key)
    if frame is not None:  # met again while generating it: recursion
        frame.recursive = True
        acc.fv.add(frame.var)
        return acc.code([frame.var, *[c.ast for c in args]])
    shown = " ".join(clip(show(v), 20) for v in static)
    var = I.fresh(S(st.msp_name), f"{st.msp_name}[{shown}]")
    frame = I.staging[key] = Frame(var)
    env = dict(st.env)
    qs: list[GSym] = []
    it = iter(static)
    for p, m in zip(st.params, st.mask):
        if m:
            env[p] = next(it)
        else:
            q = I.fresh(p, f"{st.msp_name}[{shown}]")
            env[p] = Code(q, {q})
            qs.append(q)
    sc = I.in_scope.local
    sc.extend([var, *qs])
    I.generating += 1
    try:
        body = to_code(I, I.ev(st.body, env))
    finally:
        I.generating -= 1
        del sc[len(sc) - len(qs) - 1 :]
        del I.staging[key]
    inner = Acc()
    inner.add_code(body)
    bound = {var, *qs}
    ast = inner.settle(body.ast, lambda b, placed: bool(b.fv & (bound | placed)))
    inner.fv -= bound
    loop: SlotKey | None = None
    if frame.recursive:
        # A binding used only in branches of a recursive function, and not
        # depending on its parameters, would land in those branches: inside
        # the loop, computed on every iteration. It lands around the letrec.
        for r in inner.vb:
            if r.kind == "let" and r.var in inner.cand:
                loop = loop or SlotKey()
                inner.cand[r.var] = frozenset([loop])
    acc.fv |= inner.fv
    acc.add_vb(inner.vb, inner.cand)
    if frame.recursive:
        rec: Ast = [LETREC, var, [FN, qs, ast], [var, *[c.ast for c in args]]]
        return acc.code(Slot(loop, rec) if loop else rec)
    return acc.code(inline(I, qs, args, ast))


def inline(I: Interp, qs: list[GSym], args: list[Code], body: Ast) -> Ast:
    """A function used once, inlined: its parameters bound to the arguments,
    or replaced by them when they are variables or constants."""
    sub: dict[GSym, Ast] = {}
    lets: list[tuple[GSym, Ast]] = []
    for q, c in zip(qs, args):
        a = c.ast
        trivial = (
            (isinstance(a, GSym) and a not in I.mutable)
            or a is None
            or isinstance(a, (bool, int, float, str, Const))
            or (isinstance(a, list) and len(a) == 2 and a[0] is QUOTE)
        )
        if trivial:
            sub[q] = a
        else:
            lets.append((q, a))
    out = substitute(body, sub) if sub else body
    for q, a in reversed(lets):
        out = [LET, q, a, out]
    return out


def substitute(a: Ast, sub: dict[GSym, Ast]) -> Ast:
    if isinstance(a, GSym):
        return sub.get(a, a)
    if isinstance(a, Slot):
        return Slot(a.key, substitute(a.ast, sub))
    if isinstance(a, list):
        if a and a[0] is QUOTE:
            return a
        return [substitute(x, sub) for x in a]
    return a


def entry_code(I: Interp, st: Staged, static: list[Value]) -> Code:
    """f[k] as code: (fn (x ...) <the staged call>)."""
    ck = content_key(static)
    c = st.codes.get(ck)
    if c is not None:
        return c
    names = [p for p, m in zip(st.params, st.mask) if not m]
    qs = [I.fresh(p, f"{st.msp_name}[...]") for p in names]
    sc = I.in_scope.local
    sc.extend(qs)
    try:
        body = staged_call(I, st, static, [Code(q, {q}) for q in qs])
    finally:
        del sc[len(sc) - len(qs) :]
    acc = Acc()
    acc.add_code(body)
    bound = set(qs)
    ast = acc.settle(body.ast, lambda b, placed: bool(b.fv & (bound | placed)))
    acc.fv -= bound
    c = st.codes[ck] = acc.code([FN, qs, ast])
    if I.erase_check is not None:

        def erasure(*xs: Value) -> Value:
            it_s, it_x = iter(static), iter(xs)
            return st(*[next(it_s) if m else next(it_x) for m in st.mask])

        c.erase = (lambda: erasure, [])
    return c


def entry(I: Interp, st: Staged, static: list[Value]) -> Value:
    """f[k]: the generated function for k, compiled (run), memoised."""
    ck = content_key(static)
    f = st.entries.get(ck)
    if f is None:
        c = entry_code(I, st, static)
        f = I.run_code(c)
        if I.erase_check is not None:
            f = I.check_erasure(c, f)
        st.entries[ck] = f
    return f


def make_staged(I: Interp, name: Value, mask: Value, f: Value) -> Staged:
    """(staged-fn 'name '(#t #f ...) (fn (k ... x ...) body)): what
    (def (name [k ...] x ...) body) defines."""
    if isinstance(f, Closure):
        params, body, env = f.params, f.body, f.env
    else:
        src = I.fn_src.get(id(f))  # compiled by --compile: interpret its source
        if src is None:
            raise LangError("staged-fn: expected a function written in eb")
        params, body, env = src[1], src[2], {}
    m = [bool(x) for x in to_list(mask)]
    if len(m) != len(params):
        raise LangError("staged-fn: the mask doesn't match the parameters")
    assert isinstance(name, Sym)
    return Staged(name.name, m, params, body, env)


def split_params(params: list[Any]) -> tuple[list[Any], list[bool]] | None:
    """(f [k ...] x ...)'s parameters: flat, with which are []; None if
    there is no [] group."""
    if not any(isinstance(p, list) and p and p[0] is SQUARE for p in params):
        return None
    flat: list[Any] = []
    mask: list[bool] = []
    for p in params:
        if isinstance(p, list) and p and p[0] is SQUARE:
            flat.extend(p[1:])
            mask.extend([True] * (len(p) - 1))
        else:
            flat.append(p)
            mask.append(False)
    return flat, mask


def staged_def(name: Sym, params: list[Any], body: Ast) -> Ast | None:
    """(def (name [k] x) body) as (staged-fn 'name '(mask) (fn (k x) body))."""
    sp = split_params(params)
    if sp is None:
        return None
    flat, mask = sp
    return [STAGED_FN, [QUOTE, name], [QUOTE, mask], [FN, flat, body]]


def index(I: Interp, x: Value, *ks: Value) -> Value:
    """(index x k ...), the surface syntax's x[k] (44): f[k] for a function
    with [] parameters, else an element of a vector or a string. Given code,
    the code of (vector-ref x k)."""
    if isinstance(x, Staged):
        return entry(I, x, list(ks))
    if len(ks) != 1:
        raise LangError(f"index: {clip(show(x), 30)}[...] takes one index")
    if type(x) is Code or type(ks[0]) is Code:
        return build(I, S("vector-ref"), [x, ks[0]])
    if isinstance(x, str):
        return I.glob[S("string-ref")](x, ks[0])
    return I.glob[S("vector-ref")](x, ks[0])


# ------------------------------------------------------------------ splices (45)
def splice_generate(I: Interp, f: Value, args: Value) -> Code:
    """(splice-generate f args): a surface splice's body, f, applied to its
    parameters' values while generating, as code. A parameter is bound to
    its argument's code as it is, so an argument is used where the body
    puts it, or not at all: arguments are lazy."""
    if isinstance(f, Closure):
        params, body, env = f.params, f.body, dict(f.env)
    else:
        src = I.fn_src.get(id(f))  # compiled by --compile: interpret its source
        if src is None:
            raise LangError("splice-generate: expected a function written in eb")
        params, body, env = src[1], src[2], {}
    xs = to_list(args)
    if len(xs) != len(params):
        raise LangError(f"splice-generate: {len(params)} parameters, {len(xs)} values")
    env.update(zip(params, xs))
    I.generating += 1
    I.splices_running += 1
    try:
        v = I.ev(body, env)
    finally:
        I.generating -= 1
        I.splices_running -= 1
    return to_code(I, v)


def atomic(a: Ast) -> bool:
    """Is a a variable or a constant: code a block may use as it is?"""
    if isinstance(a, Slot):
        return False
    return not isinstance(a, list) or (bool(a) and a[0] is QUOTE)


def block_call(I: Interp, s: Syntax, names: list[Sym], vs: list[Value]) -> Code:
    """A block(x ...) parameter called with values: the block's code with
    each x bound to its value (R3). A variable or a constant is used as it
    is, even a kernel's variable: only the splice can assign its own
    variables, and it can't do so inside the block's code."""
    if len(vs) != len(names):
        raise LangError(f"a block binds {len(names)} names, called with {len(vs)} values")
    direct: list[tuple[Sym, Code]] = []
    rest: list[tuple[Sym, Value]] = []
    for n, v in zip(names, vs):
        c = to_code(I, v)
        if atomic(c.ast):
            direct.append((n, c))
        else:
            rest.append((n, c))

    def k(env: dict[Any, Value]) -> Value:
        binds: list[Value] = [Pair(n, c) for n, c in direct]
        binds += [Pair(n, to_code(I, env[n])) for n, _ in rest]
        return I.code_of(s, binds)

    return to_code(I, bind(I, rest, {}, k))


def generated_effect(I: Interp, e: Sym, name: Ast) -> Callable[..., Code]:
    """An effect named in a surface splice's body: called while generating,
    the code of its call (R6); stage -1 code never performs one."""

    def call(*args: Value) -> Code:
        if not I.generating:
            raise StageError(
                f"{e.name} is an effect: in a splice's body it is generated, and "
                "this call isn't part of the code the splice returns"
            )
        return build(I, name, args)

    return call
