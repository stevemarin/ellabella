#!/usr/bin/env python3
"""107: the language server (tools/vscode-ella/server.js), driven over LSP
as an editor drives it, on the AoC files. Each check is what the editor
would show:

  diagnostics   the AoC file as it is has none; typing a misspelt name
                underlines it at its line and column (code, hint), each
                edit's diagnostics replacing the last's; an unclosed bracket
                is the reader's error at the bracket; a splice that doesn't
                end is stopped by the budget
  definition    an imported name goes into std.ella, at its def; a local
                def, a parameter, an assignment and a lambda's parameter go
                to their binding, the right one of two same-named; a
                prelude splice (record) goes into prelude.eb
  hover         std.ella's doc comment for its name (108); a local def's head;
                what a def uses (117);
                an unannotated def's inferred type (118a)
  completion    after an import's file, what std.ella exports and the
                import doesn't list yet; in a body, the locals, the imports,
                the splices and the language's names
  references    a local def's uses, in its own function only
  symbols       the defs, nested as they are
  formatting    a file laid out badly comes back as ./eb fmt lays it out,
                and formatting that changes nothing
  generated     the code a staged function generates for a key
  profile       ./eb --profile's counts at each def (116); not at a def
                edited since; an x[i] site's kinds in hover (120d); a
                statement that could run while building, and its $lift
                quick fix (124b)

The server needs node, tools/vscode-ella's npm install and the parser as
WebAssembly (npm run build there): without them this says so and fails.

  python3 tests/lsp.py [-v]
"""

import hashlib
import json
import os
import queue
import subprocess
import sys
import threading
import time
from typing import Any

import memo
from golden import EB, ENV, ROOT

EXT = os.path.join(ROOT, "tools", "vscode-ella")
SERVER = os.path.join(EXT, "server.js")
AOC = os.path.join(ROOT, "examples", "aoc", "2026")
STD = os.path.join(ROOT, "lib", "std.ella")
BUDGET = 4000  # ms: a check takes ~0.2 s

Json = Any


