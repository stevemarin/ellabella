#!/usr/bin/env python3
"""The generation cache (experiment 32): run each experiment twice with
--cache and a cache that starts empty, and check that the second run takes
every def it stored in the first from the cache, and that both runs print
what tests/golden/ says (times masked, as golden.py does). Columns: defs
stored by the first run; hits, and misses, in the second; defs that reach an
effect, and values that are resources (both evaluated every time); how long
the hits took to generate in the first run, and to load in the second.

Then each edit in EDITS (35): run the experiment, edit it in place, and run
it again with the same cache. The defs that miss must be exactly the ones
expected, those that reach the edit, and the output must be what a run of
the edited program with an empty cache prints.

  python3 tests/cache.py                 every experiment, interpreted
  python3 tests/cache.py --compile 18    only 18, compiled
  python3 tests/cache.py --native        with the native program, interpreting
                                         (with --compile: compiling)
"""

import os
import re
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import memo
from golden import ELLA, ENV, GOLD, MSP, ROOT, experiment, experiments, mask

CMD = list(MSP)  # with --native, the native program (--cache-trace, its report on stdout)

STATS = re.compile(
    r"cache: (\d+) hits, (\d+) stored, (\d+) with effects, (\d+) not imageable"
)
# hits, stored, with effects, not imageable
type Stats = tuple[int, int, int, int]
# ms to generate the hits, ms to load them
type Times = tuple[int, int]
type Run = tuple[str, Stats | None, Times]

TIMES = re.compile(r"the hits took (\d+) ms to generate, (\d+) ms to load")
TRACE = re.compile(r"^cache: (\S+): (hit|stored|effects|not imageable)$")

# experiment -> (text, its replacement, the defs that must miss after it).
# 18's orders: the data, and expected, which interprets the queries over it;
# the compiled queries take the tables as arguments, so they hit.
EDITS: dict[str, tuple[str, str, list[str]]] = {
    "18-query-compiler": (
        "(def orders (mk-orders 0 200 20))",
        "(def orders (mk-orders 0 201 20))",
        ["orders", "expected"],
    ),
}


def run_once(name: str, mode: list[str], cache: str) -> Run:
    return run_file(experiment(name), mode, cache, ROOT)[0]


def run_file(path: str, mode: list[str], cache: str, cwd: str) -> tuple[Run, list[str]]:
    """A run with the cache: (output, stats, times) and the defs it stored."""
    native = CMD != MSP
    r = memo.run(
        [*CMD, *mode, f"--cache={cache}", *(["--cache-trace"] if native else []), path],
        capture_output=True,
        text=True,
        cwd=cwd,
        timeout=1800,
        check=False,
        env={**ENV, "MSP_CACHE_TRACE": "1"},
    )
    err = (r.stdout + r.stderr) if native else r.stderr
    made = [d[1] for x in err.splitlines() if (d := TRACE.match(x)) and d[2] == "stored"]
    lines = [x for x in err.splitlines() if not TRACE.match(x)]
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
    out = (rest + "\n" if rest else "") if native else r.stdout + (rest + "\n" if rest else "")
    return (mask(out), stats, times), made


def run_edit(name: str, mode: list[str]) -> tuple[list[str], list[str], bool]:
    """-> (the defs that missed after the edit, those expected, and whether
    the output was what an empty cache gives)."""
    old, new, expected = EDITS[name]
    with (
        tempfile.TemporaryDirectory() as tree,
        tempfile.TemporaryDirectory() as cache,
        tempfile.TemporaryDirectory() as empty,
    ):
        os.makedirs(os.path.join(tree, "experiments"))
        os.symlink(os.path.join(ROOT, "lib"), os.path.join(tree, "lib"))
        path = os.path.join(tree, "experiments", name + ".msp")
        with open(experiment(name)) as f:
            src = f.read()
        assert src.count(old) == 1, f"{name}: the edit's text isn't there once"
        with open(path, "w") as f:
            f.write(src)
        run_file(path, mode, cache, tree)
        with open(path, "w") as f:
            f.write(src.replace(old, new))
        (warm, _, _), missed = run_file(path, mode, cache, tree)
        (cold, _, _), _ = run_file(path, mode, empty, tree)
    return missed, expected, warm == cold


def run(name: str, mode: list[str]) -> tuple[str, Run, Run, str | None]:
    def job() -> tuple[Run, Run]:
        with tempfile.TemporaryDirectory() as cache:
            return run_once(name, mode, cache), run_once(name, mode, cache)

    first, second = memo.memo(key(name, mode), job, memo.beside(name))
    compiled = "--compile" in mode
    path = os.path.join(GOLD, name + ("--compile" if compiled else "") + ".out")
    if CMD != MSP:  # native's golden (tests/native.py's)
        own = os.path.join(GOLD, name + ("--native-compile" if compiled else "--native") + ".out")
        path = own if os.path.exists(own) or not os.path.exists(path) else path
    want: str | None = None
    if os.path.exists(path):
        with open(path) as f:
            want = f.read()
    return name, first, second, want


def key(name: str, mode: list[str]) -> list[str]:
    return ["cache", name, *mode, *CMD[len(MSP) - 1:]]


def main(argv: list[str]) -> int:
    if "--native" in argv:
        CMD[:] = list(ELLA)
    native = CMD != MSP
    mode = (["--compile"] if "--compile" in argv else ["--interpret"]) if native else ["--compile"] if "--compile" in argv else []
    only = [a for a in argv[1:] if not a.startswith("--")]
    names = experiments(only, prototype=not native)
    results = memo.pmap(lambda n: run(n, mode), names, lambda n: key(n, mode))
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
    edits = [n for n in names if n in EDITS]
    if edits:
        print(f"\n{'edited':30} {'missed':40} output")
    for name in edits:
        misses, expected, same = run_edit(name, mode)
        right = sorted(misses) == sorted(expected)
        bad += not (right and same)
        print(
            f"{name:30} {' '.join(misses) or '-':40} {'same as empty' if same else 'DIFFERS'}"
            + ("" if right else f"  (expected {' '.join(expected)})")
        )
    print(memo.summary())
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
