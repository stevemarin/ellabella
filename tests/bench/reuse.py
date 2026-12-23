"""Research for 125b: where generated code could reuse a cell it takes apart.

    python3 tests/bench/reuse.py [-v] [GOLDEN ...]

Perceus (Koka) reuses a cell whose reference count is 1 where a function
takes it apart, so a map over a list it owns builds its result in place.
Generated code could know the same without counts when a list is made and
consumed inside it. This scans the generated code the experiments print
(each `(...) in tests/golden/*.out, as text, so it sees what generating made
and nothing of how it ran) and counts, for each function a block defines:

  taken apart   a parameter every use of which is car, cdr, null?, pair?,
                nth or the parameter's own recursion (its cdr passed on in
                the same place): the function walks it, and its cells are
                dead once walked
  rebuilding    such a function that also allocates (cons, list): a cell
                to reuse into
  owned         where the list the function walks comes from, at the calls
                that start the walk (and its own calls given a list other
                than its parameter's cdr): made here (cons, list, range, map,
                a function of the block that allocates, or a variable
                let-bound to one), an input (a parameter of an enclosing
                function: the caller's, which may share it), nil, or a call
                of something else

A cell is reusable only where all three hold: its function rebuilds, and the
list is made in the generated code (owned), so no one else holds it. -v
prints each function found.
"""

import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any

Sexp = Any  # an atom (str) or a list of Sexp

ROOT = Path(__file__).resolve().parent.parent.parent
MAKERS = {"cons", "list", "range", "map", "append", "reverse", "filter", "vector->list", "list-copy", "cons*"}
WALKS = {"car", "cdr", "null?", "pair?", "nth", "cadr", "cddr", "caddr", "length"}
ALLOCS = {"cons", "list"}


def blocks(text: str) -> list[str]:
    """Each `(...) in text: the printed code values."""
    out, i = [], 0
    while (i := text.find("`(", i)) >= 0:
        depth, j, in_str = 0, i + 1, False
        while j < len(text):
            c = text[j]
            if in_str:
                if c == "\\":
                    j += 1
                elif c == '"':
                    in_str = False
            elif c == '"':
                in_str = True
            elif c == "(":
                depth += 1
            elif c == ")":
                depth -= 1
                if depth == 0:
                    break
            j += 1
        out.append(text[i + 1 : j + 1])
        i = j + 1
    return out


TOKEN = re.compile(r'"(?:[^"\\]|\\.)*"|[()]|[^\s()]+')


def parse(s: str) -> Sexp:
    toks = TOKEN.findall(s)
    pos = 0

    def form() -> Sexp:
        nonlocal pos
        t = toks[pos]
        pos += 1
        if t != "(":
            return t
        xs = []
        while pos < len(toks) and toks[pos] != ")":
            xs.append(form())
        pos += 1
        return xs

    return form() if toks else None


def head(x: Sexp) -> str | None:
    return x[0] if isinstance(x, list) and x and isinstance(x[0], str) else None


def uses(p: str, x: Sexp, fname: str | None = None, idx: int | None = None) -> list[str]:
    """How each occurrence of p in x is used: 'walk', 'pass' (its cdr to fname at idx) or 'whole'."""
    if x == p:
        return ["whole"]
    if not isinstance(x, list):
        return []
    h = head(x)
    if h in ("fn",) and isinstance(x[1], list) and p in x[1]:
        return []  # shadowed
    if h in WALKS and len(x) >= 2 and x[1] == p:
        return ["walk"] + [u for y in x[2:] for u in uses(p, y)]
    out = []
    for k, y in enumerate(x):
        if h == fname and k - 1 == idx and y == ["cdr", p]:
            out.append("pass")
        else:
            out += uses(p, y)
    return out


def allocates(x: Sexp) -> int:
    """cons and list forms in x, not inside an inner fn."""
    if not isinstance(x, list):
        return 0
    if head(x) == "fn":
        return 0
    return (1 if head(x) in ALLOCS else 0) + sum(allocates(y) for y in x)


