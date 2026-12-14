"""The native implementation (roadmap Plan 5, S2 on eb data; experiments 58-62).

`ellabella2 file.msp` runs the program with `lib/native.eb` compiled to a
native program by the hosted tier: it reads the file, expands it (names,
splices and modules: lib/expand.eb, 60), and evaluates what that makes
(eval.eb over lib/core.eb's eb data, 58; brackets and placement, 59), with
no Python, and compiles code to C with the hosted tier (62). What it needs
to know it reads from the standard library (62b: builtins.eb, base.eb,
runtime/prelude.h).

What stays here is building it, once for its sources: eb0. Until the
prototype was frozen, the prototype built it; now the seed does, with no
Python. bootstrap/eb-seed.c is the native program's C (`eb --seed` writes
it, with no standard library's path in it): cc builds it, and it builds the
native program from the sources as they are (`--build --stdlib=DIR`),
compiling with their hosted.eb, run from source, so a seed older than the
sources builds them while what it runs them with (its reader, expander and
evaluator) can. `eb0 --build` builds it again: eb1, which builds eb2, the
same program (S4's fixed point).
"""

import glob
import hashlib
import os
import resource
import shutil
import subprocess
import sys

from .syntax import STDLIB

CACHE = os.path.join(STDLIB, "build", "native")
SEED = os.path.join(STDLIB, "bootstrap", "eb-seed.c")
CC = ["cc", "-O2", "-std=c11", "-D_POSIX_C_SOURCE=199309L"]  # runtime/eb.c's c-compile's


def sources_key() -> str:
    """What the native program is built from: if none of it changed, the
    one built before is the same."""
    h = hashlib.sha1()
    paths = sorted(glob.glob(os.path.join(STDLIB, "lib", "*.eb")))
    paths += [os.path.join(STDLIB, p) for p in ("runtime/eb.c", "runtime/prelude.h", "prelude.eb", "base.eb",
                                                 "builtins.eb")]  # fmt: skip
    paths.append(SEED)
    for p in paths:
        with open(p, "rb") as f:
            h.update(f.read())
    return h.hexdigest()[:16]


def exe_path() -> str:
    return os.path.join(CACHE, "eb-native-" + sources_key())


def self_path() -> str:
    return os.path.join(CACHE, "eb-self-" + sources_key())


def seed() -> str:
    """The seed (bootstrap/eb-seed.c), built with cc if it changed since."""
    with open(SEED, "rb") as f:
        out = os.path.join(CACHE, "eb-seed-" + hashlib.sha1(f.read()).hexdigest()[:16])
    if not os.path.exists(out):
        os.makedirs(CACHE, exist_ok=True)
        for old in glob.glob(os.path.join(CACHE, "eb-seed-*")):
            os.remove(old)
        r = subprocess.run([*CC, "-o", out + ".tmp", SEED, "-lm"], capture_output=True, text=True, check=False)
        if r.returncode != 0:
            raise RuntimeError("the seed didn't build:\n" + r.stderr)
        os.replace(out + ".tmp", out)
    return out


def build() -> str:
    """The native implementation, eb0, built by the seed if its sources
    changed since."""
    out = exe_path()
    if not os.path.exists(out):
        built = rebuild(seed(), flags=["--stdlib=" + STDLIB])[-1]
        for old in glob.glob(os.path.join(CACHE, "eb-native-*")):
            os.remove(old)
        shutil.copy(built, out + ".tmp")
        os.replace(out + ".tmp", out)
        link = os.path.join(CACHE, "eb")  # the driver: build/native/eb file.msp, or --build (62b)
        if os.path.lexists(link):
            os.remove(link)
        os.symlink(os.path.basename(out), link)
    return out


def self_build() -> str:
    """eb1 (62): the native implementation built by the native program
    (eb0, which the seed builds) from the same sources, with no
    Python: lib/hosted.eb, natively, compiles lib/native.eb to C and
    c-compile builds it. Built if its sources changed since."""
    out = self_path()
    if not os.path.exists(out):
        lines = rebuild(build())
        for old in glob.glob(os.path.join(CACHE, "eb-self-*")):
            os.remove(old)
        shutil.copy(lines[-1], out + ".tmp")
        os.replace(out + ".tmp", out)
    return out


def rebuild(exe: str, tmp: str | None = None, flags: list[str] | None = None) -> list[str]:
    """`exe --build`: the native program built by exe, with no Python (62b),
    in tmp's eb-c-<uid>/ if given -> what it printed, the built program's
    path last."""
    env = {**os.environ, "TMPDIR": tmp} if tmp else None
    r = subprocess.run([exe, "--build", *(flags or [])], cwd=CACHE, capture_output=True, text=True,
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
