#!/usr/bin/env python3
"""Verifying the C back end (docs/roadmap-usable.md §F, "Verifying the C
back end"). Re-runs the checks first made on 11 December 2026 on the kernels
of tests/verify/kernels.msp, and reports each against what was found then:

  emit             kernels.msp writes the kernels as one C unit, build/kernels.c
  alias            a C caller passing one array as a slice and an inout slice
                   gets a result stage 0 doesn't: the kernel's contract
                   requires them separated, and a MSP_CHECK_PROOFS build
                   traps instead
  llp64            the unit compiles for 64-bit Windows, where `long` is 32
                   bits, with i64 64 bits (it was long until 11 Dec 2026)
  cbmc-safety      CBMC: no undefined behaviour up to length N, in every
                   kernel but the trust-index gather, which has a
                   counterexample
  cbmc-behaviour   CBMC (z3): each kernel traps exactly where stage 0 raises
                   and otherwise returns and writes what stage 0 does, up to
                   length 3
  wp               Frama-C WP: the hand-annotated kernels of wp.c have no
                   runtime errors for any length; gather's trusted read is
                   the one goal left, and proves as a precondition
  wp-behaviour     Frama-C WP: wp-beh.c's dot product and stencil compute the
                   stage-0 meaning, for any length
  wp-cgen          Frama-C WP on what CGen emits (build/kernels.c): its
                   contracts and the loop invariants and variants it infers
                   prove, for any length, all but gather's trusted read
  wp-experiments   Frama-C WP on every experiment's kernels, as `eb build`
                   writes them: proved / total goals per experiment,
                   and the goals left (WP_EXPERIMENTS); not with --fast
  fuzz             random kernel Core, run and C on edge cases: 0 mismatches

  python3 tests/verify.py [--fast] [check ...]
                                     --fast: smaller CBMC bounds

The C is what the native program emits (lib/cgen.eb, 64), the prototype's
byte for byte until it retired (2026-12-14).

A result other than the recorded one is a change, printed as CHANGED, and
the exit status is 1: either something broke, or a finding was fixed and
the expected results should be updated. wp.c and wp-beh.c are written by
hand from build/kernels.c: wp.c with the invariants first written by hand
(CGen now infers its own, which wp-cgen checks), wp-beh.c with behaviour,
which CGen doesn't state. A change to what CGen emits for these kernels
should be copied into them.

Tools, each optional (a check whose tool is missing is skipped): gcc, clang,
cbmc (6.x), frama-c (32.x) with Alt-Ergo, z3 and cvc5 registered with why3
(`why3 config detect`). They are found on PATH, then in ~/.local/bin and
~/.local/opt/cbmc/usr/bin; frama-c also through `opam exec --switch=fc`
(another switch: FRAMA_C_SWITCH). Frama-C's opam package wants GTK's
headers; without them, pin its source with the lablgtk3 and gtksourceview
dependencies removed: the build leaves out the GUI.
"""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

import memo
from golden import EB, ENV, ROOT

MSP = [*EB, "--interpret"]

VERIFY = os.path.join(ROOT, "tests", "verify")
BUILD = os.path.join(VERIFY, "build")
HOME = os.path.expanduser("~")
EXTRA_PATH = [os.path.join(HOME, ".local", "bin"), os.path.join(HOME, ".local", "opt", "cbmc", "usr", "bin")]
PATH = os.pathsep.join([os.environ.get("PATH", ""), *EXTRA_PATH])
TOOL_ENV = {**ENV, "PATH": PATH}

