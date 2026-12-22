#!/usr/bin/env python3
"""115: the debug adapter (tools/vscode-ella/debug-adapter.js), driven over
the Debug Adapter Protocol as VS Code drives it, on an AoC file
(examples/aoc/2026/day02.ella). Each check is what the editor would show:

  breakpoint    a breakpoint on a line of a loop: the program stops there,
                the frame at that line
  locals        the frame's locals, as the program names them
  evaluate      a local's value by its name; a name not bound, an error
  step back     the call before: an earlier line, its locals
  step          forward again, to the call it stepped back from
  continue      to the breakpoint's next hit, with the loop's next values
  output        what the program prints, as output events
  exit          the program runs to its end: exited and terminated

It needs node; nothing of the extension's npm install.

  python3 tests/dap.py [-v]
"""

import hashlib
import json
import os
import queue
import subprocess
import sys
import threading
from typing import Any

import memo
from golden import ENV, ROOT

ADAPTER = os.path.join(ROOT, "tools", "vscode-ella", "debug-adapter.js")
PROGRAM = os.path.join(ROOT, "examples", "aoc", "2026", "day02.ella")
LINE = 50  # go(at, map_set(...), total + 6, total_counts - 1): part2's loop
TIMEOUT = 600  # s: a stop may need the program built and run up to it

Json = Any


class Client:
    """An editor's end of DAP: requests, and the events that come."""

    def __init__(self) -> None:
        self.p = subprocess.Popen(["node", ADAPTER], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  env={**os.environ, **ENV}, cwd=ROOT)  # fmt: skip
        self.seq = 1
        self.responses: dict[int, Json] = {}
        self.events: queue.Queue[Json] = queue.Queue()
        self.cv = threading.Condition()
        threading.Thread(target=self.read, daemon=True).start()

    def read(self) -> None:
        assert self.p.stdout
        while True:
            head = b""
            while not head.endswith(b"\r\n\r\n"):
                c = self.p.stdout.read(1)
                if not c:
                    return
                head += c
            n = int(head.split(b"Content-Length:")[1].split(b"\r\n")[0])
            m = json.loads(self.p.stdout.read(n))
            if m["type"] == "response":
                with self.cv:
                    self.responses[m["request_seq"]] = m
                    self.cv.notify_all()
            else:
                self.events.put(m)

    def request(self, command: str, arguments: Json = None) -> Json:
        s = self.seq
        self.seq += 1
        body = json.dumps({"seq": s, "type": "request", "command": command, "arguments": arguments or {}}).encode()
        assert self.p.stdin
        self.p.stdin.write(b"Content-Length: %d\r\n\r\n" % len(body) + body)
        self.p.stdin.flush()
        with self.cv:
            if not self.cv.wait_for(lambda: s in self.responses, timeout=TIMEOUT):
                raise TimeoutError(command)
            return self.responses.pop(s)

    def wait(self, name: str, output: list[str]) -> Json:
        """The next event named name; output events on the way kept."""
        while True:
            e = self.events.get(timeout=TIMEOUT)
            if e["event"] == "output" and e["body"]["category"] == "stdout":
                output.append(e["body"]["output"])
            if e["event"] == name:
                return e


def frame(c: Client) -> Json:
    fs = c.request("stackTrace", {"threadId": 1})["body"]["stackFrames"]
    return fs[0] if fs else None


def local_vars(c: Client) -> dict[str, str]:
    ref = c.request("scopes", {"frameId": 1})["body"]["scopes"][0]["variablesReference"]
    return {v["name"]: v["value"] for v in c.request("variables", {"variablesReference": ref})["body"]["variables"]}


