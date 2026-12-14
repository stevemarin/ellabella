#!/usr/bin/env python3
"""Every check at once: the harnesses run side by side, sharing the
machine's slots (tests/memo.py), and each reuses the runs whose inputs
haven't changed, so after a small change only what it can affect runs.
Their reports follow in a fixed order, then a table of what passed, how
long each took and how many runs it reused.

  python3 tests/all.py                 every harness but evaleb, mypy and ruff
  python3 tests/all.py --fresh         reusing nothing
  python3 tests/all.py golden native   only these (names below)
  python3 tests/all.py --evaleb        evaleb too: --eval=eb, the bridge 52-55 built
                                       and 56 froze; after a change to the evaluator
                                       or what it calls. Half of all the work when
                                       it runs (its 69 and 70 take 20-30 min each)
  python3 tests/all.py --no-verify     all but verify and verify-native (~12 min each when they run)

verify.py isn't a harness of experiments: it is reused whole, while nothing
it read (the C back end, the proof library, tests/verify/) has changed.
"""

import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import memo

PY = sys.executable
T = os.path.join(memo.ROOT, "tests")
HARNESSES: dict[str, list[str]] = {
    "golden": [PY, f"{T}/golden.py"],
    "erasure": [PY, f"{T}/erasure.py"],
    "cache": [PY, f"{T}/cache.py"],
    "evaleb": [PY, f"{T}/evaleb.py"],
    "native": [PY, f"{T}/native.py"],
    "reader": [PY, f"{T}/reader.py"],
    "verify": [PY, f"{T}/verify.py"],
    "verify-native": [PY, f"{T}/verify.py", "--native"],
    "mypy": ["uv", "run", "mypy"],
    "ruff": ["uv", "run", "ruff", "check", "src", "tests"],
}
WHOLE = {"verify", "verify-native"}  # reused as one run
ON_REQUEST = {"evaleb"}


def run(name: str) -> tuple[str, int, str, float]:
    t0 = time.time()
    cmd = HARNESSES[name]
    env = {**os.environ, "TEST_FRESH": "1" if memo.FRESH else "0"}
    if name in WHOLE:

        def job() -> tuple[int, str]:
            r = memo.run(cmd, capture_output=True, text=True, cwd=memo.ROOT, check=False, env=env)
            return r.returncode, r.stdout + r.stderr

        also = [os.path.relpath(os.path.join(d, f), memo.ROOT)
                for d, _, fs in os.walk(os.path.join(T, "verify")) for f in fs]  # fmt: skip
        ran = memo.fresh(["all", name])
        code, out = memo.memo(["all", name], job, also)
        out += "" if ran else "memo: reused, nothing it read has changed\n"
    else:
        r = subprocess.run(cmd, capture_output=True, text=True, cwd=memo.ROOT, check=False, env=env)
        code, out = r.returncode, r.stdout + r.stderr
    return name, code, out, time.time() - t0


def main(argv: list[str]) -> int:
    names = [a for a in argv[1:] if not a.startswith("-")]
    unknown = [n for n in names if n not in HARNESSES]
    if unknown:
        print("no harness named " + ", ".join(unknown) + "; there are " + " ".join(HARNESSES), file=sys.stderr)
        return 2
    if not names:
        names = [n for n in HARNESSES if (n not in ON_REQUEST or f"--{n}" in argv)
                 and not ("--no-verify" in argv and n in WHOLE)]  # fmt: skip
    # verify and verify-native share tests/verify/build/, so one runs after the other,
    # and the second finds the first's proofs of the same C (verify.prove)
    groups = [[n] for n in names if n not in WHOLE] + [[n for n in names if n in WHOLE]]
    with ThreadPoolExecutor(max_workers=len(groups)) as pool:
        done = {r[0]: r for g in pool.map(lambda g: [run(n) for n in g], groups) for r in g}
    results = [done[n] for n in names]
    for name, code, out, _ in results:
        print(f"==== {name}" + ("" if code == 0 else f"  FAILED (exit {code})"))
        print(out.rstrip() + "\n")
    print(f"{'harness':15} {'result':8} {'time':>7}  memo")
    for name, code, out, secs in results:
        line = next((ln for ln in reversed(out.splitlines()) if ln.startswith("memo:")), "")
        print(f"{name:15} {'ok' if code == 0 else 'FAILED':8} {secs:6.0f}s  {line.removeprefix('memo: ')}")
    return 1 if any(code for _, code, _, _ in results) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
