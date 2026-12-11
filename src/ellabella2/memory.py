"""The memory tools (21-21d, 34): regions, traces and code reports.
"""
import gc
import itertools
from collections.abc import Callable
from typing import Any

from .interp import Interp
from .values import (
    FN,
    LETREC,
    QUOTE,
    TRACKED,
    Ast,
    Closure,
    Code,
    Const,
    HNode,
    Pair,
    PMap,
    S,
    Sym,
    Value,
    from_list,
)

type Tracked = (
    Pair | Closure | Code | PMap | HNode
)  # an object of the stage-0 heap (21, 34)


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
    prev = I.__dict__.get("apply")  # the evaluator in eb's (52), if it is installed
    I.apply = traced_apply  # type: ignore[method-assign]  # an instance attribute, over the method
    try:
        r = traced_apply(thunk, [])
    finally:
        if prev is None:
            del I.apply
        else:
            I.apply = prev  # type: ignore[method-assign]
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
