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

Extensions, each measured separately (see README): shift/reset (multi-shot
by replay), effect-free let(rec)-insertion (genlet / with-locus / mkgenlet / with-locus-rec),
computed binders (gen-fn / gen-let / gen-app), and one exception to opacity: code may
reveal that it is a constant (code-const? / code-value).

With --compile, `run` compiles generated code to Python (as do bracket-free
top-level definitions), so benchmarks measure wall-clock time. (offshore 'f
code) translates generated code to C instead (CGen), and c-load / c-time
compile it with cc.

Base language: ints, bools, strings, symbols ('x), cons lists, first-class fns,
let / letrec / if / cond / and / or / do, top-level def. Pure except `print`.
Sugar, expanded when read: (let ((pattern e) ...) body ...) and case.
"""

import atexit
import ctypes
import gc
import hashlib
import itertools
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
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

    interp = None  # set by Interp: lets compiled code call interpreted closures

    def __init__(self, params, body, env, name=None):
        self.params, self.body, self.env, self.name = params, body, env, name

    def __call__(self, *args):
        return Closure.interp.apply(self, list(args))


class Code:
    """An opaque code value. .ast is private to the implementation.

    .fv is the set of generated variables (fresh names made by `build`) that
    occur free in the code, kept up to date as code is combined, so the scope
    check never has to traverse an AST.

    .vb are the code's *virtual bindings* (Kiselyov & Yallop, "let (rec)
    insertion without effects, lights or magic"): bindings made by genlet or
    genletrec that the code needs but that have not been placed yet. They are
    in dependency order, and float up as code is combined until they land.
    Variables bound by them do not count as free in .fv; the free variables of
    their right-hand sides do."""

    __slots__ = ("ast", "cand", "fv", "vb")

    def __init__(self, ast, fv=frozenset(), vb=(), cand=None):
        self.ast, self.fv, self.vb = ast, frozenset(fv), tuple(vb)
        self.cand = cand or {}  # id(VB) -> slot keys: see Interp.guarded


class VB:
    """A virtual binding. kind "let" (genlet): var = ast, waiting to be placed.
    kind "rec" (genletrec): var will be bound by the letrec its locus makes.
    fv: generated variables the right-hand side depends on (including the
    variables of the bindings it depends on), which decides where it may land."""

    __slots__ = ("ast", "fv", "kind", "locus", "var")

    def __init__(self, kind, var, ast, fv, locus):
        self.kind, self.var, self.ast, self.fv, self.locus = kind, var, ast, fv, locus


class Locus:
    """A place marked by with-locus / with-locus-rec where bindings may land."""

    def __init__(self, rec):
        self.rec = rec
        self.table = []  # with-locus-rec: [key, var, generator, rhs code, VB]


class Acc:
    """Accumulates the free variables and virtual bindings of code being built.
    cand maps a binding whose uses so far are all inside conditional
    branches to the set of their slots (see Interp.guarded)."""

    __slots__ = ("cand", "fv", "seen", "vb")

    def __init__(self):
        self.fv, self.vb, self.seen, self.cand = set(), [], set(), {}

    def add_vb(self, vbs, cand=None):
        # Ordered union: each list is already in dependency order, and a binding
        # that is new here comes after the ones (old or new) it depends on.
        # A binding seen again collects the slots of both uses; one use
        # outside any slot means it runs whenever this code does, so it is
        # no longer a candidate.
        for r in vbs:
            k = cand.get(id(r)) if cand else None
            if id(r) not in self.seen:
                self.seen.add(id(r))
                self.vb.append(r)
                if k is not None:
                    self.cand[id(r)] = k
            elif k is None:
                self.cand.pop(id(r), None)
            elif id(r) in self.cand:
                self.cand[id(r)] = self.cand[id(r)] | k

    def add_code(self, c):
        self.fv |= c.fv
        self.add_vb(c.vb, c.cand)

    def settle(self, ast, must):
        """Place the bindings that must land here around ast (see place),
        keep the rest, and update the free variables to match."""
        ast, here, self.vb = place(self.vb, ast, must, self.cand)
        for b in here:
            self.fv |= b.fv
            self.cand.pop(id(b), None)
        self.fv -= {b.var for b in here}
        return ast

    def code(self, ast):
        fv = set(self.fv)
        for r in self.vb:
            fv |= r.fv
        fv -= {r.var for r in self.vb}
        ids = {id(r) for r in self.vb}
        return Code(ast, fv, self.vb, {k: v for k, v in self.cand.items() if k in ids})


def ast_key(a):
    """A hashable structural key for an AST (type-tagged, so 1 != #t)."""
    if isinstance(a, list):
        return tuple(ast_key(x) for x in a)
    if isinstance(a, Slot):
        return ("slot", id(a.key), ast_key(a.ast))
    if isinstance(a, Const):
        return ("%", id(a.v))
    return (type(a).__name__, a)


class Slot:
    """An AST node marking a conditional branch (see Interp.guarded): bindings
    used only in that branch are placed here when they land. Removed by
    closed_ast. key identifies the branch: if its code is spliced twice, both
    copies share the key and get the same bindings."""

    __slots__ = ("ast", "key")

    def __init__(self, key, ast):
        self.key, self.ast = key, ast


def wrap_lets(rs, ast):
    for r in reversed(rs):
        ast = r.ast if ast is r.var else [LET, r.var, r.ast, ast]
    return ast


def fill_slot(ast, key, rs, found):
    """ast with every slot `key` wrapped in rs's lets; found[0] counts them."""
    if isinstance(ast, Slot):
        inner = fill_slot(ast.ast, key, rs, found)
        if ast.key is key:
            found[0] += 1
            return Slot(key, wrap_lets(rs, inner))
        return ast if inner is ast.ast else Slot(ast.key, inner)
    if isinstance(ast, list):
        new = [fill_slot(x, key, rs, found) for x in ast]
        return ast if all(a is b for a, b in zip(new, ast)) else new
    return ast


def place(vbs, ast, must, cand=None):
    """Turn the virtual bindings that must land here into real lets around ast.
    must(r, placed) says whether binding r has to land here, given the set of
    variables bound here so far. A binding that is a candidate for branch
    slots (cand) goes into each of those slots instead, unless something
    landing outside them depends on it. Returns (new ast, placed bindings,
    the rest)."""
    placed_vars, here, rest = set(), [], []
    for r in vbs:
        if r.kind == "let" and must(r, placed_vars):
            here.append(r)
            placed_vars.add(r.var)
        else:
            rest.append(r)
    dest = {}
    if cand:
        needs = {}  # var -> destinations of bindings that use it
        for r in rest:
            for v in r.fv:
                needs.setdefault(v, set()).add(None)
        for r in reversed(here):
            d = cand.get(id(r))
            for nd in needs.get(r.var, ()):
                d = None if nd is None or d is None else d | nd
            dest[id(r)] = d
            for v in r.fv:
                needs.setdefault(v, set()).add(d)
    top, slots = [], {}
    for r in here:
        d = dest.get(id(r))
        if d is None:
            top.append(r)
        else:
            for key in d:
                slots.setdefault(key, []).append(r)
    for key, rs in slots.items():
        found = [0]
        ast = fill_slot(ast, key, rs, found)
        if not found[0]:  # the branch is not in this code: land here instead
            ast = wrap_lets(rs, ast)
    return wrap_lets(top, ast), here, rest


def strip_slots(a):
    """Remove the Slot nodes. A branch that got no bindings and holds the rest
    of a cond, and or or (see build_cond) is merged back into its parent."""
    if isinstance(a, Slot):
        return strip_slots(a.ast)
    if not isinstance(a, list):
        return a
    out = [strip_slots(x) for x in a]
    if out and out[0] is COND and len(out) > 1:
        last = a[-1]
        if (
            isinstance(last, list) and len(last) == 2 and last[0] is ELSE
            and isinstance(last[1], Slot) and isinstance(last[1].ast, list)
            and last[1].ast[:1] == [COND]
        ):
            out = out[:-1] + out[-1][1][1:]
    elif out and out[0] in (AND, OR) and len(a) == 3:
        last = a[2]
        if isinstance(last, Slot) and isinstance(last.ast, list) and last.ast[:1] == [a[0]]:
            out = out[:2] + out[2][1:]
    return out


def closed_ast(c):
    """The code with every remaining let binding placed at the top (the global
    locus): what is printed, and what is run."""
    return strip_slots(place(c.vb, c.ast, lambda r, placed: True, c.cand)[0])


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


class Scope:
    """The future-stage binders whose bodies are being built right now.

    A generated variable is *in scope* only while the `build` of its binder's
    body is on the current stack. With delimited control that stack is split
    across fibers, so this is deep binding: a fiber's scope is whatever was in
    scope where it was last resumed (`base`) plus the binders it has entered
    itself since (`local`). A shift handler runs in the context of its reset,
    so binders inside the captured continuation are NOT in scope there.

    depth() is the length of the logical stack, counting binder frames and one
    frame per reset/resume. Cause-for-Concern uses it to decide when muted
    variables can be unmuted."""

    def __init__(self):
        self.base = frozenset()
        self.base_depth = 0
        self.local = []

    def __contains__(self, v):
        return v in self.base or v in self.local

    def depth(self):
        return self.base_depth + len(self.local)

    def snapshot(self):
        return self.base.union(self.local)


class Fiber(Scope):
    """A suspended computation running on its own thread, delimited by a reset.

    A thread can be resumed only once, so continuations are made multi-shot by
    REPLAY: to resume shift number i a second time, the reset's body is run
    again on a new fiber, and shifts 0..i-1 return the answers they got the
    first time (`replay`) without suspending. This relies on generation being
    deterministic, which it is apart from fresh names and print: replays make
    new fresh names (so each copy of the continuation has its own binders), and
    print is silent until the replay reaches shift i."""

    def __init__(self, interp, thunk, replay=()):
        super().__init__()
        self.interp = interp
        self.thunk = thunk
        self.replay = list(replay)  # answers to feed the first shifts
        self.answers = []  # answers to the shifts so far
        self.quiet = bool(self.replay)  # silencing print until replay is done
        self.inbox = queue.Queue()  # driver -> fiber
        self.outbox = queue.Queue()  # fiber -> driver

        def body():
            interp.fibers[threading.get_ident()] = self
            self.inbox.get()
            try:
                self.outbox.put(("done", thunk()))
            except BaseException as ex:  # noqa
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
UNCHECKED = S("unchecked")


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
        out.append(desugar(read()))
    return out


# ----------------------------------------------------------------- sugar
# A few derived forms, expanded right after reading, so the checker, the
# interpreter, the stage-1 builder and the compiler only ever see core forms.
# They work at every stage, inside brackets too. This is the language
# designer's privilege: the language itself has no way to add syntax.
#
#   (let ((p1 e1) (p2 e2) ...) body ...)   sequential bindings; each p is a
#        name, _ (ignore), or a list pattern (a (b c) . rest), nested
#   (case e ((k ...) body ...) ... (else body ...))   dispatch on eq? keys
CASE, UNDERSCORE, DOT = S("case"), S("_"), S(".")


def hidden(name):
    """An uninterned symbol: no source text can refer to it."""
    s = object.__new__(Sym)
    s.name = name
    return s


def body_of(forms):
    return forms[0] if len(forms) == 1 else [DO, *forms]


def desugar(e):
    if not isinstance(e, list) or not e or e[0] is QUOTE:
        return e
    h = e[0]
    if h is LET and len(e) >= 3 and isinstance(e[1], list):
        body = desugar(body_of(e[2:]))
        for b in reversed(e[1]):
            if not (isinstance(b, list) and len(b) == 2):
                raise LangError(f"let: a binding must be (pattern expr), got {flat(b)}")
            body = bind_pattern(b[0], desugar(b[1]), body)
        return body
    if h is CASE and len(e) >= 2:
        key = desugar(e[1])
        t = key if isinstance(key, Sym) else hidden("key")
        clauses = []
        for c in e[2:]:
            if not (isinstance(c, list) and len(c) >= 2):
                raise LangError(f"case: bad clause {flat(c)}")
            if c[0] is ELSE:
                test = ELSE
            elif isinstance(c[0], list) and c[0]:
                tests = [[S("eq?"), t, [QUOTE, k] if isinstance(k, (Sym, list)) else k] for k in c[0]]
                test = tests[0] if len(tests) == 1 else [OR, *tests]
            else:
                raise LangError(f"case: keys must be a list, got {flat(c[0])}")
            clauses.append([test, desugar(body_of(c[1:]))])
        return [COND, *clauses] if t is key else [LET, t, key, [COND, *clauses]]
    return [desugar(x) for x in e]


def bind_pattern(p, ex, body):
    """(let p ex body) for a pattern p, as core lets. ex is evaluated once."""
    if p is UNDERSCORE:
        return [LET, hidden("_"), ex, body]
    if isinstance(p, Sym):
        return [LET, p, ex, body]
    if isinstance(p, list):
        items, tail = p, None
        if len(p) >= 3 and p[-2] is DOT:
            items, tail = p[:-2], p[-1]
        if isinstance(ex, Sym):  # already a variable: no need to copy it
            return bind_items(items, tail, ex, body)
        src = hidden("xs")
        return [LET, src, ex, bind_items(items, tail, src, body)]
    raise LangError(f"let: bad pattern {flat(p)}")


def bind_items(items, tail, src, body):
    """Bind items (and tail) from the list in variable src."""
    if not items:
        return body if tail is None else bind_pattern(tail, src, body)
    rest = [S("cdr"), src]
    if len(items) == 1:
        inner = body if tail is None else bind_pattern(tail, rest, body)
    elif len(items) == 2 and tail is None:  # the rest is used once
        inner = bind_pattern(items[1], [S("car"), rest], body)
    else:
        r = hidden("xs")
        inner = [LET, r, rest, bind_items(items[1:], tail, r, body)]
    if items[0] is UNDERSCORE:
        return inner
    return bind_pattern(items[0], [S("car"), src], inner)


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
    if hasattr(v, "msp_name"):  # compiled with --compile
        return f"#<fn {v.msp_name}>" if v.msp_name else "#<fn>"
    if callable(v):
        return "#<prim>"
    if isinstance(v, Code):
        return pretty(closed_ast(v), prefix="`")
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
    if a[0] is LETREC and len(a) == 3 and isinstance(a[1], list):
        ind = indent + len(prefix) + len("(letrec (")
        bs = [pretty(b, ind, "", width) for b in a[1]]
        head = prefix + "(letrec (" + ("\n" + " " * ind).join(bs) + ")"
        return head + "\n" + pad + pretty(a[2], indent + len(prefix) + 2, "", width) + ")"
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
        self.main_scope = Scope()
        self.binder_of = {}  # generated variable -> source of the binder form
        # Scope check: "c4c" (default), "eager" (BER MetaOCaml) or "off".
        self.scope_mode = "c4c"
        self.muted = set()  # C4C: variables allowed to be out of scope for now
        self.unmute_at = INF  # C4C: unmute once the stack is this short again
        self.muted_by = {}  # generated variable -> the shift that muted it
        self.gensym_n = 0
        self.out = sys.stdout
        self.genlet_memo = {}  # (code, locus) -> its virtual binding
        self.replays = 0  # multi-shot resumptions, each one a replay
        self.quiet = 0  # > 0 while a replay is re-running already-done work
        self.compile_mode = False  # --compile: run (and closed fns) via Python
        self.c_sigs = {}  # offshored C function -> (argument types, result type)
        self.c_dir = None  # where compiled C goes (a temporary directory)
        self.c_libs = {}  # .so path -> loaded library
        self.file_dir = "."  # directory of the file being run (read-file)
        self.fn_cache = {}  # id(fn form) -> (form, python fn or None, free names)
        Closure.interp = self
        install_prims(self)

    def fresh(self, s, binder=None):
        self.gensym_n += 1
        base = s.name.rstrip("0123456789_") or "v"
        q = S(f"{base}_{self.gensym_n}")
        if binder is not None:
            self.binder_of[q] = binder
        return q

    # -------- scope-extrusion check (dynamic, as in BER MetaOCaml)
    def scope(self):
        return self.fibers.get(threading.get_ident(), self.main_scope)

    def check_scope(self, c, where):
        """Every generated variable free in code c must be in scope here, or
        (Cause-for-Concern) muted: out of scope only because a continuation
        that would bring it back into scope has been captured by a shift."""
        if not c.fv or self.scope_mode == "off":
            return
        sc = self.scope()
        for v in sorted(c.fv, key=lambda v: v.name):
            if v not in sc and v not in self.muted:
                how = ""
                if v in self.muted_by:
                    how = (
                        f"\n  It was carried out of its binder by\n"
                        f"    {clip(self.muted_by[v])}\n"
                        f"  and no continuation can bring it back into scope"
                    )
                raise StageError(
                    f"scope extrusion at {where}: the code\n"
                    f"    {clip(show(c))}\n"
                    f"  mentions {v.name}, bound by\n"
                    f"    {clip(self.binder_of.get(v, '?'))}\n"
                    f"  but that binder's body is no longer being built here" + how
                )

    # Cause-for-Concern (Lee, Xie, Kiselyov & Yallop, POPL 2026). A shift mutes
    # the binders inside the continuation it captures, because resuming that
    # continuation may put code mentioning them back in scope. Once the stack
    # is no longer than it was at the reset, no captured continuation can do
    # that any more, so everything is unmuted and checked strictly again.
    def mute(self, fiber, shift_src, reset_depth):
        if self.scope_mode != "c4c" or not fiber.local:
            return
        for v in fiber.local:
            self.muted.add(v)
            self.muted_by.setdefault(v, shift_src)
        self.unmute_at = min(self.unmute_at, reset_depth)

    def maybe_unmute(self, depth):
        if self.muted and depth <= self.unmute_at:
            self.unmute()

    def unmute(self):
        self.muted = set()
        self.unmute_at = INF

    def check_closed(self, c):
        if c.fv:
            v = min(c.fv, key=lambda v: v.name)
            raise StageError(
                f"run of open code: {v.name} is free in\n"
                f"    {clip(show(c))}\n"
                f"  (bound by {clip(self.binder_of.get(v, '?'))})"
            )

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
            if self.compile_mode:
                f = self.compiled_fn(e, env)
                if f is not None:
                    return f
            return Closure(e[1], e[2], env)
        if h is LET:
            env2 = dict(env)
            env2[e[1]] = self.ev(e[2], env)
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
            acc = Acc()
            c = acc.code(self.build(e[1], env, 1, acc))
            self.check_scope(c, "bracket " + clip(flat(e), 50))
            return c
        if h is ESC:
            raise StageError("escape (~) outside of any bracket")
        if h is UNCHECKED:
            return self.ev(e[1], env)
        if h is RESET:
            return self.reset(lambda: self.ev(e[1], env))
        if h is SHIFT:
            fiber = self.fibers.get(threading.get_ident())
            if fiber is None:
                raise LangError("shift outside of any reset")
            i = len(fiber.answers)
            if i < len(fiber.replay):  # replaying: answer as the first time
                v = fiber.replay[i]
                fiber.answers.append(v)
                if i + 1 == len(fiber.replay):
                    fiber.quiet = False
                    self.quiet -= 1
                return v
            # Suspend this fiber; hand (k-name, body, env) to whoever is driving it.
            msg = fiber.suspend((e[1], e[2], env, flat(e)))
            return msg
        if h is RUN:
            c = self.ev(e[1], env)
            if not isinstance(c, Code):
                raise LangError("run: not a code value: " + show(c))
            self.check_closed(c)
            for r in c.vb:
                if r.kind == "rec":
                    raise StageError(
                        f"run: {r.var.name} was made by genletrec but its "
                        f"with-locus-rec has not placed it"
                    )
            ast = closed_ast(c)
            if self.compile_mode:
                thunk = compile_expr(self, ast)
                if thunk is not None:
                    return thunk()
            return self.ev(ast, {})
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

    def compiled_fn(self, e, env, name=None):
        """The compiled Python function for the fn form e, if it has one and
        none of its free names is a local variable here."""
        hit = self.fn_cache.get(id(e))
        if hit is None:
            f, free = compile_fn(self, e[1], e[2], name)
            hit = self.fn_cache[id(e)] = (e, f, free)
        _, f, free = hit
        if f is None or any(v in env for v in free):
            return None
        return f

    # -------- delimited control: one-shot shift/reset
    #
    # (reset e) runs e on its own thread (a "fiber"). (shift k body) suspends the
    # current fiber and runs body -- itself under a fresh reset, as shift
    # semantics require -- with k bound to a function that resumes the fiber.
    # k may be called at most once (one-shot), which is all let-insertion needs.

    def reset(self, thunk):
        here = self.scope()
        r = self.drive(Fiber(self, thunk), None)
        if self.scope_mode == "c4c":
            self.maybe_unmute(here.depth())
            if isinstance(r, Code):
                self.check_scope(r, "the result of a reset")
        return r

    def drive(self, fiber, value):
        # Deep binding: the resumed fiber runs on top of the resumer's scope.
        here = self.scope()
        fiber.base = here.snapshot()
        fiber.base_depth = here.depth() + 1
        tag, x = fiber.resume(value)
        if tag != "shift" and fiber.quiet:
            fiber.quiet = False
            self.quiet -= 1
            if tag == "done":
                raise LangError(
                    "replay diverged: the reset's body finished before reaching "
                    "the shift being resumed (is generation deterministic?)"
                )
        if tag == "done":
            return x
        if tag == "err":
            raise x
        kname, body, env, src = x  # tag == "shift"
        self.mute(fiber, src, here.depth())

        prefix = list(fiber.answers)  # the answers that led to this shift
        used = [False]

        def k(v):
            if not used[0]:  # first time: resume the suspended thread
                used[0] = True
                fiber.answers.append(v)
                return self.drive(fiber, v)
            self.replays += 1
            self.quiet += 1
            return self.drive(Fiber(self, fiber.thunk, [*prefix, v]), None)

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
    #
    # acc collects the generated variables free in the result and its virtual
    # bindings. Each binder enters the current Scope while its body is built,
    # and leaves it after.
    def bind_body(self, qs, e, env, n, acc):
        sc = self.scope()
        sc.local.extend(qs)
        inner = Acc()
        try:
            r = self.build(e, env, n, inner)
        finally:
            # A shift in the body suspends and later resumes this same thread,
            # so sc is still our fiber's scope: pop exactly what we pushed.
            del sc.local[len(sc.local) - len(qs) :]
        self.maybe_unmute(sc.depth())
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

    def guarded(self, acc, builders):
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
        direct = [{id(r) for r in a.vb if id(r) not in a.cand} for a, _ in parts]
        everywhere = set.intersection(*direct) if len(parts) > 1 else set()
        out = []
        for a, ast in parts:
            key, mine = None, set()
            for r in a.vb:
                if r.kind != "let" or id(r) in a.cand or id(r) in everywhere:
                    continue
                if r.locus is None or r.fv & mine:
                    key = key or object()
                    a.cand[id(r)] = frozenset([key])
                    mine.add(r.var)
            acc.fv |= a.fv
            acc.add_vb(a.vb, a.cand)
            out.append(Slot(key, ast) if key else ast)
        return out

    def build_cond(self, clauses, env, n, acc):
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
                [lambda a, x=x: self.build(x, env, n, a) for x in (body, rest[0][1])],
            )
            return [[t, b], [ELSE, r]]
        rest_ast = [None]

        def build_rest(a):
            rest_ast[0] = [COND] + self.build_cond(rest, env, n, a)
            return rest_ast[0]

        b, r = self.guarded(acc, [lambda a: self.build(body, env, n, a), build_rest])
        return [[t, b]] + (r[1:] if r is rest_ast[0] else [[ELSE, r]])

    def build_andor(self, h, args, env, n, acc):
        """(and a b ...) / (or a b ...) at stage 1: everything after a runs only
        depending on a's value, so it is guarded like an if branch."""
        first = self.build(args[0], env, n, acc)
        if len(args) == 1:
            return [h, first]
        if len(args) == 2:
            (r,) = self.guarded(acc, [lambda a: self.build(args[1], env, n, a)])
            return [h, first, r]
        rest_ast = [None]

        def build_rest(a):
            rest_ast[0] = self.build_andor(h, args[1:], env, n, a)
            return rest_ast[0]

        (r,) = self.guarded(acc, [build_rest])
        return [h, first] + (r[1:] if r is rest_ast[0] else [r])

    def build(self, e, env, n, acc):
        self.steps += 1
        if isinstance(e, Sym):
            if e in env:
                v = env[e]
                if isinstance(v, Gen):
                    acc.fv.add(v.sym)
                    return v.sym
                return lift_value(v)  # cross-stage persistence
            return e  # global / primitive: resolved when run
        if not isinstance(e, list) or not e:
            return e
        h = e[0]
        if h in (FN, LET, LETREC, SHIFT):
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
            bs = [[q, self.bind_body(qs, rhs, env2, n, acc)] for q, (_, rhs) in zip(qs, e[1])]
            return [LETREC, bs, self.bind_body(qs, e[2], env2, n, acc)]
        if h is LETREC:
            q = self.fresh(e[1], src)
            env2 = dict(env)
            env2[e[1]] = Gen(q)
            rhs = self.bind_body([q], e[2], env2, n, acc)
            return [LETREC, q, rhs, self.bind_body([q], e[3], env2, n, acc)]
        if h is UNCHECKED:
            return self.build(e[1], env, n, acc)
        if h is SHIFT:
            q = self.fresh(e[1], src)
            env2 = dict(env)
            env2[e[1]] = Gen(q)
            return [SHIFT, q, self.bind_body([q], e[2], env2, n, acc)]
        if h is QUOTE:
            return e
        if h is CODE:
            return [CODE, self.build(e[1], env, n + 1, acc)]
        if h is ESC:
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
                acc, [lambda a, x=x: self.build(x, env, n, a) for x in e[2:]]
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

    # -------- top level
    def run_src(self, src):
        return self.run_forms(parse(tokenize(src)))

    def run_forms(self, forms):
        result = None
        for form in forms:
            self.unmute()  # nothing captured by a shift survives a top-level form
            self.genlet_memo.clear()  # share bindings within one form only
            if isinstance(form, list) and form and form[0] is DEF:
                if isinstance(form[1], list):  # (def (f x y) body)
                    name, params = form[1][0], form[1][1:]
                    body = form[2] if len(form) == 3 else [DO] + form[2:]
                    v = None
                    if self.compile_mode:
                        v = self.compiled_fn([FN, params, body], {}, name.name)
                    if v is None:
                        v = Closure(params, body, {}, name.name)
                else:
                    name = form[1]
                    v = self.ev(form[2], {})
                    if isinstance(v, Closure) and not v.name:
                        v.name = name.name
                    elif getattr(v, "msp_name", None) == "":
                        v.msp_name = name.name
                self.glob[name] = v
            else:
                result = self.ev(form, {})
        return result


def truthy(v):
    return v is not False and v is not None


INF = float("inf")


def equal(a, b):
    """Structural equality on stage-0 data (memo keys)."""
    if isinstance(a, Pair) and isinstance(b, Pair):
        return equal(a.car, b.car) and equal(a.cdr, b.cdr)
    if isinstance(a, (Closure, Code)) or callable(a):
        return a is b
    return type(a) == type(b) and a == b


def clip(s, n=200):
    s = " ".join(s.split())
    return s if len(s) <= n else s[: n - 1] + "…"


def lift_value(v):
    if v is None or isinstance(v, (bool, int, float, str)):
        return v
    if isinstance(v, Sym):
        return [QUOTE, v]
    if isinstance(v, Code):
        # A code value persisted into a later stage stays a code value there.
        return Const(v)
    return Const(v)


# ----------------------------------------------------------------- compiling to Python
#
# With --compile, `run` turns the generated code into Python source and execs
# it, instead of interpreting it. So do top-level definitions and closed
# lambdas that contain no brackets: that way an unstaged program and the code
# a generator makes for it are both Python, and wall-clock comparisons between
# them measure staging, not "compiled vs interpreted". Anything the compiler
# does not handle (brackets, shift/reset, run) stays interpreted. Compiled and
# interpreted functions call each other freely: interpreted closures are
# Python callables too.


class Unsupported(Exception):
    pass


_INLINE = {  # primitive -> Python operator, when the primitive is unchanged
    "+": "+", "-": "-", "*": "*", "mod": "%",
    "=": "==", "<": "<", ">": ">", "<=": "<=", ">=": ">=",
}
_BOOL = {"=", "<", ">", "<=", ">="}
_ATOM = re.compile(r"^(?:[A-Za-z_][A-Za-z0-9_]*|-?[0-9.]+|True|False|None)$")
_and_or_n = [0]


class PyGen:
    """Compiles closed ASTs (as made by `build`, or stage-0 source without
    brackets) to Python source. Every binder gets a fresh Python name, and each
    name is assigned once per call, so Python's by-reference closures behave
    like the interpreter's by-value environments."""

    def __init__(self, interp):
        self.I = interp
        self.out = []
        self.consts = {}  # python name -> value
        self.const_ids = {}
        self.n = 0
        self.globals_used = set()

    def tmp(self, base):
        self.n += 1
        return f"{base}_{self.n}"

    def var(self, sym):
        """A fresh Python name for a binder, readable in tracebacks."""
        return self.tmp(re.sub(r"\W|^(?=\d)", "_", sym.name.rstrip("0123456789_")) or "v")

    def const(self, v):
        key = id(v)
        if key not in self.const_ids:
            name = f"K{len(self.consts)}"
            self.consts[name] = v
            self.const_ids[key] = name
        return self.const_ids[key]

    def emit(self, ind, s):
        self.out.append("    " * ind + s)

    def sub(self, f):
        saved, self.out = self.out, []
        try:
            r = f()
        finally:
            buf, self.out = self.out, saved
        return r, buf

    def prim_ok(self, h):
        return h in self.I.orig and self.I.glob.get(h) is self.I.orig[h]

    def seq(self, es, env, ind):
        """Compile es in order. If a later one needs statements, earlier
        results are saved in temporaries first, to keep evaluation order."""
        parts = [self.sub(lambda e=e: self.expr(e, env, ind)[0]) for e in es]
        res = []
        for i, (x, buf) in enumerate(parts):
            self.out.extend(buf)
            if not _ATOM.match(x) and any(b for _, b in parts[i + 1 :]):
                t = self.tmp("t")
                self.emit(ind, f"{t} = {x}")
                x = t
            res.append(x)
        return res

    def test(self, e, env, ind):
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

    def fndef(self, name, params, body, env, ind):
        env2 = dict(env)
        ps = []
        for p in params:
            env2[p] = self.var(p)
            ps.append(env2[p])
        self.emit(ind, f"def {name}({', '.join(ps)}):")
        x = self.expr(body, env2, ind + 1)[0]
        self.emit(ind + 1, f"return {x}")

    def expr(self, e, env, ind):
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
            bs, body = (e[1], e[2]) if isinstance(e[1], list) else ([[e[1], e[2]]], e[3])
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
                self.sub(lambda x=x: self.expr(x, env, ind + 1))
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
        if h in (CODE, ESC, RUN, SHIFT, RESET, DEF, ELSE):
            raise Unsupported(h.name)
        if isinstance(h, Sym) and h not in env and h.name in _INLINE and self.prim_ok(h):
            xs = self.seq(e[1:], env, ind)
            op = _INLINE[h.name]
            if len(xs) == 2:
                return f"({xs[0]} {op} {xs[1]})", h.name in _BOOL
            if len(xs) == 1 and h.name == "-":
                return f"(-{xs[0]})", False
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

    def loop_group(self, bs, env, ind):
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

    def tail(self, e, env, ind, members, k):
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
                self.emit(ind, f"{', '.join([*m[2], k])} = {', '.join([*xs, str(m[0])])}")
                self.emit(ind, "continue")
                return
        self.emit(ind, f"return {self.expr(e, env, ind)[0]}")

    def cond_to_if(self, clauses):
        if not clauses:
            return None
        test, body = clauses[0]
        if test is ELSE:
            return body
        return [IF, test, body, self.cond_to_if(clauses[1:])]

    def andor_to_if(self, h, args):
        if not args:
            return h is AND
        _and_or_n[0] += 1
        t = S(f"%{h.name}{_and_or_n[0]}")
        rest = self.andor_to_if(h, args[1:]) if len(args) > 1 else None
        if h is AND:
            return [LET, t, args[0], [IF, t, rest if len(args) > 1 else t, False]]
        return [LET, t, args[0], [IF, t, t, rest if len(args) > 1 else False]]

    def finish(self, entry):
        ns = dict(self.consts)
        ns["_g"] = self.I.glob
        exec(compile("\n".join(self.out), "<msp>", "exec"), ns)  # noqa: S102
        return ns[entry]


def makes_closures(e):
    if not isinstance(e, list) or not e or e[0] is QUOTE:
        return False
    if e[0] is FN or e[0] is LETREC:
        return True
    return any(makes_closures(x) for x in e)


def tail_calls(e, names):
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


def loopable(bs):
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


def compile_expr(interp, ast):
    """A Python thunk computing the closed expression ast, or None."""
    gen = PyGen(interp)
    try:
        gen.emit(0, "def _main():")
        x = gen.expr(ast, {}, 1)[0]
        gen.emit(1, f"return {x}")
        return gen.finish("_main")
    except (Unsupported, SyntaxError, RecursionError, MemoryError):
        return None


def compile_fn(interp, params, body, name=None):
    """A Python function for (fn params body) with no free local variables,
    and the set of free names it treats as globals; or (None, None)."""
    gen = PyGen(interp)
    try:
        gen.fndef("_fn", params, body, {}, 0)
        f = gen.finish("_fn")
    except (Unsupported, SyntaxError, RecursionError, MemoryError):
        return None, None
    f.msp_name = name or ""
    if name:
        f.__name__ = f.__qualname__ = name
    return f, gen.globals_used


def host_error(ex):
    """A Python exception escaping compiled code (or a primitive), as a
    language error."""
    if isinstance(ex, KeyError) and ex.args and isinstance(ex.args[0], Sym):
        return LangError(f"unbound variable {ex.args[0].name}")
    return LangError(f"{type(ex).__name__}: {ex}")


# ----------------------------------------------------------------- offshoring to C
#
# (offshore 'name code) translates a closed code value of the form
# (fn (x ...) body) into a C function, for when generated code is to run
# somewhere other than here: "offshoring", as BER MetaOCaml calls it. Only a
# first-order subset translates: integers (C longs, no bignums), booleans,
# characters and strings (ASCII), let, if/cond/and/or, the primitives in
# _C_PRIMS, and letrec groups of functions that are called directly. Types
# are inferred by unification, so generated code needs no annotations.
#
# A letrec group whose functions only tail-call each other becomes one block
# of labels and gotos: a loop, as in the Python back end. Any other group is
# lambda-lifted into static C functions. Hygiene makes every generated name
# unique, so binders map to C names one to one.


class OffshoreError(LangError):
    pass


class TVar:
    """A type variable. lit is set for a string literal: it may become a
    char (if it has one character) or a str, whichever its uses need."""

    __slots__ = ("lit", "ref")

    def __init__(self, lit=None):
        self.ref = None
        self.lit = lit


class StrLit:
    """A string literal in code being offshored: one object per occurrence,
    so each can be typed on its own."""

    __slots__ = ("s", "t")

    def __init__(self, s):
        self.s = s
        self.t = TVar(s)


def tfind(t):
    while isinstance(t, TVar) and t.ref is not None:
        t = t.ref
    return t


def tunify(a, b, where):
    a, b = tfind(a), tfind(b)
    if a is b:
        return
    if isinstance(a, TVar) and isinstance(b, TVar):
        # keep the more constrained literal as the representative
        if a.lit is not None and (b.lit is None or len(a.lit) > len(b.lit)):
            a, b = b, a
        a.ref = b
        return
    if isinstance(b, TVar):
        a, b = b, a
    if isinstance(a, TVar):
        if a.lit is not None and not (b == "str" or (b == "char" and len(a.lit) == 1)):
            raise OffshoreError(f"{where}: the string {a.lit!r} is used as a {b}")
        a.ref = b
        return
    if a != b:
        raise OffshoreError(f"{where}: {a} where {b} is needed")


def tres(t):
    """The type t resolved to; what is still unknown defaults to long."""
    t = tfind(t)
    if isinstance(t, TVar):
        return "str" if t.lit is not None else "long"
    return t


_C_TYPES = {"long": "long", "bool": "bool", "char": "char", "str": "msp_str"}
_C_PRIMS = {  # name -> (argument types, or "n" for any number of longs; result)
    "+": ("n", "long"), "-": ("n", "long"), "*": ("n", "long"),
    "/": (("long", "long"), "long"), "mod": (("long", "long"), "long"),
    "=": (("long", "long"), "bool"), "<": (("long", "long"), "bool"),
    ">": (("long", "long"), "bool"), "<=": (("long", "long"), "bool"),
    ">=": (("long", "long"), "bool"), "eq?": (None, "bool"),
    "not": (("bool",), "bool"),
    "string-ref": (("str", "long"), "char"), "string-length": (("str",), "long"),
}
_C_INFIX = {"+": "+", "-": "-", "*": "*", "=": "==", "<": "<", ">": ">",
            "<=": "<=", ">=": ">=", "eq?": "=="}
_C_KEYWORDS = {
    "auto", "bool", "break", "case", "char", "const", "continue", "default", "do",
    "double", "else", "enum", "extern", "float", "for", "goto", "if", "inline", "int",
    "long", "register", "restrict", "return", "short", "signed", "sizeof", "static",
    "struct", "switch", "typedef", "union", "unsigned", "void", "volatile", "while",
    "true", "false", "main", "msp_str",
}

C_PRELUDE = """\
#ifndef MSP_C_PRELUDE
#define MSP_C_PRELUDE
#include <stdbool.h>
typedef struct { const char *p; long n; } msp_str;
/* msp's / and mod round towards minus infinity; C's towards zero */
static inline long msp_div(long a, long b) {
  long q = a / b;
  return (a % b != 0 && (a < 0) != (b < 0)) ? q - 1 : q;
}
static inline long msp_mod(long a, long b) {
  long r = a % b;
  return (r != 0 && (r < 0) != (b < 0)) ? r + b : r;
}
#endif
"""


C_TIMER = """
/* every name here starts with msp_, so the timed expression can use any other */
static double msp_now(void) {
  struct timespec ts;
  clock_gettime(CLOCK_MONOTONIC, &ts);
  return ts.tv_sec + ts.tv_nsec * 1e-9;
}
int main(void) {
  volatile long msp_sink = 0;
  long msp_n = 1;
  double msp_dt, msp_best;
  for (;;) {
    double msp_t0 = msp_now();
    for (long msp_k = 0; msp_k < msp_n; msp_k++) msp_sink += (long)(CALL);
    msp_dt = msp_now() - msp_t0;
    if (msp_dt >= 0.1) break;
    msp_n *= msp_dt > 0.01 ? 2 : 10;
  }
  msp_best = msp_dt;
  for (int msp_r = 0; msp_r < 2; msp_r++) {
    double msp_t0 = msp_now();
    for (long msp_k = 0; msp_k < msp_n; msp_k++) msp_sink += (long)(CALL);
    msp_dt = msp_now() - msp_t0;
    if (msp_dt < msp_best) msp_best = msp_dt;
  }
  printf("%ld %.9g\\n", (long)(CALL), msp_best / msp_n);
  return 0;
}
"""


def c_name(x):
    s = re.sub(r"\W", "_", x.name if isinstance(x, Sym) else str(x))
    if not s or s[0].isdigit() or s in _C_KEYWORDS:
        s = "_" + s
    return s


def c_indent(lines):
    return ["  " + s for s in lines]


class CGen:
    def __init__(self, interp, name):
        self.I = interp
        self.name = c_name(name)
        self.ty = {}  # binder Sym, or id(list node) -> type
        self.funs = {}  # letrec function Sym -> (parameter types, result type)
        self.loops = {}  # function of an enclosing loop group -> (label, params)
        self.lifted = {}  # lifted function Sym -> extra (free) parameters
        self.protos, self.defs = [], []
        self.n = 0

    # ---- preparation: a fresh tree, cond as nested if, literals unwrapped
    def prep(self, e):
        if isinstance(e, Const):
            if isinstance(e.v, (bool, int, str)):
                return self.prep(e.v)
            raise OffshoreError(f"a value persisted from generation time can't be offshored: {clip(show(e.v), 60)}")
        if isinstance(e, str):
            return StrLit(e)
        if not isinstance(e, list) or not e:
            return e
        if e[0] is COND:
            out = None
            for clause in reversed(e[1:]):
                if clause[0] is ELSE:
                    out = self.prep(clause[1])
                elif out is None:
                    raise OffshoreError("a cond without an else can't be offshored")
                else:
                    out = [IF, self.prep(clause[0]), self.prep(clause[1]), out]
            if out is None:
                raise OffshoreError("an empty cond can't be offshored")
            return out
        if e[0] is LETREC and not isinstance(e[1], list):
            return [LETREC, [[e[1], self.prep(e[2])]], self.prep(e[3])]
        if e[0] is LETREC:
            return [LETREC, [[n, self.prep(r)] for n, r in e[1]], self.prep(e[2])]
        if e[0] in (FN, LET):
            return [e[0], e[1], *[self.prep(x) for x in e[2:]]]
        if e[0] is QUOTE:
            raise OffshoreError(f"quoted data can't be offshored: {clip(flat(e), 60)}")
        h = e[0]
        if isinstance(h, list) and h and h[0] is LETREC:
            # ((letrec bs f) a ...) -> (letrec bs (f a ...)): genletrec's shape.
            # Hygiene: the arguments can't mention the group's names.
            h = self.prep(h)
            if isinstance(h[2], Sym) and h[2] in {n for n, _ in h[1]}:
                return [LETREC, h[1], [h[2], *[self.prep(x) for x in e[1:]]]]
        return [self.prep(x) for x in e]

    def is_prim(self, h, env):
        return (
            isinstance(h, Sym) and h not in env and h not in self.funs
            and h.name in _C_PRIMS and h in self.I.orig
            and self.I.glob.get(h) is self.I.orig[h]
        )

    # ---- type inference
    def infer(self, e, env):
        t = self._infer(e, env)
        if isinstance(e, list):
            self.ty[id(e)] = t
        return t

    def _infer(self, e, env):
        if isinstance(e, bool):
            return "bool"
        if isinstance(e, int):
            if not -(2**63) <= e < 2**63:
                raise OffshoreError(f"{e} doesn't fit in a C long")
            return "long"
        if isinstance(e, StrLit):
            return e.t
        if isinstance(e, Sym):
            if e in env:
                return env[e]
            if e in self.funs:
                raise OffshoreError(f"{e.name} is used as a value: only direct calls to letrec functions can be offshored")
            raise OffshoreError(f"{e.name} is not a variable of the generated code (global functions aren't offshored)")
        if not isinstance(e, list) or not e:
            raise OffshoreError(f"can't offshore {clip(flat(e), 60)}")
        h = e[0]
        if h is IF:
            if len(e) != 4:
                raise OffshoreError("an if without an else can't be offshored")
            tunify(self.infer(e[1], env), "bool", "the test of an if")
            t = self.infer(e[2], env)
            tunify(t, self.infer(e[3], env), "the branches of an if")
            return t
        if h is AND or h is OR:
            for x in e[1:]:
                tunify(self.infer(x, env), "bool", f"an operand of {h.name}")
            return "bool"
        if h is LET:
            t = self.infer(e[2], env)
            self.ty[e[1]] = t
            return self.infer(e[3], {**env, e[1]: t})
        if h is DO:
            for x in e[1:-1]:
                self.infer(x, env)
            return self.infer(e[-1], env)
        if h is LETREC:
            for name, rhs in e[1]:
                if not (isinstance(rhs, list) and rhs[0] is FN):
                    raise OffshoreError(f"letrec binds {name.name} to something other than a function")
                self.funs[name] = ([TVar() for _ in rhs[1]], TVar())
            for name, rhs in e[1]:
                pts, rt = self.funs[name]
                env2 = dict(env)
                for p, t in zip(rhs[1], pts):
                    self.ty[p] = env2[p] = t
                tunify(self.infer(rhs[2], env2), rt, f"the result of {name.name}")
            return self.infer(e[2], env)
        if h is FN:
            raise OffshoreError("a function value (closure) can't be offshored, only letrec functions called directly")
        if isinstance(h, Sym) and h in self.funs and h not in env:
            pts, rt = self.funs[h]
            if len(pts) != len(e) - 1:
                raise OffshoreError(f"{h.name} takes {len(pts)} arguments, called with {len(e) - 1}")
            for a, t in zip(e[1:], pts):
                tunify(self.infer(a, env), t, f"an argument of {h.name}")
            return rt
        if self.is_prim(h, env):
            args, res = _C_PRIMS[h.name]
            ts = [self.infer(a, env) for a in e[1:]]
            if args == "n":
                if not ts or (h.name == "-" and len(ts) > 2):
                    raise OffshoreError(f"({h.name}) with {len(ts)} arguments")
                args = ["long"] * len(ts)
            elif args is None:  # eq?
                if len(ts) != 2:
                    raise OffshoreError("eq? takes two arguments")
                tunify(ts[0], ts[1], "the arguments of eq?")
                self.ty[("eq?", id(e))] = ts[0]
                return res
            if len(ts) != len(args):
                raise OffshoreError(f"{h.name} takes {len(args)} arguments")
            for t, want in zip(ts, args):
                tunify(t, want, f"an argument of {h.name}")
            return res
        raise OffshoreError(f"can't offshore a call to {clip(flat(h), 40)}: only C primitives and letrec functions")

    def ctype(self, t):
        return _C_TYPES[tres(t)]

    def tmp(self, base="t"):
        self.n += 1
        return f"{base}{self.n}_"  # trailing _: never a generated name

    # ---- which letrec groups are loops
    def tail_only(self, names, e, tail):
        """Is every mention of a function in names a call in tail position?"""
        if isinstance(e, Sym):
            return e not in names
        if not isinstance(e, list) or not e:
            return True
        h = e[0]
        if h is IF:
            return self.tail_only(names, e[1], False) and all(self.tail_only(names, x, tail) for x in e[2:])
        if h in (AND, OR, DO):
            return all(self.tail_only(names, x, False) for x in e[1:-1]) and (
                len(e) == 1 or self.tail_only(names, e[-1], tail))
        if h is LET:
            return self.tail_only(names, e[2], False) and self.tail_only(names, e[3], tail)
        if h is LETREC:
            return all(self.tail_only(names, r[2], False) for _, r in e[1]) and self.tail_only(names, e[2], tail)
        if h is FN:
            return self.tail_only(names, e[2], False)
        if h in names:
            return tail and all(self.tail_only(names, a, False) for a in e[1:])
        return all(self.tail_only(names, a, False) for a in e)

    def free_vars(self, e, bound):
        if isinstance(e, Sym):
            return set() if e in bound else {e}
        if not isinstance(e, list) or not e:
            return set()
        h = e[0]
        if h is LET:
            return self.free_vars(e[2], bound) | self.free_vars(e[3], bound | {e[1]})
        if h is FN:
            return self.free_vars(e[2], bound | set(e[1]))
        if h is LETREC:
            b2 = bound | {n for n, _ in e[1]}
            out = self.free_vars(e[2], b2)
            for _, r in e[1]:
                out |= self.free_vars(r, b2)
            return out
        out = set()
        for x in e[1:] if h in (IF, AND, OR, DO) else e:
            out |= self.free_vars(x, bound)
        return out

    # ---- emission
    def atom(self, e):
        if isinstance(e, bool):
            return "true" if e else "false"
        if isinstance(e, int):
            return str(e) if e >= 0 else f"({e})"
        if isinstance(e, StrLit):
            b = e.s.encode()
            if not all(32 <= c < 127 for c in b):
                raise OffshoreError(f"only printable ASCII strings can be offshored: {e.s!r}")
            esc = e.s.replace("\\", "\\\\")
            if tres(e.t) == "char":
                return "'" + esc.replace("'", "\\'") + "'"
            esc = esc.replace('"', '\\"')
            return f'((msp_str){{"{esc}", {len(b)}}})'
        if isinstance(e, Sym):
            if e in self.funs:
                raise OffshoreError(f"{e.name} is used as a value")
            return c_name(e)
        raise OffshoreError(f"can't offshore {clip(flat(e), 60)}")

    def deliver(self, c, dest):
        if dest[0] == "ret":
            return [f"return {c};"]
        return [f"{dest[1]} = {c};"] + ([f"goto {dest[2]};"] if dest[2] else [])

    def expr(self, e):
        """-> (statements to run first, a C expression for e's value)"""
        if not isinstance(e, list):
            return [], self.atom(e)
        h = e[0]
        if h in (IF, AND, OR):
            if self.simple(e):
                cs = [self.expr(x)[1] for x in e[1:]]
                if h is IF:
                    return [], f"({cs[0]} ? {cs[1]} : {cs[2]})"
                unit = "true" if h is AND else "false"
                cs = [c for c in cs if c != unit]
                if not cs:
                    return [], unit
                return [], "(" + (" && " if h is AND else " || ").join(cs) + ")"
            return self.via_tmp(e)
        if h is LET:
            s1, c1 = self.expr(e[2])
            s2, c2 = self.expr(e[3])
            return s1 + [f"{self.ctype(self.ty[e[1]])} {c_name(e[1])} = {c1};"] + s2, c2
        if h is DO:
            out = []
            for x in e[1:-1]:
                s, c = self.expr(x)
                out += s + [f"(void){c};"]
            s, c = self.expr(e[-1])
            return out + s, c
        if h is LETREC:
            if self.loopable(e):
                return self.via_tmp(e)
            self.lift_group(e[1])
            return self.expr(e[2])
        if h in self.loops:
            raise OffshoreError(f"internal: call to loop function {h.name} not in tail position")
        parts = [self.expr(a) for a in e[1:]]
        stmts = [s for p in parts for s in p[0]]
        args = [c for _, c in parts]
        if h in self.lifted:
            return stmts, f"{c_name(h)}({', '.join(args + [c_name(v) for v in self.lifted[h]])})"
        name = h.name
        if name in ("/", "mod"):
            return stmts, f"msp_{'div' if name == '/' else 'mod'}({args[0]}, {args[1]})"
        if name == "-" and len(args) == 1:
            return stmts, f"(-{args[0]})"
        if name == "not":
            return stmts, f"(!{args[0]})"
        if name == "string-ref":
            return stmts, f"{args[0]}.p[{args[1]}]"
        if name == "string-length":
            return stmts, f"{args[0]}.n"
        if name == "eq?" and tres(self.ty[("eq?", id(e))]) == "str":
            raise OffshoreError("eq? on strings can't be offshored")
        if len(args) == 1:
            return stmts, args[0]
        return stmts, "(" + f" {_C_INFIX[name]} ".join(args) + ")"

    def simple(self, e):
        """Can e be one C expression? (no binders, no loop jumps)"""
        if not isinstance(e, list):
            return True
        if e[0] in (LET, LETREC, DO, FN) or e[0] in self.loops:
            return False
        return all(self.simple(x) for x in e[1:])

    def via_tmp(self, e):
        t = self.tmp()
        return [f"{self.ctype(self.ty[id(e)])} {t};"] + self.stmt(e, ("set", t, None)), t

    def stmt(self, e, dest):
        """Statements that compute e and deliver its value to dest: ("ret",)
        returns it; ("set", var, label) assigns it, then jumps to label."""
        if not isinstance(e, list):
            return self.deliver(self.atom(e), dest)
        h = e[0]
        if h is IF:
            s, c = self.expr(e[1])
            return s + [f"if ({c}) {{", *c_indent(self.stmt(e[2], dest)), "} else {",
                        *c_indent(self.stmt(e[3], dest)), "}"]
        if h is AND or h is OR:
            if self.simple(e):
                return self.deliver(self.expr(e)[1], dest)
            if len(e) == 2:
                return self.stmt(e[1], dest)
            # (and a b ...) = (if a (and b ...) #f), and dually for or
            s, c = self.expr(e[1])
            test = c if h is AND else f"!{c}"
            return s + [f"if ({test}) {{", *c_indent(self.stmt([h, *e[2:]], dest)), "} else {",
                        *c_indent(self.deliver("false" if h is AND else "true", dest)), "}"]
        if h is LET:
            s, c = self.expr(e[2])
            return s + [f"{self.ctype(self.ty[e[1]])} {c_name(e[1])} = {c};"] + self.stmt(e[3], dest)
        if h is DO:
            out = []
            for x in e[1:-1]:
                s, c = self.expr(x)
                out += s + [f"(void){c};"]
            return out + self.stmt(e[-1], dest)
        if h is LETREC:
            if self.loopable(e):
                return self.loop_group(e, dest)
            self.lift_group(e[1])
            return self.stmt(e[2], dest)
        if h in self.loops:
            return self.tail_call(h, e[1:])
        s, c = self.expr(e)
        return s + self.deliver(c, dest)

    def loopable(self, e):
        names = {n for n, _ in e[1]}
        return all(self.tail_only(names, r[2], True) for _, r in e[1]) and self.tail_only(names, e[2], True)

    def loop_group(self, e, dest):
        end = []
        if dest[0] == "set" and dest[2] is None:
            label = self.tmp("done")
            dest = ("set", dest[1], label)
            end = [f"{label}:;"]
        decls = []
        for name, rhs in e[1]:
            self.loops[name] = (c_name(name), rhs[1])
            decls += [f"{self.ctype(self.ty[p])} {c_name(p)};" for p in rhs[1]]
        body = decls + self.stmt(e[2], dest)
        for name, rhs in e[1]:
            body += [f"{c_name(name)}: {{", *c_indent(self.stmt(rhs[2], dest)), "}"]
        return ["{", *c_indent(body), "}"] + end

    def tail_call(self, h, args):
        label, params = self.loops[h]
        if len(params) != len(args):
            raise OffshoreError(f"{h.name} takes {len(params)} arguments")
        stmts, new = [], []
        for p, a in zip(params, args):
            s, c = self.expr(a)
            stmts += s
            if c != c_name(p):
                new.append((p, c))
        # A parameter needs a temporary only if a later new value reads it.
        direct, late = [], []
        for k, (p, c) in enumerate(new):
            if any(re.search(rf"\b{c_name(p)}\b", c2) for _, c2 in new[k + 1 :]):
                t = self.tmp()
                stmts.append(f"{self.ctype(self.ty[p])} {t} = {c};")
                late.append(f"{c_name(p)} = {t};")
            else:
                direct.append(f"{c_name(p)} = {c};")
        jump = stmts + direct + late + [f"goto {label};"]
        return jump if not stmts else ["{", *c_indent(jump), "}"]

    def lift_group(self, bs):
        names = {n for n, _ in bs}
        free = set()
        for _, rhs in bs:
            free |= self.free_vars(rhs[2], set(rhs[1]) | names)
        for v in free:
            if v in self.loops:
                raise OffshoreError(f"{v.name} is a loop, and is called from a function that isn't")
            free = free | set(self.lifted.get(v, ()))  # calls pass their extras on
        # variables only: primitives and functions aren't passed
        extra = sorted((v for v in free if v in self.ty and v not in self.funs), key=lambda v: v.name)
        for n, _ in bs:
            self.lifted[n] = extra
        saved = self.loops
        self.loops = {}
        try:
            for n, rhs in bs:
                ps = list(rhs[1]) + extra
                sig = (f"static {self.ctype(self.funs[n][1])} {c_name(n)}("
                       + (", ".join(f"{self.ctype(self.ty[p])} {c_name(p)}" for p in ps) or "void") + ")")
                self.protos.append(sig + ";")
                self.defs.append("\n".join([sig + " {", *c_indent(self.stmt(rhs[2], ("ret",))), "}"]))
        finally:
            self.loops = saved

    def function(self, ast):
        e = self.prep(ast)
        if not (isinstance(e, list) and e and e[0] is FN):
            raise OffshoreError("offshore expects code for a function, (fn (x ...) body)")
        env = {p: TVar() for p in e[1]}
        self.ty.update(env)
        rt = self.infer(e[2], env)
        sig = (f"{self.ctype(rt)} {self.name}("
               + (", ".join(f"{self.ctype(env[p])} {c_name(p)}" for p in e[1]) or "void") + ")")
        body = self.stmt(e[2], ("ret",))
        parts = []
        if self.protos:
            parts.append("\n".join(self.protos))
        parts += self.defs
        parts.append("\n".join([sig + " {", *c_indent(body), "}"]))
        return "\n\n".join(parts) + "\n", [tres(env[p]) for p in e[1]], tres(rt)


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
    g[S("apply")] = lambda f, args: I.apply(f, to_list(args))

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
    g[S("substring")] = lambda s, a, b: s[a:b]
    g[S("string->symbol")] = S
    g[S("symbol->string")] = lambda x: x.name
    # ---- let(rec)-insertion without effects (Kiselyov & Yallop; MetaOCaml N111)
    @p("genlet")
    def _genlet(c, locus=None):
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
            ast = a.settle(c.ast, lambda r, placed: id(r) in a.cand or bool(r.fv & placed))
            c = a.code(ast)
        # Identical code for the same locus shares one binding (common
        # subexpression elimination). Generated variables are fresh, so equal
        # ASTs mean the same binders, hence the same value: genlet already
        # assumes the expression is pure when it moves it.
        key = (ast_key(c.ast), id(locus))
        vb = I.genlet_memo.get(key)
        if vb is None or vb.locus is not locus:
            t = I.fresh(S("t"), "genlet " + clip(show(c), 60))
            deps = set(c.fv) | {r.var for r in c.vb}
            vb = VB("let", t, c.ast, frozenset(deps), locus)
            I.genlet_memo[key] = vb
        acc = Acc()
        acc.add_vb(c.vb)
        acc.add_vb([vb])
        return acc.code(vb.var)

    @p("with-locus")
    def _with_locus(f):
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
    def _mkgenlet(locus):
        """(mkgenlet l) -> g. (g gen key) is code for the function that
        (gen key) generates, bound in the letrec made by l's with-locus-rec.
        The same key (compared structurally) gives the same function, so
        recursive and mutually recursive calls tie the knot instead of
        generating forever."""
        if not isinstance(locus, Locus) or not locus.rec:
            raise LangError("mkgenlet: the locus must come from with-locus-rec")

        def g(gen, key):
            for entry in locus.table:
                if equal(entry[0], key):
                    return Code(entry[1], (), [entry[4]])
            name = key.name if isinstance(key, Sym) else f"f{show(key)}" if isinstance(key, int) else "f"
            var = I.fresh(S(name), "genletrec for key " + show(key))
            vb = VB("rec", var, None, frozenset(), locus)
            locus.table.append([key, var, gen, None, vb])
            return Code(var, (), [vb])

        return g

    @p("with-locus-rec")
    def _with_locus_rec(f):
        """(with-locus-rec (fn (l) ...)) -> the code f returns, inside one
        letrec binding every function requested through (mkgenlet l). The
        generators run here, each once, until no new keys appear."""
        l = Locus(rec=True)
        c = I.apply(f, [l])
        if not isinstance(c, Code):
            raise LangError("with-locus-rec: body must return code, got " + show(c))
        i = 0
        while i < len(l.table):  # generating one function may request more
            key, _var, gen, _, _ = l.table[i]
            rhs = I.apply(gen, [key])
            if not isinstance(rhs, Code):
                raise LangError("genletrec generator must return code, got " + show(rhs))
            l.table[i][3] = rhs
            i += 1
        mine = {id(e[4]) for e in l.table}
        names = {e[1] for e in l.table}
        acc = Acc()
        acc.add_code(c)
        for e in l.table:
            acc.add_code(e[3])
        rest = [r for r in acc.vb if id(r) not in mine]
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
        if not l.table:
            return out.code(c.ast)
        return out.code([LETREC, [[e[1], e[3].ast] for e in l.table], c.ast])

    @p("scope-check")
    def _scope_check(mode):
        """(scope-check 'eager | 'c4c | 'off) -> the previous mode"""
        if not isinstance(mode, Sym) or mode.name not in ("eager", "c4c", "off"):
            raise LangError("scope-check: expected 'eager, 'c4c or 'off")
        old, I.scope_mode = I.scope_mode, mode.name
        I.unmute()
        return S(old)

    @p("show")
    def _show(v):
        if isinstance(v, Code):
            I.check_scope(v, "show")
        return show(v)

    @p("print")
    def _print(*xs):
        if I.quiet:
            return
        for x in xs:
            if isinstance(x, Code):
                I.check_scope(x, "print")
        print(*[x if isinstance(x, str) else show(x) for x in xs], file=I.out)

    @p("error")
    def _error(*xs):
        raise LangError(" ".join(x if isinstance(x, str) else show(x) for x in xs))

    @p("lift")
    def _lift(v):
        return Code(lift_value(v))

    # ---- computed binders: a parameter list whose length (and name hints)
    # are stage-0 data, and a call with a computed number of arguments.
    def computed_binders(names, src, f):
        """Bind fresh variables named after names (hints only), pass their
        code to f, and settle the bindings that need them around its body.
        Returns the variables, an Acc for the result, and the body's AST."""
        qs = [I.fresh(x, src) for x in names]
        sc = I.scope()
        sc.local.extend(qs)
        try:
            c = I.apply(f, [from_list([Code(q, {q}) for q in qs])])
            if not isinstance(c, Code):
                raise LangError(src.split()[0] + ": body must return code, got " + show(c))
            I.check_scope(c, src)
        finally:
            del sc.local[len(sc.local) - len(qs) :]
        I.maybe_unmute(sc.depth())
        acc = Acc()
        acc.add_code(c)
        bound = set(qs)
        ast = acc.settle(c.ast, lambda b, placed: bool(b.fv & (bound | placed)))
        acc.fv -= bound
        return qs, acc, ast

    def hint(x, who):
        if isinstance(x, str):
            return S(x)
        if not isinstance(x, Sym):
            raise LangError(who + ": expected a name, got " + show(x))
        return x

    @p("gen-fn")
    def _gen_fn(spec, f):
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
    def _gen_let(name, rhs, f):
        """(gen-let 'name `rhs f) -> code for (let q rhs body), body = (f `q).
        `(let x ...) fixes the binder's name when the bracket is written;
        here the name is data, and like gen-fn's only a hint: q is fresh."""
        if not isinstance(rhs, Code):
            raise LangError("gen-let expects code for the bound expression, got " + show(rhs))
        x = hint(name, "gen-let")
        (q,), acc, ast = computed_binders([x], "gen-let " + x.name, lambda xs: I.apply(f, [car(xs)]))
        acc.add_code(rhs)
        return acc.code([LET, q, rhs.ast, ast])

    @p("gen-app")
    def _gen_app(f, args):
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
    def const_of(c):
        a = c.ast
        if a is None or isinstance(a, (bool, int, float, str)):
            return True, a
        if isinstance(a, list) and len(a) == 2 and a[0] is QUOTE:
            return True, datum(a[1])
        if isinstance(a, Const):
            return True, a.v
        return False, None

    @p("code-const?")
    def _code_constp(c):
        """(code-const? c) -> is c a literal or lifted constant?"""
        if not isinstance(c, Code):
            raise LangError("code-const? expects code, got " + show(c))
        return const_of(c)[0]

    @p("code-value")
    def _code_value(c):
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
    def _codep(v):
        return isinstance(v, Code)

    @p("try")
    def _try(thunk):
        """(try thunk) -> (#t . result) or (#f . error-message)"""
        try:
            return Pair(True, I.apply(thunk, []))
        except (LangError, StageError) as ex:
            return Pair(False, f"{type(ex).__name__}: {ex}")
        except Exception as ex:  # noqa: BLE001  (from compiled code or a primitive)
            return Pair(False, f"LangError: {host_error(ex)}")

    @p("check")
    def _check(src):
        """(check "source") -> list of level-check errors (nil if it passes)"""
        gtypes = dict(getattr(I, "gtypes", {})) or {name: UNK for name in g}
        return from_list(Checker(gtypes).check_forms(parse(tokenize(src))))

    @p("replay-count")
    def _replay_count():
        """(replay-count) -> multi-shot resumptions so far (each is a replay)"""
        return I.replays

    @p("compiling?")
    def _compilingp():
        """(compiling?) -> was msp started with --compile?"""
        return I.compile_mode

    @p("time-per-call")
    def _time_per_call(thunk):
        """(time-per-call thunk) -> wall-clock time of one call, as a string.
        Calls thunk in batches until a batch takes 0.1s; best of 3."""
        n = 1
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
        us = best / n * 1e6
        return f"{us:.3g} µs" if us < 1000 else f"{us / 1000:.3g} ms"

    # ---- offshoring: generated code as C (see CGen)
    @p("offshore")
    def _offshore(name, c):
        """(offshore 'name code) -> C source for code, a (fn (x ...) body),
        as a C function called name. Types are inferred. The source needs
        c-prelude before it (c-load and c-time add it)."""
        if not isinstance(c, Code):
            raise LangError("offshore expects code, got " + show(c))
        I.check_scope(c, "offshore")
        if c.fv:
            raise OffshoreError("offshore needs closed code; free: " + ", ".join(v.name for v in c.fv))
        gen = CGen(I, name)
        src, args, res = gen.function(closed_ast(c))
        I.c_sigs[gen.name] = (args, res)
        return src

    class MspStr(ctypes.Structure):
        _fields_ = [("p", ctypes.c_char_p), ("n", ctypes.c_long)]

    ctypes_of = {"long": ctypes.c_long, "bool": ctypes.c_bool, "char": ctypes.c_char, "str": MspStr,
                 "int": ctypes.c_int, "cstr": ctypes.c_char_p}  # the last two for hand-written C
    g[S("c-prelude")] = C_PRELUDE

    def c_build(src, shared):
        """Compile C source with cc -O2; cached by content. -> output path"""
        if I.c_dir is None:
            I.c_dir = tempfile.mkdtemp(prefix="msp-c-")
            atexit.register(shutil.rmtree, I.c_dir, True)
        src = C_PRELUDE + src
        key = hashlib.sha1((src + str(shared)).encode()).hexdigest()[:16]
        out = os.path.join(I.c_dir, key + (".so" if shared else ""))
        if not os.path.exists(out):
            path = os.path.join(I.c_dir, key + ".c")
            with open(path, "w") as f:
                f.write(src)
            flags = ["-shared", "-fPIC"] if shared else []
            r = subprocess.run(["cc", "-O2", "-std=c11", "-D_POSIX_C_SOURCE=199309L", "-Wall",
                                *flags, "-o", out, path],
                               check=False, capture_output=True, text=True)
            if r.returncode != 0:
                raise LangError("C compiler failed:\n" + r.stderr.strip())
        return out

    @p("c-load")
    def _c_load(src, name, *sig):
        """(c-load src 'name) -> a function calling the C function name in
        src, compiled with cc -O2. Its types come from offshore, or are given:
        (c-load src 'name '(long str) 'bool)."""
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

        def call(*xs):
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
    def _c_time(src, setup, call):
        """(c-time src setup call) -> (result . time per call). Builds a
        program from src, the declarations in setup (make inputs volatile, so
        the C compiler can't specialise on them) and a main that runs the C
        expression call in a loop until it takes 0.1s; best of 3."""
        prog = src + "\n#include <stdio.h>\n#include <time.h>\n" + setup + C_TIMER.replace("CALL", call)
        r = subprocess.run([c_build(prog, False)], capture_output=True, text=True, check=True)
        result, secs = r.stdout.split()
        ns = float(secs) * 1e9
        t = f"{ns:.3g} ns" if ns < 1000 else f"{ns / 1000:.3g} µs" if ns < 1e6 else f"{ns / 1e6:.3g} ms"
        return Pair(int(result), t)

    @p("read-file")
    def _read_file(path):
        """(read-file path) -> the file's text; relative to the file being run"""
        with open(os.path.join(I.file_dir, path)) as f:
            return f.read()

    @p("steps")
    def _steps(thunk):
        """(steps thunk) -> (result . number-of-evaluator-steps)"""
        before = I.steps
        r = I.apply(thunk, [])
        return Pair(r, I.steps - before)

    @p("allocs")
    def _allocs(thunk):
        """(allocs thunk) -> (result pairs closures code-values): what one call
        allocates. Pairs and closures are the object program's heap; msp's own
        environments are Python dicts and don't count. Closures made by code
        compiled with --compile are Python functions and don't count either."""
        made = {Pair: 0, Closure: 0, Code: 0}
        inits = {cls: cls.__init__ for cls in made}

        def counting(cls):
            orig = inits[cls]

            def init(self, *a, **k):
                made[cls] += 1
                orig(self, *a, **k)

            return init

        for cls in made:
            cls.__init__ = counting(cls)
        try:
            r = I.apply(thunk, [])
        finally:
            for cls, init in inits.items():
                cls.__init__ = init
        return from_list([r, made[Pair], made[Closure], made[Code]])

    @p("live-peak")
    def _live_peak(thunk):
        """(live-peak thunk) -> (result allocated peak): the most pairs,
        closures and code values alive at once during one call, freed as
        soon as nothing refers to them: what an ideal collector would hold.
        Python's cycle collector is off meanwhile, so this is an upper bound."""
        st = {"live": 0, "peak": 0, "made": 0}
        saved = {cls: cls.__init__ for cls in (Pair, Closure, Code)}

        def counting(orig):
            def init(self, *a, **k):
                st["made"] += 1
                st["live"] += 1
                st["peak"] = max(st["peak"], st["live"])
                orig(self, *a, **k)

            return init

        def dead(self):
            st["live"] -= 1

        gc.collect()
        gc.disable()
        for cls, init in saved.items():
            cls.__init__ = counting(init)
            cls.__del__ = dead
        try:
            r = I.apply(thunk, [])
        finally:
            for cls, init in saved.items():
                cls.__init__ = init
                del cls.__del__
            gc.enable()
        return from_list([r, st["made"], st["peak"]])

    @p("regions")
    def _regions(thunk, threshold, doubling):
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
        stack, surv = [[]], [0]
        st = {"made": 0, "total": 0, "peak": 0, "copied": 0, "colls": 0}
        dropped = []
        saved = {cls: cls.__init__ for cls in (Pair, Closure, Code)}

        def counting(orig):
            def init(self, *a, **k):
                orig(self, *a, **k)
                st["made"] += 1
                st["total"] += 1
                st["peak"] = max(st["peak"], st["total"])
                stack[-1].append(self)

            return init

        apply = I.apply

        def region_apply(f, args):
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
            cls.__init__ = counting(init)
        I.apply = region_apply
        try:
            r = region_apply(thunk, [])
        finally:
            del I.apply
            for cls, init in saved.items():
                cls.__init__ = init
        gone = {id(o) for o in dropped}  # `dropped` keeps the ids unique
        escapes = sum(id(o) in gone for o in region_reach([r, I.glob], None))
        return from_list(
            [r, st["made"], st["peak"], st["copied"], st["colls"], escapes]
        )

    @p("trace-regions")
    def _trace_regions(thunk, threshold, tail):
        """(trace-regions thunk threshold tail) -> (result allocated peak
        copied return-collections tail-collections use-after-free). Records
        one call's closure calls, allocations and returns, then replays the
        trace collecting at returns (with the doubling rule) and, with
        `tail`, at tail calls too: the region of a call that ends in a tail
        call keeps only what the callee and its arguments reach, and the
        callee goes on in it. Replaying afterwards is exact because stage 0
        is immutable: an object's references are fixed when it is made.
        use-after-free counts objects made after an object they refer to was
        dropped. Interpreted closures only, as for regions."""
        events, tails, r = record_trace(I, thunk)
        st = replay_trace(events, tails, threshold, tail is not False)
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
    def _dump_trace(thunk):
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
        num = {}
        lines, allocs, calls = [], 0, 0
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
    def _c_run(path, *args):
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

    @p("code-report")
    def _code_report(c):
        """(code-report c) -> what generated code will allocate, read off its
        syntax (a privileged read, like offshore's). See code_report."""
        if not isinstance(c, Code):
            raise LangError("code-report expects code, got " + show(c))
        return code_report(closed_ast(c))

    @p("load")
    def _load(path):
        """(load path) -> run another file in this interpreter, printing
        nothing, so its definitions can be reused. Relative to the file being
        run. Not checked: the file is checked when it is run on its own. A
        stand-in until modules exist."""
        with open(os.path.join(I.file_dir, path)) as f:
            forms = parse(tokenize(f.read()))
        quiet, I.quiet = I.quiet, True
        try:
            I.run_forms(forms)
        finally:
            I.quiet = quiet
        return True

    I.orig = dict(g)  # the primitives as installed, for the compiler to inline


# Allocating primitives, for code_report. (append and range are prelude
# functions, but generated code calls them like primitives.)
_ALLOC_PRIMS = {"cons", "list", "append", "range", "map", "string-append"}


def region_reach(root, inside):
    """The pairs, closures and code values reachable from root. With
    `inside` (a set of ids), only those in it, and the search stops at any
    other one: the objects a Cheney copy out of a region would copy.
    Python containers (environments, ASTs) are looked through."""
    out, seen, todo = [], set(), [root]
    while todo:
        x = todo.pop()
        if id(x) in seen:
            continue
        seen.add(id(x))
        if isinstance(x, (Pair, Closure, Code)):
            if inside is not None and id(x) not in inside:
                continue
            out.append(x)
            todo.extend(getattr(x, s) for s in x.__slots__ if hasattr(x, s))
        elif isinstance(x, dict):
            todo.extend(x.values())
        elif isinstance(x, (list, tuple, set, frozenset)):
            todo.extend(x)
        elif hasattr(x, "__slots__") and not isinstance(x, type):
            todo.extend(getattr(x, s) for s in x.__slots__ if hasattr(x, s))
    return out


def tracked_children(o):
    """The pairs, closures and code values o refers to directly (looking
    through Python containers such as environments)."""
    out, seen = [], set()
    todo = [getattr(o, s) for s in o.__slots__ if hasattr(o, s)]
    while todo:
        x = todo.pop()
        if isinstance(x, (Pair, Closure, Code)):
            out.append(x)
        elif id(x) in seen:
            continue
        else:
            seen.add(id(x))
            if isinstance(x, dict):
                todo.extend(x.values())
            elif isinstance(x, (list, tuple, set, frozenset)):
                todo.extend(x)
            elif hasattr(x, "__slots__") and not isinstance(x, type):
                todo.extend(getattr(x, s) for s in x.__slots__ if hasattr(x, s))
    return out


def record_trace(I, thunk):
    """Run thunk, recording ("alloc", obj), ("enter", n, roots) and
    ("return", n, result) for every closure call n; roots are the closure
    and its arguments. Returns (events, tail calls, result). A call is a
    tail call when its caller returns the same value right after it, with
    nothing allocated or called in between."""
    events, saved, count = [], {c: c.__init__ for c in (Pair, Closure, Code)}, [0]

    def recording(orig):
        def init(self, *a, **k):
            orig(self, *a, **k)
            events.append(("alloc", self))

        return init

    apply = I.apply

    def traced_apply(f, args):
        if not isinstance(f, Closure):
            return apply(f, args)
        count[0] += 1
        n = count[0]
        events.append(("enter", n, [f, *args]))
        r = apply(f, args)
        events.append(("return", n, r))
        return r

    gc.disable()  # objects stay alive in `events`; ids stay unique
    for cls, init in saved.items():
        cls.__init__ = recording(init)
    I.apply = traced_apply
    try:
        r = traced_apply(thunk, [])
    finally:
        del I.apply
        for cls, init in saved.items():
            cls.__init__ = init
        gc.enable()
    tails = {
        a[1]
        for a, b in itertools.pairwise(events)
        if a[0] == "return" and b[0] == "return" and b[2] is a[2]
    }
    return events, tails, r


def replay_trace(events, tails, threshold, use_tails):
    """Replay a trace from record_trace with collection at returns (and at
    tail calls), threshold and doubling rule as in regions."""
    st = {"made": 0, "total": 0, "peak": 0, "copied": 0, "colls": 0, "tcolls": 0}
    stack = [[[], 0]]  # per frame: [region, objects callees copied into it]
    born, dropped = {}, {}

    def collect(frame, roots, t):
        region, survivors = frame
        if not (len(region) > threshold and len(region) >= 2 * survivors):
            return region, survivors, False
        keep = region_reach(roots, {id(o) for o in region})
        kept = {id(o) for o in keep}
        for o in region:
            if id(o) not in kept:
                dropped[id(o)] = t
        st["copied"] += len(keep)
        st["total"] -= len(region) - len(keep)
        return keep, len(keep), True

    for t, e in enumerate(events):
        if e[0] == "alloc":
            stack[-1][0].append(e[1])
            born[id(e[1])] = t
            st["made"] += 1
            st["total"] += 1
            st["peak"] = max(st["peak"], st["total"])
        elif e[0] == "enter":
            if use_tails and e[1] in tails and len(stack) > 1:
                region, survivors, did = collect(stack[-1], e[2], t)
                st["tcolls"] += did
                stack[-1] = [[], 0]  # the callee goes on in the caller's region
                stack.append([region, survivors])
            else:
                stack.append([[], 0])
        else:
            region, survivors, did = collect(stack.pop(), e[2], t)
            st["colls"] += did
            stack[-1][0].extend(region)
            stack[-1][1] += survivors
    st["uaf"] = sum(
        1
        for e in events
        if e[0] == "alloc"
        for c in tracked_children(e[1])
        if dropped.get(id(c), len(events)) < born[id(e[1])]
    )
    return st


def code_report(ast):
    """What generated code allocates, read off its syntax. Generated code is
    closed and hygiene makes every binder unique, so a syntactic pass is
    precise enough to say:
      functions:  fns bound by letrec: known functions, lambda-lifted (static)
                  in C, so they are never allocated
      local:      fns passed to a known function whose parameter is only ever
                  called (or passed on in the same position): they never
                  escape, so they need no heap
      escaping:   every other fn (not counting the entry point, the outer fn)
      sites:      calls of allocating primitives
      constants:  compound constants (quoted or persisted): static data,
                  built at generation time and never allocated when run
      state:      the parameter counts of the letrec functions: for a fused
                  loop, the number of values it carries
      nodes:      the size of the code"""
    fns = {}

    def collect(a):
        if isinstance(a, list) and a:
            if a[0] is LETREC and isinstance(a[1], list):
                for name, rhs in a[1]:
                    if isinstance(rhs, list) and rhs and rhs[0] is FN:
                        fns[name] = rhs
            elif a[0] is LETREC and isinstance(a[2], list) and a[2] and a[2][0] is FN:
                fns[a[1]] = a[2]
            for x in a:
                collect(x)

    collect(ast)

    def only_called(p, body, f, i):
        ok = True

        def walk(a, pos):
            nonlocal ok
            if a is p:
                ok = ok and pos in ("head", "same")
            elif isinstance(a, list) and a and a[0] is not QUOTE:
                for j, x in enumerate(a):
                    walk(x, "head" if j == 0 else "same" if a[0] is f and j - 1 == i else "arg")

        walk(body, "arg")
        return ok

    r = {"functions": 0, "local": 0, "escaping": 0, "constants": 0}
    sites = {}
    nodes = 0

    def walk(a, ctx):
        nonlocal nodes
        nodes += 1
        if isinstance(a, Const):
            r["constants"] += isinstance(a.v, Pair)
            return
        if not (isinstance(a, list) and a):
            return
        h = a[0]
        if h is QUOTE:
            r["constants"] += isinstance(a[1], list) and bool(a[1])
            return
        if h is FN:
            if ctx == "letrec":
                r["functions"] += 1
            elif isinstance(ctx, tuple):
                f, i = ctx
                ps, body = fns[f][1], fns[f][2]
                r["local" if i < len(ps) and only_called(ps[i], body, f, i) else "escaping"] += 1
            elif ctx != "entry":
                r["escaping"] += 1
            walk(a[2], None)
            return
        if h is LETREC:
            if isinstance(a[1], list):
                for _, rhs in a[1]:
                    walk(rhs, "letrec")
                walk(a[2], None)
            else:
                walk(a[2], "letrec")
                walk(a[3], None)
            return
        if isinstance(h, Sym) and h.name in _ALLOC_PRIMS:
            sites[h.name] = sites.get(h.name, 0) + 1
        known = isinstance(h, Sym) and h in fns
        for j, x in enumerate(a):
            walk(x, (h, j - 1) if known and j > 0 else None)

    walk(ast, "entry")
    state = [len(f[1]) for f in fns.values()]
    return from_list(
        [Pair(S(k), v) for k, v in r.items()]
        + [Pair(S("sites"), from_list([Pair(S(k), v) for k, v in sorted(sites.items())]))]
        + [Pair(S("state"), from_list(state)), Pair(S("nodes"), nodes)]
    )


# ----------------------------------------------------------------- main
# ----------------------------------------------------------------- level checker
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
# Not checked: anything that flows through a function parameter (params are ?),
# and scope extrusion via shift (the misplaced reset in 05b) -- that needs
# refined environment classifiers.

UNK, NUM, BOOL, STR, SYMT = "?", "num", "bool", "str", "sym"
BASE = (NUM, BOOL, STR, SYMT)


class CodeT:
    __slots__ = ("F", "t")

    def __init__(self, t, F=frozenset()):
        self.t, self.F = t, frozenset(F)

    def __repr__(self):
        return f"code({tshow(self.t)})"


def tshow(t):
    return repr(t) if isinstance(t, CodeT) else t


def tjoin(a, b):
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
    S("string-ref"): STR,
}
NUMERIC_ARGS = {S(x) for x in _ARITH | _CMP}