# what was found on 11 December 2026
SAFETY_OK = ["dot", "conv", "lookup", "smooth", "add", "reverse"]
SAFETY_FAILS = {"gather": "pointer outside object bounds in a_1.p[j_7]"}
BEHAVIOUR_OK = ["smooth", "dot", "lookup"]
WP_ALL = ["dot_indices", "conv3_proved", "smooth_guarded", "add_into", "msp_add", "msp_sub", "msp_mul"]
WP_ONE_LEFT = {"gather": "assert_rte_mem_access"}  # the trust-index read
WP_BEHAVIOUR = ["dot_indices", "smooth_guarded"]
# WP on what CGen emits, its contracts and loop facts: function -> (proved,
# total) goals. All prove but gather's read through trust-index, the one goal
# a C caller must discharge (WP_CGEN_LEFT).
WP_CGEN = {
    "msp_add": (10, 10), "msp_sub": (10, 10), "msp_mul": (14, 14), "msp_div": (12, 12),
    "msp_mod": (13, 13), "msp_idx": (5, 5), "msp_as_u8": (6, 6),
    "lookup_guarded": (23, 23), "reverse_into": (20, 20), "dot_indices": (26, 26),
    "conv3_proved": (41, 41), "smooth_guarded": (38, 38), "add_into": (24, 24), "gather": (22, 23),
}  # fmt: skip
WP_CGEN_LEFT = {"gather": "assert_rte_mem_access_3"}
# WP on every experiment that makes kernels: name -> (proved, total, goals
# left). What is left: loops whose termination isn't a counted range (27,
# 41), 29's hand-written C (c-printer's tm_print), and 42's gather, through
# trust-index. 37's variants prove through msp_ok_V and msp_size_V, and 39's
# <ctype.h> calls through msp_uchar_or_eof. 131a's pick_k proves its unchecked
# read from clamp's ensures; what is left there is clamp_k, called with any lo
# and hi, the trusted pick_slow_k, and clamp_slow's body, graded tested.
WP_EXPERIMENTS: dict[str, tuple[int, int, list[str]]] = {
    "27-eb-c": (324, 326, ["accumulate_terminates_part2", "inversions_terminates_part2"]),
    "28-proofs": (226, 226, []),
    "29-c-tools": (187, 199, ["tm_print_assert_rte_mem_access", "tm_print_assert_rte_mem_access_10", "tm_print_assert_rte_mem_access_11", "tm_print_assert_rte_mem_access_2", "tm_print_assert_rte_mem_access_3", "tm_print_assert_rte_mem_access_4", "tm_print_assert_rte_mem_access_5", "tm_print_assert_rte_mem_access_6", "tm_print_assert_rte_mem_access_7", "tm_print_assert_rte_mem_access_8", "tm_print_assert_rte_mem_access_9", "tm_print_call_printf_va_12_requires"]),
    "36-kernels-that-write": (247, 247, []),
    "37-kernels-that-match": (325, 325, []),
    "38-one-unit": (260, 260, []),
    "39-c-in": (202, 202, []),
    "40-proofs-from-ranges": (309, 309, []),
    "41-plan2": (157, 159, ["f_2_terminates_part2", "is_http_get_terminates_part2"]),
    "42-proofs-users-make": (350, 351, ["gather_assert_rte_mem_access_3"]),
    "43-code-as-later-values": (153, 153, []),
    "47-surface-fixes": (130, 130, []),
    "48-sized-integers": (247, 247, []),
    "135-vectors": (971, 976, ["axpy_assert_rte_is_nan_or_infinite", "axpy_assert_rte_is_nan_or_infinite_2", "axpy_assert_rte_is_nan_or_infinite_3", "axpy_assert_rte_is_nan_or_infinite_4", "fsum_assert_rte_is_nan_or_infinite"]),
    "136a-narrow-lanes": (213, 220, ["blocks_3_terminates_part2", "blocks_3_terminates_part3", "dot16_blocks_3_terminates_part2", "dot16_blocks_3_terminates_part3", "dot8_blocks_3_terminates_part2", "dot8_blocks_3_terminates_part3", "scale_terminates_part2"]),
    "137a-imported-intrinsics": (147, 148, ["count32_terminates_part2"]),
    "135a-more-vectors": (815, 820, ["add_row_assert_rte_is_nan_or_infinite", "add_row_assert_rte_is_nan_or_infinite_2", "add_row_assert_rte_is_nan_or_infinite_3", "add_row_assert_rte_is_nan_or_infinite_4", "bright_loop_invariant_6_established"]),
    "133a-words": (141, 141, []),
    "135b-gathers": (455, 463, ["bins_assert_rte_is_nan_or_infinite", "bins_assert_rte_is_nan_or_infinite_2", "bins_assert_rte_mem_access_2", "bins_assigns_exit_part6", "bins_loop_assigns_part4", "msp_f2i_exits", "permute_f32_assert_rte_is_nan_or_infinite", "total_assert_rte_is_nan_or_infinite"]),
    "133b-words-and-tables": (185, 186, ["tail_8_terminates_part2"]),
    "131a-c-proofs-in-kernels": (152, 160, ["clamp_k_call_msp_c_req_clamp_requires", "clamp_slow_assigns_part1", "clamp_slow_assigns_part2", "clamp_slow_ensures", "clamp_slow_terminates_part1", "clamp_slow_terminates_part2", "pick_slow_k_call_msp_c_req_clamp_slow_requires", "pick_slow_k_call_msp_c_req_clamp_slow_requires_2"]),
}

