"""Fork-join (33): generation in forked workers, joined as images.
"""
import ctypes
import io as _io
import pickle
from typing import IO, Any

from .images import (
    _SERIAL_FIELD,
    NotImageable,
    _ImagePickler,
    _ImageUnpickler,
    placed_name,
    prim_names,
)
from .interp import Interp
from .printer import show
from .values import Closure, GSym, LangError, Place, Value

# A worker is a forked process: its own heap, as a worker has its own arena.
# Stage 0 has no mutation, so a task can't see another's work (the tasks are
# disentangled by construction). What a worker returns is copied into the
# parent as an image, at the join. Its pointers into memory older than the
# fork (generated names, loci, closures and code values made before it) stay
# pointers: the child has the parent's address space, so an address names
# the same live object in both. What a task makes is numbered under the
# place par-map took and the item's index (35), so the join keeps every
# number: they are what a sequential run would make, and in the same order.


def _under(n: Place, at: Place) -> bool:
    return n[: len(at)] == at


class _ForkPickler(_ImagePickler):
    def __init__(self, f: IO[bytes], prims: dict[int, str], at: Place) -> None:
        super().__init__(f, prims)
        self.at = at

    def persistent_id(self, x: object) -> tuple[Any, ...] | None:
        if (
            isinstance(x, GSym)
            and isinstance(x.key, tuple)
            and not _under(x.key, self.at)
        ):
            return ("o", id(x))
        f = _SERIAL_FIELD.get(type(x).__name__)
        if f is not None and not _under(getattr(x, f), self.at):
            return ("o", id(x))
        pid = super().persistent_id(x)
        if pid is None and callable(x) and not isinstance(x, (Closure, type)):
            raise NotImageable(
                f"not imageable: {show(x)} is a host function (compiled code), a resource"
            )
        return pid


class _ForkUnpickler(_ImageUnpickler):
    def persistent_load(self, pid: tuple[Any, ...]) -> Any:
        if pid[0] == "o":  # older than the fork: alive in the parent, which waits
            return ctypes.cast(pid[1], ctypes.py_object).value
        return super().persistent_load(pid)


def fork_dumps(I: Interp, v: Value, at: Place) -> bytes:
    """In a worker: its result, for the join."""
    buf = _io.BytesIO()
    _ForkPickler(buf, prim_names(I), at).dump(v)
    return pickle.dumps(("ok", buf.getvalue()), protocol=5)


def fork_loads(I: Interp, data: bytes) -> tuple[Value, int]:
    """At the join: a worker's result, numbers and all."""
    tag, payload = pickle.loads(data)
    if tag != "ok":
        raise LangError(payload)
    return _ForkUnpickler(_io.BytesIO(payload), I, placed_name).load(), len(payload)
