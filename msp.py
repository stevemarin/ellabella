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

Extensions, each measured separately (see README): effect-free let(rec)-insertion
(genlet / with-locus / mkgenlet / with-locus-rec), computed binders (gen-fn /
gen-let / gen-app / gen-cond), and one exception to opacity: code may reveal that
it is a constant (code-const? / code-value).

With --compile, `run` compiles generated code to Python (as do bracket-free
top-level definitions), so benchmarks measure wall-clock time. (offshore 'f
code) translates generated code to C instead (CGen), and c-load / c-time
compile it with cc.

Base language: ints, bools, strings, symbols ('x), cons lists, first-class fns,
let / letrec / if / cond / and / or / do, top-level def. Pure except `print`.
A file is a bracket: each top-level form is built (stage -1) before it runs,
and splices defined with def~ run then (experiment 23). let* with patterns and
case are splices in prelude.eb, and so are record, variant, match and derive-*
over records (24). Strings are UTF-8 bytes; a byte is an integer (#\a is 97);
integers are i64 and overflow is an error. Vectors and maps are immutable.
Kernels (offshore) also accept set! and while.
"""

import atexit
import contextlib
import copy
import ctypes
import functools
import gc
import hashlib
import io as _io
import itertools
import json
import os
import pickle
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import warnings
import weakref
from collections.abc import Callable, Iterable, Iterator, Sequence
from typing import IO, Any, ClassVar, NoReturn, final

# ----------------------------------------------------------------- types
# msp is dynamically typed, so to Python a stage-0 value and a node of code
# are Any. These aliases say which one a name holds.
type Value = (
    Any  # a stage-0 value: None, bool, int, str, Sym, Pair, Closure, Code, Record, ...
)
type Ast = Any  # code: a Form or list, Sym, Const, Slot, GlobalRef or literal
type Env = dict[Sym, Any]  # a variable -> its value, or a Gen if a later stage binds it
type Prim = Callable[..., Value]  # a primitive, or anything else callable as a function
type MapKey = tuple[type, Any]  # a map's key: (type, atom), so 1 and #t differ
type Cand = dict[
    GSym, frozenset[SlotKey]
]  # a binding -> the branch slots it may land in
type Must = Callable[[VB, set[GSym]], bool]  # does a binding land here? (see place)
type Pos = tuple[str, int, bool]  # a form's file, line, and whether it was generated
type Canon = tuple[Any, ...]  # something by content, hashable
type GenName = Callable[
    [str, int, str | None], GSym
]  # an image's counter names, renumbered
type PyEnv = dict[Sym, str]  # a variable -> its Python name
type CType = (
    str | TVar | tuple[Any, ...]
)  # long, (slice t), (struct tag), ... (offshore)
type CEnv = dict[Sym, CType]
type Dest = tuple[Any, ...]  # ("ret",) or ("set", var, label): where a C value goes
type CT = str | CodeT  # a level checker type
type CheckEnv = dict[Sym, tuple[int, CT, int]]  # a variable -> (level, type, id)
type Tracked = (
    Pair | Closure | Code | PMap | HNode
)  # an object of the stage-0 heap (21, 34)


# ----------------------------------------------------------------- data
class Sym:
    _table: ClassVar[dict[str, Sym]] = {}
    name: str

    def __new__(cls, name: str) -> Sym:  # noqa: PYI034 - an interned Sym, not always a new cls
        s = cls._table.get(name)
        if s is None:
            s = object.__new__(cls)
            s.name = name
            cls._table[name] = s
        return s

    def __repr__(self) -> str:
        return self.name


@final
class GSym(Sym):
    """A generated name: made by build for a binder, or by genlet and
    genletrec for a binding. Never interned, so no source text can mean it.
    base is the source name it was made from; key makes it unique: a counter
    for a binder, and a digest of the request's content for genlet and
    genletrec, so the same request always gets the same name and needs no
    table to find it (experiment 22a). SAME_NAME makes equal content names
    the same object, so GSyms compare by identity. binder describes where it
    was bound, for errors."""

    base: str
    key: int | str
    binder: str | None

    def __new__(cls, base: str, key: int | str, binder: str | None = None) -> GSym:
        s = object.__new__(cls)
        s.base, s.key, s.binder = base, key, binder
        s.name = f"{base}_{key}"
        return s


@final
class QSym(Sym):
    """A module-level name of one module instance (25): the name `base` as
    defined by the module at path, instantiated for phase. Never interned:
    one object per (path, phase, base), from QNAMES, so two instances of a
    module never share a binding. It prints as its source name."""

    path: str
    phase: int

    def __new__(cls, base: str, path: str, phase: int) -> QSym:
        q = QNAMES.get((path, phase, base))
        if q is None:
            q = object.__new__(cls)
            q.name, q.path, q.phase = base, path, phase
            QNAMES[path, phase, base] = q
        return q


QNAMES: dict[tuple[str, int, str], QSym] = {}


class ModCtx:
    """The scope a module's forms are built in (25). base is the phase the
    module's stage-0 code runs at: 0 for the program, -1 for an instance
    imported with import~. scope[s] maps the names visible to its stage-s code
    (s is 0, or -1 for def~ bodies and top-level ~) to their bindings; a name
    not there is a primitive or prelude name. qualify: the stages whose own
    definitions get instance names: both, for every module and (since 26)
    the program, whose (load "file") forms include files in its own scope."""

    def __init__(
        self,
        path: str,
        base: int,
        qualify: set[int],
        splices: dict[Sym, Any],
        program: bool = False,
    ) -> None:
        self.path, self.base, self.qualify = path, base, qualify
        self.program = program  # main's scope: the only one with effects (26)
        p = os.path.abspath(path)  # the prelude and lib/ may use PRIVILEGED (28)
        self.stdlib = p == os.path.join(STDLIB, "prelude.eb") or os.path.dirname(
            p
        ) == os.path.join(STDLIB, "lib")
        self.dir = os.path.dirname(path) if os.path.isabs(path) else "."
        self.scope: dict[int, dict[Sym, Sym]] = {0: {}, -1: {}}
        self.splices = dict(splices)
        self.own: dict[
            Sym, tuple[int, Sym]
        ] = {}  # source name -> (stage, binding): what export-all exports
        self.own_splices: set[Sym] = set()
        self.exports: list[Sym] | None = None  # None: everything it defines

    def child(self) -> ModCtx:
        c = copy.copy(self)
        c.scope = {k: dict(v) for k, v in self.scope.items()}
        c.splices, c.own, c.own_splices = (
            dict(self.splices),
            dict(self.own),
            set(self.own_splices),
        )
        return c

    def define(self, name: Sym, stage: int) -> Sym:
        prev = self.scope[stage].get(name)
        if prev is not None and self.own.get(name, (None, None))[1] is not prev:
            raise StageError(
                f"{name.name} is imported here: rename the import or the definition"
            )
        q = (
            QSym(name.name, self.path, self.base + stage)
            if stage in self.qualify
            else name
        )
        if q is not name:
            self.scope[stage][name] = q
        self.own[name] = (stage, q)
        return q


class Pair:
    __slots__ = ("car", "cdr")

    def __init__(self, a: Value, d: Value) -> None:
        self.car, self.cdr = a, d


class Record:
    """A record value (24): a tag, the record type's name, and its fields in
    declaration order. Made by the constructors `record` generates."""

    __slots__ = ("tag", "vals")

    def __init__(self, tag: Sym, vals: tuple[Value, ...]) -> None:
        self.tag, self.vals = tag, vals


class Vector:
    """An immutable vector (24). vector-set returns a new one."""

    __slots__ = ("items",)

    def __init__(self, items: Iterable[Value]) -> None:
        self.items = tuple(items)


class PMap:
    """A persistent map from atoms to values (24): a hash array mapped trie
    (34). map-set copies the path to its key, at most MAP_LEVELS nodes, and
    shares the rest with the old map. A key's hash is its content's, so the
    trie, and the order the keys are listed in, are the same on every run."""

    __slots__ = ("root", "size")

    def __init__(self, root: HNode, size: int) -> None:
        self.root, self.size = root, size

    def get(self, k: MapKey, default: Value = None) -> Value:
        h, node = key_hash(k), self.root
        for lvl in range(MAP_LEVELS):
            bit = 1 << ((h >> (MAP_TOP - MAP_BITS * lvl)) & 31)
            if not node.bitmap & bit:
                return default
            x = node.slots[(node.bitmap & (bit - 1)).bit_count()]
            if not isinstance(x, HNode):
                return x[2] if x[1] == k else default
            node = x
        for e in node.slots:  # same hash: a list
            if e[1] == k:
                return e[2]
        return default

    def has(self, k: MapKey) -> bool:
        return self.get(k, _ABSENT) is not _ABSENT

    def set(self, k: MapKey, v: Value) -> PMap:
        root, added = hamt_set(self.root, 0, key_hash(k), k, v)
        return PMap(root, self.size + added)

    def remove(self, k: MapKey) -> PMap:
        if not self.has(k):
            return self
        return PMap(hamt_remove(self.root, 0, key_hash(k), k), self.size - 1)

    def entries(self) -> Iterator[tuple[MapKey, Value]]:
        """(key, value) in the order of the keys' hashes."""
        return _node_entries(self.root)


def _node_entries(node: HNode) -> Iterator[tuple[MapKey, Value]]:
    for x in node.slots:
        if isinstance(x, HNode):
            yield from _node_entries(x)
        else:
            yield x[1], x[2]


class HNode:
    """A node of a map's trie: a 32-bit bitmap of the slots in use, and the
    slots, each an entry (hash, key, value) or a node one level down. At the
    last level, a node is a list of the entries whose hashes are equal."""

    __slots__ = ("bitmap", "slots")

    def __init__(self, bitmap: int, slots: tuple[Any, ...]) -> None:
        self.bitmap, self.slots = bitmap, slots


MAP_BITS, MAP_LEVELS = 5, 10
MAP_TOP = MAP_BITS * (MAP_LEVELS - 1)  # the top five bits of a 50-bit hash first
_ABSENT = object()
_KEY_HASH: dict[MapKey, int] = {}


def key_hash(k: MapKey) -> int:
    """A map key's hash: the 48 bits of its content's digest, shifted to 50,
    so the trie lists keys in the order of their digests. Computed once per
    key (a native runtime keeps it in the object's header)."""
    h = _KEY_HASH.get(k)
    if h is None:
        h = _KEY_HASH[k] = int(digest(map_key_content(k[1])), 16) << 2
    return h


def hamt_set(node: HNode, lvl: int, h: int, k: MapKey, v: Value) -> tuple[HNode, int]:
    """-> (the node with k bound to v, 1 if k is new else 0)"""
    if lvl == MAP_LEVELS:
        for i, e in enumerate(node.slots):
            if e[1] == k:
                return HNode(0, (*node.slots[:i], (h, k, v), *node.slots[i + 1 :])), 0
        return HNode(0, (*node.slots, (h, k, v))), 1
    bit = 1 << ((h >> (MAP_TOP - MAP_BITS * lvl)) & 31)
    pos = (node.bitmap & (bit - 1)).bit_count()
    sl = node.slots
    if not node.bitmap & bit:
        return HNode(node.bitmap | bit, (*sl[:pos], (h, k, v), *sl[pos:])), 1
    x = sl[pos]
    child: HNode | tuple[int, MapKey, Value]
    if isinstance(x, HNode):
        child, added = hamt_set(x, lvl + 1, h, k, v)
    elif x[1] == k:
        child, added = (h, k, v), 0
    else:  # two keys share this slot: a node one level down holds both
        child, _ = hamt_set(HNode(0, ()), lvl + 1, x[0], x[1], x[2])
        child, added = hamt_set(child, lvl + 1, h, k, v)
    return HNode(node.bitmap, (*sl[:pos], child, *sl[pos + 1 :])), added


def hamt_remove(node: HNode, lvl: int, h: int, k: MapKey) -> HNode:
    """node without k, which it holds"""
    if lvl == MAP_LEVELS:
        return HNode(0, tuple(e for e in node.slots if e[1] != k))
    bit = 1 << ((h >> (MAP_TOP - MAP_BITS * lvl)) & 31)
    pos = (node.bitmap & (bit - 1)).bit_count()
    sl = node.slots
    x = sl[pos]
    if isinstance(x, HNode):
        child = hamt_remove(x, lvl + 1, h, k)
        if child.slots:
            return HNode(node.bitmap, (*sl[:pos], child, *sl[pos + 1 :]))
    return HNode(node.bitmap & ~bit, (*sl[:pos], *sl[pos + 1 :]))


# Equal content names are already equal (GSym.__eq__). This weak cache also
# makes them the same object, so code that compares variables with `is`
# works too. It keeps nothing alive; a native implementation compares names
# as values and needs no such thing.
SAME_NAME: weakref.WeakValueDictionary[tuple[str, str], GSym] = (
    weakref.WeakValueDictionary()
)
CHECK_CORE = bool(os.environ.get("MSP_CHECK_CORE"))  # check every bracket (tests)


class Serial:
    """A counter that can be read without taking a number (32: an image
    records the range of serials its objects took)."""

    def __init__(self) -> None:
        self.n = 1

    def __next__(self) -> int:
        self.n += 1
        return self.n - 1


SERIAL = Serial()  # numbers closures, code values, loci and slots,
# in the order they are made: what a content key uses for a value that has no
# content of its own to compare, instead of its address

# Counter-numbered generated names by number, for an image loaded from the
# generation cache that refers to names made before its form ran (32).
COUNTER_NAMES: weakref.WeakValueDictionary[int, GSym] = weakref.WeakValueDictionary()


class Closure:
    __slots__ = ("body", "env", "name", "params", "uid")

    interp: ClassVar[
        Interp
    ]  # set by Interp: lets compiled code call interpreted closures

    def __init__(
        self, params: list[GSym], body: Ast, env: Env, name: str | None = None
    ) -> None:
        self.params, self.body, self.env, self.name = params, body, env, name
        self.uid = next(SERIAL)

    def __call__(self, *args: Value) -> Value:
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

    __slots__ = ("ast", "cand", "erase", "fv", "uid", "vb")

    def __init__(
        self,
        ast: Ast,
        fv: Iterable[GSym] = frozenset(),
        vb: Iterable[VB] = (),
        cand: Cand | None = None,
    ) -> None:
        self.ast, self.fv, self.vb = ast, frozenset(fv), tuple(vb)
        self.cand = cand or {}  # VB's var -> slot keys: see Interp.guarded
        self.uid = next(SERIAL)
        self.erase: tuple[Any, Any] | None = (
            None  # how to compute its erasure, with --erase-check (31)
        )

    def __getstate__(
        self,
    ) -> tuple[None, dict[str, Any]]:  # an image (32) keeps no erasure
        return None, {s: getattr(self, s) for s in self.__slots__ if s != "erase"}

    def __setstate__(self, state: tuple[None, dict[str, Any]]) -> None:
        for k, v in state[1].items():
            setattr(self, k, v)
        self.erase = None


# What the memory tools (21-21d, 34) count as objects of the stage-0 heap.
TRACKED = (Pair, Closure, Code, PMap, HNode)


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
        ast, here, self.vb = place(self.vb, ast, must, self.cand)
        for b in here:
            self.fv |= b.fv
            self.cand.pop(b.var, None)
        self.fv -= {b.var for b in here}
        return ast

    def code(self, ast: Ast) -> Code:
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


def closed_ast(c: Code) -> Ast:
    """The code with every remaining let binding placed at the top (the global
    locus): what is printed, and what is run."""
    return strip_slots(place(c.vb, c.ast, lambda r, placed: True, c.cand)[0])


# ------------------------------------------------------------------- Core
# The grammar of what `build` produces (docs/core.md). Every consumer of code
# checks it first; the consumer decides which forms are legal: `offshore`
# (kernels) accepts set! and while, and `run` refuses them.
CORE_KEYWORDS: frozenset[Sym] = (
    frozenset()
)  # filled in below, once the form symbols exist


def check_core(a: Ast, kernel: bool, level: int = 1, top: bool = False) -> None:
    """Raise StageError unless a is Core at the given level. kernel: may it
    use the forms only kernels accept (set!, while)? top: may it be
    definitions, (def x e), (def~ x e) or a do of them, as code that becomes
    top-level forms (a splice call or ~ at top level) may?"""
    if isinstance(a, Sym):
        if a in CORE_KEYWORDS:
            raise core_error(f"{a.name} is a keyword, not a variable", a)
        return
    if a is None or isinstance(a, (bool, int, float, str, Const, GlobalRef)) or a == []:
        return
    if isinstance(a, Slot):  # a branch not yet placed: only inside a bracket
        return check_core(a.ast, kernel, level)
    if not isinstance(a, list):
        raise core_error(f"{clip(flat(a), 40)} is not a Core expression", a)
    h, n = a[0], len(a)

    def binder(x: Ast) -> None:
        if not isinstance(x, GSym):
            raise core_error(
                f"{h.name} binds {clip(flat(x), 30)}, not a generated variable", a
            )

    def sub(*xs: Ast, lv: int = level) -> None:
        for x in xs:
            check_core(x, kernel, lv)

    if h is QUOTE:
        if n != 2:
            raise core_error("quote takes one datum", a)
    elif h is FN:
        if n != 3 or not isinstance(a[1], list):
            raise core_error("expected (fn (x ...) e)", a)
        for x in a[1]:
            binder(x)
        if len(set(a[1])) != len(a[1]):
            raise core_error("fn binds a variable twice", a)
        sub(a[2])
    elif h is LET:
        if n != 4:
            raise core_error("expected (let x e e)", a)
        binder(a[1])
        sub(a[2], a[3])
    elif h is LETREC and n == 3:
        if not isinstance(a[1], list):
            raise core_error("expected (letrec ((x e) ...) e)", a)
        for b in a[1]:
            if not (isinstance(b, list) and len(b) == 2):
                raise core_error("expected (letrec ((x e) ...) e)", a)
            binder(b[0])
            sub(b[1])
        sub(a[2])
    elif h is LETREC:
        if n != 4:
            raise core_error("expected (letrec x e e) or (letrec ((x e) ...) e)", a)
        binder(a[1])
        sub(a[2], a[3])
    elif h is IF:
        if n not in (3, 4):
            raise core_error("expected (if e e) or (if e e e)", a)
        sub(*a[1:])
    elif h is COND:
        for i, c in enumerate(a[1:], 1):
            if not (isinstance(c, list) and len(c) == 2):
                raise core_error("expected (cond (e e) ... [(else e)])", a)
            if c[0] is ELSE:
                if i != n - 1:
                    raise core_error("else must be the last cond clause", a)
            else:
                sub(c[0])
            sub(c[1])
    elif h is AND or h is OR:
        sub(*a[1:])
    elif h is DO:
        if n < 2:
            raise core_error("(do) needs at least one expression", a)
        for x in a[1:]:
            check_core(x, kernel, level, top)
    elif (h is DEF or h is DEF_SPLICE) and top:
        if n != 3 or not isinstance(a[1], Sym) or isinstance(a[1], GSym):
            raise core_error(f"expected ({h.name} name e)", a)
        sub(a[2])
    elif h is SET or h is WHILE:
        if not kernel:
            raise core_error(
                f"run refuses {h.name}: it is for kernels, which offshore accepts; "
                f"code that is run is immutable",
                a,
                "",
            )
        if h is SET:
            if n != 3:
                raise core_error("expected (set! x e)", a)
            binder(a[1])
            sub(a[2])
        else:
            if n < 3:
                raise core_error("expected (while test e ...)", a)
            sub(*a[1:])
    elif h is RUN:
        if n != 2:
            raise core_error("expected (run e)", a)
        sub(a[1])
    elif h is CODE:
        if n != 2:
            raise core_error("expected (code e)", a)
        sub(a[1], lv=level + 1)
    elif h is ESC:
        if n != 2 or level < 2:
            raise core_error("an escape (~) left in Core", a)
        sub(a[1], lv=level - 1)
    elif isinstance(h, Sym) and h in CORE_KEYWORDS:
        raise core_error(f"{h.name} is not a Core form", a)
    else:
        sub(*a)  # application


def defines(a: Ast) -> bool:
    """Is a a definition, or a do containing one?"""
    return (
        isinstance(a, list)
        and bool(a)
        and (
            a[0] is DEF
            or a[0] is DEF_SPLICE
            or (a[0] is DO and any(defines(x) for x in a[1:]))
        )
    )


def map_items(m: PMap) -> list[tuple[Value, Value]]:
    """A persistent map's entries, in the order of their keys' content
    hashes: the same on every run."""
    return [(k[1], v) for k, v in m.entries()]


def map_key_content(k: Value) -> tuple[str, Any]:
    return (type(k).__name__, k.name if isinstance(k, Sym) else k)


def core_error(msg: str, a: Ast, prefix: str = "not Core: ") -> StageError:
    w = where(a)
    return StageError(
        f"{prefix}{msg}\n    {clip(flat(a), 70)}" + (f"\n  {w}" if w else "")
    )


class Const:
    """Cross-stage-persisted value embedded in code."""

    __slots__ = ("v",)

    def __init__(self, v: Value) -> None:
        self.v = v


class Gen:
    """Env entry for a variable bound at a future stage (inside a bracket)."""

    __slots__ = ("sym",)

    def __init__(self, sym: GSym) -> None:
        self.sym = sym


class Scope:
    """The future-stage binders whose bodies are being built right now.

    A generated variable is *in scope* only while the `build` of its binder's
    body is on the current stack: bind_body pushes its binders on entry and
    pops them on exit."""

    def __init__(self) -> None:
        self.local: list[GSym] = []

    def __contains__(self, v: object) -> bool:
        return v in self.local


class StageError(Exception):
    located: bool  # its message says where already (locate)


class LangError(Exception):
    located: bool
    unbound: bool  # an unbound variable in a bracket: build names the form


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
UNCHECKED = S("unchecked")
SET, WHILE = S("set!"), S("while")  # Core forms only kernels accept (22c)


def from_list(xs: Sequence[Value], tail: Value = None) -> Value:
    r = tail
    for x in reversed(xs):
        r = Pair(x, r)
    return r


def to_list(p: Value) -> list[Value]:
    out = []
    while isinstance(p, Pair):
        out.append(p.car)
        p = p.cdr
    return out


# ----------------------------------------------------------------- reader
SOURCES: dict[
    str, str
] = {}  # a source file's base name, as positions give it -> its absolute path (29)


def source(path: str) -> str:
    """The base name a file's positions carry, remembering where it is."""
    SOURCES[os.path.basename(path)] = os.path.abspath(path)
    return os.path.basename(path)


class Form(list[Any]):
    """A list form that knows where it came from: pos is (file, line,
    generated). The reader makes them and build keeps the position. What a
    bracket builds is marked as generated, so an error in generated code can
    name the bracket that produced it; what expand builds from the file
    itself is not. Everything else treats a Form
    as the list it is."""

    __slots__ = ("pos",)

    def __init__(self, items: Iterable[Any] = (), pos: Pos | None = None) -> None:
        super().__init__(items)
        self.pos = pos


def at(e: Ast, items: list[Any]) -> list[Any]:
    """items as a Form with e's position, if e has one."""
    return Form(items, e.pos) if isinstance(e, Form) and e.pos else items


def where(e: Ast) -> str:
    """Where form e came from, for an error message; "" if unknown."""
    if not (isinstance(e, Form) and e.pos):
        return ""
    file, line, gen = e.pos
    return f"in code generated at {file}:{line}" if gen else f"at {file}:{line}"


class Toks(list[Any]):
    __slots__ = ("lines",)
    lines: list[int]


def tokenize(src: str) -> Toks:
    """The tokens of src; toks.lines[i] is the line token i starts on."""
    toks, i, n, line = Toks(), 0, len(src), 1
    toks.lines = []

    def add(t: str | tuple[str, Any]) -> None:
        toks.append(t)
        toks.lines.append(line)

    while i < n:
        c = src[i]
        if c.isspace():
            line += c == "\n"
            i += 1
        elif c == ";":
            while i < n and src[i] != "\n":
                i += 1
        elif c in "()`~'":
            add(c)
            i += 1
        elif src.startswith("#\\", i):  # #\a is the byte 97; #\space, #\newline, #\tab
            j = i + 3
            while j < n and src[j].isalpha() and src[i + 2].isalpha():
                j += 1
            text = src[i + 2 : j]
            named = {"space": " ", "newline": "\n", "tab": "\t", "nul": "\0"}
            if len(text) > 1 and text not in named:
                raise LangError(f"unknown character name #\\{text} (line {line})")
            b = named.get(text, text).encode()
            if len(b) != 1:
                raise LangError(
                    f"#\\{text} is not one byte (line {line}): use a string"
                )
            add(("byte", b[0]))
            i = j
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
            add(("str", "".join(buf)))
            line += src.count("\n", i, j)
            i = j + 1
        else:
            j = i
            # ~ starts an escape, but inside a name it is a letter (def~)
            while j < n and not src[j].isspace() and src[j] not in "()`';\"":
                j += 1
            add(src[i:j])
            i = j
    return toks


def parse(toks: list[Any], file: str = "?") -> list[Any]:
    """The forms in toks. List forms are Forms carrying their file and
    line."""
    pos = 0
    lines = getattr(toks, "lines", None)

    def read() -> Any:
        nonlocal pos
        t = toks[pos]
        here = (file, lines[pos], False) if lines else None
        pos += 1
        if t == "(":
            xs = Form(pos=here)
            while toks[pos] != ")":
                xs.append(read())
            pos += 1
            return xs
        if t == "`":
            return Form([CODE, read()], here)
        if t == "~":
            return Form([ESC, read()], here)
        if t == "'":
            return Form([QUOTE, read()], here)
        if isinstance(t, tuple):  # a string, or a byte from #\a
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


# ------------------------------------------------------------ splices (23)
# A file is a bracket: each top-level form is built at level 1 (`expand`)
# before it runs, which is stage -1. A form whose head names a splice binding,
# made by (def~ (name . params) body), is a splice call: the splice runs while
# the form is built and receives each argument as a syntax closure, the source
# datum together with the scope it appeared in. What it returns is code, put
# in place of the call. Let patterns and case are splices in prelude.eb.
DEF_SPLICE, DOT = S("def~"), S(".")
IMPORT, IMPORT_SPLICE, EXPORT = S("import"), S("import~"), S("export")
READ_FILE, LOAD, QUIET = S("read-file"), S("load"), S("%quiet")
# Privileged (28): what only the standard library (lib/ and the prelude) may
# name, as only Rust's std may use unsafe. An index proof says an index is in
# bounds; unchecked-ref trusts one.
PRIVILEGED = frozenset(S(x) for x in ("unchecked-ref", "index-proof"))
STDLIB = os.path.dirname(os.path.abspath(__file__))
# Effects (26): the root capability. (offshore, kernel, code-report and
# code-authority read code, which only the implementation may do, but they
# are pure: libraries that generate C use them, 27.) Only the program's stage-0 code (main's
# scope) can name them; a library gets one only as an argument, and stage -1
# gets none, except read-file restricted to the package. bench is a
# Python-prelude function built from them.
EFFECTS = frozenset(
    S(x)
    for x in (
        "print",
        "read-file",
        "load",
        "check",
        "c-load",
        "c-time",
        "c-run",
        "c-import",
        "c-emit",
        "c-exe",
        "c-exec",
        "c-debug",
        "time-per-call",
        "%quiet",
        "compiling?",
        "steps",
        "allocs",
        "live-peak",
        "regions",
        "trace-regions",
        "dump-trace",
        "module-instances",
        "bench",
        "image-save",
        "image-load",
        "par-stats",
        "wall-time",
    )
)


# Primitives that are not effects but leave something in the interpreter
# that a later effect reads: offshore keeps the types it inferred for c-load.
# The generation cache evaluates a def that reaches one every time (32).
WRITES_STATE = frozenset([S("offshore")])


class Proof:
    """(index-proof i a): the claim that code i, an index, is in bounds for
    code a, a vector (a slice in C). Made only by the standard library, by
    the loop that guarantees it (28); at reads it to drop the check."""

    __slots__ = ("a", "i")

    def __init__(self, i: Code, a: Code) -> None:
        self.i, self.a = i, a


class GlobalRef:
    """(gen-global 'name): a name a splice computed, resolved where the
    splice's code becomes top-level forms, to a definition of the module
    that called the splice (26)."""

    def __init__(self, name: Sym) -> None:
        self.name = name

    def __repr__(self) -> str:
        return self.name.name


CORE_KEYWORDS = frozenset(
    [
        FN,
        LET,
        LETREC,
        IF,
        QUOTE,
        CODE,
        ESC,
        RUN,
        DEF,
        DO,
        COND,
        AND,
        OR,
        ELSE,
        UNCHECKED,
        SET,
        WHILE,
        DEF_SPLICE,
        IMPORT,
        IMPORT_SPLICE,
        EXPORT,
    ]
)


class Syntax:
    """A syntax closure: a splice argument (datum) with the environment and
    level it appeared at. module: (ModCtx, stage) if it was part of a file
    being expanded, else None."""

    __slots__ = ("datum", "env", "module", "n")

    def __init__(
        self,
        datum: Ast,
        env: dict[Sym, Any],
        n: int,
        module: tuple[ModCtx | None, int] | None,
    ) -> None:
        self.datum, self.env, self.n, self.module = datum, env, n, module


def base_name(s: Sym) -> str:
    """The source name a generated name is made from: x for x, x_12 or x2."""
    if isinstance(s, GSym) and s.base:
        return s.base
    return s.name.rstrip("0123456789_") or "v"


def hidden(name: str) -> Sym:
    """An uninterned symbol: no source text can refer to it."""
    s = object.__new__(Sym)
    s.name = name
    return s


def body_of(forms: list[Any]) -> Ast:
    return forms[0] if len(forms) == 1 else [DO, *forms]


def datum(x: Ast) -> Value:
    """Turn a quoted s-expression into runtime data (symbols / cons lists)."""
    if isinstance(x, list):
        if len(x) >= 3 and x[-2] is S("."):
            return from_list([datum(y) for y in x[:-2]], datum(x[-1]))
        return from_list([datum(y) for y in x])
    return x


# ----------------------------------------------------------------- printing
def show(v: Value) -> str:
    if v is None:
        return "nil"
    if v is True:
        return "#t"
    if v is False:
        return "#f"
    if isinstance(v, str):
        return repr(v)
    if isinstance(v, GSym):  # in messages: printed code is canonical first
        return v.base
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
    if isinstance(v, Record):
        return "#<" + " ".join([v.tag.name, *map(show, v.vals)]) + ">"
    if isinstance(v, Vector):
        return "#(" + " ".join(map(show, v.items)) + ")"
    if isinstance(v, PMap):
        return "#{" + ", ".join(f"{show(k)} {show(x)}" for k, x in map_items(v)) + "}"
    if isinstance(v, Proof):
        return f"#<proof {flat(closed_ast(v.i))} in {flat(closed_ast(v.a))}>"
    if isinstance(v, Closure):
        return f"#<fn {v.name}>" if v.name else "#<fn>"
    if hasattr(v, "msp_name"):  # compiled with --compile
        return f"#<fn {v.msp_name}>" if v.msp_name else "#<fn>"
    if callable(v):
        return "#<prim>"
    if isinstance(v, Code):
        return pretty(canonical(closed_ast(v))[0], prefix="`")
    return str(v)


def flat(a: Ast) -> str:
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


def pretty(a: Ast, indent: int = 0, prefix: str = "", width: int = 78) -> str:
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
        return (
            head + "\n" + pad + pretty(a[2], indent + len(prefix) + 2, "", width) + ")"
        )
    head = prefix + "(" + flat(a[0])
    rest = a[1:]
    # keep binder lists / short args on the head line
    if a[0] in (FN, LET, LETREC, DEF, DEF_SPLICE) and rest:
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
    # Set by install_prims and main:
    const_of: Callable[[Code], tuple[bool, Value]]
    equal: Callable[[Value, Value], Value]
    orig: dict[Sym, Value]  # the primitives as installed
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
        self.gensym_n = 0
        self.out = sys.stdout
        self.quiet = 0  # > 0 while load runs a file's forms silently
        self.compile_mode = False  # --compile: run (and closed fns) via Python
        self.builder = (
            "code"  # what brackets build: code, or with-builder's eval or datum (31)
        )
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
        Closure.interp = self
        install_prims(self)

    def fresh(self, s: Sym, binder: str | None = None) -> GSym:
        """A new generated name for a binder of source name s."""
        if s in self.splices:
            raise StageError(
                f"{s.name} is a splice, so it can't be bound as a variable: rename the variable"
                + (f"\n    {binder}" if binder else "")
            )
        self.gensym_n += 1
        g = COUNTER_NAMES[self.gensym_n] = GSym(base_name(s), self.gensym_n, binder)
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
        for v in sorted(c.fv, key=lambda v: v.name):
            if v not in self.in_scope:
                raise StageError(
                    f"scope extrusion at {where}: the code\n"
                    f"    {clip(show(c))}\n"
                    f"  mentions {printed_name(c, v)}, bound by\n"
                    f"    {clip(getattr(v, 'binder', None) or '?')}\n"
                    f"  but that binder's body is no longer being built here"
                )

    def check_closed(self, c: Code) -> None:
        if c.fv:
            v = min(c.fv, key=lambda v: v.name)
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
            if self.builder == "eval":  # erasure: the bracket is just its body
                return self.ev(e[1], env)
            if self.builder == "datum":
                return self.datum_of(e[1], env)
            acc = Acc()
            c = acc.code(self.build(e[1], env, 1, acc))
            self.check_scope(c, "bracket " + clip(flat(e), 50))
            if CHECK_CORE:
                check_core(c.ast, kernel=True, top=True)
            if self.erase_check is not None:
                c.erase = (e[1], env)
            return c
        if h is ESC:
            if self.builder == "eval":
                return self.erased(self.ev(e[1], env))
            raise StageError("escape (~) outside of any bracket")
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
        try:
            f = self.ev(h, env)
            args = [self.ev(x, env) for x in e[1:]]
            return self.apply(f, args)
        except StageError:
            raise
        except LangError as ex:
            raise locate(ex, e) from None
        except HOST_ERRORS as ex:
            raise locate(host_error(ex), e) from ex

    def compiled_fn(
        self, e: Ast, env: Env, name: str | None = None
    ) -> Callable[..., Value] | None:
        """The compiled Python function for the fn form e, if it has one and
        none of its free names is a local variable here."""
        hit = self.fn_cache.get(id(e))
        if hit is None:
            f, free = compile_fn(self, e[1], e[2], name)
            hit = self.fn_cache[id(e)] = (e, f, free)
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
                    acc.fv.add(v.sym)
                    return v.sym
                return lift_value(v)  # cross-stage persistence
            if (
                self.module_build and self.ctx is not None
            ):  # a module's own or imported name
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
                ex = LangError(
                    f"unbound variable {e.name} in a bracket, when its code was built"
                )
                ex.unbound = True
                raise ex
            return e  # a module-level name: its binding, read when the code runs
        if not isinstance(e, list) or not e:
            return e
        h = e[0]
        if isinstance(h, Sym) and h in self.splices:
            return self.splice_call(e, env, n, acc)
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
                and isinstance(b.cdr.ast, GSym)
            ):
                raise LangError(
                    "code-of: binds must be (name . code of a variable) pairs, got "
                    + show(b)
                )
            env[b.car] = Gen(b.cdr.ast)
        acc = Acc()
        if s.module is None:
            saved, self.module_build = self.module_build, False
            try:
                ast = self.build(s.datum, env, s.n, acc)
            finally:
                self.module_build = saved
        else:
            ast = self.in_module(*s.module, lambda: self.build(s.datum, env, s.n, acc))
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
                if DOT in params:  # a rest parameter gets the remaining arguments
                    fixed = params.index(DOT)
                    params = params[:fixed] + params[fixed + 1 :]
                fn = self.build_module([FN, params, body_of(form[2:])], -1)
                f = self.ev(fn, {})
                f.name = name.name
                self.splices[name] = (f, fixed)
                if ctx is not None:
                    ctx.own_splices.add(name)
            else:  # (def~ name e): a stage -1 value, for splices to use
                q = ctx.define(form[1], -1) if ctx is not None else form[1]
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
            q = ctx.define(form[1][0], 0) if ctx is not None else form[1][0]
            fn = self.build_module(at(form, [FN, form[1][1:], body_of(form[2:])]))
            return [at(form, [DEF, [q, *fn[1]], fn[2]])]
        if h is DEF and len(form) == 3 and isinstance(form[1], Sym):
            q = ctx.define(form[1], 0) if ctx is not None else form[1]
            return [at(form, [DEF, q, self.build_module(form[2])])]
        if h is DEF:
            return [form]  # malformed: the checker reports it
        if isinstance(h, Sym) and h in self.splices:  # may expand to definitions
            return self.top_forms(self.build_module(form))
        return [self.build_module(form)]

    def top_forms(self, ast: Ast) -> list[Any]:
        """Code that a top-level splice call or ~ returned, as top-level
        forms: a do whose parts include definitions is split up, and a
        (def~ name e) takes effect at once. The names it defines become the
        module's, and the names it mentions are resolved in the module (a
        derive-* names functions it computed, with gen-global)."""
        ctx = self.ctx
        if isinstance(ast, list) and ast and ast[0] is DEF_SPLICE:
            q = ctx.define(ast[1], -1) if ctx is not None else ast[1]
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
            q = ctx.define(ast[1], 0) if ctx is not None else ast[1]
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
        try:
            for f in forms:
                try:
                    out.extend(self.expand(f))
                except (LangError, StageError) as ex:
                    raise locate(ex, f) from None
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
            forms = parse(tokenize(f.read()), source(path))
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
            forms = self.expand_forms(parse(tokenize(src), source(path)), ctx)
        finally:
            self.loading.discard(key)
        self.instances[key] = ctx
        if phase < 0:  # needed while the importer is built: run it now
            self.run_forms(forms)
            return ctx, []
        return ctx, forms

    # -------- top level
    def run_src(self, src: str, file: str = "prelude") -> Value:
        return self.run_forms(self.expand_forms(parse(tokenize(src), file)))

    # -------- the generation cache (32)
    # A def whose value is computed is generation, a pure function of the
    # content of its definition and of every definition it reaches (§7.10),
    # as compiled definitions are in Unison. Its key hashes those, by strongly
    # connected components of the definitions (so recursion is fine and the
    # order of definitions isn't), the implementation itself, and where the
    # counters for generated names and serials stand. Its entry is an image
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
            if isinstance(a.key, int):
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
                (msp_version(), self.compile_mode, self.gensym_n, SERIAL.n, h)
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
        gb, sb = self.gensym_n, SERIAL.n
        t0 = time.perf_counter()
        v = self.ev(rhs, {})
        t = time.perf_counter() - t0
        try:
            data = image_dumps(
                self,
                v,
                {
                    "gbase": gb,
                    "gspan": self.gensym_n - gb,
                    "sbase": sb,
                    "sspan": SERIAL.n - sb,
                    "seconds": t,
                },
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
    """A hash of this implementation: a cache entry is made by it."""
    if not _MSP_VERSION:
        with open(os.path.abspath(__file__), "rb") as f:
            _MSP_VERSION.append(hashlib.blake2b(f.read(), digest_size=16).hexdigest())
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


# ----------------------------------------------------------------- images (32)
# An image is a stage-0 value copied out into one self-contained block: every
# object the value reaches, with pointers between them as positions in the
# block, and the pointers that leave it (symbols, module-level names,
# primitives) as references by name. pickle stands in for the block written
# to a file and mapped back in. What has no content to copy (a compiled
# function, a C library, a file) is a resource, and is refused.

IMAGE_FORMAT = 1
_SERIAL_FIELD = {
    "Closure": "uid",
    "Code": "uid",
    "VB": "n",
    "Locus": "n",
    "SlotKey": "n",
}


class NotImageable(LangError):
    pass


def prim_names(I: Interp) -> dict[int, str]:
    """The primitives by identity, for references by name."""
    m: dict[int, str] | None = getattr(I, "_prim_names", None)
    if m is None:
        m = I._prim_names = {
            id(v): k.name
            for k, v in I.orig.items()
            if callable(v) and not isinstance(v, Closure)
        }
    return m


def image_scan(I: Interp, v: Value) -> dict[str, Any]:
    """Everything an image of v holds: -> dict of objects, generated names
    (counter-numbered, by number), serial-numbered objects, and the
    references leaving it. Raises NotImageable on a resource."""
    prims = prim_names(I)
    seen, gens, serials = set(), {}, []
    syms, names, used_prims = set(), set(), set()
    objects = 0
    todo = [v]
    while todo:
        x = todo.pop()
        if x is None or isinstance(x, (bool, int, float, str, bytes)):
            continue
        if isinstance(x, Sym):
            if isinstance(x, GSym):
                if isinstance(x.key, int):
                    gens[x.key] = x
            elif isinstance(x, QSym):
                names.add(x)
            else:
                syms.add(x)
            continue
        if id(x) in seen:
            continue
        seen.add(id(x))
        t = type(x).__name__
        if t in _SERIAL_FIELD:
            serials.append(x)
        if isinstance(x, (list, tuple, frozenset, set)):
            objects += 1
            todo.extend(x)
        elif isinstance(x, dict):
            objects += 1
            todo.extend(x.keys())
            todo.extend(x.values())
        elif isinstance(
            x,
            (
                Pair,
                Record,
                Vector,
                PMap,
                HNode,
                Code,
                VB,
                SlotKey,
                Slot,
                Const,
                Closure,
                Proof,
            ),
        ):
            objects += 1
            todo.extend(getattr(x, s, None) for s in x.__slots__ if s != "erase")
        elif isinstance(x, Locus):
            objects += 1
        elif callable(x) and id(x) in prims:
            used_prims.add(prims[id(x)])
        elif callable(x):
            raise NotImageable(
                f"not imageable: {show(x)} is a host function (compiled code), a resource"
            )
        else:
            raise NotImageable(f"not imageable: a {t} is a resource")
    return {
        "objects": objects,
        "gens": gens,
        "serials": serials,
        "symbols": syms,
        "names": names,
        "primitives": used_prims,
    }


class _ImagePickler(pickle.Pickler):
    def __init__(self, f: IO[bytes], prims: dict[int, str]) -> None:
        super().__init__(f, protocol=5)
        self.prims = prims

    def persistent_id(self, x: object) -> tuple[Any, ...] | None:
        if isinstance(x, GSym):
            return ("g", x.base, x.key, x.binder if isinstance(x.binder, str) else None)
        if isinstance(x, QSym):
            return ("q", x.name, x.path, x.phase)
        if isinstance(x, Sym):
            return ("s", x.name)
        if callable(x) and not isinstance(x, Closure) and id(x) in self.prims:
            return ("p", self.prims[id(x)])
        return None


class _ImageUnpickler(pickle.Unpickler):
    def __init__(self, f: IO[bytes], I: Interp, gen_name: GenName) -> None:
        super().__init__(f)
        self.I, self.gen_name = I, gen_name

    def persistent_load(self, pid: tuple[Any, ...]) -> Any:
        tag = pid[0]
        if tag == "s":
            return S(pid[1])
        if tag == "q":
            return QSym(pid[1], pid[2], pid[3])
        if tag == "p":
            return self.I.orig[S(pid[1])]
        _, base, key, binder = pid
        if not isinstance(key, int):  # a name by content is the same name anywhere
            g = SAME_NAME.get((base, key))
            if g is None:
                g = SAME_NAME[base, key] = GSym(base, key, binder)
            return g
        return self.gen_name(base, key, binder)

    def find_class(self, module: str, name: str) -> Any:
        if (
            module == __name__
            or module == "__main__"
            or (module == "builtins" and name in ("frozenset", "set"))
        ):
            return super().find_class(module, name)
        raise pickle.UnpicklingError(f"an image may not name {module}.{name}")


def image_dumps(I: Interp, v: Value, meta: dict[str, Any] | None = None) -> bytes:
    """v as an image: bytes. meta: what the generation cache adds."""
    scan = image_scan(I, v)
    gens = sorted(scan["gens"])
    ns = sorted(getattr(o, _SERIAL_FIELD[type(o).__name__]) for o in scan["serials"])
    info = {
        "format": IMAGE_FORMAT,
        "gens": (gens[0], gens[-1]) if gens else None,
        "serials": (ns[0], ns[-1]) if ns else None,
        **(meta or {}),
    }
    buf = _io.BytesIO()
    try:
        _ImagePickler(buf, prim_names(I)).dump(v)
    except (pickle.PicklingError, TypeError, AttributeError) as ex:
        raise NotImageable(f"not imageable: {ex}") from None
    return pickle.dumps((info, buf.getvalue()), protocol=5)


def image_loads(I: Interp, data: bytes, cache: bool = False) -> Value:
    """An image's value. Its counter-numbered generated names and serial
    numbers are made anew, after any the process has made, keeping their
    order. From the generation cache (cache=True) the numbers are kept, since
    the key says the counters stand where they stood when it was made, and a
    name made before the form ran is the live one."""
    info, payload = pickle.loads(data)
    if info.get("format") != IMAGE_FORMAT:
        raise LangError("image-load: not an image, or an image of another format")
    made: dict[int, GSym] = {}
    if cache:
        gbase = info["gbase"]

        def gen_name(base: str, key: int, binder: str | None) -> GSym:
            g = made.get(key)
            if g is None and key <= gbase:
                g = COUNTER_NAMES.get(key)
            if g is None:
                g = made[key] = COUNTER_NAMES[key] = GSym(base, key, binder)
            return g
    else:
        lo = info["gens"][0] if info["gens"] else 0
        goff = I.gensym_n + 1 - lo

        def gen_name(base: str, key: int, binder: str | None) -> GSym:
            g = made.get(key)
            if g is None:
                g = made[key] = COUNTER_NAMES[key + goff] = GSym(
                    base, key + goff, binder
                )
            return g

    v = _ImageUnpickler(_io.BytesIO(payload), I, gen_name).load()
    if cache:
        I.gensym_n = info["gbase"] + info["gspan"]
        SERIAL.n = info["sbase"] + info["sspan"]
        return v
    if info["gens"]:
        I.gensym_n += info["gens"][1] - info["gens"][0] + 1
    if info["serials"]:
        lo, hi = info["serials"]
        soff = SERIAL.n - lo
        for o in image_scan(I, v)["serials"]:
            f = _SERIAL_FIELD[type(o).__name__]
            setattr(o, f, getattr(o, f) + soff)
        SERIAL.n += hi - lo + 1
    return v


# ----------------------------------------------------------------- fork-join (33)
# A worker is a forked process: its own heap, as a worker has its own arena.
# Stage 0 has no mutation, so a task can't see another's work (the tasks are
# disentangled by construction). What a worker returns is copied into the
# parent as an image, at the join. Its pointers into memory older than the
# fork (generated names numbered before it, and loci, closures and code
# values made before it) stay pointers: the child has the parent's address
# space, so an address names the same live object in both. What the task
# made is copied and numbered as if the tasks had run one after another.


class _ForkPickler(_ImagePickler):
    def __init__(
        self, f: IO[bytes], prims: dict[int, str], gbase: int, sbase: int
    ) -> None:
        super().__init__(f, prims)
        self.gbase, self.sbase = gbase, sbase

    def persistent_id(self, x: object) -> tuple[Any, ...] | None:
        if isinstance(x, GSym) and isinstance(x.key, int) and x.key <= self.gbase:
            return ("o", id(x))
        f = _SERIAL_FIELD.get(type(x).__name__)
        if f is not None and getattr(x, f) < self.sbase:
            return ("o", id(x))
        pid = super().persistent_id(x)
        if pid is None and callable(x) and not isinstance(x, (Closure, type)):
            raise NotImageable(
                f"not imageable: {show(x)} is a host function (compiled code), a resource"
            )
        return pid


class _ForkUnpickler(_ImageUnpickler):
    def __init__(self, f: IO[bytes], I: Interp, gen_name: GenName) -> None:
        super().__init__(f, I, gen_name)
        self.old: set[int] = set()

    def persistent_load(self, pid: tuple[Any, ...]) -> Any:
        if (
            pid[0] == "o"
        ):  # older than the fork: alive in the parent, which waits for the join
            self.old.add(pid[1])
            return ctypes.cast(pid[1], ctypes.py_object).value
        return super().persistent_load(pid)


def fork_dumps(I: Interp, v: Value, gbase: int, sbase: int) -> bytes:
    """In a worker: its result, for the join."""
    buf = _io.BytesIO()
    _ForkPickler(buf, prim_names(I), gbase, sbase).dump(v)
    return pickle.dumps(
        ("ok", I.gensym_n - gbase, SERIAL.n - sbase, buf.getvalue()), protocol=5
    )


def fork_loads(I: Interp, data: bytes, gbase: int, sbase: int) -> tuple[Value, int]:
    """At the join: a worker's result, numbered as if its task ran now."""
    tag, *rest = pickle.loads(data)
    if tag != "ok":
        raise LangError(rest[0])
    gspan, sspan, payload = rest
    goff, soff = I.gensym_n - gbase, SERIAL.n - sbase
    made: dict[int, GSym] = {}

    def gen_name(base: str, key: int, binder: str | None) -> GSym:
        g = made.get(key)
        if g is None:
            g = made[key] = COUNTER_NAMES[key + goff] = GSym(base, key + goff, binder)
        return g

    u = _ForkUnpickler(_io.BytesIO(payload), I, gen_name)
    v = u.load()
    if soff:  # renumber what the task made; what is older is the parent's own
        seen, todo = set(u.old), [v]
        while todo:
            x = todo.pop()
            if (
                x is None
                or isinstance(x, (bool, int, float, str, bytes, Sym))
                or id(x) in seen
            ):
                continue
            seen.add(id(x))
            f = _SERIAL_FIELD.get(type(x).__name__)
            if f is not None:
                setattr(x, f, getattr(x, f) + soff)
            if isinstance(x, (list, tuple, frozenset, set)):
                todo.extend(x)
            elif isinstance(x, dict):
                todo.extend(x.keys())
                todo.extend(x.values())
            elif hasattr(x, "__slots__"):
                todo.extend(getattr(x, s, None) for s in x.__slots__ if s != "erase")
    I.gensym_n += gspan
    SERIAL.n += sspan
    return v, len(payload)


# ----------------------------------------------------------------- compiling to Python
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
}
_BOOL = {"=", "<", ">", "<=", ">="}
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
        return self.tmp(
            re.sub(r"\W|^(?=\d)", "_", sym.name.rstrip("0123456789_")) or "v"
        )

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
        if h in (CODE, ESC, RUN, DEF, ELSE):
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
    """A type variable."""

    __slots__ = ("ref",)

    def __init__(self) -> None:
        self.ref: CType | None = None


class StrLit:
    """A string literal in code being offshored: one object per occurrence,
    so each can be typed on its own."""

    __slots__ = ("s", "t")

    def __init__(self, s: str) -> None:
        self.s = s
        self.t = "str"  # a byte is an integer, so a literal is always a string


def tfind(t: CType) -> CType:
    while isinstance(t, TVar) and t.ref is not None:
        t = t.ref
    return t


def tunify(a: CType, b: CType, where: str) -> None:
    a, b = tfind(a), tfind(b)
    if a is b:
        return
    if isinstance(b, TVar):
        a, b = b, a
    if isinstance(a, TVar):
        a.ref = b
        return
    if (
        isinstance(a, tuple)
        and isinstance(b, tuple)
        and len(a) == len(b)
        and a[0] == b[0]
    ):
        for x, y in zip(a[1:], b[1:]):  # (slice t), (struct name): 27
            tunify(x, y, where)
        return
    if a != b:
        raise OffshoreError(f"{where}: {ctshow(a)} where {ctshow(b)} is needed")


def tres(t: CType) -> str | tuple[Any, ...]:
    """The type t resolved to; what is still unknown defaults to long."""
    t = tfind(t)
    if isinstance(t, TVar):
        return "long"
    if isinstance(t, tuple) and t[0] == "slice":
        return ("slice", tres(t[1]))
    return t


def ctshow(t: CType) -> str:
    t = tfind(t)
    if isinstance(t, TVar):
        return "?"
    if isinstance(t, tuple):
        return f"(slice {ctshow(t[1])})" if t[0] == "slice" else t[1].name
    return {"long": "i64"}.get(t, t)


_C_TYPES = {"long": "long", "bool": "bool", "char": "char", "str": "msp_str"}
_C_PRIMS: dict[
    str, tuple[Any, str | None]
] = {  # name -> (argument types, or "n" for any number of longs; result)
    "+": ("n", "long"),
    "-": ("n", "long"),
    "*": ("n", "long"),
    "/": (("long", "long"), "long"),
    "mod": (("long", "long"), "long"),
    "=": (("long", "long"), "bool"),
    "<": (("long", "long"), "bool"),
    ">": (("long", "long"), "bool"),
    "<=": (("long", "long"), "bool"),
    ">=": (("long", "long"), "bool"),
    "eq?": (None, "bool"),
    "not": (("bool",), "bool"),
    "string-ref": (("str", "long"), "long"),
    "string-length": (("str",), "long"),
    # a vector parameter is a C slice (27): the same code runs at stage 0
    "vector-ref": ("slice", None),
    "vector-length": ("slice", "long"),
    "unchecked-ref": ("slice", None),  # 28: only the standard library emits it
}
C_GET, C_MAKE = hidden("%get"), hidden("%make")  # record-get and make-record, tag known
_C_INFIX = {
    "+": "+",
    "-": "-",
    "*": "*",
    "=": "==",
    "<": "<",
    ">": ">",
    "<=": "<=",
    ">=": ">=",
    "eq?": "==",
}
_C_KEYWORDS = {
    "auto",
    "bool",
    "break",
    "case",
    "char",
    "const",
    "continue",
    "default",
    "do",
    "double",
    "else",
    "enum",
    "extern",
    "float",
    "for",
    "goto",
    "if",
    "inline",
    "int",
    "long",
    "register",
    "restrict",
    "return",
    "short",
    "signed",
    "sizeof",
    "static",
    "struct",
    "switch",
    "typedef",
    "union",
    "unsigned",
    "void",
    "volatile",
    "while",
    "true",
    "false",
    "main",
    "msp_str",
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
/* a slice index, checked: out of range traps (no proofs yet: 28) */
static inline long msp_idx(long i, long n) {
  if ((unsigned long)i >= (unsigned long)n) __builtin_trap();
  return i;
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


def c_name(x: object) -> str:
    s = re.sub(r"\W", "_", x.name if isinstance(x, Sym) else str(x))
    if not s or s[0].isdigit() or s in _C_KEYWORDS:
        s = "_" + s
    return s


def c_indent(lines: list[str]) -> list[str]:
    return ["  " + s for s in lines]


class CGen:
    def __init__(self, interp: Interp, name: Sym, lines: bool = False) -> None:
        self.I = interp
        self.name = c_name(name)
        self.lines = lines  # emit #line directives: C errors and debuggers land on the generator (29)
        self.at_line: tuple[str, int] | None = None
        self.headers: dict[
            Sym, str
        ] = {}  # tag -> the C header that declares an imported struct
        self.ty: dict[Any, CType] = {}  # binder Sym, or id(list node) -> type
        self.funs: dict[
            Sym, tuple[list[TVar], TVar]
        ] = {}  # letrec function Sym -> (parameter types, result type)
        self.loops: dict[
            Sym, tuple[str, list[Sym]]
        ] = {}  # function of an enclosing loop group -> (label, params)
        self.lifted: dict[
            Sym, list[Sym]
        ] = {}  # lifted function Sym -> extra (free) parameters
        self.protos: list[str] = []
        self.defs: list[str] = []
        self.n = 0
        self.owner: dict[
            Sym, Sym | None
        ] = {}  # variable -> the letrec function it is local to (None: the top)
        self.cur: Sym | None = None  # the letrec function being inferred
        # tag -> [(field, type)]: from the kernel's signature (27)
        self.structs: dict[Sym, list[tuple[Sym, CType]] | None] = {}
        self.inout: set[Sym] = (
            set()
        )  # parameters passed by pointer: set! writes through
        self.decls: dict[
            Any, str | None
        ] = {}  # C declarations the source needs: key -> text, in order
        self.rep: dict[str, Any] = {
            "loops": [],
            "while loops": 0,
            "static functions": [],
            "structs built": 0,
            "bounds checks": 0,
            "unchecked": 0,
            "string constants": 0,
        }
        self.assigned: set[Sym] = set()  # variables some set! assigns

    # ---- preparation: a fresh tree, cond as nested if, literals unwrapped
    def prep(self, e: Ast) -> Ast:
        r = self._prep(e)
        return at(e, r) if isinstance(r, list) and not isinstance(r, Form) else r

    def _prep(self, e: Ast) -> Ast:
        if isinstance(e, Const):
            if isinstance(e.v, (bool, int, str)):
                return self.prep(e.v)
            raise OffshoreError(
                f"a value persisted from generation time can't be offshored: {clip(show(e.v), 60)}"
            )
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
        if (
            self.orig_prim(h, "record-get")
            and len(e) == 4
            and isinstance(e[2], list)
            and e[2][0] is QUOTE
        ):
            return [C_GET, self.prep(e[1]), e[2][1], e[3]]
        if (
            self.orig_prim(h, "make-record")
            and len(e) >= 2
            and isinstance(e[1], list)
            and e[1][0] is QUOTE
        ):
            return [C_MAKE, e[1][1], *[self.prep(x) for x in e[2:]]]
        if isinstance(h, list) and h and h[0] is LETREC:
            # ((letrec bs f) a ...) -> (letrec bs (f a ...)): genletrec's shape.
            # Hygiene: the arguments can't mention the group's names.
            h = self.prep(h)
            if isinstance(h[2], Sym) and h[2] in {n for n, _ in h[1]}:
                return [LETREC, h[1], [h[2], *[self.prep(x) for x in e[1:]]]]
        return [self.prep(x) for x in e]

    def orig_prim(self, h: Ast, name: str) -> bool:
        return h is S(name) and self.I.glob.get(h) is self.I.orig.get(h)

    def fields(self, tag: Sym) -> list[tuple[Sym, CType]]:
        if tag not in self.structs:
            raise OffshoreError(
                f"struct {tag.name} isn't in the kernel's signature, so its layout is unknown"
            )
        fs = self.structs[tag]
        assert fs is not None  # None only while its own fields' types are read
        return fs

    def sig_type(self, t: Value, top: bool = False) -> CType:
        """A type of the signature, as data: i64 bool str (slice t)
        (struct name ((field t) ...)) and, for a parameter, (inout t)."""
        if t in (S("i64"), S("bool"), S("str")):
            name: str = t.name
            return {"i64": "long"}.get(name, name)
        if isinstance(t, Pair) and t.car is S("slice"):
            return ("slice", self.sig_type(t.cdr.car))
        if isinstance(t, Pair) and t.car is S("inout") and top:
            return ("inout", self.sig_type(t.cdr.car))
        if isinstance(t, Pair) and t.car is S("struct"):
            tag = t.cdr.car
            if tag not in self.structs:
                self.structs[tag] = (
                    None  # a struct may hold itself only through a slice
                )
                if isinstance(
                    t.cdr.cdr.cdr, Pair
                ):  # (struct name fields "header.h"): from c-import
                    self.headers[tag] = t.cdr.cdr.cdr.car
                self.structs[tag] = [
                    (f.car, self.field_type(f.cdr.car, tag))
                    for f in to_list(t.cdr.cdr.car)
                ]
            return ("struct", tag)
        raise OffshoreError(f"not a kernel type: {show(t)}")

    def field_type(self, t: Value, tag: Sym) -> CType:
        if tag in self.headers:  # a C header's types: a C int reads as an i64
            if t is S("i32"):
                return "long"
            if t is S("cstr") or not (
                t in (S("i64"), S("bool"))
                or isinstance(t, Pair)
                and t.car is S("struct")
            ):
                return ("opaque", flat(t))  # kept, passed along, never computed with
        return self.sig_type(t)

    def is_prim(self, h: Ast, env: CEnv) -> bool:
        return (
            isinstance(h, Sym)
            and h not in env
            and h not in self.funs
            and h.name in _C_PRIMS
            and h in self.I.orig
            and self.I.glob.get(h) is self.I.orig[h]
        )

    # ---- type inference
    def infer(self, e: Ast, env: CEnv) -> CType:
        t = self._infer(e, env)
        if isinstance(e, list):
            self.ty[id(e)] = t
        return t

    def _infer(self, e: Ast, env: CEnv) -> CType:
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
                raise OffshoreError(
                    f"{e.name} is used as a value: only direct calls to letrec functions can be offshored"
                )
            raise OffshoreError(
                f"{e.name} is not a variable of the generated code (global functions aren't offshored)"
            )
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
            self.owner[e[1]] = self.cur
            return self.infer(e[3], {**env, e[1]: t})
        if h is SET:
            x = e[1]
            if x not in env:
                raise OffshoreError(
                    f"set! of {x.name}, which is not a variable of the kernel"
                )
            if self.owner.get(x, False) != self.cur:
                raise OffshoreError(f"set! of {x.name} from inside another function")
            self.assigned.add(x)
            tunify(self.infer(e[2], env), env[x], f"the value assigned to {x.name}")
            return env[x]
        if h is WHILE:
            tunify(self.infer(e[1], env), "bool", "the test of a while")
            for x in e[2:]:
                self.infer(x, env)
            return "bool"
        if h is DO:
            for x in e[1:-1]:
                self.infer(x, env)
            return self.infer(e[-1], env)
        if h is LETREC:
            for name, rhs in e[1]:
                if not (isinstance(rhs, list) and rhs[0] is FN):
                    raise OffshoreError(
                        f"letrec binds {name.name} to something other than a function"
                    )
                self.funs[name] = ([TVar() for _ in rhs[1]], TVar())
            saved = self.cur
            for name, rhs in e[1]:
                pts, rt = self.funs[name]
                env2 = dict(env)
                self.cur = name
                for p, t in zip(rhs[1], pts):
                    self.ty[p] = env2[p] = t
                    self.owner[p] = name
                tunify(self.infer(rhs[2], env2), rt, f"the result of {name.name}")
            self.cur = saved
            return self.infer(e[2], env)
        if h is FN:
            raise OffshoreError(
                "a function value (closure) can't be offshored, only letrec functions called directly"
            )
        if h is C_GET:
            fs = self.fields(e[2])
            tunify(
                self.infer(e[1], env),
                ("struct", e[2]),
                f"the record of {e[2].name}-{fs[e[3]][0].name}",
            )
            return fs[e[3]][1]
        if h is C_MAKE:
            fs = self.fields(e[1])
            if len(fs) != len(e) - 2:
                raise OffshoreError(f"make-{e[1].name} takes {len(fs)} fields")
            for (f, t), a in zip(fs, e[2:]):
                tunify(self.infer(a, env), t, f"field {f.name} of {e[1].name}")
            return ("struct", e[1])
        if isinstance(h, Sym) and h in self.funs and h not in env:
            pts, rt = self.funs[h]
            if len(pts) != len(e) - 1:
                raise OffshoreError(
                    f"{h.name} takes {len(pts)} arguments, called with {len(e) - 1}"
                )
            for a, t in zip(e[1:], pts):
                tunify(self.infer(a, env), t, f"an argument of {h.name}")
            return rt
        if self.is_prim(h, env):
            args, res = _C_PRIMS[h.name]
            ts = [self.infer(a, env) for a in e[1:]]
            if args == "slice":  # vector-ref, vector-length
                if len(ts) != (2 if res is None else 1):
                    raise OffshoreError(f"{h.name}: wrong number of arguments")
                elt = TVar()
                tunify(ts[0], ("slice", elt), f"the vector of {h.name}")
                if res is None:
                    tunify(ts[1], "long", "an index")
                    return elt
                return res
            assert res is not None  # None only for vector-ref: the element's type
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
        raise OffshoreError(
            f"can't offshore a call to {clip(flat(h), 40)}: only C primitives and letrec functions"
        )

    def ctype(self, t: CType) -> str:
        t = tres(t)
        if isinstance(t, tuple) and t[0] == "opaque":
            raise OffshoreError(
                f"a field of C type {t[1]} can't be computed with in a kernel"
            )
        if isinstance(t, tuple) and t[0] == "struct" and t[1] in self.headers:
            h = self.headers[t[1]]
            self.decls.setdefault(("include", h), f"#include <{h}>")
            return f"struct {c_name(t[1])}"
        if isinstance(t, tuple) and t[0] == "struct":
            tag = t[1]
            if tag not in self.decls:
                self.decls[tag] = None  # fields first: their declarations go before
                fs = "".join(
                    f" {self.ctype(ft)} {c_name(f)};" for f, ft in self.fields(tag)
                )
                g = f"MSP_STRUCT_{c_name(tag)}"
                self.decls[tag] = (
                    f"#ifndef {g}\n#define {g}\nstruct {c_name(tag)} {{{fs} }};\n#endif"
                )
            return f"struct {c_name(tag)}"
        if isinstance(t, tuple):  # a slice: a pointer and a length, read-only
            elt = self.ctype(t[1])
            name = "msp_slice_" + re.sub(
                r"\W", "", elt.replace("struct ", "").replace("msp_", "")
            )
            if name not in self.decls:
                self.decls[name] = (
                    f"#ifndef {name.upper()}\n#define {name.upper()}\n"
                    f"typedef struct {{ const {elt} *p; long n; }} {name};\n#endif"
                )
            return name
        return _C_TYPES[t]

    def tmp(self, base: str = "t") -> str:
        self.n += 1
        return f"{base}{self.n}_"  # trailing _: never a generated name

    # ---- which letrec groups are loops
    def tail_only(self, names: set[Sym], e: Ast, tail: bool) -> bool:
        """Is every mention of a function in names a call in tail position?"""
        if isinstance(e, Sym):
            return e not in names
        if not isinstance(e, list) or not e:
            return True
        h = e[0]
        if h is IF:
            return self.tail_only(names, e[1], False) and all(
                self.tail_only(names, x, tail) for x in e[2:]
            )
        if h in (AND, OR, DO):
            return all(self.tail_only(names, x, False) for x in e[1:-1]) and (
                len(e) == 1 or self.tail_only(names, e[-1], tail)
            )
        if h is LET:
            return self.tail_only(names, e[2], False) and self.tail_only(
                names, e[3], tail
            )
        if h is LETREC:
            return all(
                self.tail_only(names, r[2], False) for _, r in e[1]
            ) and self.tail_only(names, e[2], tail)
        if h is FN:
            return self.tail_only(names, e[2], False)
        if h in names:
            return tail and all(self.tail_only(names, a, False) for a in e[1:])
        return all(self.tail_only(names, a, False) for a in e)

    def free_vars(self, e: Ast, bound: set[Sym]) -> set[Sym]:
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
        for x in e[1:] if h in (IF, AND, OR, DO, SET, WHILE) else e:
            out |= self.free_vars(x, bound)
        return out

    # ---- emission
    def atom(self, e: Ast) -> str:
        if isinstance(e, bool):
            return "true" if e else "false"
        if isinstance(e, int):
            return str(e) if e >= 0 else f"({e})"
        if isinstance(e, StrLit):
            b = e.s.encode()
            if not all(32 <= c < 127 for c in b):
                raise OffshoreError(
                    f"only printable ASCII strings can be offshored: {e.s!r}"
                )
            self.rep["string constants"] += 1
            esc = e.s.replace("\\", "\\\\").replace('"', '\\"')
            return f'((msp_str){{"{esc}", {len(b)}}})'
        if isinstance(e, Sym):
            if e in self.funs:
                raise OffshoreError(f"{e.name} is used as a value")
            return f"(*{c_name(e)})" if e in self.inout else c_name(e)
        raise OffshoreError(f"can't offshore {clip(flat(e), 60)}")

    def mark(self, e: Ast) -> list[str]:
        """A #line directive for e's position, if it moves (29)."""
        if not (self.lines and isinstance(e, Form) and e.pos):
            return []
        f, line = e.pos[0], e.pos[1]
        if (f, line) == self.at_line:
            return []
        self.at_line = (f, line)
        path = SOURCES.get(f)
        if path:
            path = os.path.relpath(path, self.I.file_dir)
        return [f'#line {line} "{path or f}"']

    def resync(self, text: str) -> str:
        """A #line names the next line only: C counts on from there. So
        state the position again before each line of code that would
        otherwise count as a later line of the source (29)."""
        if not self.lines:
            return text
        out: list[str] = []
        cur: tuple[int, str] | None = None
        n: int | None = None
        for line in text.split("\n"):
            m = re.match(r'\s*#line (\d+) (".*")$', line)
            if m:
                cur, n = (int(m.group(1)), m.group(2)), int(m.group(1))
                out.append(line)
                continue
            if cur and n != cur[0] and line.strip() not in ("{", "}", "} else {"):
                out.append(
                    " " * (len(line) - len(line.lstrip())) + f"#line {cur[0]} {cur[1]}"
                )
                n = cur[0]
            out.append(line)
            if n is not None:
                n += 1
        return "\n".join(out)

    def deliver(self, c: str, dest: Dest) -> list[str]:
        if dest[0] == "ret":
            return [f"return {c};"]
        return [f"{dest[1]} = {c};"] + ([f"goto {dest[2]};"] if dest[2] else [])

    def expr(self, e: Ast) -> tuple[list[str], str]:
        """-> (statements to run first, a C expression for e's value)"""
        if isinstance(e, list) and e and e[0] in (LET, DO, SET, WHILE):
            m = self.mark(e)
            s, c = self._expr(e)
            return m + s, c
        return self._expr(e)

    def _expr(self, e: Ast) -> tuple[list[str], str]:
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
                out += self.effect(x)
            s, c = self.expr(e[-1])
            return out + s, c
        if h is SET:
            s, c = self.expr(e[2])
            x = self.atom(e[1])
            return s + [f"{x} = {c};"], x
        if h is C_GET:
            s, c = self.expr(e[1])
            return s, f"{c}.{c_name(self.fields(e[2])[e[3]][0])}"
        if h is C_MAKE:
            parts = [self.expr(a) for a in e[2:]]
            self.rep["structs built"] += 1
            return (
                [x for p in parts for x in p[0]],
                f"(({self.ctype(('struct', e[1]))}){{{', '.join(c for _, c in parts)}}})",
            )
        if h is WHILE:
            self.rep["while loops"] += 1
            s, c = self.expr(e[1])
            body = []
            for x in e[2:]:
                body += self.effect(x)
            if s:
                return [
                    "for (;;) {",
                    *c_indent(s + [f"if (!{c}) break;"] + body),
                    "}",
                ], "false"
            return [f"while ({c}) {{", *c_indent(body), "}"], "false"
        if h is LETREC:
            if self.loopable(e):
                return self.via_tmp(e)
            self.lift_group(e[1])
            return self.expr(e[2])
        if h in self.loops:
            raise OffshoreError(
                f"internal: call to loop function {h.name} not in tail position"
            )
        parts = [self.expr(a) for a in e[1:]]
        stmts = [s for p in parts for s in p[0]]
        args = [c for _, c in parts]
        if h in self.lifted:
            return (
                stmts,
                f"{c_name(h)}({', '.join(args + [c_name(v) for v in self.lifted[h]])})",
            )
        name = h.name
        if name in ("/", "mod"):
            return stmts, f"msp_{'div' if name == '/' else 'mod'}({args[0]}, {args[1]})"
        if name == "-" and len(args) == 1:
            return stmts, f"(-{args[0]})"
        if name == "not":
            return stmts, f"(!{args[0]})"
        if name == "string-ref":
            return stmts, f"((unsigned char){args[0]}.p[{args[1]}])"
        if name == "string-length":
            return stmts, f"{args[0]}.n"
        if name == "unchecked-ref":
            for x in e[
                1:3
            ]:  # the proof was about these variables: they must keep their values
                if not isinstance(x, Sym) or x in self.assigned:
                    raise OffshoreError(
                        f"unchecked-ref through {clip(flat(x), 30)}, which isn't a variable "
                        "or is assigned: its proof may no longer hold"
                    )
            self.rep["unchecked"] += 1
            return stmts, f"{args[0]}.p[{args[1]}]"
        if name == "vector-ref":
            self.rep["bounds checks"] += 1
            return stmts, f"{args[0]}.p[msp_idx({args[1]}, {args[0]}.n)]"
        if name == "vector-length":
            return stmts, f"{args[0]}.n"
        if name == "eq?" and tres(self.ty[("eq?", id(e))]) == "str":
            raise OffshoreError("eq? on strings can't be offshored")
        if len(args) == 1:
            return stmts, args[0]
        return stmts, "(" + f" {_C_INFIX[name]} ".join(args) + ")"

    def effect(self, e: Ast) -> list[str]:
        """Statements that evaluate e for its effect only."""
        s, c = self.expr(e)
        if isinstance(e, list) and e[0] in (SET, WHILE):
            return s  # the assignment or loop is the effect
        return s + [f"(void){c};"]

    def simple(self, e: Ast) -> bool:
        """Can e be one C expression? (no binders, no loop jumps)"""
        if not isinstance(e, list):
            return True
        if e[0] in (LET, LETREC, DO, FN, SET, WHILE) or e[0] in self.loops:
            return False
        return all(self.simple(x) for x in e[1:])

    def via_tmp(self, e: Ast) -> tuple[list[str], str]:
        t = self.tmp()
        return [f"{self.ctype(self.ty[id(e)])} {t};"] + self.stmt(
            e, ("set", t, None)
        ), t

    def stmt(self, e: Ast, dest: Dest) -> list[str]:
        """Statements that compute e and deliver its value to dest: ("ret",)
        returns it; ("set", var, label) assigns it, then jumps to label."""
        m = self.mark(e)
        return m + self._stmt(e, dest)

    def _stmt(self, e: Ast, dest: Dest) -> list[str]:
        if not isinstance(e, list):
            return self.deliver(self.atom(e), dest)
        h = e[0]
        if h is IF:
            s, c = self.expr(e[1])
            return s + [
                f"if ({c}) {{",
                *c_indent(self.stmt(e[2], dest)),
                "} else {",
                *c_indent(self.stmt(e[3], dest)),
                "}",
            ]
        if h is AND or h is OR:
            if self.simple(e):
                return self.deliver(self.expr(e)[1], dest)
            if len(e) == 2:
                return self.stmt(e[1], dest)
            # (and a b ...) = (if a (and b ...) #f), and dually for or
            s, c = self.expr(e[1])
            test = c if h is AND else f"!{c}"
            return s + [
                f"if ({test}) {{",
                *c_indent(self.stmt([h, *e[2:]], dest)),
                "} else {",
                *c_indent(self.deliver("false" if h is AND else "true", dest)),
                "}",
            ]
        if h is LET:
            s, c = self.expr(e[2])
            return (
                s
                + [f"{self.ctype(self.ty[e[1]])} {c_name(e[1])} = {c};"]
                + self.stmt(e[3], dest)
            )
        if h is DO:
            out = []
            for x in e[1:-1]:
                out += self.effect(x)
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

    def loopable(self, e: Ast) -> bool:
        names = {n for n, _ in e[1]}
        return all(
            self.tail_only(names, r[2], True) for _, r in e[1]
        ) and self.tail_only(names, e[2], True)

    def loop_group(self, e: Ast, dest: Dest) -> list[str]:
        end = []
        if dest[0] == "set" and dest[2] is None:
            label = self.tmp("done")
            dest = ("set", dest[1], label)
            end = [f"{label}:;"]
        decls = []
        for name, rhs in e[1]:
            self.loops[name] = (c_name(name), rhs[1])
            decls += [f"{self.ctype(self.ty[p])} {c_name(p)};" for p in rhs[1]]
            self.rep["loops"].append(
                (c_name(name), [ctshow(tres(self.ty[p])) for p in rhs[1]])
            )
        body = decls + self.stmt(e[2], dest)
        for name, rhs in e[1]:
            body += [f"{c_name(name)}: {{", *c_indent(self.stmt(rhs[2], dest)), "}"]
        return ["{", *c_indent(body), "}"] + end

    def tail_call(self, h: Sym, args: list[Any]) -> list[str]:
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

    def lift_group(self, bs: list[Any]) -> None:
        names = {n for n, _ in bs}
        free = set()
        for _, rhs in bs:
            free |= self.free_vars(rhs[2], set(rhs[1]) | names)
        for v in free:
            if v in self.inout:
                raise OffshoreError(
                    f"{v.name} is an inout parameter, used inside another function"
                )
            if v in self.loops:
                raise OffshoreError(
                    f"{v.name} is a loop, and is called from a function that isn't"
                )
            free = free | set(self.lifted.get(v, ()))  # calls pass their extras on
        # variables only: primitives and functions aren't passed
        extra = sorted(
            (v for v in free if v in self.ty and v not in self.funs),
            key=lambda v: v.name,
        )
        for n, _ in bs:
            self.lifted[n] = extra
        saved = self.loops
        self.loops = {}
        try:
            for n, rhs in bs:
                ps = list(rhs[1]) + extra
                sig = (
                    f"static {self.ctype(self.funs[n][1])} {c_name(n)}("
                    + (
                        ", ".join(f"{self.ctype(self.ty[p])} {c_name(p)}" for p in ps)
                        or "void"
                    )
                    + ")"
                )
                self.protos.append(sig + ";")
                self.rep["static functions"].append(c_name(n))
                self.defs.append(
                    "\n".join([sig + " {", *c_indent(self.stmt(rhs[2], ("ret",))), "}"])
                )
        finally:
            self.loops = saved

    def function(
        self, ast: Ast, sig: Value = None, result: Value = None
    ) -> tuple[str, list[CType], CType]:
        """-> (C source, parameter types, result type). sig, if given, is the
        list of parameter types as data, and result the result's (27);
        otherwise they are inferred."""
        types = (
            [self.sig_type(t, top=True) for t in to_list(sig)]
            if sig is not None
            else None
        )
        rtype = self.sig_type(result) if result is not None else None
        e = self.prep(ast)
        if not (isinstance(e, list) and e and e[0] is FN):
            raise OffshoreError(
                "offshore expects code for a function, (fn (x ...) body)"
            )
        if types is not None and len(types) != len(e[1]):
            raise OffshoreError(
                f"the signature has {len(types)} types for {len(e[1])} parameters"
            )
        env = {}
        for k, p in enumerate(e[1]):
            t = types[k] if types else TVar()
            if isinstance(t, tuple) and t[0] == "inout":
                self.inout.add(p)
                t = t[1]
            env[p] = t
            self.owner[p] = None  # the kernel's own: set! may assign them
        self.ty.update(env)
        rt = self.infer(e[2], env)
        if rtype is not None:
            tunify(rt, rtype, f"the result of {self.name}")
        params = [
            f"{self.ctype(env[p])} {'*' if p in self.inout else ''}{c_name(p)}"
            for p in e[1]
        ]
        self.proto = f"{self.ctype(rt)} {self.name}({', '.join(params) or 'void'})"
        body = self.stmt(e[2], ("ret",))
        parts = [d for d in self.decls.values() if d]
        if self.protos:
            parts.append("\n".join(self.protos))
        parts += [self.resync(d) for d in self.defs]
        parts.append(self.resync("\n".join([self.proto + " {", *c_indent(body), "}"])))
        ptypes: list[CType] = [
            ("inout", tres(env[p])) if p in self.inout else tres(env[p]) for p in e[1]
        ]
        return "\n\n".join(parts) + "\n", ptypes, tres(rt)


# ----------------------------------------------------------------- primitives
def install_prims(I: Interp) -> None:
    g = I.glob

    def p(name: str) -> Callable[[Prim], Prim]:
        def deco(f: Prim) -> Prim:
            g[S(name)] = f
            return f

        return deco

    def num(op: Callable[[tuple[Value, ...]], Value]) -> Prim:
        return lambda *xs: op(xs)

    # Integers are i64 and trap on overflow (24). Compiled code (--compile)
    # doesn't check: PyGen is frozen.
    def i64(r: Value, op: str) -> Value:
        if type(r) is int and not -I64 <= r < I64:
            raise LangError(f"integer overflow in {op}: {r} doesn't fit in 64 bits")
        return r

    g[S("+")] = lambda *xs: i64(sum(xs), "+")
    g[S("-")] = lambda a, b=None: i64(-a if b is None else a - b, "-")

    def mul(*xs: Value) -> Value:
        r = 1
        for x in xs:
            r *= x
        return i64(r, "*")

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
        or (
            type(a) == type(b)
            and not isinstance(a, (Pair, Closure, Code, Record, Vector, PMap))
            and a == b
        )
    )
    g[S("cons")] = Pair

    def equal(a: Value, b: Value) -> Value:
        """Structural equality (decision 10): atoms as eq?, pairs, records,
        vectors and maps by content. Never on functions or code."""
        if isinstance(a, Pair) and isinstance(b, Pair):
            while isinstance(a, Pair) and isinstance(b, Pair):
                if not equal(a.car, b.car):
                    return False
                a, b = a.cdr, b.cdr
            return equal(a, b)
        if isinstance(a, Record) and isinstance(b, Record):
            return (
                a.tag is b.tag
                and len(a.vals) == len(b.vals)
                and all(map(equal, a.vals, b.vals))
            )
        if isinstance(a, Vector) and isinstance(b, Vector):
            return len(a.items) == len(b.items) and all(map(equal, a.items, b.items))
        if isinstance(a, PMap) and isinstance(b, PMap):
            return a.size == b.size and all(
                b.has(k) and equal(x, b.get(k)) for k, x in a.entries()
            )
        if isinstance(a, (Closure, Code)) or callable(a):
            raise LangError("equal?: functions and code have no equality")
        return g[S("eq?")](a, b)

    g[S("equal?")] = equal
    g[S("apply")] = lambda f, args: I.apply(f, to_list(args))

    def car(x: Value) -> Value:
        if not isinstance(x, Pair):
            raise LangError("car of " + show(x))
        return x.car

    def cdr(x: Value) -> Value:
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

    # Strings are immutable UTF-8 bytes (24): lengths and indices count
    # bytes, and string-ref returns one, an integer. (Python strings stand in;
    # for ASCII, which isascii() tells in O(1), bytes and characters agree.)
    def utf8(s: Value) -> str | bytes:
        if not isinstance(s, str):
            raise LangError("not a string: " + show(s))
        return s if s.isascii() else s.encode()

    def _string_ref(s: Value, i: Value) -> int:
        b = utf8(s)
        if not (type(i) is int and 0 <= i < len(b)):
            raise LangError(
                f"string-ref: index {show(i)} out of range for length {len(b)}"
            )
        return ord(b[i]) if isinstance(b, str) else b[i]

    def _substring(s: Value, a: Value, z: Value) -> str:
        b = utf8(s)
        if not (type(a) is int and type(z) is int and 0 <= a <= z <= len(b)):
            raise LangError(
                f"substring: {show(a)}..{show(z)} out of range for length {len(b)}"
            )
        if isinstance(b, str):
            return b[a:z]
        try:
            return b[a:z].decode()
        except UnicodeDecodeError:
            raise LangError(f"substring: {a}..{z} splits a UTF-8 character") from None

    def _bytes_string(*bs: Value) -> str:
        if not all(type(x) is int and 0 <= x < 256 for x in bs):
            raise LangError(
                "bytes->string: expected bytes (0..255), got " + " ".join(map(show, bs))
            )
        try:
            return bytes(bs).decode()
        except UnicodeDecodeError:
            raise LangError(
                "bytes->string: not UTF-8: " + " ".join(map(show, bs))
            ) from None

    g[S("string-length")] = lambda s: len(utf8(s))
    g[S("string-ref")] = _string_ref
    g[S("string-append")] = lambda *xs: "".join(xs)
    g[S("substring")] = _substring
    g[S("string")] = _bytes_string  # (string #\a #\b) -> "ab"
    g[S("string->symbol")] = S
    g[S("symbol->string")] = lambda x: x.name

    # ---- let(rec)-insertion without effects (Kiselyov & Yallop; MetaOCaml N111)
    @p("genlet")
    def _genlet(c: Value, locus: Value = None) -> Code:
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
            ast = a.settle(
                c.ast, lambda r, placed: r.var in a.cand or bool(r.fv & placed)
            )
            c = a.code(ast)
        # Identical code for the same locus shares one binding (common
        # subexpression elimination): its name comes from its content, so
        # the same request gets the same name, and bindings with the same
        # name are merged as code is combined. Generated variables are
        # unique, so equal ASTs mean the same binders, hence the same value:
        # genlet already assumes the expression is pure when it moves it.
        key = ("let", content_key(c.ast), locus.n if locus else None)
        t = I.content_name(S("t"), key, "genlet " + clip(show(c), 60))
        deps = set(c.fv) | {r.var for r in c.vb}
        vb = VB("let", t, c.ast, frozenset(deps), locus)
        acc = Acc()
        acc.add_vb(c.vb)
        acc.add_vb([vb])
        return acc.code(vb.var)

    @p("with-locus")
    def _with_locus(f: Value) -> Code:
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
    def _mkgenlet(locus: Value) -> Callable[[Value, Value], Code]:
        """(mkgenlet l) -> g. (g gen key) is code for the function that
        (gen key) generates, bound in the letrec made by l's with-locus-rec.
        The same key (compared structurally) gives the same function, so
        recursive and mutually recursive calls tie the knot instead of
        generating forever."""
        if not isinstance(locus, Locus) or not locus.rec:
            raise LangError("mkgenlet: the locus must come from with-locus-rec")

        def g(gen: Value, key: Value) -> Code:
            # The request travels up inside the code, like a genlet binding;
            # its name comes from the key, so asking again for the same key
            # gives the same function.
            name = (
                key.name
                if isinstance(key, Sym)
                else f"f{show(key)}"
                if isinstance(key, int)
                else "f"
            )
            var = I.content_name(
                S(name),
                ("rec", content_key(key), locus.n),
                "genletrec for key " + show(key),
            )
            vb = VB("rec", var, None, frozenset(), locus, gen, key)
            return Code(var, (), [vb])

        return g

    @p("with-locus-rec")
    def _with_locus_rec(f: Value) -> Code:
        """(with-locus-rec (fn (l) ...)) -> the code f returns, inside one
        letrec binding every function requested through (mkgenlet l). The
        generators run here, each once, until no new keys appear."""
        l = Locus(rec=True)
        c = I.apply(f, [l])
        if not isinstance(c, Code):
            raise LangError("with-locus-rec: body must return code, got " + show(c))
        acc = Acc()
        acc.add_code(c)
        fns: dict[
            GSym, tuple[int, Code]
        ] = {}  # var -> (when first requested, the code its generator made)
        while True:  # generating one function may request more
            first: dict[GSym, tuple[int, VB]] = {}
            for r in acc.vb:
                if r.kind == "rec" and r.locus is l and r.var not in fns:
                    first[r.var] = min(first.get(r.var, (r.n,))[0], r.n), r
            if not first:
                break
            for n, r in sorted(first.values(), key=lambda x: x[0]):
                rhs = I.apply(r.gen, [r.key])
                if not isinstance(rhs, Code):
                    raise LangError(
                        "genletrec generator must return code, got " + show(rhs)
                    )
                fns[r.var] = n, rhs
                acc.add_code(rhs)
        made = {v: rhs for v, (_, rhs) in sorted(fns.items(), key=lambda x: x[1][0])}
        names = set(made)
        rest = [r for r in acc.vb if r.var not in names]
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
        if not made:
            return out.code(c.ast)
        return out.code([LETREC, [[v, rhs.ast] for v, rhs in made.items()], c.ast])

    @p("scope-check")
    def _scope_check(mode: Value) -> Sym:
        """(scope-check 'eager | 'off) -> the previous mode"""
        if not isinstance(mode, Sym) or mode.name not in ("eager", "off"):
            raise LangError("scope-check: expected 'eager or 'off")
        old, I.scope_mode = I.scope_mode, mode.name
        return S(old)

    @p("show")
    def _show(v: Value) -> str:
        if isinstance(v, Code):
            I.check_scope(v, "show")
        return show(v)

    @p("print")
    def _print(*xs: Value) -> None:
        if I.quiet:
            return
        for x in xs:
            if isinstance(x, Code):
                I.check_scope(x, "print")
        print(*[x if isinstance(x, str) else show(x) for x in xs], file=I.out)

    @p("error")
    def _error(*xs: Value) -> NoReturn:
        raise LangError(" ".join(x if isinstance(x, str) else show(x) for x in xs))

    @p("lift")
    def _lift(v: Value) -> Code:
        return Code(lift_value(v))

    # ---- computed binders: a parameter list whose length (and name hints)
    # are stage-0 data, and a call with a computed number of arguments.
    def computed_binders(
        names: list[Sym], src: str, f: Value
    ) -> tuple[list[GSym], Acc, Ast]:
        """Bind fresh variables named after names (hints only), pass their
        code to f, and settle the bindings that need them around its body.
        Returns the variables, an Acc for the result, and the body's AST."""
        qs = [I.fresh(x, src) for x in names]
        sc = I.in_scope.local
        sc.extend(qs)
        try:
            c = I.apply(f, [from_list([Code(q, {q}) for q in qs])])
            if not isinstance(c, Code):
                raise LangError(
                    src.split()[0] + ": body must return code, got " + show(c)
                )
            I.check_scope(c, src)
        finally:
            del sc[len(sc) - len(qs) :]
        acc = Acc()
        acc.add_code(c)
        bound = set(qs)
        ast = acc.settle(c.ast, lambda b, placed: bool(b.fv & (bound | placed)))
        acc.fv -= bound
        return qs, acc, ast

    def hint(x: Value, who: str) -> Sym:
        if isinstance(x, str):
            return S(x)
        if not isinstance(x, Sym):
            raise LangError(who + ": expected a name, got " + show(x))
        return x

    # ---- syntax closures: what a splice receives (23)
    def syntax(s: Value, who: str) -> Syntax:
        if not isinstance(s, Syntax):
            raise LangError(
                f"{who}: expected a splice argument (syntax), got {show(s)}"
            )
        return s

    @p("syntax?")
    def _syntaxp(s: Value) -> bool:
        return isinstance(s, Syntax)

    @p("syntax->datum")
    def _syntax_datum(s: Value) -> Value:
        """(syntax->datum s) -> the source of splice argument s, as data"""
        return datum(syntax(s, "syntax->datum").datum)

    @p("syntax-parts")
    def _syntax_parts(s: Value) -> Value:
        """(syntax-parts s) -> the elements of list form s, as syntax closures
        in the same scope"""
        s = syntax(s, "syntax-parts")
        if not isinstance(s.datum, list):
            raise LangError("syntax-parts: not a list form: " + flat(s.datum))
        return from_list([Syntax(x, s.env, s.n, s.module) for x in s.datum])

    @p("code-of")
    def _code_of(s: Value, binds: Value = None) -> Code:
        """(code-of s [binds]) -> code for splice argument s, built in its own
        scope; binds, a list of (name . `var), adds the binders the expansion
        supplies"""
        return I.code_of(syntax(s, "code-of"), to_list(binds))

    @p("code-of-body")
    def _code_of_body(ss: Value, binds: Value = None) -> Code:
        """(code-of-body (list s ...) [binds]) -> code for a body of forms,
        (do s ...) if there is more than one; all from the same scope"""
        ss = [syntax(x, "code-of-body") for x in to_list(ss)]
        if not ss:
            raise LangError("code-of-body: no forms")
        if len(ss) == 1:
            return I.code_of(ss[0], to_list(binds))
        s0 = ss[0]
        if any(x.env is not s0.env or x.n != s0.n for x in ss):
            raise LangError("code-of-body: the forms come from different scopes")
        body = at(s0.datum, [DO, *[x.datum for x in ss]])
        return I.code_of(Syntax(body, s0.env, s0.n, s0.module), to_list(binds))

    @p("gen-cond")
    def _gen_cond(clauses: Value) -> Code:
        """(gen-cond (list (cons `test `body) ... [(cons 'else `body)])) ->
        code for (cond (test body) ...): a cond with a computed number of
        clauses"""
        acc, parts = Acc(), []
        for c in to_list(clauses):
            if not isinstance(c, Pair) or not isinstance(c.cdr, Code):
                raise LangError(
                    "gen-cond: a clause must be (test . code), got " + show(c)
                )
            if c.car is ELSE:
                test = ELSE
            elif isinstance(c.car, Code):
                acc.add_code(c.car)
                test = c.car.ast
            else:
                raise LangError(
                    "gen-cond: a test must be code or 'else, got " + show(c.car)
                )
            acc.add_code(c.cdr)
            parts.append([test, c.cdr.ast])
        return acc.code([COND, *parts])

    # ---- records, vectors and maps (24). record, variant, match and derive-*
    # are splices in prelude.eb; these are what they generate calls to.
    @p("make-record")
    def _make_record(tag: Value, *vals: Value) -> Record:
        """(make-record 'tag v ...) -> a record"""
        if not isinstance(tag, Sym):
            raise LangError("make-record: the tag must be a symbol, got " + show(tag))
        return Record(tag, vals)

    @p("record?")
    def _recordp(v: Value) -> bool:
        return isinstance(v, Record)

    @p("record-of?")
    def _record_of(v: Value, tag: Value) -> bool:
        """(record-of? v 'tag) -> is v a record of type tag?"""
        return isinstance(v, Record) and v.tag is tag

    @p("record-tag")
    def _record_tag(r: Value) -> Sym:
        if not isinstance(r, Record):
            raise LangError("record-tag: not a record: " + show(r))
        return r.tag

    @p("record-get")
    def _record_get(r: Value, tag: Value, i: Value) -> Value:
        """(record-get r 'tag i) -> field i of r, which must be a tag"""
        if not (isinstance(r, Record) and r.tag is tag):
            raise LangError(f"expected a {tag.name}, got {show(r)}")
        return r.vals[i]

    @p("record-in?")
    def _record_in(v: Value, tags: Value) -> bool:
        """(record-in? v '(tag ...)) -> is v a record of one of these types?"""
        return isinstance(v, Record) and any(v.tag is t for t in to_list(tags))

    @p("symbol-append")
    def _symbol_append(*xs: Value) -> Sym:
        """(symbol-append 'a "-" 'b) -> a-b"""
        return S("".join(x.name if isinstance(x, Sym) else x for x in xs))

    @p("vector")
    def _vector(*xs: Value) -> Vector:
        return Vector(xs)

    @p("vector?")
    def _vectorp(v: Value) -> bool:
        return isinstance(v, Vector)

    def vec(v: Value, who: str) -> tuple[Value, ...]:
        if not isinstance(v, Vector):
            raise LangError(f"{who}: not a vector: {show(v)}")
        return v.items

    @p("vector-length")
    def _vector_length(v: Value) -> int:
        return len(vec(v, "vector-length"))

    @p("vector-ref")
    def _vector_ref(v: Value, i: Value) -> Value:
        items = vec(v, "vector-ref")
        if not (isinstance(i, int) and 0 <= i < len(items)):
            raise LangError(
                f"vector-ref: index {show(i)} out of range for length {len(items)}"
            )
        return items[i]

    @p("vector-set")
    def _vector_set(v: Value, i: Value, x: Value) -> Vector:
        """(vector-set v i x) -> a new vector, with x at i"""
        items = list(vec(v, "vector-set"))
        if not (isinstance(i, int) and 0 <= i < len(items)):
            raise LangError(
                f"vector-set: index {show(i)} out of range for length {len(items)}"
            )
        items[i] = x
        return Vector(items)

    @p("vector->list")
    def _vector_list(v: Value) -> Value:
        return from_list(list(vec(v, "vector->list")))

    @p("list->vector")
    def _list_vector(xs: Value) -> Vector:
        return Vector(to_list(xs))

    def map_key(k: Value, who: str) -> MapKey:
        if not (k is None or isinstance(k, (bool, int, float, str, Sym))):
            raise LangError(
                f"{who}: a key must be an atom (number, string, symbol), got {show(k)}"
            )
        return (type(k), k)

    def pmap(m: Value, who: str) -> PMap:
        if not isinstance(m, PMap):
            raise LangError(f"{who}: not a map: {show(m)}")
        return m

    g[S("empty-map")] = PMap(HNode(0, ()), 0)

    @p("map?")
    def _mapp(v: Value) -> bool:
        return isinstance(v, PMap)

    @p("map-set")
    def _map_set(m: Value, k: Value, v: Value) -> PMap:
        """(map-set m k v) -> a new map, with k bound to v"""
        return pmap(m, "map-set").set(map_key(k, "map-set"), v)

    @p("map-get")
    def _map_get(m: Value, k: Value, default: Value = None) -> Value:
        """(map-get m k [default]) -> k's value, or default (nil)"""
        return pmap(m, "map-get").get(map_key(k, "map-get"), default)

    @p("map-has?")
    def _map_has(m: Value, k: Value) -> bool:
        return pmap(m, "map-has?").has(map_key(k, "map-has?"))

    @p("map-remove")
    def _map_remove(m: Value, k: Value) -> PMap:
        return pmap(m, "map-remove").remove(map_key(k, "map-remove"))

    @p("map-size")
    def _map_size(m: Value) -> int:
        return pmap(m, "map-size").size

    @p("map-keys")
    def _map_keys(m: Value) -> Value:
        """(map-keys m) -> the keys, in content-hash order"""
        pmap(m, "map-keys")
        return from_list([k for k, _ in map_items(m)])

    # ---- generating definitions and n-ary forms (24)
    def gen_seq(head: Sym, codes: list[Value], who: str) -> Code:
        acc = Acc()
        for c in codes:
            if not isinstance(c, Code):
                raise LangError(f"{who} expects code, got {show(c)}")
            acc.add_code(c)
        return acc.code([head, *[c.ast for c in codes]])

    @p("gen-do")
    def _gen_do(codes: Value) -> Value:
        """(gen-do (list `a `b ...)) -> code for (do a b ...)"""
        cs = to_list(codes)
        if not cs:
            raise LangError("gen-do: no code")
        return cs[0] if len(cs) == 1 else gen_seq(DO, cs, "gen-do")

    @p("gen-and")
    def _gen_and(codes: Value) -> Value:
        """(gen-and (list `a ...)) -> code for (and a ...)"""
        cs = to_list(codes)
        return cs[0] if len(cs) == 1 else gen_seq(AND, cs, "gen-and")

    @p("gen-or")
    def _gen_or(codes: Value) -> Value:
        """(gen-or (list `a ...)) -> code for (or a ...)"""
        cs = to_list(codes)
        return cs[0] if len(cs) == 1 else gen_seq(OR, cs, "gen-or")

    def gen_definition(head: Sym, name: Value, c: Value, who: str) -> Code:
        if not isinstance(name, Sym) or isinstance(name, GSym) or name in CORE_KEYWORDS:
            raise LangError(f"{who}: the name must be a symbol, got {show(name)}")
        if not isinstance(c, Code):
            raise LangError(f"{who} expects code, got {show(c)}")
        acc = Acc()
        acc.add_code(c)
        return acc.code([head, name, c.ast])

    @p("gen-def")
    def _gen_def(name: Value, c: Value) -> Code:
        """(gen-def 'name `e) -> code for (def name e): a definition, which a
        top-level splice call or ~ may return"""
        return gen_definition(DEF, name, c, "gen-def")

    @p("gen-def~")
    def _gen_def_splice(name: Value, c: Value) -> Code:
        """(gen-def~ 'name `e) -> code for (def~ name e): a stage -1 value"""
        return gen_definition(DEF_SPLICE, name, c, "gen-def~")

    @p("gen-global")
    def _gen_global(name: Value) -> Code:
        """(gen-global 'name) -> code for a name computed from data (derive-eq
        calls point-eq? for a point field): only a stage-0 definition of the
        module that called the splice, never an import, a primitive or an
        effect (26)"""
        if not isinstance(name, Sym) or isinstance(name, GSym) or name in CORE_KEYWORDS:
            raise LangError("gen-global: expected a name, got " + show(name))
        own = I.ctx.own.get(name) if I.ctx is not None else None
        if own is not None and own[0] == 0:
            return Code(own[1])
        return Code(GlobalRef(name))  # maybe defined by the same splice: see top_forms

    @p("declared")
    def _declared(name: Value) -> Value:
        """(declared 'name) -> name's stage -1 value: the descriptor that
        record or variant bound it to"""
        q = I.ctx.scope[-1].get(name) if I.ctx is not None else None
        if (
            q not in I.glob
        ):  # only stage -1 definitions: no lookup of a binding by name (26)
            raise LangError(f"{show(name)} is not declared")
        return I.glob[q]

    @p("module-instances")
    def _module_instances() -> Value:
        """(module-instances) -> ((file phase) ...): the modules imported so
        far, one instance per phase each is used at"""
        return from_list(
            [from_list([os.path.basename(p), ph]) for p, ph in sorted(I.instances)]
        )

    @p("gen-fn")
    def _gen_fn(spec: Value, f: Value) -> Code:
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
    def _gen_let(name: Value, rhs: Value, f: Value) -> Code:
        """(gen-let 'name `rhs f) -> code for (let q rhs body), body = (f `q).
        `(let x ...) fixes the binder's name when the bracket is written;
        here the name is data, and like gen-fn's only a hint: q is fresh."""
        if not isinstance(rhs, Code):
            raise LangError(
                "gen-let expects code for the bound expression, got " + show(rhs)
            )
        x = hint(name, "gen-let")
        (q,), acc, ast = computed_binders(
            [x], "gen-let " + x.name, lambda xs: I.apply(f, [car(xs)])
        )
        acc.add_code(rhs)
        return acc.code([LET, q, rhs.ast, ast])

    @p("gen-app")
    def _gen_app(f: Value, args: Value) -> Code:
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
    def const_of(c: Code) -> tuple[bool, Value]:
        a = c.ast
        if a is None or isinstance(a, (bool, int, float, str)):
            return True, a
        if isinstance(a, list) and len(a) == 2 and a[0] is QUOTE:
            return True, datum(a[1])
        if isinstance(a, Const):
            return True, a.v
        return False, None

    @p("index-proof")
    def _index_proof(i: Value, a: Value) -> Proof:
        """(index-proof i a) -> a proof that code i is an index in bounds for
        code a. Privileged: only the standard library, whose loop guarantees
        it, may make one (28)."""
        if not (isinstance(i, Code) and isinstance(a, Code)):
            raise LangError("index-proof expects code for an index and a vector")
        return Proof(i, a)

    @p("proof?")
    def _proofp(x: Value) -> bool:
        return isinstance(x, Proof)

    @p("proof-index")
    def _proof_index(p: Value) -> Code:
        """(proof-index p) -> the code for the index p is about"""
        if not isinstance(p, Proof):
            raise LangError("proof-index expects a proof, got " + show(p))
        return p.i

    @p("proof-for?")
    def _proof_for(p: Value, a: Value) -> bool:
        """(proof-for? p a) -> is p a proof about vector code a, the same
        variable? (a proof about one vector says nothing about another)"""
        return (
            isinstance(p, Proof)
            and isinstance(a, Code)
            and isinstance(a.ast, GSym)
            and p.a.ast is a.ast
        )

    @p("unchecked-ref")
    def _unchecked_ref(v: Value, i: Value) -> Value:
        """(unchecked-ref v i): vector-ref that C emits without a bounds
        check. Privileged (28). Here, at stage 0, it is still checked."""
        return g[S("vector-ref")](v, i)

    @p("code-const?")
    def _code_constp(c: Value) -> bool:
        """(code-const? c) -> is c a literal or lifted constant?"""
        if not isinstance(c, Code):
            raise LangError("code-const? expects code, got " + show(c))
        return const_of(c)[0]

    @p("code-value")
    def _code_value(c: Value) -> Value:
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
    def _codep(v: Value) -> bool:
        return isinstance(v, Code)

    @p("try")
    def _try(thunk: Value) -> Pair:
        """(try thunk) -> (#t . result) or (#f . error-message)"""
        try:
            return Pair(True, I.apply(thunk, []))
        except (LangError, StageError) as ex:
            return Pair(False, f"{type(ex).__name__}: {ex}")
        except Exception as ex:  # noqa: BLE001  (from compiled code or a primitive)
            return Pair(False, f"LangError: {host_error(ex)}")

    @p("check")
    def _check(src: Value) -> Value:
        """(check "source") -> list of level-check errors (nil if it passes)"""
        gtypes = dict(getattr(I, "gtypes", {})) or {name: UNK for name in g}
        ctx = I.ctx or I.program or I.program_ctx(os.path.join(I.file_dir, "check"))
        ctx = ctx.child()  # sees the module's names and splices, defines nothing in it
        return from_list(
            Checker(gtypes).check_forms(
                I.expand_forms(parse(tokenize(src), "check"), ctx)
            )
        )

    @p("compiling?")
    def _compilingp() -> bool:
        """(compiling?) -> was msp started with --compile?"""
        return I.compile_mode

    @p("time-per-call")
    def _time_per_call(thunk: Value) -> str:
        """(time-per-call thunk) -> wall-clock time of one call, as a string.
        Calls thunk in batches until a batch takes 0.1s; best of 3. How many
        calls that is depends on the clock, so afterwards the counters for
        generated names and serials stand where one call left them: what
        follows doesn't depend on the clock (32)."""
        n = 1
        I.apply(thunk, [])
        after = I.gensym_n, SERIAL.n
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
        I.gensym_n, SERIAL.n = after
        us = best / n * 1e6
        return f"{us:.3g} µs" if us < 1000 else f"{us / 1000:.3g} ms"

    # ---- offshoring: generated code as C (see CGen)
    @p("offshore")
    def _offshore(name: Value, c: Value) -> str:
        """(offshore 'name code) -> C source for code, a (fn (x ...) body),
        as a C function called name. Types are inferred. The source needs
        c-prelude before it (c-load and c-time add it)."""
        if not isinstance(c, Code):
            raise LangError("offshore expects code, got " + show(c))
        I.check_scope(c, "offshore")
        if c.fv:
            raise OffshoreError(
                "offshore needs closed code; free: " + ", ".join(v.name for v in c.fv)
            )
        ast = closed_ast(c)
        check_core(ast, kernel=True)
        gen = CGen(I, name)
        src, args, res = gen.function(canonical(ast)[0])
        I.c_sigs[gen.name] = (args, res)
        return src

    def with_globals(ast: Ast, kname: Sym) -> Ast:
        """ast, a (fn ...), with the module-level functions it reaches
        bound around its body: a kernel's C carries its own copies, as static
        functions named after the kernel (27)."""
        found: dict[Sym, Ast] = {}

        def walk(a: Ast) -> None:
            if (
                isinstance(a, Sym)
                and a in I.fn_asts
                and I.glob.get(a) is not I.orig.get(a)
            ):
                if a not in found:
                    found[a] = None
                    found[a] = I.fn_asts[a]
                    walk(found[a])
            elif isinstance(a, list) and a and a[0] is not QUOTE:
                for x in a:
                    walk(x)

        walk(ast)
        if not found:
            return ast
        names = {g: hidden(f"{c_name(kname)}__{c_name(g)}") for g in found}

        def sub(a: Ast) -> Ast:
            if isinstance(a, Sym):
                return names.get(a, a)
            if isinstance(a, list) and a and a[0] is not QUOTE:
                return at(a, [sub(x) for x in a])
            return a

        return [
            FN,
            ast[1],
            [LETREC, [[names[g], sub(f)] for g, f in found.items()], sub(ast[2])],
        ]

    @p("kernel")
    def _kernel(name: Value, sig: Value, result: Value, c: Value) -> Record:
        """(kernel 'name '(type ...) 'type code) -> a c-kernel record: (fn (x
        ...) body) as an exported C function with these parameter and result
        types (i64 bool str (slice t) (struct name fields), and (inout t) for
        a parameter), its C source and header, and a memory report (27).
        Everything inside is inferred."""
        if not isinstance(c, Code):
            raise LangError("kernel expects code, got " + show(c))
        I.check_scope(c, "kernel")
        if c.fv:
            raise OffshoreError(
                "kernel needs closed code; free: " + ", ".join(v.name for v in c.fv)
            )
        ast = closed_ast(c)
        check_core(ast, kernel=True)
        gen = CGen(I, name, lines=True)
        src, _, _ = gen.function(canonical(with_globals(ast, name))[0], sig, result)
        header = (
            "\n\n".join([*(d for d in gen.decls.values() if d), gen.proto + ";"]) + "\n"
        )
        r = gen.rep
        report = from_list(
            [
                Pair(S("heap"), 0),
                Pair(
                    S("loops"),
                    from_list(
                        [from_list([S(lbl), *map(S, ts)]) for lbl, ts in r["loops"]]
                    ),
                ),
                Pair(S("while-loops"), r["while loops"]),
                Pair(
                    S("static-functions"),
                    from_list([S(f) for f in r["static functions"]]),
                ),
                Pair(S("structs-built"), r["structs built"]),
                Pair(S("bounds-checks"), r["bounds checks"]),
                Pair(S("unchecked"), r["unchecked"]),
                Pair(S("string-constants"), r["string constants"]),
            ]
        )
        return Record(S("c-kernel"), (S(gen.name), src, header, sig, result, report))

    class MspStr(ctypes.Structure):
        _fields_ = [("p", ctypes.c_char_p), ("n", ctypes.c_long)]

    ctypes_of = {
        "long": ctypes.c_long,
        "bool": ctypes.c_bool,
        "char": ctypes.c_char,
        "str": MspStr,
        "int": ctypes.c_int,
        "cstr": ctypes.c_char_p,
    }  # the last two for hand-written C
    g[S("c-prelude")] = C_PRELUDE

    def c_build(src: str, shared: bool) -> str:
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
            r = subprocess.run(
                [
                    "cc",
                    "-O2",
                    "-std=c11",
                    "-D_POSIX_C_SOURCE=199309L",
                    "-Wall",
                    *flags,
                    "-o",
                    out,
                    path,
                ],
                check=False,
                capture_output=True,
                text=True,
            )
            if r.returncode != 0:
                raise LangError("C compiler failed:\n" + r.stderr.strip())
        return out

    class KStr(ctypes.Structure):  # msp_str, read back by its length
        _fields_ = [("p", ctypes.c_void_p), ("n", ctypes.c_long)]

    ktypes: dict[str, Any] = {}

    def kctype(t: Value) -> Any:
        """The ctypes type for a kernel type given as data (27)."""
        if t is S("i64"):
            return ctypes.c_long
        if t is S("bool"):
            return ctypes.c_bool
        if t is S("str"):
            return KStr
        if t is S("i32"):
            return ctypes.c_int
        if t is S("cstr"):
            return ctypes.c_char_p
        key = flat(t)
        if key not in ktypes:
            if t.car is S("slice"):
                ktypes[key] = type(
                    "Slice",
                    (ctypes.Structure,),
                    {
                        "_fields_": [
                            ("p", ctypes.POINTER(kctype(t.cdr.car))),
                            ("n", ctypes.c_long),
                        ]
                    },
                )
            elif t.car is S("struct"):
                fs = [
                    (c_name(f.car), kctype(f.cdr.car)) for f in to_list(t.cdr.cdr.car)
                ]
                ktypes[key] = type(
                    c_name(t.cdr.car), (ctypes.Structure,), {"_fields_": fs}
                )
            else:
                raise LangError(f"c-load: not a kernel type: {show(t)}")
        return ktypes[key]

    def to_c(x: Value, t: Value, keep: list[Any]) -> Any:
        if t is S("cstr"):
            b = x.encode()
            keep.append(b)
            return b
        if t is S("str"):
            b = ctypes.create_string_buffer(
                x.encode() if isinstance(x, str) else bytes(x)
            )
            keep.append(b)
            return KStr(ctypes.cast(b, ctypes.c_void_p), len(b) - 1)
        if isinstance(t, Pair) and t.car is S("slice"):
            et = t.cdr.car
            items = vec(x, "a slice argument")
            arr = (kctype(et) * len(items))(*[to_c(v, et, keep) for v in items])
            keep.append(arr)
            return kctype(t)(ctypes.cast(arr, ctypes.POINTER(kctype(et))), len(items))
        if isinstance(t, Pair) and t.car is S("struct"):
            if not (isinstance(x, Record) and x.tag is t.cdr.car):
                raise LangError(f"expected a {t.cdr.car.name} record, got {show(x)}")
            fs = to_list(t.cdr.cdr.car)
            return kctype(t)(*[to_c(v, f.cdr.car, keep) for v, f in zip(x.vals, fs)])
        return x

    def from_c(v: Any, t: Value) -> Value:
        if t is S("cstr"):
            return v.decode() if v is not None else None
        if t is S("str"):
            return ctypes.string_at(v.p, v.n).decode()
        if isinstance(t, Pair) and t.car is S("slice"):
            return Vector(from_c(v.p[i], t.cdr.car) for i in range(v.n))
        if isinstance(t, Pair) and t.car is S("struct"):
            fs = to_list(t.cdr.cdr.car)
            return Record(
                t.cdr.car,
                tuple(from_c(getattr(v, c_name(f.car)), f.cdr.car) for f in fs),
            )
        return bool(v) if t is S("bool") else v

    def structs_in(t: Value, out: dict[Sym, Value]) -> dict[Sym, Value]:
        if isinstance(t, Pair) and t.car is S("struct"):
            out[t.cdr.car] = t
            for f in to_list(t.cdr.cdr.car):
                structs_in(f.cdr.car, out)
        elif isinstance(t, Pair):
            structs_in(t.cdr.car, out)
        return out

    def load_kernel(k: Record) -> Prim:
        """(c-load kernel) -> a function calling it in C. A struct goes in
        as a record and comes back as one; an inout argument's new value is
        returned after the result: (result new ...)."""
        name, src, _, sig, res, _ = k.vals
        sig = to_list(sig)
        structs: dict[Sym, Value] = {}
        for t in sig:
            structs_in(t, structs)
        path = c_build(src, True)
        if path not in I.c_libs:
            I.c_libs[path] = ctypes.CDLL(path)
        f = getattr(I.c_libs[path], name.name)
        inout = [isinstance(t, Pair) and t.car is S("inout") for t in sig]
        base = [t.cdr.car if io else t for t, io in zip(sig, inout)]
        f.argtypes = [
            ctypes.POINTER(kctype(t)) if io else kctype(t) for t, io in zip(base, inout)
        ]
        f.restype = kctype(res)

        def call(*xs: Value) -> Value:
            if len(xs) != len(sig):
                raise LangError(f"arity: {name.name} wants {len(sig)} got {len(xs)}")
            keep: list[Any] = []
            cs: list[Any] = []
            cells: list[tuple[Any, Value]] = []
            for x, t, io in zip(xs, base, inout):
                c = to_c(x, t, keep)
                if io:
                    cells.append((c, t))
                    c = ctypes.pointer(c)
                cs.append(c)
            r = from_c(f(*cs), res)
            return from_list([r, *(from_c(c, t) for c, t in cells)]) if cells else r

        return call

    @p("c-load")
    def _c_load(src: Value, name: Value = None, *sig: Value) -> Prim:
        """(c-load src 'name) -> a function calling the C function name in
        src, compiled with cc -O2. Its types come from offshore, or are given:
        (c-load src 'name '(long str) 'bool). (c-load kernel) loads a kernel."""
        if isinstance(src, Record) and src.tag is S("c-kernel"):
            return load_kernel(src)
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

        def call(*xs: Value) -> Value:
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
    def _c_time(src: Value, setup: Value, call: Value) -> Pair:
        """(c-time src setup call) -> (result . time per call). Builds a
        program from src, the declarations in setup (make inputs volatile, so
        the C compiler can't specialise on them) and a main that runs the C
        expression call in a loop until it takes 0.1s; best of 3."""
        prog = (
            src
            + "\n#include <stdio.h>\n#include <time.h>\n"
            + setup
            + C_TIMER.replace("CALL", call)
        )
        r = subprocess.run(
            [c_build(prog, False)], capture_output=True, text=True, check=True
        )
        result, secs = r.stdout.split()
        ns = float(secs) * 1e9
        t = (
            f"{ns:.3g} ns"
            if ns < 1000
            else f"{ns / 1000:.3g} µs"
            if ns < 1e6
            else f"{ns / 1e6:.3g} ms"
        )
        return Pair(int(result), t)

    @p("read-file")
    def _read_file(path: Value) -> str:
        """(read-file path) -> the file's text; relative to the file being run"""
        with open(os.path.join(I.file_dir, path)) as f:
            return f.read()

    @p("steps")
    def _steps(thunk: Value) -> Pair:
        """(steps thunk) -> (result . number-of-evaluator-steps)"""
        before = I.steps
        r = I.apply(thunk, [])
        return Pair(r, I.steps - before)

    @p("allocs")
    def _allocs(thunk: Value) -> Value:
        """(allocs thunk) -> (result pairs closures code-values): what one call
        allocates. Pairs and closures are the object program's heap; msp's own
        environments are Python dicts and don't count. Closures made by code
        compiled with --compile are Python functions and don't count either."""
        made: dict[type[Pair | Closure | Code], int] = {Pair: 0, Closure: 0, Code: 0}
        inits: dict[type[Pair | Closure | Code], Callable[..., None]] = {
            cls: cls.__init__ for cls in made
        }

        def counting(cls: type[Pair | Closure | Code]) -> Callable[..., None]:
            orig = inits[cls]

            def init(self: object, *a: Any, **k: Any) -> None:
                made[cls] += 1
                orig(self, *a, **k)

            return init

        for cls in made:
            cls.__init__ = counting(cls)  # type: ignore[method-assign]
        try:
            r = I.apply(thunk, [])
        finally:
            for cls, init in inits.items():
                cls.__init__ = init  # type: ignore[method-assign]
        return from_list([r, made[Pair], made[Closure], made[Code]])

    @p("live-peak")
    def _live_peak(thunk: Value) -> Value:
        """(live-peak thunk) -> (result allocated peak): the most pairs,
        closures and code values alive at once during one call, freed as
        soon as nothing refers to them: what an ideal collector would hold.
        Python's cycle collector is off meanwhile, so this is an upper bound."""
        st = {"live": 0, "peak": 0, "made": 0}
        saved = {cls: cls.__init__ for cls in TRACKED}

        def counting(orig: Callable[..., None]) -> Callable[..., None]:
            def init(self: object, *a: Any, **k: Any) -> None:
                st["made"] += 1
                st["live"] += 1
                st["peak"] = max(st["peak"], st["live"])
                orig(self, *a, **k)

            return init

        def dead(self: object) -> None:
            st["live"] -= 1

        gc.collect()
        gc.disable()
        for cls, init in saved.items():
            cls.__init__ = counting(init)  # type: ignore[method-assign]
            cls.__del__ = dead  # type: ignore[union-attr]
        try:
            r = I.apply(thunk, [])
        finally:
            for cls, init in saved.items():
                cls.__init__ = init  # type: ignore[method-assign]
                del cls.__del__  # type: ignore[union-attr]
            gc.enable()
        return from_list([r, st["made"], st["peak"]])

    @p("heap-objects")
    def _heap_objects(v: Value) -> int:
        """(heap-objects v) -> how many objects of the stage-0 heap v reaches
        (pairs, closures, code values, maps and their nodes, as 21's tools
        count them): what copying v out of an arena would copy (34)."""
        return len(region_reach(v, None))

    @p("regions")
    def _regions(thunk: Value, threshold: Value, doubling: Value) -> Value:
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
        stack: list[list[object]] = [[]]
        surv = [0]
        st = {"made": 0, "total": 0, "peak": 0, "copied": 0, "colls": 0}
        dropped: list[object] = []
        saved = {cls: cls.__init__ for cls in TRACKED}

        def counting(orig: Callable[..., None]) -> Callable[..., None]:
            def init(self: object, *a: Any, **k: Any) -> None:
                orig(self, *a, **k)
                st["made"] += 1
                st["total"] += 1
                st["peak"] = max(st["peak"], st["total"])
                stack[-1].append(self)

            return init

        apply = I.apply

        def region_apply(f: Value, args: list[Value]) -> Value:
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
            cls.__init__ = counting(init)  # type: ignore[method-assign]
        I.apply = region_apply  # type: ignore[method-assign]  # an instance attribute, over the method
        try:
            r = region_apply(thunk, [])
        finally:
            del I.apply
            for cls, init in saved.items():
                cls.__init__ = init  # type: ignore[method-assign]
        gone = {id(o) for o in dropped}  # `dropped` keeps the ids unique
        escapes = sum(id(o) in gone for o in region_reach([r, I.glob], None))
        return from_list(
            [r, st["made"], st["peak"], st["copied"], st["colls"], escapes]
        )

    @p("trace-regions")
    def _trace_regions(thunk: Value, threshold: Value, tail: Value) -> Value:
        """(trace-regions thunk threshold tail) -> (result allocated peak
        copied return-collections tail-collections use-after-free). Records
        one call's closure calls, allocations and returns, then replays the
        trace collecting at returns (with the doubling rule) and, with
        `tail`, at tail calls too: the region of a call that ends in a tail
        call keeps only what the callee and its arguments reach, and the
        callee goes on in it. tail 'tenure also tenures what survives a
        collection at a tail call (34; see replay_trace). Replaying afterwards is exact because stage 0
        is immutable: an object's references are fixed when it is made.
        use-after-free counts objects made after an object they refer to was
        dropped. Interpreted closures only, as for regions."""
        events, tails, r = record_trace(I, thunk)
        st = replay_trace(
            events, tails, threshold, tail is not False, tail is S("tenure")
        )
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
    def _dump_trace(thunk: Value) -> Value:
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
        num: dict[int, int] = {}
        lines: list[str] = []
        allocs, calls = 0, 0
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
    def _c_run(path: Value, *args: Value) -> str:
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

    # ---- C files and C programs (29). A header's structs depend on the C
    # dialect (glibc hides tm_gmtoff under -std=c11), so c-import reads
    # headers with the same flags c-exe builds with.
    c_std = "-std=gnu11"

    def c_field(qt: str) -> Value:
        """A C field type, as clang spells it, as data."""
        qt = re.sub(r"\s+", " ", qt.strip())
        m = re.fullmatch(r"(.*?) ?\[(\d+)\]", qt)
        if m:
            elt = (
                S("char")
                if m.group(1) in ("char", "const char")
                else c_field(m.group(1))
            )
            return from_list([S("array"), elt, int(m.group(2))])
        if qt in (
            "int",
            "signed int",
            "short",
            "unsigned short",
            "signed char",
            "unsigned char",
            "char",
        ):
            return S("i32")
        if qt in (
            "long",
            "long int",
            "long long",
            "signed long",
            "ssize_t",
            "int64_t",
            "time_t",
        ):
            return S("i64")
        if qt in ("_Bool", "bool"):
            return S("bool")
        if qt in ("const char *", "char *"):
            return S("cstr")
        if qt.startswith("struct "):
            return from_list([S("struct-ref"), S(qt[7:])])
        return from_list([S("c"), qt])

    @p("c-import")
    def _c_import(header: Value, *names: Value) -> Value:
        """(c-import "time.h" 'tm ...) -> descriptors of the named structs, read
        from a C header with clang's AST: (struct tm ((tm_sec i32) ...) "time.h").
        Field types: i32 i64 bool cstr (array t n) (struct-ref name) (c "type")."""
        try:
            r = subprocess.run(
                [
                    "clang",
                    "-x",
                    "c",
                    c_std,
                    "-fsyntax-only",
                    "-Xclang",
                    "-ast-dump=json",
                    "-",
                ],
                input=f"#include <{header}>\n",
                capture_output=True,
                text=True,
                check=False,
            )
        except FileNotFoundError:
            raise LangError("c-import needs clang") from None
        if r.returncode != 0:
            raise LangError(
                f"c-import: clang failed on {header}:\n{r.stderr.strip()[:300]}"
            )
        found = {}
        for n in json.loads(r.stdout).get("inner", []):
            if (
                n.get("kind") == "RecordDecl"
                and n.get("tagUsed") == "struct"
                and n.get("completeDefinition")
                and n.get("name") in {x.name for x in names}
            ):
                fs = [
                    from_list(
                        [
                            S(f["name"]),
                            c_field(
                                f["type"].get(
                                    "desugaredQualType", f["type"]["qualType"]
                                )
                            ),
                        ]
                    )
                    for f in n.get("inner", [])
                    if f["kind"] == "FieldDecl"
                ]
                found[n["name"]] = from_list(
                    [S("struct"), S(n["name"]), from_list(fs), header]
                )
        missing = [x.name for x in names if x.name not in found]
        if missing:
            raise LangError(f"c-import: no struct {', '.join(missing)} in {header}")
        return from_list([found[x.name] for x in names])

    @p("c-emit")
    def _c_emit(path: Value, kernels: Value) -> Value:
        """(c-emit "dir/name" (list k ...)) -> (list "name.h" "name.c"): write the
        kernels as a C header and source a C program can build with, relative
        to the file being run. Each kernel's declarations are guarded, so two
        kernels may share a struct."""
        base = os.path.join(I.file_dir, path)
        os.makedirs(os.path.dirname(base) or ".", exist_ok=True)
        name = os.path.basename(base)
        guard = "MSP_" + re.sub(r"\W", "_", name).upper() + "_H"
        ks = [k for k in to_list(kernels)]
        if not all(isinstance(k, Record) and k.tag is S("c-kernel") for k in ks):
            raise LangError("c-emit expects a list of kernels")
        h = "\n".join(
            [
                f"#ifndef {guard}",
                f"#define {guard}",
                C_PRELUDE,
                *(k.vals[2] for k in ks),
                f"#endif /* {guard} */",
                "",
            ]
        )
        c = "\n".join([f'#include "{name}.h"', "", *(k.vals[1] for k in ks)])
        for ext, text in ((".h", h), (".c", c)):
            with open(base + ext, "w") as f:
                f.write(text)
        return from_list([name + ".h", name + ".c"])

    @p("c-exe")
    def _c_exe(files: Value) -> str:
        """(c-exe (list "a.c" ...)) -> an executable built from C files with
        cc -g -O0, in the directory of the file being run, so that #line
        paths resolve for a debugger. Cached in a temporary directory."""
        if I.c_dir is None:
            I.c_dir = tempfile.mkdtemp(prefix="msp-c-")
            atexit.register(shutil.rmtree, I.c_dir, True)
        paths = [os.path.join(I.file_dir, f) for f in to_list(files)]
        h = hashlib.sha1()
        for p in paths:
            with open(p, "rb") as f:
                h.update(f.read())
        key = h.hexdigest()[:16]
        exe = os.path.join(I.c_dir, key + ".exe")
        if not os.path.exists(exe):
            r = subprocess.run(
                ["cc", "-g", "-O0", c_std, "-Wall", "-o", exe, *to_list(files)],
                cwd=I.file_dir,
                capture_output=True,
                text=True,
                check=False,
            )
            if r.returncode != 0:
                raise LangError("C compiler failed:\n" + r.stderr.strip())
        return exe

    @p("c-exec")
    def _c_exec(exe: Value) -> str:
        """(c-exec exe) -> what it prints"""
        r = subprocess.run([exe], capture_output=True, text=True, check=False)
        if r.returncode != 0:
            raise LangError(f"the program failed ({r.returncode}):\n{r.stderr.strip()}")
        return r.stdout.rstrip("\n")

    @p("c-debug")
    def _c_debug(exe: Value, fn: Value, steps: Value) -> Value:
        """(c-debug exe 'function n) -> ((file line text) ...): break at
        function in gdb (or lldb), then step n lines with next. Each stop is
        where the debugger says the program is, and the source line it shows."""
        stops = []
        if shutil.which("gdb"):
            cmd = ["gdb", "-batch", "-nx", "-ex", f"break {c_name(fn)}", "-ex", "run"]
            cmd += [x for _ in range(steps) for x in ("-ex", "next")]
            r = subprocess.run(
                [*cmd, exe],
                capture_output=True,
                text=True,
                cwd=I.file_dir,
                check=False,
                timeout=120,
            )
            # gdb prints the stop as "LINE\tTEXT" after a "Breakpoint 1, f (...) at FILE:LINE" line
            file = None
            for line in r.stdout.splitlines():
                m = re.search(r" at (\S+):(\d+)$", line)
                if m:
                    file = os.path.basename(m.group(1))
                    continue
                m = re.match(r"(\d+)\t(.*)$", line)
                if m and file:
                    stops.append(from_list([file, int(m.group(1)), m.group(2).strip()]))
        elif shutil.which("lldb"):
            cmd = ["lldb", "-b", "-o", f"b {c_name(fn)}", "-o", "run"]
            cmd += [x for _ in range(steps) for x in ("-o", "next")]
            r = subprocess.run(
                [*cmd, exe],
                capture_output=True,
                text=True,
                cwd=I.file_dir,
                check=False,
                timeout=120,
            )
            for line in r.stdout.splitlines():
                m = re.search(r"frame #0: .* at (\S+?):(\d+)", line)
                if m:
                    stops.append(
                        from_list([os.path.basename(m.group(1)), int(m.group(2)), ""])
                    )
        else:
            raise LangError("c-debug needs gdb or lldb")
        return from_list(stops)

    @p("code-report")
    def _code_report(c: Value) -> Value:
        """(code-report c) -> what generated code will allocate, read off its
        syntax (a privileged read, like offshore's). See code_report."""
        if not isinstance(c, Code):
            raise LangError("code-report expects code, got " + show(c))
        return code_report(closed_ast(c))

    @p("code-authority")
    def _code_authority(c: Value) -> Value:
        """(code-authority c) -> ((effects name ...) (names name ...) (persisted . n)):
        everything code c can reach besides its own variables (26). Names are
        module-level bindings and primitives, resolved when c was built;
        effects are those of them in the root capability; persisted counts
        the values carried in from the generator, closures included, which
        bring what they themselves can reach."""
        if not isinstance(c, Code):
            raise LangError("code-authority expects code, got " + show(c))
        names, persisted = set(), [0]

        def walk(a: Ast) -> None:
            if isinstance(a, GSym):
                return
            if isinstance(a, Sym):
                if a not in CORE_KEYWORDS:
                    names.add(a)
            elif isinstance(a, Const):
                persisted[0] += 1
            elif isinstance(a, Slot):
                walk(a.ast)
            elif isinstance(a, list) and a and a[0] is not QUOTE:
                for x in a:
                    walk(x)

        walk(closed_ast(c))
        effects = sorted((n for n in names if n in EFFECTS), key=lambda n: n.name)
        others = sorted((n for n in names if n not in EFFECTS), key=lambda n: n.name)
        return from_list(
            [
                from_list([S("effects"), *effects]),
                from_list([S("names"), *others]),
                Pair(S("persisted"), persisted[0]),
            ]
        )

    @p("%quiet")
    def _quiet(on: Value) -> None:
        """(%quiet #t) ... (%quiet #f): around a loaded file's forms, so they
        print nothing (see expand's load)"""
        I.quiet += 1 if on else -1

    # ---- builders (31). Under (with-builder 'eval ...) brackets erase: the
    # code primitives compute values instead (the unstaged program). Under
    # 'datum they build s-expressions. Under the default, with --erase-check,
    # what they make remembers how to erase it.
    I.const_of, I.equal = const_of, equal

    def builders(name: str, ev_fn: Prim, datum_fn: Prim | None = None) -> None:
        code_fn = g[S(name)]

        def f(*args: Value) -> Value:
            b = I.builder
            if (
                b == "eval"
            ):  # code made earlier, held in data (19's prims), is erased too
                return ev_fn(*[I.erased_deep(a) for a in args])
            if b == "datum":
                if datum_fn is None:
                    raise LangError(f"{name}: the datum builder has no meaning for it")
                return datum_fn(*args)
            c = code_fn(*args)
            if I.erase_check is not None and isinstance(c, Code) and c.erase is None:
                c.erase = (ev_fn, args)
            return c

        f.__doc__ = code_fn.__doc__
        g[S(name)] = f

    def first_true(clauses: Value) -> Value:
        for c in to_list(clauses):
            if c.car is ELSE or truthy(c.car):
                return c.cdr
        return None

    def seq(vs: Value, op: str) -> Value:
        v = op == "and"
        for v in to_list(vs):
            if (op == "and") != truthy(v):
                return v
        return v

    def eval_fn(spec: Value, f: Value) -> Prim:
        def fn(*xs: Value) -> Value:
            return I.erased(I.apply(f, [from_list(list(xs))]))

        fn.msp_name = "gen-fn"  # type: ignore[attr-defined]
        return fn

    def eval_g(gen: Value, key: Value) -> Value:
        return I.erased(I.apply(gen, [key]))

    builders("genlet", lambda v, locus=None: v, lambda d, locus=None: d)
    builders("with-locus", lambda f: I.erased(I.apply(f, [Locus(rec=False)])))
    builders("with-locus-rec", lambda f: I.erased(I.apply(f, [Locus(rec=True)])))
    mk_code = g[S("mkgenlet")]

    def mkgenlet(locus: Value) -> Prim:
        if I.builder == "eval":
            return eval_g
        code_g = mk_code(locus)

        def gl(gen: Value, key: Value) -> Value:
            if I.builder == "eval":
                return eval_g(gen, key)
            c = code_g(gen, key)
            if I.erase_check is not None:
                c.erase = (eval_g, (gen, key))
            return c

        return gl

    g[S("mkgenlet")] = mkgenlet
    builders(
        "lift",
        lambda v: v,
        lambda v: (
            v
            if v is None or isinstance(v, (bool, int, float, str))
            else from_list([QUOTE, v])
        ),
    )
    builders("gen-cond", first_true)
    builders("gen-do", lambda vs: to_list(vs)[-1])
    builders("gen-and", lambda vs: seq(vs, "and"))
    builders("gen-or", lambda vs: seq(vs, "or"))
    builders("gen-fn", eval_fn)
    builders("gen-let", lambda name, rhs, f: I.erased(I.apply(f, [rhs])))
    builders(
        "gen-app",
        lambda f, args: I.apply(f, to_list(args)),
        lambda f, args: Pair(f, args),
    )
    builders("code-const?", lambda v: False, lambda v: False)
    builders("code?", lambda v: False, lambda v: False)
    # 28's proofs, erased: about the index and the vector themselves
    builders("index-proof", lambda i, a: Proof(i, a))
    builders("proof-for?", lambda p, a: isinstance(p, Proof) and p.a is a)

    @p("with-builder")
    def _with_builder(b: Value, thunk: Value) -> Value:
        """(with-builder 'eval thunk) or (with-builder 'datum thunk) -> what
        thunk returns when brackets build with that builder (31): 'eval erases
        them, giving the unstaged program's value; 'datum builds data, an
        s-expression. 'code is the default. Code values stay opaque: what a
        builder reads is a generator you run yourself."""
        if not (isinstance(b, Sym) and b.name in ("code", "eval", "datum")):
            raise LangError(
                "with-builder: expected 'code, 'eval or 'datum, got " + show(b)
            )
        saved, I.builder = I.builder, b.name
        try:
            v = I.apply(thunk, [])
            return under_eval(I.erased(v)) if b.name == "eval" else v
        finally:
            I.builder = saved

    def under_eval(v: Value) -> Value:
        """An erased function, as a value outside with-builder: a call to it
        still runs under the eval builder (its body may hold escapes)."""
        if not callable(v):
            return v

        def fn(*xs: Value) -> Value:
            saved, I.builder = I.builder, "eval"
            try:
                return under_eval(I.erased(I.apply(v, list(xs))))
            finally:
                I.builder = saved

        fn.msp_name = getattr(v, "msp_name", "erased")  # type: ignore[attr-defined]
        return fn

    # ---- images (32)
    @p("image-info")
    def _image_info(v: Value) -> Value:
        """(image-info v) -> what an image of v holds, as an association
        list: objects copied, bytes, and the references that leave it
        (symbols, module-level names, primitives) and generated names."""
        sc = image_scan(I, v)
        size = len(image_dumps(I, v))
        return from_list(
            [
                Pair(S(k), x)
                for k, x in (
                    ("objects", sc["objects"]),
                    ("bytes", size),
                    ("symbols", len(sc["symbols"])),
                    ("module-names", len(sc["names"])),
                    ("primitives", len(sc["primitives"])),
                    ("generated-names", len(sc["gens"])),
                )
            ]
        )

    @p("content-hash")
    def _content_hash(v: Value) -> str:
        """(content-hash v) -> a hash of v's content, as the generation cache
        computes it: code by its Core, up to the names of its binders."""
        flags: set[str] = set()
        c = I.value_canon(v, set(), flags)
        if flags:
            raise LangError(f"content-hash: {show(v)} has no content to hash")
        return hashlib.blake2b(repr(c).encode(), digest_size=6).hexdigest()

    @p("image-save")
    def _image_save(v: Value, path: Value) -> int:
        """(image-save v "dir/name.img") -> the number of bytes written: v as
        an image, relative to the file being run."""
        data = image_dumps(I, v)
        full = os.path.join(I.file_dir, path)
        os.makedirs(os.path.dirname(full) or ".", exist_ok=True)
        with open(full, "wb") as f:
            f.write(data)
        return len(data)

    @p("image-load")
    def _image_load(path: Value) -> Value:
        """(image-load "dir/name.img") -> the value saved there. Its generated
        names are made anew, so it can't capture a name of this process."""
        with open(os.path.join(I.file_dir, path), "rb") as f:
            return image_loads(I, f.read())

    # ---- fork-join (33)
    @p("par-map")
    def _par_map(f: Value, xs: Value, workers: Value = None) -> Value:
        """(par-map f xs [workers]) -> (map f xs), computed by worker
        processes, each over a run of xs, joined in order. The result is the
        same as map's, generated names included. A task has no effects."""
        items = to_list(xs)
        w = min(
            len(items), int(workers) if workers is not None else os.cpu_count() or 1
        )
        if w <= 1:
            return from_list([I.apply(f, [x]) for x in items])
        size, extra = divmod(len(items), w)
        chunks, at = [], 0
        for i in range(w):
            n = size + (i < extra)
            chunks.append(items[at : at + n])
            at += n
        sys.stdout.flush()
        sys.stderr.flush()
        gbase, sbase = I.gensym_n, SERIAL.n
        tmp = tempfile.mkdtemp(prefix="msp-par-")
        jobs = []
        try:
            for i, chunk in enumerate(chunks):
                path = os.path.join(tmp, f"{i}.img")
                with (
                    warnings.catch_warnings()
                ):  # fork in a threaded process: the child runs only this thread
                    warnings.simplefilter("ignore", DeprecationWarning)
                    pid = os.fork()
                if pid == 0:  # the worker: whatever happens, it ends here
                    try:
                        try:
                            for e in EFFECTS | WRITES_STATE:
                                if e in I.glob:
                                    I.glob[e] = no_effect(e)
                            data = fork_dumps(
                                I,
                                from_list([I.apply(f, [x]) for x in chunk]),
                                gbase,
                                sbase,
                            )
                        except BaseException as ex:  # noqa: BLE001 - reported at the join
                            data = pickle.dumps(
                                (
                                    "error",
                                    f"par-map: a task failed: {type(ex).__name__}: {ex}",
                                )
                            )
                        with open(path, "wb") as fh:
                            fh.write(data)
                    finally:
                        os._exit(0)
                jobs.append((pid, path))
            out, copied = [], 0
            for pid, path in jobs:
                os.waitpid(pid, 0)
                with open(path, "rb") as fh:
                    v, size = fork_loads(I, fh.read(), gbase, sbase)
                copied += size
                out.extend(to_list(v))
            I.par_stats = {"workers": w, "bytes": copied}
            return from_list(out)
        finally:
            for pid, _ in jobs:
                with contextlib.suppress(ChildProcessError):
                    os.waitpid(pid, os.WNOHANG)
            shutil.rmtree(tmp, True)

    def no_effect(e: Sym) -> Prim:
        def f(*_: Value) -> NoReturn:
            raise LangError(f"{e.name} is an effect, and a par-map task has none")

        return f

    @p("par-stats")
    def _par_stats() -> Value:
        """(par-stats) -> ((workers . n) (bytes . n)): the last par-map's
        workers, and the bytes its joins copied into this process."""
        st = getattr(I, "par_stats", None) or {"workers": 0, "bytes": 0}
        return from_list([Pair(S(k), x) for k, x in st.items()])

    @p("wall-time")
    def _wall_time(thunk: Value) -> Pair:
        """(wall-time thunk) -> (value . "time"): one call, timed."""
        t0 = time.perf_counter()
        v = I.apply(thunk, [])
        dt = time.perf_counter() - t0
        return Pair(v, f"{dt * 1000:.3g} ms" if dt < 1 else f"{dt:.3g} s")

    I.orig = dict(g)  # the primitives as installed, for the compiler to inline


# Allocating primitives, for code_report. (append and range are prelude
# functions, but generated code calls them like primitives.)
_ALLOC_PRIMS = {"cons", "list", "append", "range", "map", "string-append"}


def region_reach(root: object, inside: set[int] | None) -> list[Tracked]:
    """The pairs, closures and code values reachable from root. With
    `inside` (a set of ids), only those in it, and the search stops at any
    other one: the objects a Cheney copy out of a region would copy.
    Python containers (environments, ASTs) are looked through."""
    out: list[Tracked] = []
    seen: set[int] = set()
    todo = [root]
    while todo:
        x = todo.pop()
        if id(x) in seen:
            continue
        seen.add(id(x))
        if isinstance(x, TRACKED):
            if inside is not None and id(x) not in inside:
                continue
            out.append(x)
            todo.extend(
                getattr(x, s) for s in x.__slots__ if s != "erase" and hasattr(x, s)
            )
        elif isinstance(x, dict):
            todo.extend(x.values())
        elif isinstance(x, (list, tuple, set, frozenset)):
            todo.extend(x)
        elif hasattr(x, "__slots__") and not isinstance(x, type):
            todo.extend(getattr(x, s) for s in x.__slots__ if hasattr(x, s))
    return out


def tracked_children(o: Tracked) -> list[Tracked]:
    """The pairs, closures and code values o refers to directly (looking
    through Python containers such as environments)."""
    out: list[Tracked] = []
    seen: set[int] = set()
    todo = [
        getattr(o, s) for s in o.__slots__ if s != "erase" and hasattr(o, s)
    ]  # erase: 31's bookkeeping
    while todo:
        x = todo.pop()
        if isinstance(x, TRACKED):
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


def record_trace(
    I: Interp, thunk: Value
) -> tuple[list[tuple[Any, ...]], set[int], Value]:
    """Run thunk, recording ("alloc", obj), ("enter", n, roots) and
    ("return", n, result) for every closure call n; roots are the closure
    and its arguments. Returns (events, tail calls, result). A call is a
    tail call when its caller returns the same value right after it, with
    nothing allocated or called in between."""
    events: list[tuple[Any, ...]] = []
    saved = {c: c.__init__ for c in TRACKED}
    count = [0]

    def recording(orig: Callable[..., None]) -> Callable[..., None]:
        def init(self: object, *a: Any, **k: Any) -> None:
            orig(self, *a, **k)
            events.append(("alloc", self))

        return init

    apply = I.apply

    def traced_apply(f: Value, args: list[Value]) -> Value:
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
        cls.__init__ = recording(init)  # type: ignore[method-assign]
    I.apply = traced_apply  # type: ignore[method-assign]  # an instance attribute, over the method
    try:
        r = traced_apply(thunk, [])
    finally:
        del I.apply
        for cls, init in saved.items():
            cls.__init__ = init  # type: ignore[method-assign]
        gc.enable()
    tails = {
        a[1]
        for a, b in itertools.pairwise(events)
        if a[0] == "return" and b[0] == "return" and b[2] is a[2]
    }
    return events, tails, r


def replay_trace(
    events: list[tuple[Any, ...]],
    tails: set[int],
    threshold: int,
    use_tails: bool,
    tenure: bool = False,
) -> dict[str, int]:
    """Replay a trace from record_trace with collection at returns (and at
    tail calls), threshold and doubling rule as in regions. With tenure
    (34), what survives a collection at a tail call is TENURED: later
    collections at tail calls copy only what was made since, and stop at
    tenured objects, which can't point to younger ones (stage 0 is
    immutable, so no barrier is needed). The tenured objects are collected
    themselves when they have doubled since they last were."""
    st = {"made": 0, "total": 0, "peak": 0, "copied": 0, "colls": 0, "tcolls": 0}
    stack: list[list[Any]] = [
        [[], 0]
    ]  # per frame: [region, objects callees copied into it]
    old: list[list[Any]] = [
        []
    ]  # with tenure, per frame: [tenured objects, how many survived the last full collection]
    born: dict[int, int] = {}
    dropped: dict[int, int] = {}

    def tenured_collect(
        frame: list[Any], ten: list[Any], roots: object, t: int
    ) -> tuple[list[Tracked], bool]:
        """At a tail call, with tenure: -> the region, now all tenured."""
        region = frame[0]
        did = False
        if len(region) > threshold:  # the young: copy what the callee reaches
            keep = region_reach(roots, {id(o) for o in region})
            kept = {id(o) for o in keep}
            for o in region:
                if id(o) not in kept:
                    dropped[id(o)] = t
            st["copied"] += len(keep)
            st["total"] -= len(region) - len(keep)
            ten[0].extend(keep)
            region, did = [], True
        if (
            len(ten[0]) > threshold and len(ten[0]) >= 2 * ten[1]
        ):  # the tenured, when doubled
            whole = ten[0] + region
            keep = region_reach(roots, {id(o) for o in whole})
            kept = {id(o) for o in keep}
            for o in whole:
                if id(o) not in kept:
                    dropped[id(o)] = t
            st["copied"] += len(keep)
            st["total"] -= len(whole) - len(keep)
            ten[0], ten[1], region, did = keep, len(keep), [], True
        return region, did

    def collect(
        frame: list[Any], roots: object, t: int
    ) -> tuple[list[Tracked], int, bool]:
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
                if tenure:
                    ten = old[-1]
                    region, did = tenured_collect(stack[-1], ten, e[2], t)
                    st["tcolls"] += did
                    stack[-1], old[-1] = [[], 0], [[], 0]
                    stack.append([region, 0])
                    old.append(ten)
                else:
                    region, survivors, did = collect(stack[-1], e[2], t)
                    st["tcolls"] += did
                    stack[-1] = [[], 0]  # the callee goes on in the caller's region
                    stack.append([region, survivors])
                    old.append([[], 0])
            else:
                stack.append([[], 0])
                old.append([[], 0])
        else:
            frame, ten = stack.pop(), old.pop()
            if ten[0]:  # at a return, the tenured are part of the region again
                frame = [ten[0] + frame[0], frame[1] + len(ten[0])]
            region, survivors, did = collect(frame, e[2], t)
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


def code_report(ast: Ast) -> Value:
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
    fns: dict[Sym, Ast] = {}

    def collect(a: Ast) -> None:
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

    def only_called(p: Ast, body: Ast, f: Ast, i: int) -> bool:
        ok = True

        def walk(a: Ast, pos: str) -> None:
            nonlocal ok
            if a is p:
                ok = ok and pos in ("head", "same")
            elif isinstance(a, list) and a and a[0] is not QUOTE:
                for j, x in enumerate(a):
                    walk(
                        x,
                        "head"
                        if j == 0
                        else "same"
                        if a[0] is f and j - 1 == i
                        else "arg",
                    )

        walk(body, "arg")
        return ok

    r = {"functions": 0, "local": 0, "escaping": 0, "constants": 0}
    sites: dict[str, int] = {}
    nodes = 0

    def walk(a: Ast, ctx: str | tuple[Any, int] | None) -> None:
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
                r[
                    "local"
                    if i < len(ps) and only_called(ps[i], body, f, i)
                    else "escaping"
                ] += 1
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
        + [
            Pair(
                S("sites"), from_list([Pair(S(k), v) for k, v in sorted(sites.items())])
            )
        ]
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
            if n == 0:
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


PRELUDE_EB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "prelude.eb")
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


def main(argv: list[str]) -> None:
    I = Interp()
    I.compile_mode = "--compile" in argv
    for a in argv:
        if a.startswith("--cache="):  # the generation cache (32)
            os.makedirs(a[8:], exist_ok=True)
            I.cache = {
                "dir": a[8:],
                "trace": bool(os.environ.get("MSP_CACHE_TRACE")),
                "stats": {
                    "hits": 0,
                    "stored": 0,
                    "effects": 0,
                    "not imageable": 0,
                    "saved": 0.0,
                    "loading": 0.0,
                },
            }
            atexit.register(report_cache, I.cache["stats"])
    if "--erase-check" in argv:  # every run is compared with its erasure (31)
        I.erase_check = {
            "runs": 0,
            "calls": 0,
            "staging errors": 0,
            "not erasable": [],
            "mismatches": [],
        }
        atexit.register(report_erasure, I.erase_check)
    I.run_src(PRELUDE)
    with open(PRELUDE_EB) as f:  # a library like any other: no effects (26)
        pctx = ModCtx(PRELUDE_EB, 0, set(), I.splices)
        I.run_forms(I.expand_forms(parse(tokenize(f.read()), source(PRELUDE_EB)), pctx))
    I.prelude_splices = dict(pctx.splices)
    I.gtypes = {name: UNK for name in I.glob}
    checking = "--unchecked" not in argv
    for path in [a for a in argv[1:] if not a.startswith("--")]:
        with open(path) as f:
            src = f.read()
        I.file_dir = os.path.dirname(os.path.abspath(path))
        try:
            I.program = I.program_ctx(path)
            forms = I.expand_forms(parse(tokenize(src), source(path)), I.program)
        except (LangError, StageError) as ex:
            print(f"!! {type(ex).__name__}: {ex}")
            sys.exit(1)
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


def report_cache(st: dict[str, Any]) -> None:
    """--cache's summary, on stderr."""
    print(
        f"cache: {st['hits']} hits, {st['stored']} stored, {st['effects']} with effects, "
        f"{st['not imageable']} not imageable",
        file=sys.stderr,
    )
    if st["hits"]:
        print(
            f"  the hits took {st['saved'] * 1000:.0f} ms to generate, {st['loading'] * 1000:.0f} ms to load",
            file=sys.stderr,
        )


def report_erasure(st: dict[str, Any]) -> None:
    """--erase-check's summary, on stderr: one line, then the details."""
    print(
        f"erasure: {st['runs']} runs erased, {len(st['not erasable'])} not erasable, "
        f"{st['calls']} calls compared, {len(st['mismatches'])} mismatches, "
        f"{st['staging errors']} staging errors",
        file=sys.stderr,
    )
    for m in st["mismatches"][:10]:
        print("  MISMATCH " + m, file=sys.stderr)
    for m in sorted(set(st["not erasable"]))[:10]:
        print("  not erasable: " + m, file=sys.stderr)


if __name__ == "__main__":
    sys.setrecursionlimit(1_000_000)
    threading.stack_size(1 << 29)
    t = threading.Thread(target=main, args=(sys.argv,))
    t.start()
    t.join()
