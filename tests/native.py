#!/usr/bin/env python3
"""The native implementation's golden harness (61): every experiment run
with `ellabella2 --native`, what it prints compared with native's golden.
lib/native.eb, compiled to C, reads the program, expands it (names,
splices and modules, 60), evaluates it, brackets, placement and generation
included (59), and prints values and code (61), with no Python.

Native's golden is the interpreted golden, tests/golden/NN.out, unless
native prints something else: then it is tests/golden/NN--native.out. An
experiment prints something else when it calls what isn't native, a
retired consumer (the C back end, check, the meters, images, the hosted
tier's Python side): it stops there, and its golden records where.

  python3 tests/native.py              compare; exit 1 on any difference
  python3 tests/native.py --update     record the current outputs
  python3 tests/native.py -v           and each one's first difference from
                                       the interpreted golden
  python3 tests/native.py 06 17        only the experiments whose names start so

The summary counts the experiments native runs whole: their golden is the
interpreted one.
"""

import difflib
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

from golden import ENV, EXP, GOLD, MSP, ROOT, experiment, mask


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


def read(path: str) -> str:
    if not os.path.exists(path):
        return ""
    with open(path) as f:
        return f.read()


def first_difference(want: str, got: str) -> tuple[int, str, str]:
    """-> (the lines that agree, the golden line there, native's)"""
    w, g = want.splitlines(), got.splitlines()
    n = 0
    while n < len(w) and n < len(g) and w[n] == g[n]:
        n += 1
    return n, w[n] if n < len(w) else "(end)", g[n] if n < len(g) else "(end)"


def main(argv: list[str]) -> int:
    update = "--update" in argv
    verbose = "-v" in argv
    only = [a for a in argv[1:] if not a.startswith("-")]
    names = sorted(
        os.path.splitext(f)[0]
        for f in os.listdir(EXP)
        if f.endswith((".msp", ".ella")) and (not only or any(f.startswith(o) for o in only))
    )
    if not names:
        return 0
    first = [run(names[0])]  # builds the native program, once
    with ThreadPoolExecutor(max_workers=os.cpu_count() or 4) as pool:
        results = first + list(pool.map(run, names[1:]))
    whole, failed = 0, 0
    for name, out in results:
        interpreted = read(os.path.join(GOLD, name + ".out"))
        own = os.path.join(GOLD, name + "--native.out")
        whole += out == interpreted
        if update:
            if out == interpreted:
                if os.path.exists(own):
                    os.remove(own)
            else:
                with open(own, "w") as f:
                    f.write(out)
        else:
            want = read(own) if os.path.exists(own) else interpreted
            if out != want:
                failed += 1
                print(f"FAIL {name} (native)")
                diff = difflib.unified_diff(want.splitlines(True), out.splitlines(True), "golden", "now", n=1)
                sys.stdout.writelines(list(diff)[:40])
                continue
        if verbose:
            n, w, g = first_difference(interpreted, out)
            total = len(interpreted.splitlines())
            print(f"{name:34} " + ("whole" if out == interpreted else f"{n}/{total} lines, then  native: {g[:80]}"))
            if out != interpreted:
                print(f"{'':34}   golden: {w[:80]}")
    print(f"{whole}/{len(results)} experiments run whole natively")
    if update:
        print(f"recorded {len(results)} native outputs, {len(results) - whole} of them their own")
    else:
        print(f"{len(results) - failed}/{len(results)} pass")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
