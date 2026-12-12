"""The native implementation (roadmap Plan 5, S2 on eb data; experiments 58-60).

`ellabella2 --native file.msp` runs the program with `lib/native.eb`
compiled to a native program by the hosted tier: it reads the file,
expands it (names, splices and modules: lib/expand.eb, 60), and evaluates
what that makes (eval.eb over lib/core.eb's eb data, 58; brackets and
placement, 59), with no Python. What stays here is building it, once for
its sources, and what it is handed: the Python prelude's source (cli.py),
the effects and privileged names (syntax.py), and where the standard
library is.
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
# implementation hands it print, read-file and command-line, and what it
# needs to know (config).
BUILD = """(import "{}" native-main native-links)
(hosted-exe `(native-main (fn (s) (print s)) (fn (p) (read-file p)) (fn () (command-line)) '{})
            native-links)
"""


def config(I: Any) -> str:
    """What the native program is handed: the effects, the privileged names,
    the prototype's primitives (a name it has that the native program lacks
    is an error where it is called, not where it is named), the Python
    prelude's source, and the standard library's directory."""
    def names(xs: Any) -> str:  # those a datum can write ([] is native's own)
        return "(" + " ".join(sorted(x.name for x in xs if not set(x.name) & set("()[]`~'\";"))) + ")"

    return (f"((effects . {names(EFFECTS)}) (privileged . {names(PRIVILEGED)}) "
            f"(prims . {names(I.orig)}) "
            f"(prelude . {string(PRELUDE)}) (stdlib . {string(STDLIB)}))")  # fmt: skip


def exe_path() -> str:
    return os.path.join(CACHE, "eb-native-" + sources_key())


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
