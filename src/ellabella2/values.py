"""The data of stage 0: symbols, pairs, records, vectors, maps (HAMTs),
closures and code values, and the errors.
"""
import contextlib
import copy
import math
import os
import re
import weakref
from collections.abc import Callable, Iterable, Iterator, Sequence
from typing import Any, ClassVar, final

lazy from .core import map_key_content
lazy from .interp import Interp
lazy from .placement import VB, SlotKey, digest
lazy from .syntax import STDLIB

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
type Place = tuple[int, ...]  # (namespace, n, ...): where a number was taken (35)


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
    base is the source name it was made from; key makes it unique: a serial
    number for a binder (by place, 35), and a digest of the request's content for genlet and
    genletrec, so the same request always gets the same name and needs no
    table to find it (experiment 22a). SAME_NAME makes equal content names
    the same object, so GSyms compare by identity. binder describes where it
    was bound, for errors."""

    base: str
    key: Place | str
    binder: str | None

    def __new__(cls, base: str, key: Place | str, binder: str | None = None) -> GSym:
        s = object.__new__(cls)
        s.base, s.key, s.binder = base, key, binder
        if isinstance(key, tuple):  # x_<namespace>.<numbers>, for reading only
            s.name = f"{base}_{key[0]:012x}"[: len(base) + 5] + "." + ".".join(
                str(k) for k in key[1:]
            )
        else:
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
        # (name, stage) -> (its file, where): a second definition is an error
        self.made: dict[tuple[Sym, int], tuple[str, str]] = {}
        self.own_file: str | None = None  # the file of its own source, if not path's
        self.exports: list[Sym] | None = None  # None: everything it defines

    def child(self) -> ModCtx:
        c = copy.copy(self)
        c.scope = {k: dict(v) for k, v in self.scope.items()}
        c.splices, c.own, c.own_splices = (
            dict(self.splices),
            dict(self.own),
            set(self.own_splices),
        )
        c.made = {}  # check's source may define the module's names over: it defines nothing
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


class EditNode(HNode):
    """A node a transient map owns (49): it is written in place while its
    edit token is the builder's, as Clojure's transients do [CljT]. Frozen,
    it is an ordinary node; a later transient copies it before writing."""

    __slots__ = ("edit",)

    def __init__(self, bitmap: int, slots: tuple[Any, ...], edit: object) -> None:
        super().__init__(bitmap, slots)
        self.edit = edit


GROWN = [0]  # slots a transient added to nodes it owns, for (words thunk) (49)


def hamt_tset(
    node: HNode, lvl: int, h: int, k: MapKey, v: Value, edit: object
) -> tuple[HNode, int]:
    """hamt_set for a transient (49): a node owned by edit is written in
    place, any other copied once into one it owns. -> (node, 1 if k is new)"""
    if not (isinstance(node, EditNode) and node.edit is edit):
        node = EditNode(node.bitmap, node.slots, edit)
    if lvl == MAP_LEVELS:
        for i, e in enumerate(node.slots):
            if e[1] == k:
                node.slots = (*node.slots[:i], (h, k, v), *node.slots[i + 1 :])
                return node, 0
        node.slots = (*node.slots, (h, k, v))
        GROWN[0] += 1
        return node, 1
    bit = 1 << ((h >> (MAP_TOP - MAP_BITS * lvl)) & 31)
    pos = (node.bitmap & (bit - 1)).bit_count()
    sl = node.slots
    if not node.bitmap & bit:
        node.bitmap |= bit
        node.slots = (*sl[:pos], (h, k, v), *sl[pos:])
        GROWN[0] += 1  # natively a node grows as a vector builder does
        return node, 1
    x = sl[pos]
    child: HNode | tuple[int, MapKey, Value]
    if isinstance(x, HNode):
        child, added = hamt_tset(x, lvl + 1, h, k, v, edit)
        if child is x:
            return node, added  # written in place: nothing above changes
    elif x[1] == k:
        child, added = (h, k, v), 0
    else:
        child, _ = hamt_tset(HNode(0, ()), lvl + 1, x[0], x[1], x[2], edit)
        child, added = hamt_tset(child, lvl + 1, h, k, v, edit)
    node.slots = (*sl[:pos], child, *sl[pos + 1 :])
    return node, added


class Arena:
    """Where stage 0 allocates (decision 11). In the prototype it is only a
    name: each top-level form runs in a new one, and so does (with-arena
    thunk). Copying out is invisible, so an arena is observable only
    through a builder, which may be written only in the arena it was made
    in (49)."""

    __slots__ = ("what",)

    def __init__(self, what: str) -> None:
        self.what = what


class Builder:
    """A transient (49): a vector, map or string being built, the one
    mutable value of stage 0. It is written in place while it is in the
    current arena, read like what it builds, and frozen, in O(1), into an
    immutable value; after that it is dead. In the native runtime freezing
    clears a header bit; here a vector's list becomes a tuple."""

    __slots__ = ("arena", "data", "edit", "kind", "size")

    def __init__(self, kind: str, data: Any, arena: Arena, size: int = 0) -> None:
        self.kind, self.data, self.arena, self.size = kind, data, arena, size
        self.edit: object | None = object()  # None once frozen

    def __getstate__(self) -> dict[str, Any]:
        raise TypeError("a builder can't be saved: freeze it first")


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
    """Numbers what is made by place, not by count (35): a number is the
    place being numbered, path, followed by a counter that starts over in
    each place. A top-level form's path is (its namespace,) when it is
    expanded and (namespace, 0, j) when its j-th expansion runs; an item
    of a par-map is numbered under (the number the call took, its index).
    So what one form makes doesn't depend on how much the forms before it
    made, and numbers compare (as tuples) in the order a sequential run
    would make them, within a place and the places under it."""

    def __init__(self) -> None:
        self.path: Place = (0,)  # nothing runs outside a form but the setup
        self.n = 0

    def __next__(self) -> Place:
        self.n += 1
        return (*self.path, self.n)

    @contextlib.contextmanager
    def within(self, path: Place) -> Iterator[None]:
        """Number under path, from 1, until the block ends."""
        saved = self.path, self.n
        self.path, self.n = path, 0
        try:
            yield
        finally:
            self.path, self.n = saved


