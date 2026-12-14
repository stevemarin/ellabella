#!/usr/bin/env python3
"""The evaluator in eb (52) against the goldens: every experiment, run with
--eval=eb, should print what the prototype's evaluator prints (its
interpreted golden, timings masked the same way). A table of what passes,
what differs and how long each took; with -v, the first lines of each
difference.

  python3 tests/evaleb.py [-v] [NN ...]
"""

import difflib
import os
import re
import subprocess
import sys

import memo
from golden import ENV, EXP, GOLD, MSP, ROOT, experiment, mask

TIMEOUT = 3600  # 69 and 70 take 20-30 min each here when the machine is full
# live-peak's "ideal peak" counts what the evaluator's own stack keeps alive:
# since 72 eval.eb's tail calls drop a finished caller's environment, which
# the prototype's evaluator keeps (21b, 21c), so the number is the evaluator's.
_IDEAL = re.compile(r"ideal peak \d+")


def same(want: str, out: str) -> bool:
    return _IDEAL.sub("ideal peak #", want) == _IDEAL.sub("ideal peak #", out)


def run(name: str) -> tuple[str, str, float]:
    def job() -> str:
        r = memo.run(
            [*MSP, "--eval=eb", experiment(name)],
            capture_output=True,
            text=True,
            cwd=ROOT,
            timeout=TIMEOUT,
            check=False,
            env={**ENV, "MSP_CHECK_CORE": "1"},
        )
        return mask(r.stdout + r.stderr)

    try:
        out = memo.memo(["evaleb", name], job, memo.beside(name))
    except subprocess.TimeoutExpired:  # not kept: the next run tries again
        out = f"!! timed out after {TIMEOUT} s\n"
    return name, out, memo.seconds(["evaleb", name]) or 0.0


def main(argv: list[str]) -> int:
    verbose = "-v" in argv
    only = [a for a in argv[1:] if not a.startswith("-")]
    names = sorted(
        os.path.splitext(f)[0]
        for f in os.listdir(EXP)
        if f.endswith((".msp", ".ella")) and (not only or any(f.startswith(o) for o in only))
    )
    results = memo.pmap(run, names, lambda n: ["evaleb", n])
    failed = 0
    for name, out, secs in results:
        with open(os.path.join(GOLD, name + ".out")) as f:
            want = f.read()
        ok = same(want, out)
        failed += not ok
        print(f"{name:32} {'same' if ok else 'DIFFERS':8} {secs:7.1f} s")
        if not ok and verbose:
            diff = difflib.unified_diff(want.splitlines(True), out.splitlines(True), n=0)
            sys.stdout.writelines(["    " + d for d in list(diff)[2:14]])
    print(f"{len(results) - failed}/{len(results)} print what the prototype's evaluator prints")
    print(memo.summary())
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