E0 = frozenset()  # type: ignore


class Checker:
    def __init__(self, gtypes, file_dir="."):
        self.g = gtypes  # global name -> type
        self.file_dir = file_dir  # for (load "file"): see loaded_defs
        self.errors = []
        self.ctx = ""
        self.n_ids = 0
        self.names = {}

    def err(self, msg, e):
        where = flat(e)
        if len(where) > 90:
            where = where[:87] + "..."
        self.errors.append(f"{self.ctx}: {msg}\n      in: {where}")

    def bind(self, env, name, n, t=UNK):
        self.n_ids += 1
        self.names[self.n_ids] = name.name
        env2 = dict(env)
        env2[name] = (n, t, self.n_ids)
        return env2, self.n_ids

    def check_forms(self, forms, src_defs=True):
        for f in forms:  # forward references between top-level defs are fine
            if isinstance(f, list) and f and f[0] is DEF:
                name = f[1][0] if isinstance(f[1], list) else f[1]
                self.g.setdefault(name, UNK)
            self.loaded_defs(f)
        for i, f in enumerate(forms):
            if isinstance(f, list) and f and f[0] is DEF:
                if isinstance(f[1], list):
                    name, params = f[1][0], f[1][1:]
                    self.ctx = f"def {name.name}"
                    self.chk([FN, params, f[2] if len(f) == 3 else [DO] + f[2:]], {}, 0)
                else:
                    self.ctx = f"def {f[1].name}"
                    self.g[f[1]] = self.chk(f[2], {}, 0)[0]
            else:
                self.ctx = f"top-level form {i + 1}"
                self.chk(f, {}, 0)
        return self.errors

    def loaded_defs(self, f, seen=None):
        """A top-level (load "file") defines that file's names: register them
        as unknown. The file itself is checked when it is run on its own."""
        if not (isinstance(f, list) and len(f) == 2 and f[0] is S("load") and isinstance(f[1], str)):
            return
        path = os.path.join(self.file_dir, f[1])
        seen = seen if seen is not None else set()
        if path in seen or not os.path.exists(path):
            return
        seen.add(path)
        with open(path) as fh:
            for g in parse(tokenize(fh.read())):
                if isinstance(g, list) and g and g[0] is DEF:
                    self.g.setdefault(g[1][0] if isinstance(g[1], list) else g[1], UNK)
                self.loaded_defs(g, seen)

    def chk(self, e, env, n):
        """-> (type, M): M = ids of bracket-bound variables e mentions free."""
        if isinstance(e, Sym):
            if e in env:
                m, t, i = env[e]
                if m > n:
                    self.err(
                        f"{e.name} is bound at level {m} but used at level {n}: "
                        f"it does not exist yet at this stage",
                        e,
                    )
                    return UNK, E0
                return t, (frozenset([i]) if m >= 1 else E0)
            if e in self.g:
                return self.g[e], E0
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
            M = set()
            for _, rhs in e[1]:
                M |= self.chk(rhs, env2, n)[1]
            t2, M2 = self.chk(e[2], env2, n)
            return t2, frozenset((M | M2) - ids)
        if h is LETREC:
            env2, i = self.bind(env, e[1], n)
            _, M1 = self.chk(e[2], env2, n)
            t2, M2 = self.chk(e[3], env2, n)
            return t2, (M1 | M2) - {i}
        if h is SHIFT:
            env2, i = self.bind(env, e[1], n)
            t, M = self.chk(e[2], env2, n)
            return t, M - {i}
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
            t, M = None, E0
            for c in e[1:]:
                if c[0] is not ELSE:
                    M |= self.chk(c[0], env, n)[1]
                tc, Mc = self.chk(c[1], env, n)
                t = tc if t is None else tjoin(t, tc)
                M |= Mc
            return (t or UNK), M
        if h in (DO, AND, OR, RESET):
            t, M = UNK, E0
            for x in e[1:]:
                t, Mx = self.chk(x, env, n)
                M |= Mx
            return (t if h in (DO, RESET) else UNK), M
        if h is DEF:
            self.err("def is only allowed at top level", e)
            return UNK, E0
        # application
        ts, M = [], E0
        for x in e:
            t, Mx = self.chk(x, env, n)
            ts.append(t)
            M |= Mx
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
    (do (if (compiling?)
            (print label "=>" (car r) "  time:" (time-per-call thunk))
            (print label "=>" (car r) "  steps:" (cdr r)))
        (car r))))
