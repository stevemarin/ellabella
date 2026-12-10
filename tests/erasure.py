#!/usr/bin/env python3
"""Differential tests against erasure (experiment 31): run every experiment
with --erase-check, which compares each (run c) with c's erasure, the value
of the unstaged program (brackets and escapes removed), on every call made
through it. Prints a table; exit 1 if any experiment disagrees with its
erasure.

  python3 tests/erasure.py            every experiment
  python3 tests/erasure.py 01 17      only those whose names start so
"""

import os
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

# runs erased, not erasable, calls compared, mismatches, staging errors
type Counts = tuple[int, int, int, int, int]

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXP = os.path.join(ROOT, "experiments")
SUMMARY = re.compile(
    r"erasure: (\d+) runs erased, (\d+) not erasable, (\d+) calls compared, (\d+) mismatches, (\d+) staging errors"
)

# Disagreements an experiment makes on purpose, to show the check finding them.
EXPECTED = {"31-builders": 1}


def run(name: str) -> tuple[str, Counts | None, list[str], bool]:
    r = subprocess.run(
        [
            sys.executable,
            os.path.join(ROOT, "msp.py"),
            "--erase-check",
            os.path.join(EXP, name + ".msp"),
        ],
        capture_output=True,
        text=True,
        cwd=ROOT,
        timeout=3600,
        check=False,
    )
    m = SUMMARY.search(r.stderr)
    details = [line.strip() for line in r.stderr.splitlines() if line.startswith("  ")]
    failed = r.returncode != 0
    counts: Counts | None = None
    if m:
        a, b, c, d, e = (int(x) for x in m.groups())
        counts = (a, b, c, d, e)
    return name, counts, details, failed


def main(argv: list[str]) -> int:
    only = argv[1:]
    names = sorted(
        f[:-4]
        for f in os.listdir(EXP)
        if f.endswith(".msp") and (not only or any(f.startswith(o) for o in only))
    )
    with ThreadPoolExecutor(max_workers=os.cpu_count()) as ex:
        results = list(ex.map(run, names))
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
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
