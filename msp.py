#!/usr/bin/env python3
"""
msp — a tiny untyped language whose ONLY metaprogramming facility is
MetaML-style multi-stage programming.

  `e      bracket: build code for e (one stage later)
  ~e      escape:  inside a bracket, evaluate e now and splice the code it returns
  (run e) run a code value (compile-and-execute the next stage)
  (lift v) turn a present-stage value into code for a literal

Deliberately absent: macros, quasiquote over data-as-code, any way to inspect,
pattern-match, compare or traverse a code value, gensym, eval of data, types.
Code values are opaque: you can only build them, splice them, run them, print them.

Binders inside brackets are renamed automatically (hygiene). A present-stage
variable used inside a bracket is "cross-stage persisted": numbers/bools become
literals, anything else (closures, lists) is embedded by reference as (% value).

Base language: ints, bools, strings, symbols ('x), cons lists, first-class fns,
let / letrec / if / cond / and / or / do, top-level def. Pure except `print`.
"""

import queue
import sys
import threading
from typing import ClassVar


# ----------------------------------------------------------------- data
class Sym:
    _table: ClassVar[dict[str, Sym]] = {}
    name: str

    def __new__(cls, name):
        s = cls._table.get(name)
        if s is None:
            s = object.__new__(cls)
            s.name = name
            cls._table[name] = s
        return s

    def __repr__(self):
        return self.name


class Pair:
    __slots__ = ("car", "cdr")

    def __init__(self, a, d):
        self.car, self.cdr = a, d


class Closure:
    __slots__ = ("body", "env", "name", "params")

    def __init__(self, params, body, env, name=None):
        self.params, self.body, self.env, self.name = params, body, env, name


class Code:
    """An opaque code value. .ast is private to the implementation."""

    __slots__ = ("ast",)

    def __init__(self, ast):
        self.ast = ast


class Const:
    """Cross-stage-persisted value embedded in code."""

    __slots__ = ("v",)

    def __init__(self, v):
        self.v = v


class Gen:
    """Env entry for a variable bound at a future stage (inside a bracket)."""

    __slots__ = ("sym",)

    def __init__(self, sym):
        self.sym = sym


class Fiber:
    """A suspended computation running on its own thread, delimited by a reset."""

    def __init__(self, interp, thunk):
        self.interp = interp
        self.inbox = queue.Queue()  # driver -> fiber
        self.outbox = queue.Queue()  # fiber -> driver

        def body():
            interp.fibers[threading.get_ident()] = self
            self.inbox.get()
            try:
                self.outbox.put(("done", thunk()))
            except BaseException as ex:
                self.outbox.put(("err", ex))
            finally:
                interp.fibers.pop(threading.get_ident(), None)

        threading.Thread(target=body, daemon=True).start()

    def resume(self, value):
        self.inbox.put(value)
        return self.outbox.get()

    def suspend(self, payload):
        self.outbox.put(("shift", payload))
        return self.inbox.get()


class StageError(Exception):
    pass


class LangError(Exception):
    pass


S = Sym
FN, LET, LETREC, IF, QUOTE, CODE, ESC, RUN, DEF, DO, COND, AND, OR, ELSE = map(
    S,
    [
        "fn",
        "let",
        "letrec",
        "if",
        "quote",
        "code",
        "esc",
        "run",
        "def",
        "do",
        "cond",
        "and",
        "or",
        "else",
    ],
)
SHIFT, RESET = S("shift"), S("reset")


def from_list(xs, tail=None):
    r = tail
    for x in reversed(xs):
        r = Pair(x, r)
    return r


def to_list(p):
    out = []
    while isinstance(p, Pair):
        out.append(p.car)
        p = p.cdr
    return out


# ----------------------------------------------------------------- reader
def tokenize(src):
    toks, i, n = [], 0, len(src)
    while i < n:
        c = src[i]
        if c.isspace():
            i += 1
        elif c == ";":
            while i < n and src[i] != "\n":
                i += 1
        elif c in "()`~'":
            toks.append(c)
            i += 1
        elif c == '"':
            j = i + 1
            buf = []
            while src[j] != '"':
                if src[j] == "\\":
                    j += 1
                    buf.append({"n": "\n", "t": "\t"}.get(src[j], src[j]))
                else:
                    buf.append(src[j])
                j += 1
            toks.append(("str", "".join(buf)))
            i = j + 1
        else:
            j = i
            while j < n and not src[j].isspace() and src[j] not in "()`~';\"":
                j += 1
            toks.append(src[i:j])
            i = j
    return toks


