"""The command line: the preludes, main and the reports printed at exit.
"""
import atexit
import os
import sys
import threading
from typing import Any

from . import ebeval, native
from .check import UNK, Checker
from .interp import Interp
from .pygen import host_error
from .reader import parse, source, tokenize
from .syntax import STDLIB
from .values import LangError, ModCtx, S, StageError, to_list

PRELUDE_EB = os.path.join(STDLIB, "prelude.eb")
# The Python prelude, as it was (62b: a file, so the native program reads it
# too): the functions every program has before prelude.eb.
with open(os.path.join(STDLIB, "base.eb")) as _f:
    PRELUDE = _f.read()


# What only the prototype does: with one of these, a run needs --proto (71).
PROTO_ONLY = ("--eval=eb",)


def native_main(exe: str, argv: list[str]) -> int:
    """Each file run by the native implementation (60; since 71 the
    default), compiling as it runs (65) unless --interpret; `build file
    [dir/name]` runs it, then has it write its kernels as C (41, 64)."""
    args = [a for a in argv[1:] if not a.startswith("--")]
    flags = [a for a in argv if a in ("--interpret", "--unchecked", "--check-proofs", "--check-core", "--erase-check",
                                      "--cache-trace") or a.startswith("--cache=")]
    # the program runs in its own directory (native.run): the cache's is the caller's
    flags = ["--cache=" + os.path.abspath(a[8:]) if a.startswith("--cache=") else a for a in flags]
    if args and args[0] == "build":
        if len(args) not in (2, 3):
            print("usage: ellabella2 build file [dir/name]")
            return 2
        stem = os.path.splitext(os.path.basename(args[1]))[0]
        build = args[2] if len(args) == 3 else os.path.join("build", stem)
        status = native.run(exe, args[1], [*flags, "--emit=" + build])
        if status == 0:
            out = os.path.join(os.path.dirname(os.path.abspath(args[1])), build)
            for ext in (".h", ".c"):
                print(os.path.relpath(out + ext))
        return status
    for path in args:
        status = native.run(exe, path, flags)
        if status:
            return status
    return 0


