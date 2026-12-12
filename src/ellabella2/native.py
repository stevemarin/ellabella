"""The native implementation (roadmap Plan 5, S2 on eb data; experiments 58-62).

`ellabella2 --native file.msp` runs the program with `lib/native.eb`
compiled to a native program by the hosted tier: it reads the file,
expands it (names, splices and modules: lib/expand.eb, 60), and evaluates
what that makes (eval.eb over lib/core.eb's eb data, 58; brackets and
placement, 59), with no Python, and compiles code to C with the hosted
tier (62). What stays here is building it, once for its sources, and what
it is handed: the Python prelude's source (cli.py), the effects and
privileged names (syntax.py), the C prelude (cgen.py), and where the
standard library is.
"""

import glob
import hashlib
import os
import resource
import shutil
import subprocess
import sys
from typing import Any

from .cgen import C_PRELUDE
from .reader import parse, tokenize
from .syntax import EFFECTS, PRIVILEGED, STDLIB
lazy from .cli import PRELUDE  # the Python prelude: the native program expands it too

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
    paths += [os.path.join(STDLIB, "runtime", "eb.c"), os.path.join(STDLIB, "prelude.eb")]
    paths += sorted(glob.glob(os.path.join(here, "*.py")))
    for p in paths:
        with open(p, "rb") as f:
            h.update(f.read())
    return h.hexdigest()[:16]


# A library has no effects (26): the program that builds the native
# implementation hands it print, read-file and command-line, what it needs
# to know (config), and c-compile, c-exec and c-hosted-run (62).
BUILD = """(import "{}" native-main native-links)
(hosted-exe `(native-main (fn (s) (print s)) (fn (p) (read-file p)) (fn () (command-line)) '{}
                         (fn (src shared) (c-compile src shared)) (fn (exe args) (c-exec exe args))
                         (fn (path) (c-hosted-run path)))
            native-links)
"""


def config(I: Any) -> str:
    """What the native program is handed: the effects, the privileged names,
    the prototype's primitives (a name it has that the native program lacks
    is an error where it is called, not where it is named), the Python
    prelude's source, the C prelude (what a hosted program's C starts with,
    62), and the standard library's directory."""
    def names(xs: Any) -> str:  # those a datum can write ([] is native's own)
        return "(" + " ".join(sorted(x.name for x in xs if not set(x.name) & set("()[]`~'\";"))) + ")"

    return (f"((effects . {names(EFFECTS)}) (privileged . {names(PRIVILEGED)}) "
            f"(prims . {names(I.orig)}) "
            f"(prelude . {string(PRELUDE)}) (c-prelude . {string(C_PRELUDE)}) "
            f"(stdlib . {string(STDLIB)}))")  # fmt: skip


# What the native program builds itself with (62): the same program, its
# value, the built program's path, printed.
SELF = BUILD.replace("(hosted-exe", "(print (hosted-exe", 1).rstrip() + ")\n"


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
            src = BUILD.format(os.path.join(lib, "native.eb"), config(I))
            built = I.run_forms(I.expand_forms(parse(tokenize(src), "native-build"), I.program))
        finally:
            I.file_dir, I.program = saved
        os.makedirs(CACHE, exist_ok=True)
        for old in glob.glob(os.path.join(CACHE, "eb-native-*")):
            os.remove(old)
        shutil.copy(built, out + ".tmp")
        os.replace(out + ".tmp", out)
    return out


def self_build(I: Any) -> str:
    """eb1 (62): the native implementation built by the native program
    (eb0, which the prototype builds) from the same sources, with no
    Python: lib/hosted.eb, natively, compiles lib/native.eb to C and
    c-compile builds it. Built if its sources changed since."""
    out = self_path()
    if not os.path.exists(out):
        eb0 = build(I)
        src = os.path.join(CACHE, "self-build.msp")
        with open(src, "w") as f:
            f.write(SELF.format(os.path.join(STDLIB, "lib", "native.eb"), config(I)))
        r = subprocess.run([eb0, src], cwd=CACHE, capture_output=True, text=True,
                           preexec_fn=big_stack, check=False)  # fmt: skip
        lines = r.stdout.splitlines()
        if r.returncode != 0 or not lines or not os.path.exists(lines[-1]):
            raise RuntimeError("the native program didn't build itself:\n" + r.stdout + r.stderr)
        for old in glob.glob(os.path.join(CACHE, "eb-self-*")):
            os.remove(old)
        shutil.copy(lines[-1], out + ".tmp")
        os.replace(out + ".tmp", out)
    return out


def big_stack() -> None:
    """The evaluator recurses as the program does, as the prototype's does."""
    _, hard = resource.getrlimit(resource.RLIMIT_STACK)
    resource.setrlimit(resource.RLIMIT_STACK, (hard, hard))


def run(exe: str, path: str) -> int:
    """Run the program natively: -> its exit status."""
    path = os.path.abspath(path)
    sys.stdout.flush()
    r = subprocess.run([exe, path], cwd=os.path.dirname(path), preexec_fn=big_stack, check=False)
    if r.returncode not in (0, 1):
        print(f"!! native: the native program exited with status {r.returncode}")
    return r.returncode
