"""The native evaluator (roadmap Plan 5, S2 on eb data; experiment 58).

`ellabella2 --native file.msp` expands the program as usual, then hands its
Core to `lib/native.eb` compiled to a native program (eval.eb over
lib/core.eb's eb data, built by the hosted tier), which evaluates it with
no Python. What stays here until 60 is the expansion and this module's
dump: the top-level forms, the preludes' and the imports' first, as text
lib/read.eb reads.

The dump's Core: a form with a position is (%at "at f.msp:3" form); a
value expansion computed is (%const datum); a quoted datum is written as
it reads back, a vector as (%vector x ...). A module's or a generated name
(QSym, GSym) gets a suffix ·N, unique in the dump, which printing drops;
the symbol [] (43's keys) is %square.
What has no text yet (a float, a code value, a closure in a constant) is
NotNative, and the program isn't run.
"""

import glob
import hashlib
import os
import resource
import shutil
import subprocess
import sys
import tempfile
from typing import Any

from .reader import Form, parse, tokenize, where
from .syntax import STDLIB
from .values import QUOTE, SQUARE, Const, GSym, Pair, QSym, Record, Sym, Value, Vector

CACHE = os.path.join(STDLIB, "build", "native")


class NotNative(Exception):
    pass


class Dump:
    def __init__(self) -> None:
        self.names: dict[int, str] = {}
        self.keep: list[Any] = []  # the named objects, so their ids stay theirs

    def name(self, x: Sym) -> str:
        if isinstance(x, (QSym, GSym)):
            got = self.names.get(id(x))
            if got is None:
                got = self.names[id(x)] = f"{x.name if isinstance(x, QSym) else x.base}\u00b7{len(self.names)}"
                self.keep.append(x)
            return got
        if x is SQUARE:  # [k] reads as ([] k): the symbol itself has no text read.eb reads
            return "%square"
        return x.name

    def form(self, e: Any) -> str:
        if isinstance(e, list):
            if e and e[0] is QUOTE and len(e) == 2:
                text = f"(quote {self.datum(e[1])})"
            else:
                text = "(" + " ".join(self.form(x) for x in e) + ")"
            w = where(e) if isinstance(e, Form) else ""
            return f"(%at {string(w)} {text})" if w else text
        if isinstance(e, Const):
            return f"(%const {self.datum(e.v)})"
        return self.atom(e)

    def atom(self, e: Any) -> str:
        if e is None:
            return "nil"
        if e is True or e is False:
            return "#t" if e else "#f"
        if type(e) is int:
            return str(e)
        if isinstance(e, str):
            return string(e)
        if isinstance(e, Sym):
            return self.name(e)
        raise NotNative(f"{type(e).__name__} {e!r:.60} has no text yet")

    def datum(self, d: Value) -> str:
        if isinstance(d, list):  # Core's quoted s-expression
            return "(" + " ".join(self.datum(x) for x in d) + ")"
        if isinstance(d, Pair):
            items = []
            while isinstance(d, Pair):
                items.append(self.datum(d.car))
                d = d.cdr
            if d is not None:
                items += [".", self.datum(d)]
            return "(" + " ".join(items) + ")"
        if isinstance(d, Vector):
            return "(%vector" + "".join(" " + self.datum(x) for x in d.items) + ")"
        if isinstance(d, Record):
            raise NotNative("a record in a constant has no text yet")
        return self.atom(d)


def string(s: str) -> str:
    """s as read.eb reads a string back."""
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\t", "\\t") + '"'


def dump(forms: list[Any]) -> str:
    d = Dump()
    return "".join(d.form(f) + "\n" for f in forms)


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


# A library has no effects (26): the program that builds the evaluator
# hands it print, read-file and command-line.
BUILD = """(import "{}" native-main native-links)
(hosted-exe `(native-main (fn (s) (print s)) (fn (p) (read-file p)) (fn () (command-line)))
            native-links)
"""


def native_exe(I: Any) -> str:
    """The native evaluator, built if its sources changed since."""
    out = os.path.join(CACHE, "eb-native-" + sources_key())
    if not os.path.exists(out):
        lib = os.path.join(STDLIB, "lib")
        saved = I.file_dir, I.program
        I.file_dir, I.program = lib, I.program_ctx(os.path.join(lib, "native-build"))
        try:
            src = BUILD.format(os.path.join(lib, "native.eb"))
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


def run(I: Any, prelude: list[Any], forms: list[Any], path: str) -> int:
    """Run the program natively: -> its exit status."""
    try:
        text = dump(prelude + forms)
    except NotNative as ex:
        print(f"!! native: {ex}")
        return 2
    exe = native_exe(I)
    with tempfile.NamedTemporaryFile("w", suffix=".core", delete=False) as f:
        f.write(text)
    try:
        sys.stdout.flush()
        r = subprocess.run([exe, f.name], cwd=os.path.dirname(os.path.abspath(path)),
                           preexec_fn=big_stack, check=False)  # fmt: skip
    finally:
        os.remove(f.name)
    if r.returncode not in (0, 1):
        print(f"!! native: the evaluator exited with status {r.returncode}")
    return r.returncode