def parse(toks):
    pos = 0

    def read():
        nonlocal pos
        t = toks[pos]
        pos += 1
        if t == "(":
            xs = []
            while toks[pos] != ")":
                xs.append(read())
            pos += 1
            return xs
        if t == "`":
            return [CODE, read()]
        if t == "~":
            return [ESC, read()]
        if t == "'":
            return [QUOTE, read()]
        if isinstance(t, tuple):
            return t[1]
        if t == "#t":
            return True
        if t == "#f":
            return False
        if t == "nil":
            return None
        try:
            return int(t)
        except ValueError:
            pass
        try:
            return float(t)
        except ValueError:
            return S(t)

    out = []
    while pos < len(toks):
        out.append(read())
    return out


def datum(x):
    """Turn a quoted s-expression into runtime data (symbols / cons lists)."""
    if isinstance(x, list):
        if len(x) >= 3 and x[-2] is S("."):
            return from_list([datum(y) for y in x[:-2]], datum(x[-1]))
        return from_list([datum(y) for y in x])
    return x


# ----------------------------------------------------------------- printing
def show(v):
    if v is None:
        return "nil"
    if v is True:
        return "#t"
    if v is False:
        return "#f"
    if isinstance(v, str):
        return repr(v)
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
    if isinstance(v, Closure):
        return f"#<fn {v.name}>" if v.name else "#<fn>"
    if callable(v):
        return "#<prim>"
    if isinstance(v, Code):
        return pretty(v.ast, prefix="`")
    return str(v)


def flat(a):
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


def pretty(a, indent=0, prefix="", width=78):
    s = prefix + flat(a)
    if len(s) + indent <= width or not isinstance(a, list) or len(a) < 2:
        return s
    if a[0] is CODE:
        return pretty(a[1], indent, prefix + "`", width)
    if a[0] is ESC:
        return pretty(a[1], indent, prefix + "~", width)
    pad = " " * (indent + len(prefix) + 2)
    head = prefix + "(" + flat(a[0])
    rest = a[1:]
    # keep binder lists / short args on the head line
    if a[0] in (FN, LET, LETREC) and rest:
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


