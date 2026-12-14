"""What a run reads, for tests/memo.py: when EB_DEPS_FILE is set, every file
this Python process opens for reading is appended to it, as a real path.
memo.py puts this directory first on PYTHONPATH, so the prototype, and the
Python side of the native program (`ellabella2` without `--proto`), load it
at startup; runtime/eb.c's read-file does the same for the native program.
Imports are opens too, of a module's .py or its cached .pyc."""

import os
import sys

_OUT = os.environ.get("EB_DEPS_FILE")

if _OUT:
    _out: str = _OUT
    _seen: set[str] = set()

    def _hook(event: str, args: tuple[object, ...]) -> None:
        if event != "open" or not args or not isinstance(args[0], (str, bytes)):
            return
        mode = args[1] if len(args) > 1 else "r"
        if isinstance(mode, str) and any(c in mode for c in "wax+"):
            return
        path = os.path.realpath(os.fsdecode(args[0]))
        if path in _seen:
            return
        _seen.add(path)
        with open(_out, "a") as f:  # opened for writing: not recorded
            f.write(path + "\n")

    sys.addaudithook(_hook)
