"""The benchmark suite (121): each program in tests/bench/ as eb, OCaml, Python and C.

    python3 tests/bench.py [--runs N] [--interpret] [--write] [NAME ...]

Each benchmark is NAME.ella, NAME.ml, NAME.py and NAME.c, doing the same work and
printing the same line. eb runs compiled (./eb, tiered as usual: its time includes
warming up and cc), and with --interpret interpreted too; OCaml is ocamlopt -O3 where
flambda has it, C cc -O2. The time is the least wall time of N runs (default 3).
A language whose tool is missing is skipped. --write puts the table in
tests/bench/results.md. Outputs that disagree fail the run.
"""

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BENCH = ROOT / "tests" / "bench"


def least(cmd: list[str], runs: int, cwd: Path) -> tuple[float, str]:
    best, out = float("inf"), ""
    for _ in range(runs):
        t0 = time.perf_counter()
        r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, check=False)
        dt = time.perf_counter() - t0
        if r.returncode != 0:
            sys.exit(f"{' '.join(cmd)} failed ({r.returncode}):\n{r.stdout}{r.stderr}")
        best, out = min(best, dt), r.stdout.strip()
    return best, out


def build(name: str, tmp: Path, interpret: bool) -> dict[str, list[str]]:
    """Each language's command for benchmark name, built into tmp where it must be."""
    cmds: dict[str, list[str]] = {"eb": [str(ROOT / "eb"), f"{name}.ella"]}
    if interpret:
        cmds["eb --interpret"] = [str(ROOT / "eb"), "--interpret", f"{name}.ella"]
    if shutil.which("ocamlfind") or shutil.which("ocamlopt"):
        exe = tmp / f"{name}-ml"
        src = tmp / f"{name}.ml"
        shutil.copy(BENCH / f"{name}.ml", src)
        flags = ["-O3"] if "flambda" in ocaml_config() else []
        subprocess.run(["ocamlopt", *flags, "-o", str(exe), str(src)], cwd=tmp, check=True, capture_output=True)
        cmds["OCaml"] = [str(exe)]
    if shutil.which("cc"):
        exe = tmp / f"{name}-c"
        subprocess.run(["cc", "-O2", "-o", str(exe), str(BENCH / f"{name}.c")], check=True)
        cmds["C"] = [str(exe)]
    cmds["Python"] = [sys.executable, f"{name}.py"]
    return cmds


def ocaml_config() -> str:
    r = subprocess.run(["ocamlopt", "-config"], capture_output=True, text=True, check=False)
    return r.stdout if r.returncode == 0 else ""


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--interpret", action="store_true")
    ap.add_argument("--write", action="store_true")
    ap.add_argument("names", nargs="*")
    args = ap.parse_args()
    names = args.names or sorted(p.stem for p in BENCH.glob("*.ella"))
    langs = ["eb", *(["eb --interpret"] if args.interpret else []), "OCaml", "Python", "C"]
    rows = []
    with tempfile.TemporaryDirectory() as t:
        tmp = Path(t)
        for name in names:
            cmds = build(name, tmp, args.interpret)
            times: dict[str, float] = {}
            outs: dict[str, str] = {}
            for lang in langs:
                if lang in cmds:
                    times[lang], outs[lang] = least(cmds[lang], args.runs, BENCH)
            if len(set(outs.values())) != 1:
                sys.exit(f"{name}: the outputs disagree: {outs}")
            rows.append((name, outs["eb"], times))
            print(f"{name:10} " + "  ".join(f"{lang} {times[lang] * 1000:.0f} ms" for lang in langs if lang in times),
                  flush=True)
    head = "| benchmark | " + " | ".join(langs) + " | eb / C |"
    sep = "| --- | " + " | ".join("---:" for _ in langs) + " | ---: |"
    lines = [head, sep]
    for name, _out, times in rows:
        cells = [f"{times[lang] * 1000:.0f} ms" if lang in times else "" for lang in langs]
        ratio = f"{times['eb'] / times['C']:.1f}×" if "C" in times else ""
        lines.append(f"| {name} | " + " | ".join(cells) + f" | {ratio} |")
    table = "\n".join(lines)
    print()
    print(table)
    if args.write:  # the table between results.md's markers; the rest is kept
        path = BENCH / "results.md"
        start, end = "<!-- bench.py: start -->", "<!-- bench.py: end -->"
        text = path.read_text() if path.exists() else f"# Benchmark results (121)\n\n{start}\n{end}\n"
        note = (f"Written by `python3 tests/bench.py --write` on {os.uname().machine}: the least wall time of"
                f" {args.runs} runs, each a whole process (eb's includes warming up and `cc`).")
        a, b = text.index(start) + len(start), text.index(end)
        path.write_text(text[:a] + "\n\n" + note + "\n\n" + table + "\n\n" + text[b:])


if __name__ == "__main__":
    main()