Result = tuple[str, str]  # (status, detail): status is ok, CHANGED or skipped


def tool(name: str) -> list[str] | None:
    """The command that runs a tool, or None if it isn't installed."""
    found = shutil.which(name, path=PATH)
    if found:
        return [found]
    if name == "frama-c" and shutil.which("opam"):
        switch = os.environ.get("FRAMA_C_SWITCH", "fc")
        probe = subprocess.run(
            ["opam", "exec", f"--switch={switch}", "--", "frama-c", "-version"],
            capture_output=True,
            text=True,
            check=False,
        )
        if probe.returncode == 0:
            return ["opam", "exec", f"--switch={switch}", "--", "frama-c"]
    return None


def run(cmd: list[str], cwd: str = VERIFY, timeout: float = 1800) -> tuple[int, str]:
    try:
        r = subprocess.run(
            cmd, capture_output=True, text=True, cwd=cwd, timeout=timeout, check=False, env=TOOL_ENV
        )
        return r.returncode, r.stdout + r.stderr
    except subprocess.TimeoutExpired:
        return -1, f"timed out after {timeout:.0f} s"


def _c_closure(path: str, idirs: list[str], seen: set[str]) -> None:
    """path and every file it includes with #include "...", found beside
    the includer or in idirs, into seen."""
    if path in seen or not os.path.isfile(path):
        return
    seen.add(path)
    with open(path, errors="replace") as f:
        for inc in re.findall(r'^\s*#\s*include\s+"([^"]+)"', f.read(), re.MULTILINE):
            for d in [os.path.dirname(path), *idirs]:
                if os.path.isfile(os.path.join(d, inc)):
                    _c_closure(os.path.join(d, inc), idirs, seen)
                    break


def prove(cmd: list[str], cwd: str = VERIFY, idirs: list[str] | None = None, timeout: float = 1800) -> tuple[int, str]:
    """run(cmd) for a prover (CBMC, Frama-C), whose answer depends only on
    its command and the C it reads: the files named in cmd and what they
    include. That answer is kept (build/test-memo/provers/) and reused while
    they are unchanged, so a change that leaves the C as it was
    proves nothing again. --fresh proves anyway."""
    idirs = [os.path.join(cwd, d) for d in (idirs or [])] + [cwd]
    files: set[str] = set()
    for a in cmd:
        _c_closure(os.path.join(cwd, a), idirs, files)
    h = hashlib.sha256(json.dumps([cmd, os.path.relpath(cwd, ROOT)]).encode())
    for name in sorted(files):
        with open(name, "rb") as g:
            h.update(os.path.relpath(name, ROOT).encode() + b"\0" + g.read())
    path = os.path.join(memo.DIR, "provers", h.hexdigest()[:32] + ".json")
    if not memo.FRESH and os.path.exists(path):
        with open(path) as f:
            code, out = json.load(f)
            return int(code), str(out)
    code, out = run(cmd, cwd, timeout)
    if code != -1:  # a timeout isn't an answer
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path + f".{os.getpid()}", "w") as f:
            json.dump([code, out], f)
        os.replace(path + f".{os.getpid()}", path)
    return code, out


def emit() -> Result:
    os.makedirs(BUILD, exist_ok=True)
    code, out = run([*MSP, os.path.join(VERIFY, "kernels.msp")], cwd=ROOT, timeout=600)
    if code != 0 or not os.path.exists(os.path.join(BUILD, "kernels.c")):
        return "CHANGED", "kernels.msp failed: " + out.strip()[-300:]
    return "ok", "build/kernels.{h,c}"