def functions(x: Sexp, scope: dict[str, Sexp], params: set[str], out: list[Any]) -> None:
    """Each (name, params, body, starts) a block defines; scope maps let-bound names to their values."""
    if not isinstance(x, list):
        return
    h = head(x)
    if h == "letrec" and len(x) >= 3:
        binds = [x[1:3]] if isinstance(x[1], str) else [b for b in x[1] if isinstance(b, list) and len(b) == 2]
        body = x[3] if isinstance(x[1], str) else x[2]
        for name, f in binds:
            if head(f) == "fn" and isinstance(f[1], list):
                starts = calls(name, body) + [c for g in binds for c in calls(name, g[1])]   # its own calls too
                out.append((name, f[1], f[2], starts, dict(scope), set(params)))
                functions(f[2], scope, params | set(f[1]), out)
        functions(body, scope, params, out)
        return
    if h == "fn" and isinstance(x[1], list):
        for y in x[2:]:
            functions(y, scope, params | set(x[1]), out)
        return
    if h == "let" and len(x) == 4 and isinstance(x[1], str):
        functions(x[2], scope, params, out)
        functions(x[3], {**scope, x[1]: x[2]}, params - {x[1]}, out)
        return
    for y in x:
        functions(y, scope, params, out)


def calls(name: str, x: Sexp) -> list[Sexp]:
    if not isinstance(x, list):
        return []
    here = [x[1:]] if head(x) == name else []
    if head(x) == "fn" and isinstance(x[1], list) and name in x[1]:
        return here
    return here + [c for y in x for c in calls(name, y)]


def origin(e: Sexp, scope: dict[str, Sexp], params: set[str], makers: set[str], p: str) -> str:
    if e in ("nil", "'()"):
        return "nil"
    if isinstance(e, str):
        if e in scope:
            return origin(scope[e], scope, params, makers, p)
        return "input" if e in params else "unknown"
    h = head(e)
    if h == "cdr" and e[1:] == [p]:
        return "itself"  # its own walk, passed on
    if h in MAKERS or h in makers:  # a block's function that allocates returns what it made
        return "made"
    if h == "quote":
        return "constant"
    return "call"


def main(argv: list[str]) -> int:
    verbose = "-v" in argv
    files = [Path(a) for a in argv if a != "-v"] or [  # a --compile twin prints the same code
        p for p in sorted((ROOT / "tests" / "golden").glob("*.out")) if not p.name.endswith("--compile.out")]
    counts: Counter[str] = Counter()
    for path in files:
        for b in blocks(path.read_text()):
            tree = parse(b)
            found: list[Any] = []
            functions(tree, {}, set(), found)
            makers = {name for name, ps, body, *_ in found if allocates(body) > 0}
            for name, ps, body, starts, scope, params in found:
                counts["functions"] += 1
                for i, p in enumerate(ps):
                    us = uses(p, body, fname=name, idx=i)
                    if "walk" not in us or "whole" in us:
                        continue
                    counts["taken apart"] += 1
                    rebuild = allocates(body) > 0
                    origins = sorted({origin(s[i], scope, params, makers, p) for s in starts if i < len(s)} - {"itself"})
                    counts["rebuilding"] += rebuild
                    for o in origins:
                        counts["from " + o] += 1
                    if rebuild and "made" in origins:
                        counts["reusable"] += 1
                    if verbose:
                        print(f"{path.name}: {name}({p}) rebuilds={rebuild} from={','.join(origins) or '-'}")
    print(f"{len(files)} goldens: {counts['functions']} functions; {counts['taken apart']} take a parameter apart, "
          f"{counts['rebuilding']} of them allocating; the walked list from: "
          + ", ".join(f"{k[5:]} {v}" for k, v in sorted(counts.items()) if k.startswith("from "))
          + f"; reusable (rebuilding, walking a list made here): {counts['reusable']}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
