#!/usr/bin/env python3
"""Differential tests against erasure (experiment 31): run every experiment
with --erase-check, which compares each (run c) with c's erasure, the value
of the unstaged program (brackets and escapes removed), on every call made
through it. Prints a table; exit 1 if any experiment disagrees with its
erasure.

Each piece of generated code (a run's, a function f[k]) is also typed by
the program's checker and compared with the type its erasure has there
(118b, docs/staged-types.md §6): the table's typed, agree and disagree
columns; a disagreement fails the run too, as a counterexample to §6 or a
checker bug. Untyped pieces (the erasure's type or the code's is any)
compare nothing.

  python3 tests/erasure.py            every experiment
  python3 tests/erasure.py 01 17      only those whose names start so

The native program runs them, interpreting; it prints the report last, on
stdout. 15-wall-clock's counts follow the clock.
"""

import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import memo
from golden import EB, ENV, ROOT, experiment, experiments

# runs erased, not erasable, calls compared, mismatches, staging errors
type Counts = tuple[int, int, int, int, int]
# generated pieces typed, agreeing, disagreeing, untyped (118b)
type Types = tuple[int, int, int, int]

SUMMARY = re.compile(
    r"erasure: (\d+) runs erased, (\d+) not erasable, (\d+) calls compared, (\d+) mismatches, (\d+) staging errors"
)

TYPES = re.compile(
    r"erasure types: (\d+) generated pieces typed, (\d+) agree with their erasure, (\d+) disagree, (\d+) untyped"
)

# Disagreements an experiment makes on purpose, to show the check finding them.
# (118b's planted type disagreement is in 118b/staged.ella, which its
# experiment runs under --erase-check itself: its golden shows it.)
EXPECTED = {"31-builders": 1}
EXPECTED_TYPES: dict[str, int] = {}

# The long ones in parts (162), each comparing every Nth call, which run
# beside each other: how many. Each runs the whole program, so a part takes
# at least what the program takes without the check.
PARTS = {"136-vector-types": 8, "136a-narrow-lanes": 8, "137-intrinsics": 4}


CMD = [*EB, "--interpret"]


type Part = tuple[str, int]


def run(part: Part) -> tuple[str, Counts | None, list[str], bool, Types]:
    name, k = part
    parts = PARTS.get(name, 1)

    def job() -> tuple[str, int]:
        r = memo.run(
            [*CMD, "--erase-check", *([f"--erase-part={k}/{parts}"] if parts > 1 else []), experiment(name)],
            capture_output=True,
            text=True,
            cwd=ROOT,
            timeout=3600,
            check=False,
            env=ENV,
        )
        return r.stdout + r.stderr, r.returncode

    stderr, code = memo.memo(key(part), job, memo.beside(name))
    found = SUMMARY.findall(stderr)  # the last: a program's own output may show another's (113)
    m = found[-1] if found else None
    details = [line.strip() for line in stderr.splitlines()
               if line.startswith(("  MISMATCH ", "  not erasable: ", "  TYPE MISMATCH "))]  # fmt: skip
    tfound = TYPES.findall(stderr)
    types: Types = (0, 0, 0, 0)
    if tfound:
        t = [int(x) for x in tfound[-1]]
        types = (t[0], t[1], t[2], t[3])
    failed = code != 0
    counts: Counts | None = None
    if m:
        a, b, c, d, e = (int(x) for x in m)
        counts = (a, b, c, d, e)
    return name, counts, details, failed, types


def key(part: Part) -> list[str]:
    name, k = part
    return ["erasure", name, *([f"{k}/{PARTS[name]}"] if name in PARTS else [])]


type Result = tuple[str, Counts | None, list[str], bool, Types]


def whole(rs: list[Result]) -> Result:
    """An experiment's result from its parts': the calls compared and what
    differs are theirs together; its runs, and the pieces typed, each has."""
    name, counts, _, _, types = rs[0]
    details = list(dict.fromkeys(d for r in rs for d in r[2]))
    all_counts = [r[1] for r in rs if r[1] is not None]
    if counts is None or len(all_counts) < len(rs):
        return name, None, details, True, types
    calls, mism, sterr = (sum(c[i] for c in all_counts) for i in (2, 3, 4))
    return name, (counts[0], counts[1], calls, mism, sterr), details, any(r[3] for r in rs), types


def main(argv: list[str]) -> int:
    only = [a for a in argv[1:] if not a.startswith("--")]
    names = experiments(only)
    parts = [(n, k) for n in names for k in range(PARTS.get(n, 1))]
    ran = memo.pmap(run, parts, key)
    results = [whole([r for r, (n, _) in zip(ran, parts) if n == name]) for name in names]
    total = [0, 0, 0, 0, 0]
    ttotal = [0, 0, 0, 0]
    bad = 0
    print(
        f"{'experiment':32} {'runs':>5} {'calls':>6} {'not erasable':>13} {'mismatches':>11} {'staging err':>12}"
        f" {'typed':>6} {'agree':>6} {'disagree':>9}"
    )
    for name, counts, details, failed, types in results:
        if counts is None:
            print(f"{name:32} (no summary: the program failed)")
            bad += 1
            continue
        runs, noterase, calls, mism, sterr = counts
        total = [a + b for a, b in zip(total, counts)]
        ttotal = [a + b for a, b in zip(ttotal, types)]
        expected = EXPECTED.get(name, 0)
        texpected = EXPECTED_TYPES.get(name, 0)
        mark = (
            "  FAILED"
            if failed
            else "  (expected)"
            if (mism or types[2]) and mism == expected and types[2] == texpected
            else ""
        )
        print(
            f"{name:32} {runs:>5} {calls:>6} {noterase:>13} {mism:>11} {sterr:>12}"
            f" {types[0]:>6} {types[1]:>6} {types[2]:>9}{mark}"
        )
        for d in details:
            print("    " + d)
        bad += mism != expected or types[2] != texpected or failed
    print(
        f"{'total':32} {total[0]:>5} {total[2]:>6} {total[1]:>13} {total[3]:>11} {total[4]:>12}"
        f" {ttotal[0]:>6} {ttotal[1]:>6} {ttotal[2]:>9}"
    )
    print(f"generated pieces untyped (the erasure's type or the code's any): {ttotal[3]}")
    print(memo.summary())
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