SERIAL = Serial()  # numbers binders, closures, code values, loci and slots:
# what a content key uses for a value that has no content of its own to
# compare, instead of its address

# Generated names numbered by place, by their number: so an image (from the
# generation cache, or a fork's join) that refers to a name already made in
# this process gets the live one.
PLACED_NAMES: weakref.WeakValueDictionary[Place, GSym] = weakref.WeakValueDictionary()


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


class Const:
    """Cross-stage-persisted value embedded in code."""

    __slots__ = ("v",)

    def __init__(self, v: Value) -> None:
        self.v = v


class Gen:
    """Env entry for a variable bound at a future stage (inside a bracket),
    or a constant a splice's block binds a name to (45)."""

    __slots__ = ("sym",)

    def __init__(self, sym: Any) -> None:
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
SQUARE = S("[]")  # [a b] reads as ([] a b): [] parameters and keys (43)
STAGED_FN = S("staged-fn")  # what (def (f [k] x) ...) calls (43)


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


# Floats (80): IEEE 754 doubles. A literal has a '.' or an exponent, or is
# one of the three that name what has no digits; it prints as the shortest
# text that reads back to it (Python's repr, the rule runtime/eb.c's
# eb_float_text follows), the infinities and NaN as Scheme writes them.
_FLOAT = re.compile(r"[+-]?[0-9]+(?:\.[0-9]+)?(?:e[+-]?[0-9]+)?")
_FLOAT_NAMED = {"+inf.0": math.inf, "-inf.0": -math.inf, "+nan.0": math.nan}


def float_of_text(t: str) -> float | None:
    """t's float, if t is a float literal; else None."""
    if t in _FLOAT_NAMED:
        return _FLOAT_NAMED[t]
    if _FLOAT.fullmatch(t) and ("." in t or "e" in t):
        return float(t)
    return None


def show_float(x: float) -> str:
    if math.isnan(x):
        return "+nan.0"
    if math.isinf(x):
        return "+inf.0" if x > 0 else "-inf.0"
    return repr(x)