def main(argv: list[str]) -> None:
    proto = "--proto" in argv  # the prototype runs it (71: the native program, by default)
    if not proto:
        only = [a for a in argv[1:] if a.startswith(PROTO_ONLY)]
        if only:
            print(f"!! {only[0].split('=')[0]} is the prototype's: run with --proto")
            sys.exit(2)
    I = Interp()
    I.compile_mode = "--compile" in argv
    for a in argv if proto else []:
        if a.startswith("--cache="):  # the generation cache (32)
            os.makedirs(a[8:], exist_ok=True)
            I.cache = {
                "dir": a[8:],
                "trace": bool(os.environ.get("MSP_CACHE_TRACE")),
                "stats": {
                    "hits": 0,
                    "stored": 0,
                    "effects": 0,
                    "not imageable": 0,
                    "saved": 0.0,
                    "loading": 0.0,
                },
            }
            atexit.register(report_cache, I.cache["stats"])
    I.check_proofs = "--check-proofs" in argv  # C built with proved indexes checked (42)
    if proto and "--erase-check" in argv:  # every run is compared with its erasure (31)
        I.erase_check = {
            "runs": 0,
            "calls": 0,
            "staging errors": 0,
            "not erasable": [],
            "mismatches": [],
        }
        atexit.register(report_erasure, I.erase_check)
    self_mode = not proto and "--native-self" in argv  # the native program it built itself runs it (62)
    native_mode = not proto and not self_mode  # the native implementation runs the program (58-60, 71)
    if native_mode:  # eb0, built by the seed first (native.py)
        sys.exit(native_main(native.build(), argv))
    if self_mode:
        sys.exit(native_main(native.self_build(), argv))
    I.run_src(PRELUDE)
    with open(PRELUDE_EB) as f:  # a library like any other: no effects (26)
        pctx = ModCtx(PRELUDE_EB, 0, set(), I.splices)
        I.run_forms(I.expand_forms(parse(tokenize(f.read()), source(PRELUDE_EB)), pctx))
    I.prelude_splices = dict(pctx.splices)
    if "--eval=eb" in argv:  # the evaluator in eb evaluates the program (52)
        ebeval.install(I)
        sys.setrecursionlimit(4_000_000)  # it takes about four frames for each of Interp.ev's
    I.gtypes = {name: UNK for name in I.glob}
    checking = "--unchecked" not in argv
    args = [a for a in argv[1:] if not a.startswith("--")]
    build = None  # ellabella2 build file [out]: run it, then write its kernels as C (41)
    if args and args[0] == "build":
        if len(args) not in (2, 3):
            print("usage: ellabella2 build file [dir/name]")
            sys.exit(2)
        stem = os.path.splitext(os.path.basename(args[1]))[0]
        build = args[2] if len(args) == 3 else os.path.join("build", stem)
        args = [args[1]]
    for path in args:
        with open(path) as f:
            src = f.read()
        I.file_dir = os.path.dirname(os.path.abspath(path))
        try:
            I.program = I.program_ctx(path)
            forms = I.expand_forms(I.read_forms(src, path), I.program)
        except (LangError, StageError) as ex:
            print(f"!! {type(ex).__name__}: {ex}")
            sys.exit(1)
        if checking:
            errors = Checker(I.gtypes, I.file_dir).check_forms(forms)
            if errors:
                print(f"!! level check failed for {path}:")
                for msg in errors:
                    print("  - " + msg)
                sys.exit(1)
        try:
            I.run_forms(forms)
        except (LangError, StageError) as ex:
            print(f"!! {type(ex).__name__}: {ex}")
            sys.exit(1)
        except Exception as ex:
            if not I.compile_mode:
                raise
            print(f"!! LangError: {host_error(ex)}")
            sys.exit(1)
        if build is not None:
            try:
                files = I.glob[S("eb-build")](build)
            except LangError as ex:
                print(f"!! {type(ex).__name__}: {ex}")
                sys.exit(1)
            out = os.path.join(I.file_dir, os.path.dirname(build))
            for f in to_list(files):
                print(os.path.relpath(os.path.join(out, f)))


def report_cache(st: dict[str, Any]) -> None:
    """--cache's summary, on stderr."""
    print(
        f"cache: {st['hits']} hits, {st['stored']} stored, {st['effects']} with effects, "
        f"{st['not imageable']} not imageable",
        file=sys.stderr,
    )
    if st["hits"]:
        print(
            f"  the hits took {st['saved'] * 1000:.0f} ms to generate, {st['loading'] * 1000:.0f} ms to load",
            file=sys.stderr,
        )


def report_erasure(st: dict[str, Any]) -> None:
    """--erase-check's summary, on stderr: one line, then the details."""
    print(
        f"erasure: {st['runs']} runs erased, {len(st['not erasable'])} not erasable, "
        f"{st['calls']} calls compared, {len(st['mismatches'])} mismatches, "
        f"{st['staging errors']} staging errors",
        file=sys.stderr,
    )
    for m in st["mismatches"][:10]:
        print("  MISMATCH " + m, file=sys.stderr)
    for m in sorted(set(st["not erasable"]))[:10]:
        print("  not erasable: " + m, file=sys.stderr)


def run() -> None:
    """The entry point: main on a thread with a deep stack, since the
    evaluator recurses as deeply as the programs it runs."""
    sys.setrecursionlimit(1_000_000)
    threading.stack_size(1 << 29)
    status = [0]

    def go() -> None:  # sys.exit on a thread ends only the thread: its status, the process's (71)
        try:
            main(sys.argv)
        except SystemExit as ex:
            status[0] = ex.code if isinstance(ex.code, int) else 0 if ex.code is None else 1
        except BaseException:
            status[0] = 1
            raise

    t = threading.Thread(target=go)
    t.start()
    t.join()
    sys.exit(status[0])
