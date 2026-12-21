#!/usr/bin/env python3
"""118a's measurements: the type check (lib/types.eb) on every program in
the repository (the experiments, the examples, lib's .ella files), each
built but not run, as ./eb check --json builds it. For each file:

  defs       its unannotated defs, which level 0 infers (staged-types.md §2)
  inferred   those whose result is inferred past any
  errors     the type check's definite errors: none, since each of these
             programs runs (an error here is a false positive, or a
             mistake the program never reaches)
  literal    x == 5 and x == "r" in it: where 118b's literal types of
             ints and strings would narrow (§3.1)

tests/golden/typecheck.out records the table; a change to what is inferred
shows as a difference, and any error fails the run.

  python3 tests/typecheck.py [--update] [NAME ...]
"""

import difflib
import glob
import json
import os
import sys

import memo
from golden import EB, ENV, GOLD, ROOT

GOLDEN = os.path.join(GOLD, "typecheck.out")


def sources(only: list[str]) -> list[str]:
    """The programs checked, relative to the repository."""
    pats = ["experiments/*.ella", "experiments/*.msp", "examples/*.ella", "examples/*/*/*.ella", "lib/*.ella"]
    found = sorted({os.path.relpath(p, ROOT) for pat in pats for p in glob.glob(os.path.join(ROOT, pat))})
    return [f for f in found if not only or any(os.path.basename(f).startswith(o) for o in only)]


Row = tuple[str, int, int, list[str], int]


def run(rel: str) -> Row:
    path = os.path.join(ROOT, rel)

    def job() -> tuple[str, int]:
        r = memo.run([*EB, "check", "--json", path], capture_output=True, text=True,
                     cwd=os.path.dirname(path), check=False, env=ENV)  # fmt: skip
        return r.stdout, r.returncode

    out, _ = memo.memo(["typecheck", rel], job)
    line = next((x for x in reversed(out.splitlines()) if x.startswith('{"diagnostics"')), None)
    if line is None:
        return rel, 0, 0, ["no JSON: " + out.strip()[-300:]], 0
    d = json.loads(line)
    mine = [m for m in d["modules"] if os.path.realpath(m["path"]) == os.path.realpath(path)]
    types = [x["type"] for m in mine for x in m["defs"] if "type" in x]
    errors = [f"{x['line']}: {x['message']}" for x in d["diagnostics"]]
    literal = sum(1 for a in d["types"]["literal_sites"] if os.path.basename(a.split(":")[0]) == os.path.basename(path))
    return rel, len(types), sum(1 for t in types if not t.endswith("-> any")), errors, literal


def main(argv: list[str]) -> int:
    only = [a for a in argv[1:] if not a.startswith("--")]
    rows = memo.pmap(run, sources(only), lambda rel: ["typecheck", rel])
    lines = [f"{'file':48} {'defs':>5} {'inferred':>9} {'errors':>7} {'literal':>8}"]
    for rel, defs, inferred, errors, literal in rows:
        lines.append(f"{rel:48} {defs:5} {inferred:9} {len(errors):7} {literal:8}")
        lines += [f"    {e}" for e in errors]
    t = [sum(r[1] for r in rows), sum(r[2] for r in rows), sum(r[4] for r in rows)]
    errs = sum(len(r[3]) for r in rows)
    lines.append(f"{'total':48} {t[0]:5} {t[1]:9} {errs:7} {t[2]:8}")
    got = "\n".join(lines) + "\n"
    print(got, end="")
    if "--update" in argv:
        if not only:
            with open(GOLDEN, "w") as f:
                f.write(got)
            print(f"recorded {len(rows)} files")
        return 0
    if only:
        return 1 if errs else 0
    want = ""
    if os.path.exists(GOLDEN):
        with open(GOLDEN) as f:
            want = f.read()
    if want != got:
        sys.stdout.writelines(list(difflib.unified_diff(want.splitlines(True), got.splitlines(True), "golden", "now", n=0))[:60])
    pct = 100 * t[1] // t[0] if t[0] else 0
    print(f"{len(rows)} files: {t[1]}/{t[0]} unannotated defs inferred past any ({pct}%), {errs} errors; {memo.summary()}")
    return 0 if want == got and not errs else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
