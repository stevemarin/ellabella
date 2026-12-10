#!/usr/bin/env python3
"""The generation cache (experiment 32): run each experiment twice with
--cache and a cache that starts empty, and check that the second run takes
every def it stored in the first from the cache, and that both runs print
what tests/golden/ says (times masked, as golden.py does). Columns: defs
stored by the first run; hits, and misses, in the second; defs that reach an
effect, and values that are resources (both evaluated every time); how long
the hits took to generate in the first run, and to load in the second.

  python3 tests/cache.py                 every experiment, interpreted
  python3 tests/cache.py --compile 18    only 18, compiled
"""

import os
import re
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from golden import EXP, GOLD, ROOT, mask

STATS = re.compile(
    r"cache: (\d+) hits, (\d+) stored, (\d+) with effects, (\d+) not imageable"
)
# hits, stored, with effects, not imageable
type Stats = tuple[int, int, int, int]
# ms to generate the hits, ms to load them
type Times = tuple[int, int]
type Run = tuple[str, Stats | None, Times]

TIMES = re.compile(r"the hits took (\d+) ms to generate, (\d+) ms to load")


def run_once(name: str, mode: list[str], cache: str) -> Run:
    r = subprocess.run(
        [
            sys.executable,
            os.path.join(ROOT, "msp.py"),
            *mode,
            f"--cache={cache}",
            os.path.join(EXP, name + ".msp"),
        ],
        capture_output=True,
        text=True,
        cwd=ROOT,
        timeout=1800,
        check=False,
    )
    lines = r.stderr.splitlines()
    m = next((STATS.search(x) for x in lines if STATS.search(x)), None)
    t = next((TIMES.search(x) for x in lines if TIMES.search(x)), None)
    rest = "\n".join(x for x in lines if not STATS.search(x) and not TIMES.search(x))
    stats: Stats | None = None
    if m:
        hits, stored, effects, resources = (int(x) for x in m.groups())
        stats = (hits, stored, effects, resources)
    times: Times = (0, 0)
    if t:
        gen, load = (int(x) for x in t.groups())
        times = (gen, load)
    return mask(r.stdout + (rest + "\n" if rest else "")), stats, times


def run(name: str, mode: list[str]) -> tuple[str, Run, Run, str | None]:
    with tempfile.TemporaryDirectory() as cache:
        first = run_once(name, mode, cache)
        second = run_once(name, mode, cache)
    path = os.path.join(GOLD, name + ("--compile" if mode else "") + ".out")
    want: str | None = None
    if os.path.exists(path):
        with open(path) as f:
            want = f.read()
    return name, first, second, want


def main(argv: list[str]) -> int:
    mode = ["--compile"] if "--compile" in argv else []
    only = [a for a in argv[1:] if not a.startswith("--")]
    names = sorted(
        f[:-4]
        for f in os.listdir(EXP)
        if f.endswith(".msp") and (not only or any(f.startswith(o) for o in only))
    )
    with ThreadPoolExecutor(max_workers=os.cpu_count()) as ex:
        results = list(ex.map(lambda n: run(n, mode), names))
    bad = 0
    print(
        f"{'experiment':30} {'stored':>6} {'hits':>5} {'missed':>6} {'effects':>7} {'resource':>8}"
        f" {'generation':>10} {'loading':>8}  output"
    )
    for name, (out1, s1, _), (out2, s2, (gen_ms, load_ms)), want in results:
        if s1 is None or s2 is None:
            print(f"{name:30} (no cache summary: the program failed)")
            bad += 1
            continue
        ok = want is not None and out1 == want and out2 == want
        missed = s2[1]  # stored again on the second run: a miss
        good = ok and missed == 0 and s2[0] == s1[1]
        bad += not good
        print(
            f"{name:30} {s1[1]:>6} {s2[0]:>5} {missed:>6} {s2[2]:>7} {s2[3]:>8}"
            f" {gen_ms:>8}ms {load_ms:>6}ms  {'same' if ok else 'DIFFERS'}"
        )
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