def alias() -> Result:
    cc = tool("gcc")
    if cc is None:
        return "skipped", "no gcc"
    exe = os.path.join(BUILD, "alias")
    code, out = run([*cc, "-O2", "-I", VERIFY, "alias.c", "-o", exe])
    if code != 0:
        return "CHANGED", "doesn't compile: " + out.strip()[-300:]
    _, out = run([exe])
    rows = {
        (m.group(1), m.group(2).startswith("separate")): m.group(3).split()
        for m in re.finditer(r"^(\w+), (separate|out aliases \w+)[^:]*:\s+(.*)$", out, re.MULTILINE)
    }
    differs = [k for k in ("reverse", "smooth") if rows.get((k, True)) != rows.get((k, False))]
    if differs != ["reverse", "smooth"]:
        return "CHANGED", f"aliasing now differs only in {differs or 'nothing'}:\n{out}"
    code, out2 = run([*cc, "-O2", "-DMSP_CHECK_PROOFS", "-I", VERIFY, "alias.c", "-o", exe + "-checked"])
    if code != 0:
        return "CHANGED", "doesn't compile with MSP_CHECK_PROOFS: " + out2.strip()[-300:]
    _, out2 = run([exe + "-checked"])
    lines = out2.splitlines()
    if len(lines) != 2 or lines[1] != "trap: an inout slice shares memory with another argument":
        return "CHANGED", f"with MSP_CHECK_PROOFS, expected the aliased call to trap:\n{out2}"
    rev = " ".join(rows[("reverse", False)])
    return "ok", f"aliased reverse gives {rev} (stage 0 5 4 3 2 1); with MSP_CHECK_PROOFS it traps"


def llp64() -> Result:
    clang = tool("clang")
    if clang is None:
        return "skipped", "no clang"
    code, out = run(
        [*clang, "--target=x86_64-pc-windows-msvc", "-ffreestanding", "-fsyntax-only", "-I", VERIFY, "llp64.c"]
    )
    if code == 0:
        return "ok", "i64 and slice lengths are 64 bits on x86_64-pc-windows-msvc"
    return "CHANGED", out.strip()[-300:]


def cbmc_verdict(out: str) -> str:
    m = re.search(r"^VERIFICATION (SUCCESSFUL|FAILED)", out, re.MULTILINE)
    return m.group(1) if m else "ERROR"


def cbmc_safety(n: int) -> Result:
    cbmc = tool("cbmc")
    if cbmc is None:
        return "skipped", "no cbmc"
    checks = ["--bounds-check", "--pointer-check", "--signed-overflow-check", "--div-by-zero-check",
              "--pointer-overflow-check", "--undefined-shift-check"]  # fmt: skip
    changed, times = [], []
    for h in [*SAFETY_OK, *SAFETY_FAILS]:
        t0 = time.time()
        _, out = prove([*cbmc, "safety.c", "-I.", f"-DN={n}", "--function", f"h_{h}",
                      "--unwind", str(n + 3), "--unwinding-assertions", *checks])  # fmt: skip
        times.append(f"{h} {time.time() - t0:.0f}s")
        verdict = cbmc_verdict(out)
        if h in SAFETY_FAILS:
            if verdict != "FAILED" or SAFETY_FAILS[h] not in out:
                changed.append(f"{h}: {verdict}, expected the trusted read to fail")
        elif verdict != "SUCCESSFUL":
            failures = [ln.strip() for ln in out.splitlines() if "FAILURE" in ln][:3]
            changed.append(f"{h}: {verdict} " + "; ".join(failures))
    if changed:
        return "CHANGED", "\n".join(changed)
    return "ok", f"N={n}: {len(SAFETY_OK)} kernels safe, gather's trusted read fails ({', '.join(times)})"


def cbmc_behaviour(n: int) -> Result:
    cbmc = tool("cbmc")
    if cbmc is None:
        return "skipped", "no cbmc"
    if tool("z3") is None:
        return "skipped", "no z3 (CBMC's SAT backend times out on 64-bit * and /)"
    changed, times = [], []
    for h in BEHAVIOUR_OK:
        t0 = time.time()
        _, out = prove([*cbmc, "behaviour.c", "-I.", f"-DN={n}", "--function", f"b_{h}",
                      "--unwind", str(n + 3), "--unwinding-assertions", "--z3"], timeout=900)  # fmt: skip
        times.append(f"{h} {time.time() - t0:.0f}s")
        if cbmc_verdict(out) != "SUCCESSFUL":
            failures = [ln.strip() for ln in out.splitlines() if "FAILURE" in ln][:3]
            changed.append(f"{h}: {cbmc_verdict(out)} " + "; ".join(failures))
    if changed:
        return "CHANGED", "\n".join(changed)
    return "ok", f"N={n}: {', '.join(BEHAVIOUR_OK)} agree with stage 0 ({', '.join(times)})"


