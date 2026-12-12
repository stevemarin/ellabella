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
PRELUDE = r"""
(def (map f xs) (if (null? xs) nil (cons (f (car xs)) (map f (cdr xs)))))
(def (foldr f z xs) (if (null? xs) z (f (car xs) (foldr f z (cdr xs)))))
(def (foldl f z xs) (if (null? xs) z (foldl f (f z (car xs)) (cdr xs))))
(def (length xs) (if (null? xs) 0 (+ 1 (length (cdr xs)))))
(def (nth xs i) (if (= i 0) (car xs) (nth (cdr xs) (- i 1))))
(def (range a b) (if (>= a b) nil (cons a (range (+ a 1) b))))
(def (assoc k al) (cond ((null? al) #f) ((eq? k (car (car al))) (car al)) (else (assoc k (cdr al)))))
(def (cadr x) (car (cdr x)))
(def (caddr x) (car (cdr (cdr x))))
(def (cadddr x) (car (cdr (cdr (cdr x)))))
(def (cddr x) (cdr (cdr x)))
(def (lookup k al) (let p (assoc k al) (if p (cdr p) (error "unbound" k))))
(def (append xs ys) (if (null? xs) ys (cons (car xs) (append (cdr xs) ys))))
(def (bench label thunk)
  (let r (steps thunk)
    (do (if (compiling?)
            (print label "=>" (car r) "  time:" (time-per-call thunk))
            (print label "=>" (car r) "  steps:" (cdr r)))
        (car r))))
"""


def native_main(exe: str, argv: list[str]) -> int:
    """--native: each file run by the native implementation (60)."""
    for path in [a for a in argv[1:] if not a.startswith("--")]:
        status = native.run(exe, path)
        if status:
            return status
    return 0


def main(argv: list[str]) -> None:
    I = Interp()
    I.compile_mode = "--compile" in argv
    for a in argv:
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
    if "--erase-check" in argv:  # every run is compared with its erasure (31)
        I.erase_check = {
            "runs": 0,
            "calls": 0,
            "staging errors": 0,
            "not erasable": [],
            "mismatches": [],
        }
        atexit.register(report_erasure, I.erase_check)
    native_mode = "--native" in argv  # the native implementation runs the program (58-60)
    if native_mode and os.path.exists(native.exe_path()):
        sys.exit(native_main(native.exe_path(), argv))
    self_mode = "--native-self" in argv  # the native program it built itself runs it (62)
    if self_mode and os.path.exists(native.self_path()):
        sys.exit(native_main(native.self_path(), argv))
    I.run_src(PRELUDE)
    with open(PRELUDE_EB) as f:  # a library like any other: no effects (26)
        pctx = ModCtx(PRELUDE_EB, 0, set(), I.splices)
        I.run_forms(I.expand_forms(parse(tokenize(f.read()), source(PRELUDE_EB)), pctx))
    I.prelude_splices = dict(pctx.splices)
    if native_mode:  # built first
        sys.exit(native_main(native.build(I), argv))
    if self_mode:
        sys.exit(native_main(native.self_build(I), argv))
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
    t = threading.Thread(target=main, args=(sys.argv,))
    t.start()
    t.join()
