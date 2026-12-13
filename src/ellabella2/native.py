"""The native implementation (roadmap Plan 5, S2 on eb data; experiments 58-62).

`ellabella2 --native file.msp` runs the program with `lib/native.eb`
compiled to a native program by the hosted tier: it reads the file,
expands it (names, splices and modules: lib/expand.eb, 60), and evaluates
what that makes (eval.eb over lib/core.eb's eb data, 58; brackets and
placement, 59), with no Python, and compiles code to C with the hosted
tier (62). What stays here is building it, once for its sources, with the
prototype: eb0. What it needs to know it reads from the standard library
(62b: builtins.eb, base.eb, runtime/prelude.h), and `eb0 --build` builds it
again with no Python: eb1, which builds eb2, the same program (S4's fixed
point).
"""

import glob
import hashlib
import os
import resource
import shutil
import subprocess
import sys
from typing import Any

from .reader import parse, tokenize
from .syntax import STDLIB

CACHE = os.path.join(STDLIB, "build", "native")


def string(s: str) -> str:
    """s as read.eb reads a string back."""
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\t", "\\t") + '"'


def sources_key() -> str:
    """What the native program is built from: if none of it changed, the
    one built before is the same."""
    h = hashlib.sha1()
    here = os.path.dirname(__file__)
    paths = sorted(glob.glob(os.path.join(STDLIB, "lib", "*.eb")))
    paths += [os.path.join(STDLIB, p) for p in ("runtime/eb.c", "runtime/prelude.h", "prelude.eb", "base.eb",
                                                 "builtins.eb")]  # fmt: skip
    paths += sorted(glob.glob(os.path.join(here, "*.py")))
    for p in paths:
        with open(p, "rb") as f:
            h.update(f.read())
    return h.hexdigest()[:16]


# A library has no effects (26): the program that builds the native
# implementation hands it print, read-file and command-line, where the
# standard library is (what it needs to know it reads there: builtins.eb,
# base.eb and the C prelude, 62b), c-compile, c-exec and c-hosted-run (62),
# clock-ns (time-per-call's, 63), c-call (c-load's) and c-write (c-emit's, 64). native.eb's
# build-source is the same program: `eb-native --build` builds the native
# program with no Python and prints its path.
BUILD = """(import {} native-main native-links)
(hosted-exe `(native-main (fn (s) (print s)) (fn (p) (read-file p)) (fn () (command-line)) {}
                         (fn (src shared) (c-compile src shared)) (fn (exe args) (c-exec exe args))
                         (fn (path) (c-hosted-run path)) (fn () (clock-ns))
                         (fn (path name args) (c-call path name args)) (fn (path text) (c-write path text)))
            native-links)
"""


def build_source() -> str:
    return BUILD.format(string(os.path.join(STDLIB, "lib", "native.eb")), string(STDLIB))


def exe_path() -> str:
    return os.path.join(CACHE, "eb-native-" + sources_key())


def self_path() -> str:
    return os.path.join(CACHE, "eb-self-" + sources_key())


def build(I: Any) -> str:
    """The native implementation, built if its sources changed since."""
    out = exe_path()
    if not os.path.exists(out):
        lib = os.path.join(STDLIB, "lib")
        saved = I.file_dir, I.program
        I.file_dir, I.program = lib, I.program_ctx(os.path.join(lib, "native-build"))
        try:
            built = I.run_forms(I.expand_forms(parse(tokenize(build_source()), "native-build"), I.program))
        finally:
            I.file_dir, I.program = saved
        os.makedirs(CACHE, exist_ok=True)
        for old in glob.glob(os.path.join(CACHE, "eb-native-*")):
            os.remove(old)
        shutil.copy(built, out + ".tmp")
        os.replace(out + ".tmp", out)
        link = os.path.join(CACHE, "eb")  # the driver: build/native/eb file.msp, or --build (62b)
        if os.path.lexists(link):
            os.remove(link)
        os.symlink(os.path.basename(out), link)
    return out


def self_build(I: Any) -> str:
    """eb1 (62): the native implementation built by the native program
    (eb0, which the prototype builds) from the same sources, with no
    Python: lib/hosted.eb, natively, compiles lib/native.eb to C and
    c-compile builds it. Built if its sources changed since."""
    out = self_path()
    if not os.path.exists(out):
        lines = rebuild(build(I))
        for old in glob.glob(os.path.join(CACHE, "eb-self-*")):
            os.remove(old)
        shutil.copy(lines[-1], out + ".tmp")
        os.replace(out + ".tmp", out)
    return out


def rebuild(exe: str, tmp: str | None = None) -> list[str]:
    """`exe --build`: the native program built by exe, with no Python (62b),
    in tmp's eb-c-<uid>/ if given -> what it printed, the built program's
    path last."""
    env = {**os.environ, "TMPDIR": tmp} if tmp else None
    r = subprocess.run([exe, "--build"], cwd=CACHE, capture_output=True, text=True,
                       preexec_fn=big_stack, check=False, env=env)  # fmt: skip
    lines = r.stdout.splitlines()
    if r.returncode != 0 or not lines or not os.path.exists(lines[-1]):
        raise RuntimeError("the native program didn't build itself:\n" + r.stdout + r.stderr)
    return lines


def big_stack() -> None:
    """The evaluator recurses as the program does, as the prototype's does."""
    _, hard = resource.getrlimit(resource.RLIMIT_STACK)
    resource.setrlimit(resource.RLIMIT_STACK, (hard, hard))


def run(exe: str, path: str, flags: list[str]) -> int:
    """Run the program natively, with flags (--compile, 63): -> its exit
    status."""
    path = os.path.abspath(path)
    sys.stdout.flush()
    r = subprocess.run([exe, *flags, path], cwd=os.path.dirname(path), preexec_fn=big_stack, check=False)
    if r.returncode not in (0, 1):
        print(f"!! native: the native program exited with status {r.returncode}")
    return r.returncode