class Client:
    """An editor's end of LSP: requests, and the notifications that come."""

    def __init__(self) -> None:
        self.p = subprocess.Popen(["node", SERVER, "--stdio"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  env={**os.environ, **ENV}, cwd=ROOT)  # fmt: skip
        self.next = 1
        self.responses: dict[int, Json] = {}
        self.notes: queue.Queue[Json] = queue.Queue()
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
            if "id" in m and "method" not in m:
                with self.cv:
                    self.responses[m["id"]] = m
                    self.cv.notify_all()
            elif "id" in m:  # the server asks: answer nothing
                self.send({"id": m["id"], "result": None})
            else:
                self.notes.put(m)

    def send(self, m: Json) -> None:
        assert self.p.stdin
        body = json.dumps({"jsonrpc": "2.0", **m}).encode()
        self.p.stdin.write(b"Content-Length: %d\r\n\r\n" % len(body) + body)
        self.p.stdin.flush()

    def request(self, method: str, params: Json, timeout: float = 120) -> Json:
        i = self.next
        self.next += 1
        self.send({"id": i, "method": method, "params": params})
        with self.cv:
            if not self.cv.wait_for(lambda: i in self.responses, timeout):
                raise TimeoutError(method)
            r = self.responses.pop(i)
        if "error" in r:
            raise RuntimeError(f"{method}: {r['error']}")
        return r.get("result")

    def notify(self, method: str, params: Json) -> None:
        self.send({"method": method, "params": params})

    def diagnostics(self, uri: str, version: int, timeout: float = 600) -> list[Json]:
        """The diagnostics published for uri at version (earlier ones dropped)."""
        end = time.time() + timeout
        while True:
            m = self.notes.get(timeout=max(end - time.time(), 0.1))
            p = m.get("params", {})
            if m["method"] == "textDocument/publishDiagnostics" and p["uri"] == uri and p.get("version") == version:
                d: list[Json] = p["diagnostics"]
                return d

    def close(self) -> None:
        self.request("shutdown", None)
        self.notify("exit", None)
        self.p.wait(timeout=10)


def uri(p: str) -> str:
    return "file://" + p


def read(p: str) -> str:
    with open(p, encoding="utf-8") as f:
        return f.read()


def pos(text: str, line: int, word: str, nth: int = 0) -> Json:
    """The position of word's nth occurrence on line (from 1), at its middle."""
    t = text.split("\n")[line - 1]
    i = -1
    for _ in range(nth + 1):
        i = t.index(word, i + 1)
    return {"line": line - 1, "character": i + len(word) // 2}


def session() -> list[tuple[str, bool, str]]:
    """One editor session: (what, passed, what was seen)."""
    out: list[tuple[str, bool, str]] = []

    def expect(what: str, ok: bool, seen: object) -> None:
        out.append((what, bool(ok), str(seen)[:600]))

    c = Client()
    init = c.request("initialize", {"processId": None, "rootUri": uri(ROOT), "capabilities": {},
                                    "workspaceFolders": [{"uri": uri(AOC), "name": "aoc"}],
                                    "initializationOptions": {"budget": BUDGET}})  # fmt: skip
    caps = init["capabilities"]
    expect("capabilities", all(caps.get(k) for k in ("hoverProvider", "definitionProvider", "referencesProvider",
                                                    "completionProvider", "documentSymbolProvider",
                                                    "documentFormattingProvider")), caps)  # fmt: skip
    c.notify("initialized", {})

    # ---- diagnostics, while typing
    day03 = os.path.join(AOC, "day03.ella")
    text = read(day03)
    u = uri(day03)
    c.notify("textDocument/didOpen", {"textDocument": {"uri": u, "languageId": "ella", "version": 1, "text": text}})
    d = c.diagnostics(u, 1)
    expect("day03 as it is: no diagnostics", d == [], d)
    lines = text.split("\n")
    typo = text.replace(">>> split_lines", ">>> split_line", 1)
    for v, t in ((2, typo.replace("split_line", "split_l", 1)), (3, typo.replace("split_line", "split_li", 1)), (4, typo)):
        c.notify("textDocument/didChange", {"textDocument": {"uri": u, "version": v}, "contentChanges": [{"text": t}]})
    d = c.diagnostics(u, 4)
    row = next(i for i, line in enumerate(lines) if ">>> split_lines" in line)
    col = lines[row].index("split_lines")
    want = {"start": {"line": row, "character": col}, "end": {"line": row, "character": col + len("split_line")}}
    expect("a misspelt name underlined at its line and column, as typed",
           len(d) == 1 and d[0]["range"] == want and d[0]["code"] == "unbound" and "did you mean split_lines?" in d[0]["message"],
           d)  # fmt: skip
    unclosed = text.replace("max(row, col)))", "max(row, col))", 1)
    c.notify("textDocument/didChange", {"textDocument": {"uri": u, "version": 5}, "contentChanges": [{"text": unclosed}]})
    d = c.diagnostics(u, 5)
    expect("an unclosed bracket: the reader's error", len(d) == 1 and d[0]["code"] == "syntax", d)
    c.notify("textDocument/didChange", {"textDocument": {"uri": u, "version": 6}, "contentChanges": [{"text": text}]})
    d = c.diagnostics(u, 6)
    expect("fixed: the diagnostics go", d == [], d)

    # ---- definition
    def definition(doc: str, text: str, line: int, word: str, nth: int = 0) -> Json:
        r = c.request("textDocument/definition", {"textDocument": {"uri": uri(doc)}, "position": pos(text, line, word, nth)})
        return r and (r["uri"].removeprefix("file://"), r["range"]["start"]["line"] + 1, r["range"]["start"]["character"])

    std_lines = read(STD).split("\n")
    std_def = next(i for i, line in enumerate(std_lines) if line.startswith("def split_lines(")) + 1
    r = definition(day03, text, row + 1, "split_lines")
    expect("an imported name: into std.ella, at its def's name", r == (STD, std_def, 4), (r, std_def))
    r = definition(day03, text, 1, "split_lines")
    expect("a name an import lists: into std.ella", r == (STD, std_def, 4), r)

    def line_of(prefix: str, nth: int = 0) -> int:
        return [i for i, line in enumerate(lines) if line.strip().startswith(prefix)][nth] + 1

    hash1, hash2 = line_of("def hash?("), line_of("def hash?(", 1)
    sq1 = line_of("def squares_at(")
    r = definition(day03, text, sq1 + 1, "hash?")
    expect("a local def: its own function's, not the other's", r == (day03, hash1, 8), (r, hash1, hash2))
    r = definition(day03, text, hash1 + 1, "m")
    expect("a variable: its assignment", r == (day03, line_of("m = filename"), 4), r)
    r = definition(day03, text, hash1 + 1, "row")
    expect("a parameter", r == (day03, hash1, 14), r)
    r = definition(day03, text, sq1 + 1, "gap", 1)
    expect("a lambda's parameter", r and r[1] == sq1 + 1 and r[2] == lines[sq1].index("gap =>"), r)
    rec = os.path.join(ROOT, "experiments", "94-records.ella")
    rec_text = read(rec)
    c.notify("textDocument/didOpen", {"textDocument": {"uri": uri(rec), "languageId": "ella", "version": 1, "text": rec_text}})
    c.diagnostics(uri(rec), 1)
    rec_line = next(i for i, line in enumerate(rec_text.split("\n")) if line.startswith("record ")) + 1
    r = definition(rec, rec_text, rec_line, "record")
    prelude = read(os.path.join(ROOT, "prelude.eb")).split("\n")
    expect("a prelude splice: into prelude.eb",
           r and r[0] == os.path.join(ROOT, "prelude.eb") and "record" in prelude[r[1] - 1], r)  # fmt: skip

    # ---- hover
    h = c.request("textDocument/hover", {"textDocument": {"uri": u}, "position": pos(text, row + 1, "split_lines")})
    v = h and h["contents"]["value"]
    expect("hover: std.ella's doc comment", v and "def split_lines(s: str) -> list[str]" in v
           and "without their newlines" in v and '```ella\nsplit_lines("a\\nb\\n")' in v, v)  # fmt: skip
    h = c.request("textDocument/hover", {"textDocument": {"uri": u}, "position": pos(text, sq1 + 1, "hash?")})
    v = h and h["contents"]["value"]
    expect("hover: a local def's head", v and "def hash?(row, col)" in v, v)
    h = c.request("textDocument/hover", {"textDocument": {"uri": u}, "position": pos(text, line_of("assert part1("), "part1")})
    v = h and h["contents"]["value"]
    expect("hover: an unannotated def's inferred type (118a)", v and "inferred: `part1(filename) -> int`" in v, v)
    expect("hover: what a def uses, the module's names (117)", v and "uses: " in v and "`split_lines`" in v and "`filename`" not in v, v)

    # ---- completion
    def labels(line: int, character: int) -> set[str]:
        r = c.request("textDocument/completion", {"textDocument": {"uri": u}, "position": {"line": line, "character": character}})
        return {i["label"] for i in (r["items"] if isinstance(r, dict) else r)}

    got = labels(0, len(lines[0]))
    expect("completion after an import's file: std.ella's exports, those not imported yet",
           {"filter", "split", "sort_by", "group_by"} <= got and not {"chars", "count", "part1"} & got,
           sorted(got)[:40])  # fmt: skip
    got = labels(hash1, len(lines[hash1 - 1]) - 2)
    expect("completion in a body: locals, imports, splices, the language's",
           {"m", "rows", "row", "col", "hash?", "squares_at", "part1", "split_lines", "chars", "match", "record",
            "length", "print"} <= got and "gap" not in got,
           sorted(got)[:40])  # fmt: skip

    # ---- references
    r = c.request("textDocument/references", {"textDocument": {"uri": u}, "position": pos(text, hash1, "hash?"),
                                              "context": {"includeDeclaration": True}})  # fmt: skip
    rows = sorted(x["range"]["start"]["line"] + 1 for x in r)
    part2 = line_of("def part2(")
    expect("references of a local def: its def and uses, in its function only",
           len(rows) == 5 and rows[0] == hash1 and all(x < part2 for x in rows), rows)  # fmt: skip
    r = c.request("textDocument/references", {"textDocument": {"uri": u}, "position": pos(text, row + 1, "split_lines"),
                                              "context": {"includeDeclaration": True}})  # fmt: skip
    files = {x["uri"].removeprefix("file://") for x in r}
    expect("references of an imported name: its def, and in the files that import it",
           day03 in files and os.path.join(AOC, "day01.ella") in files and STD in files, sorted(files))  # fmt: skip

    # ---- symbols
    s = c.request("textDocument/documentSymbol", {"textDocument": {"uri": u}})
    tree = [(x["name"], [y["name"] for y in x["children"]]) for x in s]
    expect("document symbols", tree == [("part1", ["hash?", "squares_at", "row_total"]),
                                        ("part2", ["hash?", "squares_at", "row_total"])], tree)  # fmt: skip

    # ---- formatting
    messy = os.path.join(ROOT, "experiments", "106", "messy.ella")
    mt = read(messy)
    c.notify("textDocument/didOpen", {"textDocument": {"uri": uri(messy), "languageId": "ella", "version": 1, "text": mt}})
    edits = c.request("textDocument/formatting", {"textDocument": {"uri": uri(messy)}, "options": {"tabSize": 4, "insertSpaces": True}})
    want_text = formatted(mt)
    expect("formatting: as ./eb fmt lays it out", len(edits) == 1 and edits[0]["newText"] == want_text and want_text != mt,
           edits and edits[0]["newText"][:300])  # fmt: skip
    c.notify("textDocument/didChange", {"textDocument": {"uri": uri(messy), "version": 2},
                                        "contentChanges": [{"text": want_text}]})  # fmt: skip
    edits = c.request("textDocument/formatting", {"textDocument": {"uri": uri(messy)}, "options": {"tabSize": 4, "insertSpaces": True}})
    expect("formatting a formatted file changes nothing", edits == [], edits)

    # ---- the budget
    spin = os.path.join(AOC, "spin.ella")  # not on disk: the editor's text only
    st = "splice spin(e):\n    def go(n): go(n + 1)\n    go(0)\nx = spin(1)\n"
    c.notify("textDocument/didOpen", {"textDocument": {"uri": uri(spin), "languageId": "ella", "version": 1, "text": st}})
    t0 = time.time()
    d = c.diagnostics(uri(spin), 1)
    took = time.time() - t0
    expect("a splice that doesn't end: stopped by the budget",
           len(d) == 1 and d[0]["code"] == "budget" and took < BUDGET / 1000 * 3 + 5, (d, took))  # fmt: skip

    # ---- generated code
    staged = os.path.join(ROOT, "experiments", "75-local-staged-functions.ella")
    stx = read(staged)
    c.notify("textDocument/didOpen", {"textDocument": {"uri": uri(staged), "languageId": "ella", "version": 1, "text": stx}})
    g = c.request("workspace/executeCommand", {"command": "ella.generatedCode", "arguments": [uri(staged), "power_at_top[3]"]})
    expect("the code a staged function generates for a key", g and "code" in g and g["code"].count("x *") == 3, g)

    # ---- the profile (116): ./eb --profile beside a file, shown at its defs
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        prog = os.path.join(tmp, "hot.ella")
        ptext = "def hot(n):\n    if n == 0: 0\n    else: 1 + hot(n - 1)\ndef cold(): string_length(\"ab\")\nprint(hot(300) + cold())\n"
        with open(prog, "w", encoding="utf-8") as f:
            f.write(ptext)
        subprocess.run([*EB, "--profile", prog], capture_output=True, check=False, env=ENV)
        c.notify("textDocument/didOpen", {"textDocument": {"uri": uri(prog), "languageId": "ella", "version": 1, "text": ptext}})
        lens = c.request("textDocument/codeLens", {"textDocument": {"uri": uri(prog)}}) or []
        titles = {ln["range"]["start"]["line"]: ln["command"]["title"] for ln in lens}
        expect("the profile at each def: hot's share the most", titles.get(0, "").startswith("hot: ") and "cold: " in titles.get(3, "")
               and float(titles[0].split(": ")[1].split("%")[0]) > float(titles[3].split(": ")[1].split("%")[0]), titles)  # fmt: skip
        edited = ptext.replace("def cold(): string_length", "def cold(): 1 + string_length")
        c.notify("textDocument/didChange", {"textDocument": {"uri": uri(prog), "version": 2}, "contentChanges": [{"text": edited}]})
        lens = c.request("textDocument/codeLens", {"textDocument": {"uri": uri(prog)}}) or []
        expect("an edited def's line: no profile shown for it", [ln["range"]["start"]["line"] for ln in lens] == [0], lens)
        # x[i] sites (120d): what each was given, in hover on its x
        sprog = os.path.join(tmp, "sites.ella")
        stext = "def at(v, i): v[i]\ndef any_at(x): x[0]\nprint(at(list->vector([1, 2]), 1), any_at(list->vector([3])), any_at(\"z\"))\n"
        with open(sprog, "w", encoding="utf-8") as f:
            f.write(stext)
        subprocess.run([*EB, "--profile", sprog], capture_output=True, check=False, env=ENV)
        c.notify("textDocument/didOpen", {"textDocument": {"uri": uri(sprog), "languageId": "ella", "version": 1, "text": stext}})
        h = c.request("textDocument/hover", {"textDocument": {"uri": uri(sprog)}, "position": {"line": 0, "character": 14}})
        v = h and h["contents"]["value"]
        expect("hover on x in x[i]: what the profile saw (120d)", v and "given a vector" in v and "compiled for vectors alone" in v, v)
        h = c.request("textDocument/hover", {"textDocument": {"uri": uri(sprog)}, "position": {"line": 1, "character": 15}})
        v = h and h["contents"]["value"]
        expect("hover on a site given two kinds: index called", v and "a vector, a string" in v and "a call of index" in v, v)
        # a parameter the check infers any, typed by its x[i]'s profile (120f): offered for v, not for x (two kinds)
        h = c.request("textDocument/hover", {"textDocument": {"uri": uri(sprog)}, "position": {"line": 0, "character": 7}})
        v = h and h["contents"]["value"]
        expect("hover on a parameter whose x[i] saw vectors: a hint (120f)", v and "profile hint: `v: vector[any]`" in v, v)
        h = c.request("textDocument/hover", {"textDocument": {"uri": uri(sprog)}, "position": {"line": 1, "character": 11}})
        v = h and h["contents"]["value"]
        expect("hover on a parameter given two kinds: no hint", v and "profile hint" not in v, v)
    # what could run while building (124a, 124b): 97 with its $lift taken off its parse, profiled; the
    # parse is suggested, with a quick fix putting the $lift back; the prints after it name the file's
    # own definitions, which a $ doesn't see, so they get no quick fix. Beside 97, for its package.
    p97 = os.path.join(ROOT, "experiments", "97-parsed-input.ella")
    staged = 'input = $lift(parse(read_file("97/day02.txt")))'
    utext = read(p97).replace(staged, 'input = parse(read_file("97/day02.txt"))')
    uprog = os.path.join(ROOT, "experiments", ".lsp-97.ella")
    try:
        with open(uprog, "w", encoding="utf-8") as f:
            f.write(utext)
        subprocess.run([*EB, "--profile", uprog], capture_output=True, check=False, env=ENV)
        c.notify("textDocument/didOpen", {"textDocument": {"uri": uri(uprog), "languageId": "ella", "version": 1, "text": utext}})
        ds = c.diagnostics(uri(uprog), 1)
        urow = utext.split("\n").index('input = parse(read_file("97/day02.txt"))')
        build = {d["range"]["start"]["line"]: d["message"] for d in ds if d.get("code") == "build-time"}
        expect("a statement that could run while building: a diagnostic on 97's parse", urow in build and "$lift(...) around it" in build[urow], ds)
        acts = c.request("textDocument/codeAction", {"textDocument": {"uri": uri(uprog)}, "context": {"diagnostics": []},
                                                     "range": {"start": {"line": urow, "character": 0}, "end": {"line": urow, "character": 0}}}) or []
        edits = [e["newText"] for a in acts for e in a["edit"]["changes"][uri(uprog)]]
        expect("its quick fix: the $lift written by hand", edits == [staged], acts)
        prow = utext.split("\n").index('print("part 1:", sum(map(spread, input)))')
        acts = c.request("textDocument/codeAction", {"textDocument": {"uri": uri(uprog)}, "context": {"diagnostics": []},
                                                     "range": {"start": {"line": prow, "character": 0}, "end": {"line": prow, "character": 0}}}) or []
        expect("a statement naming the file's own defs: said, no quick fix", acts == [] and "spread" in build.get(prow, ""), (acts, build))
    finally:
        for made in (uprog, os.path.join(ROOT, "experiments", ".eb-cache", "profile", ".lsp-97.ella.json")):
            if os.path.exists(made):
                os.remove(made)
    c.close()
    return out


def formatted(text: str) -> str:
    """./eb fmt's layout of text."""
    import tempfile

    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "messy.ella")
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)
        subprocess.run([*EB, "fmt", p], capture_output=True, check=False, env=ENV)
        return read(p)