def wp_goals(fc: list[str], file: str, fn: str, extra: list[str]) -> tuple[int, int, str]:
    """(proved, total, output) of WP with RTE on function fn of file."""
    _, out = prove(
        [*fc, os.path.join(VERIFY, file), *extra, "-wp", "-wp-rte", "-wp-fct", fn,
         "-wp-timeout", "30", "-wp-par", "8", "-wp-prover", "alt-ergo,z3,cvc5"],
        cwd=BUILD,
    )  # fmt: skip
    m = re.search(r"Proved goals:\s+(\d+) / (\d+)", out)
    return (int(m.group(1)), int(m.group(2)), out) if m else (-1, -1, out)


def wp() -> Result:
    fc = tool("frama-c")
    if fc is None:
        return "skipped", "no frama-c"
    changed, shown = [], []
    for fn in WP_ALL:
        p, t, out = wp_goals(fc, "wp.c", fn, [])
        shown.append(f"{fn} {p}/{t}")
        if p != t or t <= 0:
            changed.append(f"{fn}: {p}/{t} " + " ".join(re.findall(r"\[(?:Timeout|Unknown|Failed)\] \S+", out)))
    for fn, left in WP_ONE_LEFT.items():
        p, t, out = wp_goals(fc, "wp.c", fn, [])
        shown.append(f"{fn} {p}/{t}")
        if not (t > 0 and p == t - 1 and left in out):
            changed.append(f"{fn}: {p}/{t}, expected all but the trusted read")
        p, t, out = wp_goals(fc, "wp.c", fn, ["-cpp-extra-args=-DTRUST_AS_PRECONDITION"])
        shown.append(f"{fn} with trust as a precondition {p}/{t}")
        if p != t or t <= 0:
            changed.append(f"{fn} with trust as a precondition: {p}/{t}")
    return ("CHANGED", "\n".join(changed)) if changed else ("ok", ", ".join(shown))


def wp_behaviour() -> Result:
    fc = tool("frama-c")
    if fc is None:
        return "skipped", "no frama-c"
    changed, shown = [], []
    for fn in WP_BEHAVIOUR:
        p, t, out = wp_goals(fc, "wp-beh.c", fn, [])
        shown.append(f"{fn} {p}/{t}")
        if p != t or t <= 0:
            changed.append(f"{fn}: {p}/{t} " + " ".join(re.findall(r"\[(?:Timeout|Unknown|Failed)\] \S+", out)))
    return ("CHANGED", "\n".join(changed)) if changed else ("ok", ", ".join(shown))


def wp_cgen() -> Result:
    fc = tool("frama-c")
    if fc is None:
        return "skipped", "no frama-c"
    changed, shown = [], []
    for fn, want in WP_CGEN.items():
        _, out = prove(
            [*fc, "kernels.c", "-wp", "-wp-rte", "-wp-fct", fn, "-wp-timeout", "20",
             "-wp-par", "8", "-wp-prover", "alt-ergo,z3,cvc5"],
            cwd=BUILD,
        )  # fmt: skip
        m = re.search(r"Proved goals:\s+(\d+) / (\d+)", out)
        got = (int(m.group(1)), int(m.group(2))) if m else (-1, -1)
        shown.append(f"{fn} {got[0]}/{got[1]}")
        left_now = re.findall(r"\[(?:Timeout|Unknown|Failed)\] typed_\w+?_(assert\S+|\w+)", out)
        if fn in WP_CGEN_LEFT and left_now != [WP_CGEN_LEFT[fn]]:
            changed.append(f"{fn}: left {left_now}, expected only {WP_CGEN_LEFT[fn]}")
        if got != want:
            left = re.findall(r"\[(?:Timeout|Unknown|Failed)\] (\S+)", out)
            changed.append(f"{fn}: {got[0]}/{got[1]}, was {want[0]}/{want[1]} " + " ".join(left))
    return ("CHANGED", "\n".join(changed)) if changed else ("ok", ", ".join(shown))


