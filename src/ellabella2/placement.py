"""Where generated bindings land: genlet placement over branch slots, and
names by content.
"""
import hashlib
from collections.abc import Iterable, Sequence
from typing import Any

from .values import (
    AND,
    COND,
    ELSE,
    LET,
    OR,
    QUOTE,
    SERIAL,
    Ast,
    Cand,
    Closure,
    Code,
    Const,
    GSym,
    Must,
    Pair,
    Sym,
    Value,
)
lazy from .reader import at
lazy from .syntax import hidden

# Placement in eb (54, lib/place.eb): ellabella2 --eval=eb puts its
# functions here, and Acc, place and strip_slots call them instead.
EB: dict[str, Any] = {}


class VB:
    """A virtual binding. kind "let" (genlet): var = ast, waiting to be placed.
    kind "rec" (genletrec): var will be bound by the letrec its locus makes.
    fv: generated variables the right-hand side depends on (including the
    variables of the bindings it depends on), which decides where it may land.

    A binding is identified by its var: genlet and genletrec name a request
    by its content, so two VBs with the same var are the same binding.
    A "rec" binding also carries the request: its generator and key, which
    with-locus-rec runs once it has collected the requests (no table), and n,
    which orders requests by when they were made."""

    __slots__ = ("ast", "fv", "gen", "key", "kind", "locus", "n", "var")

    def __init__(
        self,
        kind: str,
        var: GSym,
        ast: Ast,
        fv: frozenset[GSym],
        locus: Locus | None,
        gen: Value = None,
        key: Value = None,
    ) -> None:
        self.kind, self.var, self.ast, self.fv, self.locus = kind, var, ast, fv, locus
        self.gen, self.key, self.n = gen, key, next(SERIAL)


class Locus:
    """A place marked by with-locus / with-locus-rec where bindings may land.
    n numbers it, for the content keys of the bindings aimed at it."""

    def __init__(self, rec: bool) -> None:
        self.rec = rec
        self.n = next(SERIAL)


class SlotKey:
    """Identifies a conditional branch (see Slot); n numbers it."""

    __slots__ = ("n",)

    def __init__(self) -> None:
        self.n = next(SERIAL)


class Acc:
    """Accumulates the free variables and virtual bindings of code being built.
    cand maps a binding whose uses so far are all inside conditional
    branches to the set of their slots (see Interp.guarded)."""

    __slots__ = ("cand", "fv", "seen", "vb")

    def __init__(self) -> None:
        self.fv: set[GSym] = set()
        self.vb: list[VB] = []
        self.seen: set[GSym] = set()
        self.cand: Cand = {}

    def add_vb(self, vbs: Iterable[VB], cand: Cand | None = None) -> None:
        # Ordered union: each list is already in dependency order, and a binding
        # that is new here comes after the ones (old or new) it depends on.
        # A binding seen again collects the slots of both uses; one use
        # outside any slot means it runs whenever this code does, so it is
        # no longer a candidate.
        if EB:
            EB["add-vb!"](self, vbs, cand)
            return
        for r in vbs:
            k = cand.get(r.var) if cand else None
            if r.var not in self.seen:
                self.seen.add(r.var)
                self.vb.append(r)
                if k is not None:
                    self.cand[r.var] = k
            elif k is None:
                self.cand.pop(r.var, None)
            elif r.var in self.cand:
                self.cand[r.var] = self.cand[r.var] | k

    def add_code(self, c: Code) -> None:
        self.fv |= c.fv
        self.add_vb(c.vb, c.cand)

    def settle(self, ast: Ast, must: Must) -> Ast:
        """Place the bindings that must land here around ast (see place),
        keep the rest, and update the free variables to match."""
        if EB:
            return EB["settle!"](self, ast, must)
        ast, here, self.vb = place(self.vb, ast, must, self.cand)
        for b in here:
            self.fv |= b.fv
            self.cand.pop(b.var, None)
        self.fv -= {b.var for b in here}
        return ast

    def code(self, ast: Ast) -> Code:
        if EB:
            c: Code = EB["acc-code"](self, ast)
            return c
        fv = set(self.fv)
        for r in self.vb:
            fv |= r.fv
        fv -= {r.var for r in self.vb}
        mine = {r.var for r in self.vb}
        return Code(ast, fv, self.vb, {k: v for k, v in self.cand.items() if k in mine})