def missing() -> str | None:
    """What the server needs and doesn't have, or None."""
    try:
        subprocess.run(["node", "--version"], capture_output=True, check=True)
    except (OSError, subprocess.CalledProcessError):
        return "node"
    for p, how in ((os.path.join(EXT, "node_modules", "web-tree-sitter"), "npm install"),
                   (os.path.join(EXT, "tree-sitter-ella.wasm"), "npm run build")):  # fmt: skip
        if not os.path.exists(p):
            return f"{os.path.relpath(p, ROOT)} ({how} in tools/vscode-ella)"
    return None


def main(argv: list[str]) -> int:
    if "--session" in argv:
        print(json.dumps(session()))
        return 0
    need = missing()
    if need:
        print(f"the language server can't run: no {need}")
        return 1
    also = [os.path.relpath(SERVER, ROOT), "tools/vscode-ella/package-lock.json"]
    digest = hashlib.sha256(b"lsp").hexdigest()[:16]

    def job() -> Json:
        r = memo.run([sys.executable, os.path.abspath(__file__), "--session"], capture_output=True, text=True,
                     cwd=ROOT, check=False, env=ENV, timeout=1200)  # fmt: skip
        if r.returncode:
            sys.exit(f"the session failed:\n{r.stdout[-3000:]}{r.stderr[-3000:]}")
        return json.loads(r.stdout.strip().split("\n")[-1])

    results = memo.memo(["lsp", digest], job, also)
    bad = [r for r in results if not r[1]]
    for what, ok, seen in results:
        if not ok or "-v" in argv:
            print(("ok   " if ok else "FAIL ") + what + ("" if ok else f"\n     saw: {seen}"))
    print(f"{len(results) - len(bad)}/{len(results)} of what an editor shows, as it should be")
    print(memo.summary())
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
