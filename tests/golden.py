#!/usr/bin/env python3
"""Golden tests: run every experiment in both modes and compare what it
prints with tests/golden/. Timings are masked, since they change from run to
run: a number and its time unit (with the spaces before it, which change
with its width, and the unit, which changes with its size), and a ratio (2.5x, 3×) on a line that has one.

  python3 tests/golden.py              compare; exit 1 on any difference
  python3 tests/golden.py --update     write the current outputs as golden
  python3 tests/golden.py 06 17        only the experiments whose names start so
  python3 tests/golden.py --fresh      run every experiment, reusing no result

A run is reused while nothing it read has changed (tests/memo.py).
"""

import difflib
import os
import re
import sys

import memo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXP = os.path.join(ROOT, "experiments")
GOLD = os.path.join(ROOT, "tests", "golden")


# The prototype is frozen after 80: it runs the experiments up to 80 but those
# retired from it, against tests/golden/. A later one is the native
# program's alone, and so is a retired one: what it prints natively is its
# golden (tests/native.py --update), the prototype's harnesses (this,
# erasure, cache, evaleb) skip it. Retire an experiment when a change the
# prototype doesn't have (it gets none) is one the experiment needs.
FROZEN = 80
RETIRED: set[str] = set()


def prototype_runs(name: str) -> bool:
    m = re.match(r"\d+", name)
    return name not in RETIRED and (m is None or int(m.group()) <= FROZEN)


def experiments(only: list[str], prototype: bool = True) -> list[str]:
    """The experiments whose names start as one in only does (all, if none),
    -> their names; with prototype, only those the prototype runs."""
    return sorted(
        os.path.splitext(f)[0]
        for f in os.listdir(EXP)
        if f.endswith((".msp", ".ella"))
        and (not only or any(f.startswith(o) for o in only))
        and (not prototype or prototype_runs(os.path.splitext(f)[0]))
    )


def experiment(name: str) -> str:
    """The source of experiment name: .msp, or .ella in the surface syntax (44)."""
    path = os.path.join(EXP, name + ".msp")
    return path if os.path.exists(path) else os.path.join(EXP, name + ".ella")
# The command, the package in src/, installed or not: ELLA runs the native
# program (71), MSP the prototype, whose output the goldens are.
ELLA = [sys.executable, "-m", "ellabella2"]
MSP = [*ELLA, "--proto"]
# PYTHONPATH kept after src: tests/memo.py's hook (tests/deps) reaches every process a run starts
ENV = {**os.environ, "PYTHONPATH": os.pathsep.join(p for p in (os.path.join(ROOT, "src"), os.environ.get("PYTHONPATH")) if p)}
MODES = {"": [], "--compile": ["--compile"]}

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


def run(name: str, mode: str) -> tuple[str, str, str]:
    def job() -> str:
        r = memo.run(
            [*MSP, *MODES[mode], experiment(name)],
            capture_output=True,
            text=True,
            cwd=ROOT,
            timeout=1800,
            check=False,
            env={**ENV, "MSP_CHECK_CORE": "1"},  # every bracket is Core
        )
        return mask(r.stdout + r.stderr)

    return name, mode, memo.memo(key(name, mode), job, memo.beside(name))


def key(name: str, mode: str) -> list[str]:
    return ["golden", name, mode]


def main(argv: list[str]) -> int:
    update = "--update" in argv
    only = [a for a in argv[1:] if not a.startswith("--")]
    names = experiments(only)
    jobs = [(n, m) for n in names for m in MODES]
    results = memo.pmap(lambda j: run(*j), jobs, lambda j: key(*j))
    os.makedirs(GOLD, exist_ok=True)
    failed = 0
    for name, mode, out in results:
        path = os.path.join(GOLD, name + mode + ".out")
        if update:
            with open(path, "w") as f:
                f.write(out)
            continue
        want = ""
        if os.path.exists(path):
            with open(path) as f:
                want = f.read()
        if out != want:
            failed += 1
            print(f"FAIL {name} {mode or '(interpreted)'}")
            sys.stdout.writelines(
                list(
                    difflib.unified_diff(
                        want.splitlines(True),
                        out.splitlines(True),
                        "golden",
                        "now",
                        n=1,
                    )
                )[:40]
            )
    if update:
        print(f"wrote {len(results)} golden outputs")
    else:
        print(f"{len(results) - failed}/{len(results)} pass")
    print(memo.summary())
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