def content_key(a: Any) -> tuple[Any, ...]:
    """A hashable key for an AST or a stage-0 value, from its content alone
    (type-tagged, so 1 != #t). Nothing in it depends on an address: values
    with no content to compare (closures, code values, primitives) are keyed
    by their serial number or name."""
    if isinstance(a, list):
        return tuple(content_key(x) for x in a)
    if isinstance(a, Slot):
        return ("slot", a.key.n, content_key(a.ast))
    if isinstance(a, Const):
        return ("%", content_key(a.v))
    if isinstance(a, GSym):
        return ("gen", a.base, a.key)
    if isinstance(a, Sym):
        return ("sym", a.name)
    if isinstance(a, Pair):
        items = []
        while isinstance(a, Pair):
            items.append(content_key(a.car))
            a = a.cdr
        return ("list", tuple(items), content_key(a))
    if isinstance(a, (Closure, Code, Locus)):
        return (type(a).__name__, a.uid if not isinstance(a, Locus) else a.n)
    if callable(a):
        return ("prim", getattr(a, "__name__", "?"))
    return (type(a).__name__, a)


def digest(key: object) -> str:
    """A short name for a content key."""
    return hashlib.blake2b(repr(key).encode(), digest_size=6).hexdigest()


def form_namespace(module: tuple[str, int], f: Ast, seen: dict[str, int]) -> int:
    """A top-level form's namespace (35): a hash of its module and phase,
    its source text, and how many identical forms came before it there
    (seen counts them). Not its position, so an edit elsewhere doesn't
    change it. An integer, so a number is all integers, written by value."""
    d = digest((module, content_key(f)))
    k = seen.get(d, 0)
    seen[d] = k + 1
    return int(digest((d, k)), 16)


class Slot:
    """An AST node marking a conditional branch (see Interp.guarded): bindings
    used only in that branch are placed here when they land. Removed by
    closed_ast. key identifies the branch: if its code is spliced twice, both
    copies share the key and get the same bindings."""

    __slots__ = ("ast", "key")

    def __init__(self, key: SlotKey, ast: Ast) -> None:
        self.key, self.ast = key, ast


def wrap_lets(rs: Sequence[VB], ast: Ast) -> Ast:
    for r in reversed(rs):
        ast = r.ast if ast is r.var else [LET, r.var, r.ast, ast]
    return ast


def fill_slot(ast: Ast, key: SlotKey, rs: list[VB], found: list[int]) -> Ast:
    """ast with every slot `key` wrapped in rs's lets; found[0] counts them."""
    if isinstance(ast, Slot):
        inner = fill_slot(ast.ast, key, rs, found)
        if ast.key is key:
            found[0] += 1
            return Slot(key, wrap_lets(rs, inner))
        return ast if inner is ast.ast else Slot(ast.key, inner)
    if isinstance(ast, list):
        new = [fill_slot(x, key, rs, found) for x in ast]
        return ast if all(a is b for a, b in zip(new, ast)) else at(ast, new)
    return ast


def place(
    vbs: Iterable[VB], ast: Ast, must: Must, cand: Cand | None = None
) -> tuple[Ast, list[VB], list[VB]]:
    """Turn the virtual bindings that must land here into real lets around ast.
    must(r, placed) says whether binding r has to land here, given the set of
    variables bound here so far. A binding that is a candidate for branch
    slots (cand) goes into each of those slots instead, unless something
    landing outside them depends on it. Returns (new ast, placed bindings,
    the rest)."""
    if EB:
        r = EB["place"](vbs, ast, must, cand).data
        return r[0], list(r[1].data), list(r[2].data)
    placed_vars: set[GSym] = set()
    here: list[VB] = []
    rest: list[VB] = []
    for r in vbs:
        if r.kind == "let" and must(r, placed_vars):
            here.append(r)
            placed_vars.add(r.var)
        else:
            rest.append(r)
    dest: dict[GSym, frozenset[SlotKey] | None] = {}
    if cand:
        needs: dict[
            GSym, set[frozenset[SlotKey] | None]
        ] = {}  # var -> destinations of bindings that use it
        for r in rest:
            for v in r.fv:
                needs.setdefault(v, set()).add(None)
        for r in reversed(here):
            d = cand.get(r.var)
            for nd in needs.get(r.var, ()):
                d = None if nd is None or d is None else d | nd
            dest[r.var] = d
            for v in r.fv:
                needs.setdefault(v, set()).add(d)
    top: list[VB] = []
    slots: dict[SlotKey, list[VB]] = {}
    for r in here:
        d = dest.get(r.var)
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
    multi = {v for v, d in dest.items() if d is not None and len(d) > 1}
    if multi:  # one slot may be inside another: bind once, in the outer one
        ast = drop_rebinds(ast, multi, frozenset())
    return wrap_lets(top, ast), here, rest