def session() -> list[tuple[str, bool, str]]:
    results: list[tuple[str, bool, str]] = []

    def check(what: str, ok: bool, seen: object) -> None:
        results.append((what, ok, json.dumps(seen)[:400]))

    c = Client()
    output: list[str] = []
    caps = c.request("initialize", {"adapterID": "ella", "linesStartAt1": True, "columnsStartAt1": True})["body"]
    check("initialize: it can step back", caps.get("supportsStepBack") is True, caps)
    c.wait("initialized", output)
    c.request("launch", {"program": PROGRAM})
    bs = c.request("setBreakpoints", {"source": {"path": PROGRAM}, "breakpoints": [{"line": LINE}]})["body"]
    check("setBreakpoints: verified", [b["line"] for b in bs["breakpoints"] if b["verified"]] == [LINE], bs)
    c.request("configurationDone")

    e = c.wait("stopped", output)
    f = frame(c)
    check("breakpoint: stopped at it", e["body"]["reason"] == "breakpoint" and f and f["line"] == LINE, [e, f])
    check("breakpoint: the frame's source is the file", f and f["source"]["path"] == PROGRAM, f)
    first = local_vars(c)
    check("locals: the loop's, as written", first.get("at") == '"r"' and first.get("total") == "0"
          and "total_counts" in first and "chs" in first and "filename" in first, first)  # fmt: skip
    check("locals: a shadowed name once", list(first).count("chs") == 1, list(first))
    ev = c.request("evaluate", {"expression": "total_counts", "frameId": 1})
    check("evaluate: a local", ev["success"] and ev["body"]["result"] == first["total_counts"], ev)
    ev = c.request("evaluate", {"expression": "no_such_name", "frameId": 1})
    check("evaluate: a name not bound is an error", not ev["success"] and "isn't bound" in (ev.get("message") or ""), ev)

    c.request("stepBack", {"threadId": 1})
    c.wait("stopped", output)
    back = frame(c)
    check("step back: the call before, a line earlier", back and back["line"] == LINE - 1, back)
    vs = local_vars(c)
    check("step back: its locals", vs.get("at") == first["at"] and vs.get("total") == first["total"], vs)

    c.request("next", {"threadId": 1})
    c.wait("stopped", output)
    again = frame(c)
    check("step: forward again, to the breakpoint's call", again and again["line"] == LINE
          and again["column"] == f["column"], again)  # fmt: skip

    c.request("continue", {"threadId": 1})
    c.wait("stopped", output)
    vs = local_vars(c)
    check("continue: the next hit, the loop's next values", frame(c)["line"] == LINE and vs.get("total") == "6", vs)

    c.request("setBreakpoints", {"source": {"path": PROGRAM}, "breakpoints": []})
    c.request("continue", {"threadId": 1})
    ex = c.wait("exited", output)
    c.wait("terminated", output)
    check("exit: the program ran to its end", ex["body"]["exitCode"] == 0, ex)
    check("output: none, as the program prints nothing", output == [], output)
    c.request("disconnect")
    return results


def main(argv: list[str]) -> int:
    if "--session" in argv:
        print(json.dumps(session()))
        return 0
    try:
        subprocess.run(["node", "--version"], capture_output=True, check=True)
    except (OSError, subprocess.CalledProcessError):
        print("the debug adapter can't run: no node")
        return 1
    also = [os.path.relpath(ADAPTER, ROOT), os.path.relpath(PROGRAM, ROOT)]
    digest = hashlib.sha256(b"dap").hexdigest()[:16]

    def job() -> Json:
        r = memo.run([sys.executable, os.path.abspath(__file__), "--session"], capture_output=True, text=True,
                     cwd=ROOT, check=False, env=ENV, timeout=1200)  # fmt: skip
        if r.returncode:
            sys.exit(f"the session failed:\n{r.stdout[-3000:]}{r.stderr[-3000:]}")
        return json.loads(r.stdout.strip().split("\n")[-1])

    results = memo.memo(["dap", digest], job, also)
    bad = [r for r in results if not r[1]]
    for what, ok, seen in results:
        if not ok or "-v" in argv:
            print(("ok   " if ok else "FAIL ") + what + ("" if ok else f"\n     saw: {seen}"))
    print(f"{len(results) - len(bad)}/{len(results)} of what a debugger shows, as it should be")
    print(memo.summary())
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