# ----------------------------------------------------------------- evaluator
class Interp:
    def __init__(self):
        self.glob = {}
        self.steps = 0
        self.fibers = {}
        self.gensym_n = 0
        self.out = sys.stdout
        install_prims(self)

    def fresh(self, s):
        self.gensym_n += 1
        base = s.name.rstrip("0123456789_") or "v"
        return S(f"{base}_{self.gensym_n}")

    # -------- stage 0 evaluation
    def ev(self, e, env):
        self.steps += 1
        if isinstance(e, Sym):
            if e in env:
                v = env[e]
                if isinstance(v, Gen):
                    raise StageError(
                        f"variable {e.name} is bound at a later stage "
                        f"but used at the current stage"
                    )
                return v
            if e in self.glob:
                return self.glob[e]
            raise LangError(f"unbound variable {e.name}")
        if isinstance(e, Const):
            return e.v
        if not isinstance(e, list):
            return e
        if not e:
            raise LangError("empty application")
        h = e[0]
        if h is IF:
            c = self.ev(e[1], env)
            return self.ev(e[2] if c is not False and c is not None else e[3], env)
        if h is FN:
            return Closure(e[1], e[2], env)
        if h is LET:
            env2 = dict(env)
            env2[e[1]] = self.ev(e[2], env)
            return self.ev(e[3], env2)
        if h is LETREC:
            env2 = dict(env)
            v = self.ev(e[2], env2)  # closure captures env2 (mutated below)
            if isinstance(v, Closure):
                v.name = v.name or e[1].name
            env2[e[1]] = v
            return self.ev(e[3], env2)
        if h is QUOTE:
            return datum(e[1])
        if h is CODE:
            return Code(self.build(e[1], env, 1))
        if h is ESC:
            raise StageError("escape (~) outside of any bracket")
        if h is RESET:
            return self.reset(lambda: self.ev(e[1], env))
        if h is SHIFT:
            fiber = self.fibers.get(threading.get_ident())
            if fiber is None:
                raise LangError("shift outside of any reset")
            # Suspend this fiber; hand (k-name, body, env) to whoever is driving it.
            msg = fiber.suspend((e[1], e[2], env))
            return msg
        if h is RUN:
            c = self.ev(e[1], env)
            if not isinstance(c, Code):
                raise LangError("run: not a code value: " + show(c))
            return self.ev(c.ast, {})
        if h is DO:
            v = None
            for x in e[1:]:
                v = self.ev(x, env)
            return v
        if h is AND:
            v = True
            for x in e[1:]:
                v = self.ev(x, env)
                if v is False or v is None:
                    return False
            return v
        if h is OR:
            for x in e[1:]:
                v = self.ev(x, env)
                if v is not False and v is not None:
                    return v
            return False
        if h is COND:
            for clause in e[1:]:
                if clause[0] is ELSE or truthy(self.ev(clause[0], env)):
                    return self.ev(clause[1], env)
            return None
        f = self.ev(h, env)
        args = [self.ev(x, env) for x in e[1:]]
        return self.apply(f, args)

    # -------- delimited control: one-shot shift/reset
    #
    # (reset e) runs e on its own thread (a "fiber"). (shift k body) suspends the
    # current fiber and runs body -- itself under a fresh reset, as shift
    # semantics require -- with k bound to a function that resumes the fiber.
    # k may be called at most once (one-shot), which is all let-insertion needs.

    def reset(self, thunk):
        return self.drive(Fiber(self, thunk), None)

    def drive(self, fiber, value):
        tag, x = fiber.resume(value)
        if tag == "done":
            return x
        if tag == "err":
            raise x
        kname, body, env = x  # tag == "shift"

        used = [False]

        def k(v):
            if used[0]:
                raise LangError("continuation already resumed (continuations are one-shot)")
            used[0] = True
            return self.drive(fiber, v)

        env2 = dict(env)
        env2[kname] = k
        return self.reset(lambda: self.ev(body, env2))

    def apply(self, f, args):
        if isinstance(f, Closure):
            if len(args) != len(f.params):
                raise LangError(
                    f"arity: {show(f)} wants {len(f.params)} got {len(args)}"
                )
            env2 = dict(f.env)
            for p, a in zip(f.params, args):
                env2[p] = a
            return self.ev(f.body, env2)
        if callable(f):
            return f(*args)
        raise LangError("not a function: " + show(f))

    # -------- building code at stage n >= 1
    def build(self, e, env, n):
        self.steps += 1
        if isinstance(e, Sym):
            if e in env:
                v = env[e]
                if isinstance(v, Gen):
                    return v.sym
                return lift_value(v)  # cross-stage persistence
            return e  # global / primitive: resolved when run
        if not isinstance(e, list) or not e:
            return e
        h = e[0]
        if h is FN:
            env2 = dict(env)
            ps = []
            for p in e[1]:
                q = self.fresh(p)
                env2[p] = Gen(q)
                ps.append(q)
            return [FN, ps, self.build(e[2], env2, n)]
        if h is LET:
            q = self.fresh(e[1])
            env2 = dict(env)
            env2[e[1]] = Gen(q)
            return [LET, q, self.build(e[2], env, n), self.build(e[3], env2, n)]
        if h is LETREC:
            q = self.fresh(e[1])
            env2 = dict(env)
            env2[e[1]] = Gen(q)
            return [LETREC, q, self.build(e[2], env2, n), self.build(e[3], env2, n)]
        if h is SHIFT:
            q = self.fresh(e[1])
            env2 = dict(env)
            env2[e[1]] = Gen(q)
            return [SHIFT, q, self.build(e[2], env2, n)]
        if h is QUOTE:
            return e
        if h is CODE:
            return [CODE, self.build(e[1], env, n + 1)]
        if h is ESC:
            if n == 1:
                c = self.ev(e[1], env)
                if not isinstance(c, Code):
                    raise LangError("~ expects a code value, got " + show(c))
                return c.ast
            return [ESC, self.build(e[1], env, n - 1)]
        if h is COND:
            return [COND] + [
                [
                    ELSE if c[0] is ELSE else self.build(c[0], env, n),
                    self.build(c[1], env, n),
                ]
                for c in e[1:]
            ]
        return [self.build(x, env, n) for x in e]

    # -------- top level
    def run_src(self, src):
        result = None
        for form in parse(tokenize(src)):
            if isinstance(form, list) and form and form[0] is DEF:
                if isinstance(form[1], list):  # (def (f x y) body)
                    name, params = form[1][0], form[1][1:]
                    v = Closure(
                        params,
                        form[2] if len(form) == 3 else [DO] + form[2:],
                        {},
                        name.name,
                    )
                else:
                    name = form[1]
                    v = self.ev(form[2], {})
                    if isinstance(v, Closure) and not v.name:
                        v.name = name.name
                self.glob[name] = v
            else:
                result = self.ev(form, {})
        return result


def truthy(v):
    return v is not False and v is not None


def lift_value(v):
    if v is None or isinstance(v, (bool, int, float, str)):
        return v
    if isinstance(v, Sym):
        return [QUOTE, v]
    if isinstance(v, Code):
        # A code value persisted into a later stage stays a code value there.
        return Const(v)
    return Const(v)


