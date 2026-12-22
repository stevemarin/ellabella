#!/usr/bin/env python3
"""Golden tests: run every experiment with the native program (./eb),
interpreting and compiling, and compare what it prints with tests/golden/:
NN.out, interpreted, and NN--compile.out where compiling prints something
else (timings, step counts, what the meters count). Timings are masked,
since they change from run to run: a number and its time unit (with the
spaces before it, which change with its width, and the unit, which changes
with its size), and a ratio (2.5x, 3×) on a line that has one. Every
bracket is checked as Core (--check-core).

The goldens were the prototype's output until it retired (2026-12-14), and
where the native program printed something else (it measures itself: the
meters count its heap, images are its text) its own. Since then they are
what it prints.

  python3 tests/golden.py              compare; exit 1 on any difference
  python3 tests/golden.py --update     write the current outputs as golden
  python3 tests/golden.py 06 17        only the experiments whose names start so
  python3 tests/golden.py --interpret  only interpreted (--compile: only compiled)
  python3 tests/golden.py --check-inferred  interpreted, each inferred result
                                       checked (118c): the interpreted golden,
                                       step counts and error locations aside;
                                       51, 57, 62 (they print their own C) skipped
  python3 tests/golden.py --self       run by eb1, the native program the native
                                       program builds itself (62), not by eb0,
                                       which the seed builds (./eb); and eb1
                                       builds eb2, the same (S4, 62b)
  python3 tests/golden.py -v           and where compiled output differs from
                                       interpreted, but for what compiling changes
  python3 tests/golden.py --fresh      run every experiment, reusing no result

The summary counts the experiments that stop early, on an error their
interpreted golden doesn't have (66's acceptance test: none), and those
whose compiled output is the interpreted one but for what compiling changes:
timings and step counts (compiled code doesn't count steps), and where an
error was (compiled code doesn't know where generated code came from).

A run is reused while nothing it read has changed (tests/memo.py).
"""

import difflib
import os
import re
import resource
import subprocess
import sys
import tempfile

import memo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXP = os.path.join(ROOT, "experiments")
GOLD = os.path.join(ROOT, "tests", "golden")
CACHE = os.path.join(ROOT, "build", "native")
EB = [os.path.join(ROOT, "eb")]  # the command: the native program, built first if its sources changed
ENV = dict(os.environ)
MODES = {"": ["--interpret"], "--compile": [], "--check-inferred": ["--interpret", "--check-inferred"]}  # the golden's suffix -> the flags
ASKED = {"--check-inferred"}  # run only when asked
# what these print is the native program's own C or heap, which the checks change: not compared there
OWN_CODE = {"51-hosted-programs", "57-native-state", "62-native-hosted-tier"}


def experiments(only: list[str]) -> list[str]:
    """The experiments whose names start as one in only does (all, if
    none), -> their names."""
    return sorted(
        os.path.splitext(f)[0]
        for f in os.listdir(EXP)
        if f.endswith((".msp", ".ella")) and (not only or any(f.startswith(o) for o in only))
    )


def experiment(name: str) -> str:
    """The source of experiment name: .msp, or .ella in the surface syntax (44)."""
    path = os.path.join(EXP, name + ".msp")
    return path if os.path.exists(path) else os.path.join(EXP, name + ".ella")


def read(path: str) -> str:
    if not os.path.exists(path):
        return ""
    with open(path) as f:
        return f.read()


def golden(name: str, mode: str) -> str:
    """name's golden output in mode: compiled, NN--compile.out if there is one."""
    own = os.path.join(GOLD, name + mode + ".out")
    return read(own) if os.path.exists(own) else read(os.path.join(GOLD, name + ".out"))


_UNIT = r"(?:ns|µs|us|ms|s)\b"
_TIME = re.compile(r"\s*-?\d+(?:\.\d+)?(?:e[-+]?\d+)?( ?)(" + _UNIT + r")")
_RATIO = re.compile(r"\d+(?:\.\d+)?( ?)(×|x\b)")


def mask(text: str) -> str:
    out: list[str] = []
    for line in text.splitlines():
        timed = _TIME.search(line)
        line = _TIME.sub(" #time", line)
        if timed:
            line = _RATIO.sub(r"#\1\2", line)
        out.append(line)
    return "\n".join(out) + "\n"


SELF: list[str] = []  # with --self: ["--self"]


def run(name: str, mode: str) -> tuple[str, str, str]:
    def job() -> str:
        r = memo.run(
            [*EB, *SELF, *MODES[mode], "--check-core", experiment(name)],
            capture_output=True,
            text=True,
            cwd=ROOT,
            timeout=1800,
            check=False,
            env=ENV,
        )
        return mask(r.stdout + r.stderr)

    return name, mode, memo.memo(key(name, mode), job, memo.beside(name))


def key(name: str, mode: str) -> list[str]:
    return ["golden", name, mode, *SELF]


def as_interpreted(text: str) -> str:
    """text less what compiling changes (63): timings, step counts and error
    locations."""
    text = re.sub(r"(steps|time): (#time|\d+)", "#cost", text)
    return "\n".join(line for line in text.splitlines() if not re.match(r"\s+(at|in code generated at) ", line))


def steps_aside(text: str) -> str:
    """text, the numbers on a line that counts steps masked."""
    return "\n".join(re.sub(r"\d+", "#", ln) if "step" in ln else ln for ln in text.splitlines())


def ends_in_error(text: str) -> bool:
    """Does the output end in an error ("!! ..." and where it was)?"""
    tail = [ln for ln in text.splitlines() if ln.strip()][-4:]
    return any(ln.startswith("!! ") for ln in tail) and all(
        ln.startswith(("!! ", "  ")) for ln in tail[next(i for i, ln in enumerate(tail) if ln.startswith("!! ")):]
    )


