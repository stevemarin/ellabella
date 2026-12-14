#!/usr/bin/env python3
"""Differential tests against erasure (experiment 31): run every experiment
with --erase-check, which compares each (run c) with c's erasure, the value
of the unstaged program (brackets and escapes removed), on every call made
through it. Prints a table; exit 1 if any experiment disagrees with its
erasure.

  python3 tests/erasure.py            every experiment
  python3 tests/erasure.py 01 17      only those whose names start so
  python3 tests/erasure.py --native   with the native program, interpreting
"""

import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import memo
from golden import ELLA, ENV, MSP, ROOT, experiment, experiments

# runs erased, not erasable, calls compared, mismatches, staging errors
type Counts = tuple[int, int, int, int, int]

SUMMARY = re.compile(
    r"erasure: (\d+) runs erased, (\d+) not erasable, (\d+) calls compared, (\d+) mismatches, (\d+) staging errors"
)

# Disagreements an experiment makes on purpose, to show the check finding them.
EXPECTED = {"31-builders": 1}


CMD = list(MSP)  # with --native, the native program, interpreting


def run(name: str) -> tuple[str, Counts | None, list[str], bool]:
    def job() -> tuple[str, int]:
        r = memo.run(
            [*CMD, "--erase-check", experiment(name)],
            capture_output=True,
            text=True,
            cwd=ROOT,
            timeout=3600,
            check=False,
            env=ENV,
        )
        # the prototype reports on stderr; the native program last, on stdout
        return (r.stderr if CMD == MSP else r.stdout + r.stderr), r.returncode

    stderr, code = memo.memo(key(name), job, memo.beside(name))
    m = SUMMARY.search(stderr)
    details = [line.strip() for line in stderr.splitlines() if line.startswith(("  MISMATCH ", "  not erasable: "))]
    failed = code != 0
    counts: Counts | None = None
    if m:
        a, b, c, d, e = (int(x) for x in m.groups())
        counts = (a, b, c, d, e)
    return name, counts, details, failed


def key(name: str) -> list[str]:
    return ["erasure", name, *CMD[len(MSP) - 1:]]


def main(argv: list[str]) -> int:
    if "--native" in argv:
        CMD[:] = [*ELLA, "--interpret"]
    only = [a for a in argv[1:] if not a.startswith("--")]
    names = experiments(only, prototype=CMD == MSP)
    results = memo.pmap(run, names, key)
    total = [0, 0, 0, 0, 0]
    bad = 0
    print(
        f"{'experiment':32} {'runs':>5} {'calls':>6} {'not erasable':>13} {'mismatches':>11} {'staging err':>12}"
    )
    for name, counts, details, failed in results:
        if counts is None:
            print(f"{name:32} (no summary: the program failed)")
            bad += 1
            continue
        runs, noterase, calls, mism, sterr = counts
        total = [a + b for a, b in zip(total, counts)]
        expected = EXPECTED.get(name, 0)
        mark = (
            "  FAILED"
            if failed
            else "  (expected)"
            if mism and mism == expected
            else ""
        )
        print(
            f"{name:32} {runs:>5} {calls:>6} {noterase:>13} {mism:>11} {sterr:>12}{mark}"
        )
        for d in details:
            print("    " + d)
        bad += mism != expected or failed
    print(
        f"{'total':32} {total[0]:>5} {total[2]:>6} {total[1]:>13} {total[3]:>11} {total[4]:>12}"
    )
    print(memo.summary())
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