def drop_rebinds(ast: Ast, vs: set[GSym], bound: frozenset[GSym]) -> Ast:
    """ast without the lets of a variable in vs inside a let of the same
    variable: the same genlet request (content names, 22a), so the same value."""
    if isinstance(ast, Slot):
        inner = drop_rebinds(ast.ast, vs, bound)
        return ast if inner is ast.ast else Slot(ast.key, inner)
    if not isinstance(ast, list) or not ast:
        return ast
    if ast[0] is LET and ast[1] in vs:
        if ast[1] in bound:
            return drop_rebinds(ast[3], vs, bound)
        body = drop_rebinds(ast[3], vs, bound | {ast[1]})
        rhs = drop_rebinds(ast[2], vs, bound)
        return (
            ast
            if body is ast[3] and rhs is ast[2]
            else at(ast, [LET, ast[1], rhs, body])
        )
    new = [drop_rebinds(x, vs, bound) for x in ast]
    return ast if all(a is b for a, b in zip(new, ast)) else at(ast, new)


def strip_slots(a: Ast) -> Ast:
    """Remove the Slot nodes. A branch that got no bindings and holds the rest
    of a cond, and or or (see build_cond) is merged back into its parent."""
    if EB:
        return EB["strip-slots"](a)
    if isinstance(a, Slot):
        return strip_slots(a.ast)
    if not isinstance(a, list):
        return a
    out = at(a, [strip_slots(x) for x in a])
    if out and out[0] is COND and len(out) > 1:
        last = a[-1]
        if (
            isinstance(last, list)
            and len(last) == 2
            and last[0] is ELSE
            and isinstance(last[1], Slot)
            and isinstance(last[1].ast, list)
            and last[1].ast[:1] == [COND]
        ):
            out = out[:-1] + out[-1][1][1:]
    elif out and out[0] in (AND, OR) and len(a) == 3:
        last = a[2]
        if (
            isinstance(last, Slot)
            and isinstance(last.ast, list)
            and last.ast[:1] == [a[0]]
        ):
            out = out[:2] + out[2][1:]
    return out


def canonical(ast: Ast) -> tuple[Ast, dict[GSym, Sym]]:
    """ast with its generated names renamed x_1, x_2, ... in order of
    appearance, and the renaming. What is printed, so output depends neither
    on how many names were made before nor on how they were made (decision
    14); offshore uses it too, so C output is stable."""
    names: dict[GSym, Sym] = {}

    def walk(a: Ast) -> Ast:
        if isinstance(a, GSym):
            if a not in names:
                names[a] = hidden(f"{a.base}_{len(names) + 1}")
            return names[a]
        if isinstance(a, Slot):
            return Slot(a.key, walk(a.ast))
        if isinstance(a, list) and not (a and a[0] is QUOTE):
            return at(a, [walk(x) for x in a])
        return a

    return walk(ast), names


def printed_name(c: Code, v: GSym) -> str:
    """v's name as it appears when code c is printed."""
    return canonical(closed_ast(c))[1].get(v, v).name


def first_printed(c: Code, vs: Iterable[GSym]) -> GSym:
    """Of vs, the name that appears first when c is printed: an order that
    depends on the code alone, not on how its names were numbered."""
    pos = {v: i for i, v in enumerate(canonical(closed_ast(c))[1])}
    return min(vs, key=lambda v: pos.get(v, len(pos)))


def closed_ast(c: Code) -> Ast:
    """The code with every remaining let binding placed at the top (the global
    locus): what is printed, and what is run."""
    return strip_slots(place(c.vb, c.ast, lambda r, placed: True, c.cand)[0])
