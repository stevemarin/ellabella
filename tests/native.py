#!/usr/bin/env python3
"""The native evaluator (58) against the goldens: every experiment run with
`ellabella2 --native`, its output compared with the interpreted golden
output. The prototype still expands each program (names, splices and
modules are 60); lib/native.eb, compiled to C, evaluates what it expands
to, brackets, placement and generation included (59). An experiment stops
where it first calls what isn't native: a retired consumer (the C back end,
check, the meters, images) or what 60 brings.

  python3 tests/native.py [-v] [NN ...]   -v: the first difference of each

An experiment is `same` (its whole output), or it differs: at the line
where it stops agreeing, with what native printed there. The summary
counts each, and the exit status is 1 if an experiment in NATIVE, which
agreed when it was recorded, no longer does.
"""

import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

from golden import ENV, EXP, GOLD, MSP, ROOT, experiment, mask

# what agrees whole, as of experiment 59
NATIVE = [
    *("01-power", "02-interpreter-to-compiler", "03-macros", "04-partially-static"),
    *("05-let-insertion", "05b-let-insertion-cps", "06-regex", "07-three-stages"),
    *("08-autodiff", "08b-autodiff-cps", "09-limits", "10-deriving", "12-scope-check"),
    *("13-genlet", "14-binders-and-constants", "16-the-trick", "17-streams"),
    *("18-query-compiler", "19-self-interpreter", "22a-names-by-content", "44-surface-syntax"),
    *("52-evaluator-in-eb", "53-building-in-eb", "54-placement-in-eb"),
    *("55-names-and-splices-in-eb", "58-native-evaluator", "59-native-staging"),
]


def run(name: str) -> tuple[str, str]:
    r = subprocess.run(
        [*MSP, "--native", experiment(name)],
        capture_output=True,
        text=True,
        cwd=ROOT,
        timeout=1800,
        check=False,
        env=ENV,
    )
    return name, mask(r.stdout + r.stderr)


def golden(name: str) -> list[str]:
    with open(os.path.join(GOLD, name + ".out")) as f:
        return f.read().splitlines()


def compare(name: str, out: str) -> tuple[bool, int, str, str]:
    """-> (same, the lines that agree, the golden line there, native's)"""
    want = golden(name)
    got = out.splitlines()
    n = 0
    while n < len(want) and n < len(got) and want[n] == got[n]:
        n += 1
    same = n == len(want) == len(got)
    w = want[n] if n < len(want) else "(end)"
    g = got[n] if n < len(got) else "(end)"
    return same, n, w, g


def main(argv: list[str]) -> int:
    verbose = "-v" in argv
    only = [a for a in argv[1:] if not a.startswith("-")]
    names = sorted(
        os.path.splitext(f)[0]
        for f in os.listdir(EXP)
        if f.endswith((".msp", ".ella")) and (not only or any(f.startswith(o) for o in only))
    )
    if not names:
        return 0
    first = [run(names[0])]  # builds the native evaluator, once
    with ThreadPoolExecutor(max_workers=os.cpu_count() or 4) as pool:
        results = first + list(pool.map(run, names[1:]))
    same_n, broken = 0, []
    for name, out in results:
        same, n, w, g = compare(name, out)
        same_n += same
        total = len(golden(name))
        print(f"{name:34} {'same' if same else f'{n}/{total} lines, then'}"
              + ("" if same else f"  native: {g[:90]}"))  # fmt: skip
        if verbose and not same:
            print(f"{'':34}   golden: {w[:90]}")
        if name in NATIVE and not same:
            broken.append(name)
    print(f"{same_n}/{len(results)} experiments print what the goldens print, natively")
    if broken:
        print("no longer the same: " + " ".join(broken))
    return 1 if broken else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
