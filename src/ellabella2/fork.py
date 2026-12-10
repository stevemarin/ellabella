"""Fork-join (33): generation in forked workers, joined as images.
"""
import ctypes
import io as _io
import pickle
from typing import IO, Any

from .images import (
    _SERIAL_FIELD,
    GenName,
    NotImageable,
    _ImagePickler,
    _ImageUnpickler,
    prim_names,
)
from .interp import Interp
from .printer import show
from .values import COUNTER_NAMES, SERIAL, Closure, GSym, LangError, Sym, Value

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