def big_stack() -> None:
    """The evaluator recurses as the program does."""
    _, hard = resource.getrlimit(resource.RLIMIT_STACK)
    resource.setrlimit(resource.RLIMIT_STACK, (hard, hard))


def rebuild(exe: str, tmp: str | None = None) -> str:
    """`exe --build`: the native program built by exe (62b), in tmp's
    eb-c-<uid>/ if given -> the built program's path."""
    env = {**os.environ, "TMPDIR": tmp} if tmp else None
    r = subprocess.run([exe, "--build"], cwd=CACHE, capture_output=True, text=True,
                       preexec_fn=big_stack, check=False, env=env)  # fmt: skip
    lines = r.stdout.splitlines()
    if r.returncode != 0 or not lines or not os.path.exists(lines[-1]):
        raise RuntimeError("the native program didn't build itself:\n" + r.stdout + r.stderr)
    return lines[-1]


def fixed_point() -> str | None:
    """With --self (S4, 62b): eb0 builds eb1 with `--build`, and eb1 builds
    eb2, compiling it afresh in an empty directory: eb2's C is eb1's, and
    the program the same. -> what differs, or None"""
    eb1 = rebuild(os.path.realpath(os.path.join(CACHE, "eb")))  # c-compile names it by its C's digest
    with tempfile.TemporaryDirectory() as tmp:
        eb2 = rebuild(eb1, tmp)
        if os.path.basename(eb2) != os.path.basename(eb1):
            return f"eb2's C isn't eb1's: {os.path.basename(eb2)}, eb1 {os.path.basename(eb1)}"
        for a, b in ((eb1 + ".c", eb2 + ".c"), (eb1, eb2)):
            with open(a, "rb") as f, open(b, "rb") as g:
                if f.read() != g.read():
                    return f"eb2 isn't eb1: {os.path.basename(b)} differs"
    print(f"eb1 builds eb2: its C eb1's byte for byte ({os.path.basename(eb2)}.c), and the same program")
    return None


def first_difference(want: str, got: str) -> tuple[int, str, str]:
    """-> (the lines that agree, the first line of want that differs, got's)"""
    w, g = want.splitlines(), got.splitlines()
    n = 0
    while n < len(w) and n < len(g) and w[n] == g[n]:
        n += 1
    return n, w[n] if n < len(w) else "(end)", g[n] if n < len(g) else "(end)"


def main(argv: list[str]) -> int:
    update = "--update" in argv
    verbose = "-v" in argv
    if "--self" in argv:
        SELF[:] = ["--self"]
    picked = {m or "--interpret": (m or "--interpret") in argv for m in MODES}
    modes = [m for m in MODES if picked[m or "--interpret"] or (not any(picked.values()) and m not in ASKED)]
    only = [a for a in argv[1:] if not a.startswith("-")]
    names = experiments(only)
    jobs = [(n, m) for n in names for m in modes if not (m in ASKED and n in OWN_CODE)]
    # the first job that runs builds the native program (and with --self, eb1), alone
    results = memo.pmap(lambda j: run(*j), jobs, lambda j: key(*j), first=True)
    outs = {(n, m): out for n, m, out in results}
    failed = 0
    if SELF:
        differs = fixed_point()
        if differs:
            print("FAIL " + differs)
            failed += 1
    stopped, as_interp, compiled = [], 0, 0
    for name, mode, out in results:
        interpreted = outs.get((name, ""), golden(name, ""))
        if mode == "" and ends_in_error(out) and not ends_in_error(golden(name, "")):
            stopped.append(name)
        if mode == "--compile":
            compiled += 1
            same = as_interpreted(out) == as_interpreted(interpreted)
            as_interp += same
            if verbose and not same:
                n, w, g = first_difference(as_interpreted(interpreted), as_interpreted(out))
                print(f"{name:34} compiled differs from interpreted at line {n + 1}: {g[:60]}  (interpreted: {w[:60]})")
        if mode in ASKED:  # the checks it adds cost steps: a line that counts them, its numbers aside
            want, now = (steps_aside(as_interpreted(t)) for t in (golden(name, ""), out))
            if now != want:
                failed += 1
                print(f"FAIL {name} {mode}")
                diff = difflib.unified_diff(want.splitlines(True), now.splitlines(True), "golden", "now", n=1)
                sys.stdout.writelines(list(diff)[:40])
            continue
        path = os.path.join(GOLD, name + mode + ".out")
        if update:
            if mode == "--compile" and out == interpreted:
                if os.path.exists(path):
                    os.remove(path)
            else:
                with open(path, "w") as f:
                    f.write(out)
            continue
        want = golden(name, mode)
        if out != want:
            failed += 1
            print(f"FAIL {name} {mode or '(interpreted)'}" + (" (eb1)" if SELF else ""))
            diff = difflib.unified_diff(want.splitlines(True), out.splitlines(True), "golden", "now", n=1)
            sys.stdout.writelines(list(diff)[:40])
    if "" in modes:
        print(f"{len(stopped)} stop early, on an error their golden doesn't have" + (": " + " ".join(stopped) if stopped else ""))
    if compiled:
        print(f"{as_interp}/{compiled} print compiled what they print interpreted, timings, step counts"
              " and error locations aside")
    if update:
        print(f"wrote {len(results)} golden outputs")
    else:
        print(f"{len(results) - failed}/{len(results)} pass")
    print(memo.summary())
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
