"""The harnesses' memo: a job's result kept with the files it read, and
reused while none of them has changed.

A job is a function of a key (the harness, the experiment, the mode) that
runs subprocesses through `run`. While it runs, every file those
processes read is recorded: Python's opens by an audit hook
(tests/deps/sitecustomize.py: a harness run whole, as all.py runs
verify.py), the native program's read-file by runtime/eb.c, and the sources
./eb built the native program from, all through EB_DEPS_FILE. That covers
the experiment, what it imports and loads, the prelude and the native
program's sources. Files beside the experiment (`NN-*`, `experiments/NN/`), which
cc may read as headers, and the harness's own source are added. A result
is reused when every recorded file has the content it had; the harness
then compares it with the goldens as if it had just run.

What a run depends on that isn't a file in the repository (cc, the clock,
the machine) is not in the key: `--fresh` (or TEST_FRESH=1) runs every job
anyway. Entries are in build/test-memo/, one JSON file per key.

Jobs also share the machine across harnesses running at once
(tests/all.py): each subprocess holds one of os.cpu_count() slots, file
locks in build/test-memo/slots/. And `pmap` starts the slowest jobs first,
by how long each took last time, so a long one doesn't start last, and those
of TIMED, whose goldens the clock is in, after every other (162).
"""

import fcntl
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, suppress
from typing import Any

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DIR = os.path.join(ROOT, "build", "test-memo")
SITE = os.path.join(ROOT, "tests", "deps")
VERSION = "1"  # change to forget every entry
# what runs write, not sources: a file an experiment writes and reads back (an image) isn't an input
# opened by every run but not what a result depends on: the memo itself (VERSION resets it) and its hook
NOT_INPUTS = {"tests/memo.py", "tests/deps/sitecustomize.py"}
OUTPUTS = ("build/", "experiments/build/", "tests/verify/build/", ".venv/", ".git/")
SLOTS = int(os.environ.get("TEST_SLOTS") or os.cpu_count() or 4)  # fewer leave the machine to other work