def wp_experiments() -> Result:
    fc = tool("frama-c")
    if fc is None:
        return "skipped", "no frama-c"
    out_dir = os.path.join(BUILD, "experiments")
    os.makedirs(out_dir, exist_ok=True)
    exps = os.path.join(ROOT, "experiments")

    def one(name: str) -> tuple[str, str | None]:  # (what it proved, or what changed)
        want = WP_EXPERIMENTS[name]
        src = next(f for f in os.listdir(exps) if f.startswith(name + ".") and f.endswith((".msp", ".ella")))
        unit = os.path.join(out_dir, name)
        code, out = run([*MSP, "build", os.path.join(exps, src), unit], cwd=ROOT, timeout=600)
        if code != 0 or not os.path.exists(unit + ".c"):
            return "", f"{name}: build failed: {out.strip()[-200:]}"
        _, out = prove(
            [*fc, unit + ".c", f"-cpp-extra-args=-I{out_dir} -I{exps}", "-wp", "-wp-rte",
             "-wp-timeout", "20", "-wp-par", "4", "-wp-prover", "alt-ergo,z3,cvc5"],
            cwd=out_dir, idirs=[out_dir, exps],
        )  # fmt: skip
        m = re.search(r"Proved goals:\s+(\d+) / (\d+)", out)
        got = (int(m.group(1)), int(m.group(2))) if m else (-1, -1)
        left = sorted(re.findall(r"\[(?:Timeout|Unknown|Failed)\] typed_(\S+)", out))
        shown = f"{name.split('-')[0]} {got[0]}/{got[1]}"
        if got != want[:2] or left != sorted(want[2]):
            return shown, f"{name}: {got[0]}/{got[1]}, was {want[0]}/{want[1]}; left {' '.join(left)}"
        return shown, None

    with ThreadPoolExecutor(max_workers=4) as pool:  # four at a time, four provers each
        results = list(pool.map(one, WP_EXPERIMENTS))
    changed = [c for _, c in results if c]
    shown = [s for s, _ in results if s]
    return ("CHANGED", "\n".join(changed)) if changed else ("ok", ", ".join(shown))


def fuzz() -> Result:
    _, out = run([*MSP, os.path.join(VERIFY, "fuzz.msp")], cwd=ROOT, timeout=1800)
    m = re.search(r"\(ok (\d+) no-kernel (\d+) mismatch (\d+)\)", out)
    if m is None:
        return "CHANGED", "fuzz.msp failed: " + out.strip()[-300:]
    if m.group(3) != "0" or m.group(2) != "0":
        return "CHANGED", out.strip()[-1500:]
    return "ok", f"{m.group(1)} random programs, 8 inputs each: run and C agree"


def main(argv: list[str]) -> int:
    fast = "--fast" in argv
    only = [a for a in argv if not a.startswith("--")]
    checks: list[tuple[str, Callable[[], Result]]] = [
        ("emit", emit),
        ("alias", alias),
        ("llp64", llp64),
        ("cbmc-safety", lambda: cbmc_safety(3 if fast else 8)),
        ("cbmc-behaviour", lambda: cbmc_behaviour(2 if fast else 3)),
        ("wp", wp),
        ("wp-behaviour", wp_behaviour),
        ("wp-cgen", wp_cgen),
        ("wp-experiments", lambda: ("skipped", "--fast") if fast else wp_experiments()),
        ("fuzz", fuzz),
    ]
    unknown = [o for o in only if o not in {name for name, _ in checks}]
    if unknown:
        print("no check named " + ", ".join(unknown), file=sys.stderr)
        return 2
    changed = 0
    for name, check in checks:
        if only and name not in only and name != "emit":  # the rest need its C
            continue
        t0 = time.time()
        status, detail = check()
        changed += status == "CHANGED"
        lines = detail.splitlines() or [""]
        print(f"{name:<15} {status:<8} {time.time() - t0:5.0f}s  {lines[0]}")
        for ln in lines[1:]:
            print(f"{'':<31}{ln}")
        sys.stdout.flush()
        if name == "emit" and status != "ok":
            return 1
    print(f"{changed} changed" if changed else "all as recorded")
    return 1 if changed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
