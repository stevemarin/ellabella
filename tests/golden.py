#!/usr/bin/env python3
"""Golden tests: run every experiment in both modes and compare what it
prints with tests/golden/. Timings are masked, since they change from run to
run: a number and its time unit (with the spaces before it, which change
with its width, and the unit, which changes with its size), and a ratio (2.5x, 3×) on a line that has one.

  python3 tests/golden.py              compare; exit 1 on any difference
  python3 tests/golden.py --update     write the current outputs as golden
  python3 tests/golden.py 06 17        only the experiments whose names start so
"""

import difflib
import os
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXP = os.path.join(ROOT, "experiments")
GOLD = os.path.join(ROOT, "tests", "golden")


def experiment(name: str) -> str:
    """The source of experiment name: .msp, or .ella in the surface syntax (44)."""
    path = os.path.join(EXP, name + ".msp")
    return path if os.path.exists(path) else os.path.join(EXP, name + ".ella")
# The command, the package in src/, installed or not: ELLA runs the native
# program (71), MSP the prototype, whose output the goldens are.
ELLA = [sys.executable, "-m", "ellabella2"]
MSP = [*ELLA, "--proto"]
ENV = {**os.environ, "PYTHONPATH": os.path.join(ROOT, "src")}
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
    r = subprocess.run(
        [
            *MSP,
            *MODES[mode],
            experiment(name),
        ],
        capture_output=True,
        text=True,
        cwd=ROOT,
        timeout=1800,
        check=False,
        env={**ENV, "MSP_CHECK_CORE": "1"},  # every bracket is Core
    )
    return name, mode, mask(r.stdout + r.stderr)


def main(argv: list[str]) -> int:
    update = "--update" in argv
    only = [a for a in argv[1:] if not a.startswith("--")]
    names = sorted(
        os.path.splitext(f)[0]
        for f in os.listdir(EXP)
        if f.endswith((".msp", ".ella")) and (not only or any(f.startswith(o) for o in only))
    )
    jobs = [(n, m) for n in names for m in MODES]
    with ThreadPoolExecutor(max_workers=os.cpu_count() or 4) as pool:
        results = list(pool.map(lambda j: run(*j), jobs))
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
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