"""


def main(argv):
    I = Interp()
    threading.stack_size(1 << 26)  # fibers (shift/reset) get smaller stacks
    I.compile_mode = "--compile" in argv
    I.run_src(PRELUDE)
    I.gtypes = {name: UNK for name in I.glob}
    checking = "--unchecked" not in argv
    for path in [a for a in argv[1:] if not a.startswith("--")]:
        with open(path) as f:
            src = f.read()
        I.file_dir = os.path.dirname(os.path.abspath(path))
        forms = parse(tokenize(src))
        if checking:
            errors = Checker(I.gtypes, I.file_dir).check_forms(forms)
            if errors:
                print(f"!! level check failed for {path}:")
                for msg in errors:
                    print("  - " + msg)
                sys.exit(1)
        try:
            I.run_forms(forms)
        except (LangError, StageError) as ex:
            print(f"!! {type(ex).__name__}: {ex}")
            sys.exit(1)
        except Exception as ex:
            if not I.compile_mode:
                raise
            print(f"!! LangError: {host_error(ex)}")
            sys.exit(1)


if __name__ == "__main__":
    sys.setrecursionlimit(1_000_000)
    threading.stack_size(1 << 29)
    t = threading.Thread(target=main, args=(sys.argv,))
    t.start()
    t.join()
