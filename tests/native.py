#!/usr/bin/env python3
"""The native implementation's golden harness (61): every experiment run
with `ellabella2 --interpret`, the native program interpreting it, what it prints compared with native's golden.
lib/native.eb, compiled to C, reads the program, expands it (names,
splices and modules, 60), evaluates it, brackets, placement and generation
included (59), and prints values and code (61), with no Python.

Native's golden is the interpreted golden, tests/golden/NN.out, unless
native prints something else: then it is tests/golden/NN--native.out. An
experiment prints something else where it measures the implementation (the
meters count the native heap, images are its text, timings) and where the
native program does differ (a quoted constant is made once, maps are hash
tables). Since 66 none stops early: the summary counts those whose output
ends in an error their interpreted golden doesn't (66's acceptance test).

  python3 tests/native.py              compare; exit 1 on any difference
  python3 tests/native.py --update     record the current outputs
  python3 tests/native.py -v           and each one's first difference from
                                       the interpreted golden
  python3 tests/native.py 06 17        only the experiments whose names start so
  python3 tests/native.py --compile    with --compile (63): what run runs and the
                                       module-level functions compiled to C;
                                       against the prototype's --compile golden,
                                       or tests/golden/NN--native-compile.out
  python3 tests/native.py --self       run by eb1, the native program the native
                                       program builds itself (62), not by eb0,
                                       which the prototype builds; and eb1
                                       builds eb2, the same (S4, 62b)

The summary counts the experiments native runs whole: their golden is the
interpreted one. With --compile it also counts those that print what the
native program prints interpreted, but for what compiling changes: timings
and step counts (compiled code doesn't count steps), and where an error was
(compiled code doesn't know where generated code came from).
"""

import difflib
import os
import re
import subprocess
import sys
import tempfile

import memo
from golden import ELLA, ENV, EXP, GOLD, MSP, ROOT, experiment, mask

sys.path.insert(0, os.path.join(ROOT, "src"))

from ellabella2 import native

MODE = ["--interpret"]  # the native program, interpreting
SUFFIX = ["", "--native"]  # the golden native is compared with, and its own


def as_interpreted(text: str) -> str:
    """text less what compiling changes (63): timings, step counts and error
    locations."""
    text = re.sub(r"(steps|time): (#time|\d+)", "#cost", text)
    return "\n".join(line for line in text.splitlines() if not re.match(r"\s+(at|in code generated at) ", line))


def run(name: str) -> tuple[str, str]:
    def job() -> str:
        r = memo.run(
            [*ELLA, *MODE, experiment(name)],
            capture_output=True,
            text=True,
            cwd=ROOT,
            timeout=1800,
            check=False,
            env=ENV,
        )
        return mask(r.stdout + r.stderr)

    return name, memo.memo(key(name), job, memo.beside(name))


def key(name: str) -> list[str]:
    return ["native", name, *MODE]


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
    for cmd in ([*MSP, "--unchecked"], [*ELLA, "--interpret"]):
        r = subprocess.run([*cmd, path], capture_output=True, cwd=ROOT, timeout=1800, check=False, env=ENV)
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


def ends_in_error(text: str) -> bool:
    """Does the output end in an error ("!! ..." and where it was)?"""
    tail = [ln for ln in text.splitlines() if ln.strip()][-4:]
    return any(ln.startswith("!! ") for ln in tail) and all(
        ln.startswith(("!! ", "  ")) for ln in tail[next(i for i, ln in enumerate(tail) if ln.startswith("!! ")):]
    )


def main(argv: list[str]) -> int:
    update = "--update" in argv
    verbose = "-v" in argv
    if "--self" in argv:
        MODE[:] = ["--native-self", "--interpret"]
    if "--compile" in argv:
        MODE[-1] = "--compile"
        SUFFIX[:] = ["--compile", "--native-compile"]
    only = [a for a in argv[1:] if not a.startswith("-")]
    names = sorted(
        os.path.splitext(f)[0]
        for f in os.listdir(EXP)
        if f.endswith((".msp", ".ella")) and (not only or any(f.startswith(o) for o in only))
    )
    if not names:
        return 0
    # the first job that runs builds the native program (and with --self, eb1), alone
    results = memo.pmap(run, names, key, first=True)
    whole, failed = 0, 0
    stale = builtins_current()
    if stale:
        print("FAIL " + stale)
        failed += 1
    if MODE[0] == "--native-self":
        for differs in (same_c_for_itself(), fixed_point()):
            if differs:
                print("FAIL " + differs)
                failed += 1
    as_native, stopped = 0, []
    for name, out in results:
        interpreted = read(os.path.join(GOLD, name + SUFFIX[0] + ".out"))
        own = os.path.join(GOLD, name + SUFFIX[1] + ".out")
        whole += out == interpreted
        if ends_in_error(out) and not ends_in_error(interpreted):
            stopped.append(name)
        if SUFFIX[0]:  # compiled: what native prints interpreted, but for what compiling changes
            nat = os.path.join(GOLD, name + "--native.out")
            native = read(nat) if os.path.exists(nat) else read(os.path.join(GOLD, name + ".out"))
            same = as_interpreted(out) == as_interpreted(native)
            as_native += same
            if verbose and not same:
                n, w, g = first_difference(as_interpreted(native), as_interpreted(out))
                print(f"{name:34} compiled differs from interpreted at line {n + 1}: {g[:60]}  (interpreted: {w[:60]})")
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
        if verbose and not SUFFIX[0]:
            n, w, g = first_difference(interpreted, out)
            total = len(interpreted.splitlines())
            print(f"{name:34} " + ("whole" if out == interpreted else f"{n}/{total} lines, then  native: {g[:80]}"))
            if out != interpreted:
                print(f"{'':34}   golden: {w[:80]}")
    print(f"{whole}/{len(results)} experiments run whole natively" + (" (their --compile golden)" if SUFFIX[0] else ""))
    print(f"{len(stopped)} stop early, on an error their golden doesn't have" + (": " + " ".join(stopped) if stopped else ""))
    if SUFFIX[0]:
        print(f"{as_native}/{len(results)} print what the native program prints interpreted, timings, step counts"
              " and error locations aside")
    if update:
        print(f"recorded {len(results)} native outputs, {len(results) - whole} of them their own")
    else:
        print(f"{len(results) - failed}/{len(results)} pass")
    print(memo.summary())
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
