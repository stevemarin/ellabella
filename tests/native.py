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
  python3 tests/native.py --self       run by eb1, the native program the native
                                       program builds itself (62), not by eb0,
                                       which the prototype builds; and eb1
                                       builds eb2, the same (S4, 62b)

The summary counts the experiments native runs whole: their golden is the
interpreted one.
"""

import difflib
import os
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

from golden import ENV, EXP, GOLD, MSP, ROOT, experiment, mask

sys.path.insert(0, os.path.join(ROOT, "src"))

from ellabella2 import native

MODE = ["--native"]


def run(name: str) -> tuple[str, str]:
    r = subprocess.run(
        [*MSP, *MODE, experiment(name)],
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


def same_c_for_itself() -> str | None:
    """With --self: the C eb0 writes for the native program, natively, and
    the C the prototype writes for it, from the same program, compared byte
    for byte. -> what differs, or None"""
    path = os.path.join(ROOT, "build", "native", "self-c.msp")
    with open(path, "w") as f:
        f.write(native.build_source().replace("\n(hosted-exe", "\n(print (hosted-c", 1).rstrip() + ")\n")
    outs = []
    for mode in (["--unchecked"], ["--native"]):
        r = subprocess.run([*MSP, *mode, path], capture_output=True, cwd=ROOT, timeout=1800, check=False, env=ENV)
        outs.append(r.stdout + r.stderr)
    if outs[0] != outs[1]:
        return f"eb0's C for itself differs from the prototype's ({len(outs[1])} bytes, against {len(outs[0])})"
    print(f"eb0's C for itself: {len(outs[0])} bytes, the prototype's byte for byte")
    return None


def fixed_point() -> str | None:
    """With --self (S4, 62b): eb1 builds eb2 with `--build`, as eb0 built
    eb1, compiling it afresh in an empty directory: eb2's C is eb1's, and
    the program the same. -> what differs, or None"""
    eb1 = native.rebuild(native.exe_path())[-1]  # eb0's: c-compile names it by its C's digest
    with tempfile.TemporaryDirectory() as tmp:
        eb2 = native.rebuild(native.self_path(), tmp)[-1]
        if os.path.basename(eb2) != os.path.basename(eb1):
            return f"eb2's C isn't eb1's: {os.path.basename(eb2)}, eb1 {os.path.basename(eb1)}"
        for a, b in ((eb1 + ".c", eb2 + ".c"), (eb1, eb2)):
            with open(a, "rb") as f, open(b, "rb") as g:
                if f.read() != g.read():
                    return f"eb2 isn't eb1: {os.path.basename(b)} differs"
    print(f"eb1 builds eb2: its C eb1's byte for byte ({os.path.basename(eb2)}.c), and the same program")
    return None


def builtins_current() -> str | None:
    """builtins.eb's prims are the prototype's primitives (62b), those a
    datum can write. -> what differs, or None"""
    from ellabella2.interp import Interp
    from ellabella2.syntax import NAMES

    have = {x.name for x in Interp().orig if not set(x.name) & set("()[]`~'\";")}
    listed = set(NAMES["prims"])
    if have == listed:
        return None
    return ("builtins.eb's prims aren't the prototype's: missing " + " ".join(sorted(have - listed))
            + "; extra " + " ".join(sorted(listed - have)))  # fmt: skip


def main(argv: list[str]) -> int:
    update = "--update" in argv
    verbose = "-v" in argv
    if "--self" in argv:
        MODE[:] = ["--native-self"]
    only = [a for a in argv[1:] if not a.startswith("-")]
    names = sorted(
        os.path.splitext(f)[0]
        for f in os.listdir(EXP)
        if f.endswith((".msp", ".ella")) and (not only or any(f.startswith(o) for o in only))
    )
    if not names:
        return 0
    first = [run(names[0])]  # builds the native program (and with --self, eb1), once
    with ThreadPoolExecutor(max_workers=os.cpu_count() or 4) as pool:
        results = first + list(pool.map(run, names[1:]))
    whole, failed = 0, 0
    stale = builtins_current()
    if stale:
        print("FAIL " + stale)
        failed += 1
    if MODE == ["--native-self"]:
        for differs in (same_c_for_itself(), fixed_point()):
            if differs:
                print("FAIL " + differs)
                failed += 1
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
