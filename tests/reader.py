#!/usr/bin/env python3
"""The reader in eb (56), native, against the prototype's: lib/read.eb is
compiled to a standalone program by the hosted tier (hosted-exe); it reads
every source file (the experiments, their modules, the prelude, lib/) and
prints each form as canonical text (dump-form). This harness writes the
prototype's reading of the same files in the same text, and compares.

  python3 tests/reader.py [-v]
"""

import difflib
import glob
import os
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from ellabella2.reader import Form, parse, tokenize
from ellabella2.values import Sym, show_float


def sources() -> list[str]:
    pats = ["experiments/*.msp", "experiments/*.eb", "experiments/*/*.msp", "experiments/*/*.eb",
            "prelude.eb", "base.eb", "builtins.eb", "lib/*.eb"]  # fmt: skip
    return sorted({os.path.join(ROOT, p) for pat in pats for p in glob.glob(os.path.join(ROOT, pat))})


def escape(s: str) -> str:
    out = []
    for b in s.encode():
        if b == 92:
            out.append("\\\\")
        elif b == 34:
            out.append('\\"')
        elif b == 10:
            out.append("\\n")
        elif b < 32 or b > 126:
            out.append(f"\\x{b:02x}")
        else:
            out.append(chr(b))
    return "".join(out)


def dump(x: object) -> str:
    """lib/read.eb's dump-form, of the prototype's reading."""
    if isinstance(x, Form):
        return "(" + str(x.pos[1] if x.pos else 0) + ":" + "".join(" " + dump(y) for y in x) + ")"
    if x is True:
        return "#t"
    if x is False:
        return "#f"
    if x is None:
        return "nil"
    if isinstance(x, int):
        return str(x)
    if isinstance(x, float):  # (80)
        return show_float(x)
    if isinstance(x, Sym):
        return x.name
    if isinstance(x, str):
        return '"' + escape(x) + '"'
    raise TypeError(f"can't dump {x!r}")


def prototype(paths: list[str]) -> str:
    out = []
    for p in paths:
        out.append("== " + p)
        with open(p) as f:
            out.extend(dump(x) for x in parse(tokenize(f.read()), os.path.basename(p)))
    return "\n".join(out) + "\n"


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
                "                             (read-forms (read-file p) p))))\n"
                f"            (list {quoted}))\n"
                "       nil))))\n"
            )
        t0 = time.time()
        r = subprocess.run(
            [sys.executable, "-m", "ellabella2", driver],
            capture_output=True, text=True, cwd=ROOT, check=False,
            env={**os.environ, "PYTHONPATH": os.path.join(ROOT, "src")},
        )  # fmt: skip
        if r.returncode or r.stdout.startswith("!!"):
            sys.exit(f"the native reader failed:\n{r.stdout[-3000:]}{r.stderr[-3000:]}")
        return r.stdout, time.time() - t0


def main(argv: list[str]) -> int:
    paths = sources()
    want = prototype(paths)
    got, secs = native(paths)
    wf, gf = want.split("\n== "), got.split("\n== ")
    same = sum(a == b for a, b in zip(wf, gf))
    if want != got:
        sys.stdout.writelines(list(difflib.unified_diff(
            want.splitlines(True), got.splitlines(True), "prototype", "native", n=1))[:40])  # fmt: skip
    forms = want.count("\n") - len(paths)
    print(f"{same}/{len(paths)} files read alike ({forms} forms); building and running the native reader took {secs:.1f} s")
    return 0 if want == got else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
