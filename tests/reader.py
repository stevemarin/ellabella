#!/usr/bin/env python3
"""The reader in eb (56), native, against the prototype's reading: lib/read.eb
is compiled to a standalone program by the hosted tier (hosted-exe); it reads
every experiment's source (the experiments and their modules, in the
S-expression syntax) and prints each form as canonical text (dump-form).
tests/golden/reader.out is the prototype's reading of the same files in the
same text, recorded when it retired (2026-12-14); since then a new or
changed source is recorded with --update, from the native reader.

  python3 tests/reader.py [--update]
"""

import difflib
import glob
import os
import sys
import tempfile
import time

import memo
from golden import EB, ENV, GOLD, ROOT

GOLDEN = os.path.join(GOLD, "reader.out")


def sources() -> list[str]:
    """The files read, relative to the repository."""
    pats = ["experiments/*.msp", "experiments/*.eb", "experiments/*/*.msp", "experiments/*/*.eb"]
    return sorted({os.path.relpath(p, ROOT) for pat in pats for p in glob.glob(os.path.join(ROOT, pat))})


def native(paths: list[str]) -> tuple[str, float]:
    """Build the reader as a program and run it on paths (c-exec) -> (what
    it printed, seconds for the whole: building it, then running it)."""
    with tempfile.TemporaryDirectory() as d:
        driver = os.path.join(d, "driver.msp")
        quoted = " ".join('"' + p + '"' for p in paths)
        with open(driver, "w") as f:
            f.write(
                f'(import "{ROOT}/lib/read.eb")\n'
                "(print (c-exec (hosted-exe\n"
                "  `(do (map (fn (p) (do (print (string-append \"== \" p))\n"
                "                        (map (fn (x) (print (dump-form x)))\n"
                f'                             (read-forms (read-file (string-append "{ROOT}/" p)) p))))\n'
                f"            (list {quoted}))\n"
                "       nil))))\n"
            )
        t0 = time.time()
        r = memo.run([*EB, driver], capture_output=True, text=True, cwd=ROOT, check=False, env=ENV)
        if r.returncode or r.stdout.startswith("!!"):
            sys.exit(f"the native reader failed:\n{r.stdout[-3000:]}{r.stderr[-3000:]}")
        return r.stdout, time.time() - t0


def main(argv: list[str]) -> int:
    paths = sources()
    got, secs = native(paths)
    if "--update" in argv:
        with open(GOLDEN, "w") as f:
            f.write(got)
        print(f"recorded the native reader's reading of {len(paths)} files")
        return 0
    with open(GOLDEN) as f:
        want = f.read()
    wf, gf = want.split("\n== "), got.split("\n== ")
    same = sum(a == b for a, b in zip(wf, gf))
    if want != got:
        sys.stdout.writelines(list(difflib.unified_diff(
            want.splitlines(True), got.splitlines(True), "golden", "native", n=1))[:40])  # fmt: skip
    forms = want.count("\n") - len(paths)
    print(f"{same}/{len(paths)} files read as recorded ({forms} forms); building and running the native reader took {secs:.1f} s")
    return 0 if want == got else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
