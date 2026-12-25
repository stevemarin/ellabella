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


CMD = [*EB, "--interpret"]


def run(name: str) -> tuple[str, Counts | None, list[str], bool, Types]:
    def job() -> tuple[str, int]:
        r = memo.run(
            [*CMD, "--erase-check", experiment(name)],
            capture_output=True,
            text=True,
            cwd=ROOT,
            timeout=7200,  # 136 takes 25 to 60 minutes, by what else runs
            check=False,
            env=ENV,
        )
        return r.stdout + r.stderr, r.returncode

    stderr, code = memo.memo(key(name), job, memo.beside(name))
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


def key(name: str) -> list[str]:
    return ["erasure", name]


def main(argv: list[str]) -> int:
    only = [a for a in argv[1:] if not a.startswith("--")]
    names = experiments(only)
    results = memo.pmap(run, names, key)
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