# ----------------------------------------------------------------- primitives
def install_prims(I):
    g = I.glob

    def p(name):
        def deco(f):
            g[S(name)] = f
            return f

        return deco

    def num(op):
        return lambda *xs: op(xs)

    g[S("+")] = lambda *xs: sum(xs)
    g[S("-")] = lambda a, b=None: -a if b is None else a - b

    def mul(*xs):
        r = 1
        for x in xs:
            r *= x
        return r

    g[S("*")] = mul
    g[S("/")] = lambda a, b: (
        a // b if isinstance(a, int) and isinstance(b, int) else a / b
    )
    g[S("mod")] = lambda a, b: a % b
    g[S("=")] = lambda a, b: a == b
    g[S("<")] = lambda a, b: a < b
    g[S(">")] = lambda a, b: a > b
    g[S("<=")] = lambda a, b: a <= b
    g[S(">=")] = lambda a, b: a >= b
    g[S("not")] = lambda a: not truthy(a)
    g[S("eq?")] = lambda a, b: (
        a is b
        or (type(a) == type(b) and not isinstance(a, (Pair, Closure, Code)) and a == b)
    )
    g[S("cons")] = Pair

    def car(x):
        if not isinstance(x, Pair):
            raise LangError("car of " + show(x))
        return x.car

    def cdr(x):
        if not isinstance(x, Pair):
            raise LangError("cdr of " + show(x))
        return x.cdr

    g[S("car")] = car
    g[S("cdr")] = cdr
    g[S("null?")] = lambda x: x is None
    g[S("pair?")] = lambda x: isinstance(x, Pair)
    g[S("sym?")] = lambda x: isinstance(x, Sym)
    g[S("num?")] = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool)
    g[S("str?")] = lambda x: isinstance(x, str)
    g[S("list")] = lambda *xs: from_list(list(xs))
    g[S("string-length")] = len
    g[S("string-ref")] = lambda s, i: s[i]
    g[S("string-append")] = lambda *xs: "".join(xs)
    g[S("show")] = show

    @p("print")
    def _print(*xs):
        print(*[x if isinstance(x, str) else show(x) for x in xs], file=I.out)

    @p("error")
    def _error(*xs):
        raise LangError(" ".join(x if isinstance(x, str) else show(x) for x in xs))

    @p("lift")
    def _lift(v):
        return Code(lift_value(v))

    @p(
        "code?"
    )  # the ONLY question you may ask about code: is this a code value at all?
    def _codep(v):
        return isinstance(v, Code)

    @p("try")
    def _try(thunk):
        """(try thunk) -> (#t . result) or (#f . error-message)"""
        try:
            return Pair(True, I.apply(thunk, []))
        except (LangError, StageError) as ex:
            return Pair(False, f"{type(ex).__name__}: {ex}")

    @p("steps")
    def _steps(thunk):
        """(steps thunk) -> (result . number-of-evaluator-steps)"""
        before = I.steps
        r = I.apply(thunk, [])
        return Pair(r, I.steps - before)


# ----------------------------------------------------------------- main
PRELUDE = r"""
(def (map f xs) (if (null? xs) nil (cons (f (car xs)) (map f (cdr xs)))))
(def (foldr f z xs) (if (null? xs) z (f (car xs) (foldr f z (cdr xs)))))
(def (foldl f z xs) (if (null? xs) z (foldl f (f z (car xs)) (cdr xs))))
(def (length xs) (if (null? xs) 0 (+ 1 (length (cdr xs)))))
(def (nth xs i) (if (= i 0) (car xs) (nth (cdr xs) (- i 1))))
(def (range a b) (if (>= a b) nil (cons a (range (+ a 1) b))))
(def (assoc k al) (cond ((null? al) #f) ((eq? k (car (car al))) (car al)) (else (assoc k (cdr al)))))
(def (cadr x) (car (cdr x)))
(def (caddr x) (car (cdr (cdr x))))
(def (cadddr x) (car (cdr (cdr (cdr x)))))
(def (cddr x) (cdr (cdr x)))
(def (lookup k al) (let p (assoc k al) (if p (cdr p) (error "unbound" k))))
(def (append xs ys) (if (null? xs) ys (cons (car xs) (append (cdr xs) ys))))
(def (bench label thunk)
  (let r (steps thunk)
    (do (print label "=>" (car r) "  steps:" (cdr r)) (car r))))
"""


def main(argv):
    I = Interp()
    threading.stack_size(1 << 26)  # fibers (shift/reset) get smaller stacks
    I.run_src(PRELUDE)
    for path in argv[1:]:
        with open(path) as f:
            src = f.read()
        try:
            I.run_src(src)
        except (LangError, StageError) as ex:
            print(f"!! {type(ex).__name__}: {ex}")
            sys.exit(1)


if __name__ == "__main__":
    sys.setrecursionlimit(1_000_000)
    threading.stack_size(1 << 29)
    t = threading.Thread(target=main, args=(sys.argv,))
    t.start()
    t.join()
