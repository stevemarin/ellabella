"""Images (32): a stage-0 value copied out into one self-contained block.
"""
import io as _io
import pickle
from collections.abc import Callable
from typing import IO, Any

from .interp import Interp
from .placement import VB, Locus, Slot, SlotKey
from .printer import show
from .syntax import Proof
from .values import (
    PLACED_NAMES,
    SAME_NAME,
    SERIAL,
    Closure,
    Code,
    Const,
    GSym,
    HNode,
    LangError,
    Pair,
    Place,
    PMap,
    QSym,
    Record,
    S,
    Sym,
    Value,
    Vector,
)

type GenName = Callable[[str, Place, str | None], GSym]  # an image's names, as loaded


# An image is a stage-0 value copied out into one self-contained block: every
# object the value reaches, with pointers between them as positions in the
# block, and the pointers that leave it (symbols, module-level names,
# primitives) as references by name. pickle stands in for the block written
# to a file and mapped back in. What has no content to copy (a compiled
# function, a C library, a file) is a resource, and is refused.

IMAGE_FORMAT = 2  # 2: names and serials numbered by place (35)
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
    (numbered by place, by number), serial-numbered objects, and the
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
                if isinstance(x.key, tuple):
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
            skip = ("erase", _SERIAL_FIELD.get(t))  # a serial is a number (35)
            todo.extend(getattr(x, s, None) for s in x.__slots__ if s not in skip)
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
        if not isinstance(key, tuple):  # a name by content is the same name anywhere
            g = SAME_NAME.get((base, key))
            if g is None:
                g = SAME_NAME[base, key] = GSym(base, key, binder)
            return g
        return self.gen_name(base, key, binder)

    def find_class(self, module: str, name: str) -> Any:
        if (
            module.partition(".")[0] == __name__.partition(".")[0]  # this package
            or (module == "builtins" and name in ("frozenset", "set"))
        ):
            return super().find_class(module, name)
        raise pickle.UnpicklingError(f"an image may not name {module}.{name}")


def image_dumps(I: Interp, v: Value, meta: dict[str, Any] | None = None) -> bytes:
    """v as an image: bytes. meta: what the generation cache adds."""
    image_scan(I, v)  # refuses a resource
    info = {"format": IMAGE_FORMAT, **(meta or {})}
    buf = _io.BytesIO()
    try:
        _ImagePickler(buf, prim_names(I)).dump(v)
    except (pickle.PicklingError, TypeError, AttributeError) as ex:
        raise NotImageable(f"not imageable: {ex}") from None
    return pickle.dumps((info, buf.getvalue()), protocol=5)


def placed_name(base: str, key: Place, binder: str | None) -> GSym:
    """The generated name numbered key: the live one if this process has
    it, as when a def from the generation cache refers to a binder another
    def made; else made now."""
    g = PLACED_NAMES.get(key)
    if g is None:
        g = PLACED_NAMES[key] = GSym(base, key, binder)
    return g


def image_loads(I: Interp, data: bytes, cache: bool = False) -> Value:
    """An image's value. From the generation cache (cache=True) its numbers
    are kept: they are where its form made them (35), and a name it shares
    with a def already run is the live one. Loaded with image-load, every
    number is moved under the place the load took, so nothing in it can be
    mistaken for something this process made."""
    info, payload = pickle.loads(data)
    if info.get("format") != IMAGE_FORMAT:
        raise LangError("image-load: not an image, or an image of another format")
    if cache:
        return _ImageUnpickler(_io.BytesIO(payload), I, placed_name).load()
    at = next(SERIAL)

    def gen_name(base: str, key: Place, binder: str | None) -> GSym:
        return placed_name(base, (*at, *key), binder)

    v = _ImageUnpickler(_io.BytesIO(payload), I, gen_name).load()
    for o in image_scan(I, v)["serials"]:
        f = _SERIAL_FIELD[type(o).__name__]
        setattr(o, f, (*at, *getattr(o, f)))
    return v