# The experiments whose output says how long something took, or that wait a
# set time (162): their goldens fail when the machine is busy, so they run
# after every other job, each holding this many slots: all of them where
# the experiment itself uses every processor.
ALONE = SLOTS
QUIET = max(SLOTS // 4, 1)
TIMED = {
    "100-strings": QUIET, "119-indexing": QUIET, "123b-inline": QUIET, "123f-hints-combine": QUIET,
    "132a-more-libraries": QUIET, "132c-every-join": QUIET, "134-autotuning": ALONE, "135b-gathers": QUIET,
    "138-parallel": ALONE, "138a-parallel-pool": ALONE, "138c-loops-in-loops": ALONE,
    "139c-shapes-while-building": ALONE, "140-tasks": ALONE, "140b-interrupted": ALONE,
    "143-loops-compiled-while-they-run": QUIET, "144-lambdas-called-directly": QUIET, "149-library-already-checked": QUIET,
    "153-vars-inside-a-function": QUIET, "21c-collect-at-tail-calls": QUIET,
}  # fmt: skip
COMPARED = {"golden", "cache"}  # the harnesses that compare what an experiment printed

FRESH = os.environ.get("TEST_FRESH") == "1"
if "--fresh" in sys.argv:
    sys.argv.remove("--fresh")
    FRESH = True

_local = threading.local()
_lock = threading.Lock()
_hashes: dict[tuple[str, int, int], str] = {}
stats = {"reused": 0, "ran": 0}


def _digest(rel: str) -> str | None:
    """rel's content digest, or None if it is gone (cached by mtime and size)."""
    path = os.path.join(ROOT, rel)
    try:
        st = os.stat(path)
    except OSError:
        return None
    k = (path, st.st_mtime_ns, st.st_size)
    with _lock:
        if k in _hashes:
            return _hashes[k]
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            h.update(f.read())
    except OSError:
        return None
    with _lock:
        _hashes[k] = h.hexdigest()
    return _hashes[k]


def _entry_path(key: Sequence[str]) -> str:
    return os.path.join(DIR, hashlib.sha256(json.dumps([VERSION, *key]).encode()).hexdigest()[:32] + ".json")


def _load(key: Sequence[str]) -> dict[str, Any] | None:
    try:
        with open(_entry_path(key)) as f:
            e: dict[str, Any] = json.load(f)
            return e
    except (OSError, ValueError):
        return None


def _current(e: dict[str, Any]) -> bool:
    return all(_digest(p) == h for p, h in e["deps"].items() if p not in NOT_INPUTS)


def fresh(key: Sequence[str]) -> bool:
    """Would memo run this job, rather than reuse it?"""
    e = _load(key)
    return FRESH or e is None or not _current(e)


def need(key: Sequence[str]) -> int:
    """How many slots the job holds: 1, or a timed experiment's."""
    return TIMED.get(key[1], 1) if len(key) > 1 and key[0] in COMPARED else 1


def seconds(key: Sequence[str]) -> float | None:
    """How long the job's processes ran when it last ran, if it has."""
    e = _load(key)
    return None if e is None else float(e["seconds"])


def _relative(path: str) -> str | None:
    """A recorded path as the repository's, or None if it isn't a source:
    outside it, or in build/. A cached module is its source."""
    path = os.path.realpath(path)
    if not path.startswith(ROOT + os.sep):
        return None
    rel = os.path.relpath(path, ROOT)
    m = re.match(r"(.*)/__pycache__/(\w+)\.[\w-]+\.pyc$", rel)
    if m:
        rel = f"{m[1]}/{m[2]}.py"
    if rel.startswith(OUTPUTS):
        return None
    return rel


def beside(name: str) -> list[str]:
    """Files beside experiment name that it may read without read-file
    (headers cc reads, a C program it builds): experiments/NN-*, and
    experiments/NN/ (NN: the name's number, 41 of 41-plan2)."""
    num = name.split("-")[0]
    exp = os.path.join(ROOT, "experiments")
    out = [os.path.join("experiments", f) for f in os.listdir(exp) if f.startswith(num + "-")]
    sub = os.path.join(exp, num)
    for d, _, fs in os.walk(sub):
        out += [os.path.relpath(os.path.join(d, f), ROOT) for f in fs]
    return out


def memo[T](key: Sequence[str], job: Callable[[], T], also: Sequence[str] = ()) -> T:
    """job(), or what it returned when it last ran, if nothing it read (and
    nothing in also) has changed since. T must survive JSON: a tuple comes
    back a list. A job that raises (a timeout) keeps nothing."""
    if not FRESH:
        e = _load(key)
        if e is not None and _current(e):
            with _lock:
                stats["reused"] += 1
            v: T = e["value"]
            return v
    fd, deps = tempfile.mkstemp(prefix="eb-deps-", suffix=".txt")
    os.close(fd)
    _local.deps, _local.busy = deps, 0.0
    _local.need = need(key)
    # a job not timed yet may be long: early; one that measures time, after the rest
    _local.priority = 0.0 if _local.need > 1 else seconds(key) or 1e6
    try:
        value = job()
    finally:
        _local.deps, _local.priority, _local.need = None, 0.0, 1
    took = _local.busy  # the time it held slots, not the time it waited for them
    with open(deps) as f:
        read = {r for line in f.read().splitlines() if (r := _relative(line))}
    os.remove(deps)
    harness = os.path.relpath(os.path.realpath(sys.argv[0]), ROOT)
    read |= {*also, harness, "tests/golden.py"}
    read -= NOT_INPUTS
    hashes = {p: _digest(p) for p in sorted(read)}
    os.makedirs(DIR, exist_ok=True)
    tmp = _entry_path(key) + f".{os.getpid()}.{threading.get_ident()}"
    with open(tmp, "w") as f:
        json.dump({"key": list(key), "seconds": took, "deps": hashes, "value": value}, f)
    os.replace(tmp, _entry_path(key))
    with _lock:
        stats["ran"] += 1
    return value


@contextmanager
def slot(priority: float = 0.0, count: int = 1) -> Iterator[None]:
    """One of the machine's slots, or count of them, shared by every harness
    running now. A slot that comes free goes to the waiting job with the
    highest priority (its expected seconds), in whichever harness it is: each
    waits with a ticket in build/test-memo/waiting/, and only the first
    ticket tries. One that wants several keeps those it has while it is
    first, and gives them back when another comes before it."""
    d, w = os.path.join(DIR, "slots"), os.path.join(DIR, "waiting")
    os.makedirs(d, exist_ok=True)
    os.makedirs(w, exist_ok=True)
    with _lock:
        _tickets[0] += 1
        n = _tickets[0]
    ticket = os.path.join(w, f"{min(priority, 1e9):013.2f}-{os.getpid()}-{n}")
    open(ticket, "w").close()
    held: dict[int, int] = {}
    try:
        while True:
            if _first(w) == os.path.basename(ticket):
                for i in range(SLOTS):
                    if i not in held and len(held) < count:
                        f = os.open(os.path.join(d, str(i)), os.O_CREAT | os.O_WRONLY)
                        try:
                            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                            held[i] = f
                        except BlockingIOError:
                            os.close(f)
                if len(held) == count:
                    os.remove(ticket)
                    yield
                    return
            else:
                _release(held)
            time.sleep(0.02)
    finally:
        _release(held)
        if os.path.exists(ticket):
            os.remove(ticket)


def _release(held: dict[int, int]) -> None:
    for f in held.values():
        os.close(f)  # and its lock with it
    held.clear()


_tickets = [0]


def _first(w: str) -> str | None:
    """The waiting ticket with the highest priority, the earliest of equals;
    a ticket of a process that has gone is removed."""
    best: tuple[float, int, int, str] | None = None
    for t in os.listdir(w):
        prio, pid, n = t.split("-")
        try:
            os.kill(int(pid), 0)
        except ProcessLookupError:
            with suppress(FileNotFoundError):
                os.remove(os.path.join(w, t))
            continue
        k = (-float(prio), int(pid), int(n), t)
        if best is None or k < best:
            best = k
    return best[3] if best else None


def run(cmd: Sequence[str], **kw: Any) -> subprocess.CompletedProcess[Any]:
    """subprocess.run, holding a slot, and inside a memo job recording what
    the process reads."""
    if "input" not in kw:
        kw.setdefault("stdin", subprocess.DEVNULL)  # 140-tasks waits for a line of it
    deps = getattr(_local, "deps", None)
    if deps:
        env = dict(kw.pop("env", None) or os.environ)
        env["EB_DEPS_FILE"] = deps
        env["PYTHONPATH"] = SITE + os.pathsep + env.get("PYTHONPATH", "")
        kw["env"] = env
    check = kw.pop("check", False)
    with slot(getattr(_local, "priority", 0.0), getattr(_local, "need", 1)):
        t0 = time.time()
        try:
            return subprocess.run(cmd, check=check, **kw)
        finally:
            _local.busy = getattr(_local, "busy", 0.0) + time.time() - t0


def pmap[A, R](f: Callable[[A], R], items: Sequence[A], key: Callable[[A], Sequence[str]],
               first: bool = False) -> list[R]:  # fmt: skip
    """[f(x) for x in items], in parallel, the jobs that will run started
    slowest first (by their last time; a new one first of all), and those
    that measure time last. With first,
    one job that will run runs alone before the rest (to build what they
    share, such as the native program). Results in items' order."""
    order = sorted(range(len(items)), key=lambda i: (not fresh(key(items[i])), need(key(items[i])) > 1, -(seconds(key(items[i])) or 1e9)))
    out: dict[int, R] = {}
    if first and order and fresh(key(items[order[0]])):
        out[order[0]] = f(items[order[0]])
        order = order[1:]
    with ThreadPoolExecutor(max_workers=SLOTS) as pool:
        for i, r in zip(order, pool.map(lambda i: f(items[i]), order)):
            out[i] = r
    return [out[i] for i in range(len(items))]


def summary() -> str:
    """A line for the end of a harness's report."""
    total = stats["reused"] + stats["ran"]
    return f"memo: {stats['ran']} of {total} runs ran, {stats['reused']} reused" + (" (--fresh)" if FRESH else "")
