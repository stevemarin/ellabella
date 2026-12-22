"""Research for 124: what of a file could run while it is built.

    python3 tests/bta.py [--profile] [--write] [FILE ...]

A binding-time analysis over a whole .ella file, written as a scan of its
text, to measure what one would find. Each top-level def is pure if its body
names no effect (builtins.eb's, but read_file, which stage -1 has for the
package's files) and every def it names is pure (a fixpoint; a function it
is given is taken to be pure). A top-level statement is static if every name
in it is a pure def, a static value, a parameter-free std function, or a
literal: `x = e`, `print(...)` and `assert ...` count, if they name no
effect but print's own; a statement whose value is dropped (a warm-up, a
loop) doesn't, since running it early would save nothing. What was staged by hand is
counted beside: `$(`, `$name`, `def f[`, `import static`. --profile runs each
file with ./eb --profile and adds the steps of the defs the static
statements call, which running them while building would save. Without
FILE: experiments/*.ella and examples/**/*.ella. --write puts the table
between tests/bench/bta.md's markers.
"""

import argparse
import json
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_?!]*(?:->[A-Za-z_][A-Za-z0-9_?!]*)?")
STRING = re.compile(r'"(?:[^"\\]|\\.)*"')
COMMENT = re.compile(r"#.*$")
KEYWORDS = {
    "if", "elif", "else", "and", "or", "not", "for", "in", "while", "fn", "def", "return",
    "true", "false", "nil", "match", "case", "it", "import", "export", "assert", "var",
}


def library() -> set[str]:
    """The names a file has without importing them: builtins.eb's, and std.ella's exports."""
    words = set(re.findall(r"[A-Za-z_][\w?!>-]*", (ROOT / "builtins.eb").read_text()))
    for ln in (ROOT / "lib" / "std.ella").read_text().split("\n"):
        if ln.startswith("export"):
            words |= set(ln.split()[1:])
    return {w.replace("-", "_") for w in words} | words


def effects() -> set[str]:
    text = (ROOT / "builtins.eb").read_text()
    m = re.search(r"\(effects(.*?)\)", text, re.DOTALL)
    if not m:
        sys.exit("builtins.eb: no (effects ...)")
    names = {n for n in m.group(1).split() if not n.startswith(";")}
    return {n.replace("-", "_") for n in names} | names


@dataclass
class Unit:
    """A top-level def or statement: its first line, and its text."""

    line: int
    head: str
    text: str
    name: str = ""
    params: set[str] = field(default_factory=set)


def units(src: str) -> list[Unit]:
    out: list[Unit] = []
    lines = src.split("\n")
    i = 0
    while i < len(lines):
        raw = lines[i]
        if not raw.strip() or raw.startswith("#") or raw[0] in " \t":
            i += 1
            continue
        j = i + 1
        while j < len(lines) and (not lines[j].strip() or lines[j][0] in " \t" or lines[j].lstrip().startswith(">>>")):
            j += 1
        text = "\n".join(COMMENT.sub("", STRING.sub('""', ln)) for ln in lines[i:j])
        u = Unit(i + 1, raw.split("(")[0].split()[0] if raw.split() else "", text)
        m = re.match(r"(?:@\S+\s+)*def\s+([A-Za-z_][\w?!]*)\s*([\[(])([^)\]]*)", raw)
        if m:
            u.head, u.name = "def", m.group(1)
            u.params = set(NAME.findall(m.group(3)))
            if m.group(2) == "[":
                u.head = "staged"
        elif re.match(r"[A-Za-z_][\w?!]*\s*=[^=]", raw):
            u.head, u.name = "value", raw.split("=")[0].strip()
        out.append(u)
        i = j
    return out


def names_in(text: str) -> set[str]:
    return {n for n in NAME.findall(text) if n not in KEYWORDS}


def balanced(text: str, i: int) -> str:
    """The bracketed text starting at text[i], an opening ( or [."""
    close = {"(": ")", "[": "]"}[text[i]]
    depth = 0
    for j in range(i, len(text)):
        if text[j] in "([":
            depth += 1
        elif text[j] in ")]":
            depth -= 1
            if depth == 0:
                return text[i + 1 : j]
    return text[i + 1 :] if close else ""


def hand_sites(us: list[Unit]) -> list[tuple[int, str, str]]:
    """What was staged by hand: (line, kind, the expression known then); kind "build" for $(e) and
    import static, which run while the file is built, "key" for f[k]'s k, which runs when f[k] is called."""
    out: list[tuple[int, str, str]] = []
    staged = {u.name for u in us if u.head == "staged"}
    for u in us:
        if u.text.startswith("import static"):
            out.append((u.line, "build", '""'))
            continue
        # a $ in a top-level statement with no bracket runs while building (97); one in a
        # bracket, or in a def or splice's body, is an escape, code made when that runs
        top = u.head not in ("def", "staged") and not u.text.startswith("splice") and "`" not in u.text
        for m in re.finditer(r"\$\(", u.text) if top else ():
            out.append((u.line, "build", balanced(u.text, m.end() - 1)))
        for m in re.finditer(r"\$([A-Za-z_][\w?!]*)(\()?", u.text) if top else ():
            e = m.group(1) + "(" + balanced(u.text, m.end() - 1) + ")" if m.group(2) else m.group(1)
            out.append((u.line, "build", e))
        for f in staged:
            for m in re.finditer(re.escape(f) + r"\[", u.text):
                if u.head == "staged" and u.name == f and m.start() < u.text.find(":"):
                    continue
                out.append((u.line, "key", balanced(u.text, m.end() - 1)))
    return out


@dataclass
class Report:
    file: str
    statements: int = 0
    static: int = 0
    static_lines: list[int] = field(default_factory=list)
    hand: int = 0
    hand_found: int = 0
    keys: int = 0
    keys_found: int = 0
    calls: set[str] = field(default_factory=set)
    steps: int = 0


def analyse(path: Path, effs: set[str], lib: set[str]) -> Report:
    src = path.read_text()
    us = units(src)
    imported = set()
    for u in us:
        if u.text.startswith("import"):
            imported |= names_in(u.text.split('""', 1)[-1])
    defs = {u.name: u for u in us if u.head in ("def", "staged")}
    pure = {n: True for n in defs}
    changed = True
    while changed:
        changed = False
        for n, u in defs.items():
            if not pure[n]:
                continue
            ns = names_in(u.text.split(":", 1)[-1]) - u.params
            if (ns & effs) - {"read_file"} or any(m in defs and not pure[m] for m in ns):
                pure[n] = False
                changed = True
    static_values: set[str] = set()
    r = Report(str(path.relative_to(ROOT)))

    def static(text: str, known: set[str]) -> bool:
        """Is every name in text known while building?"""
        ns = names_in(text) - {"print", "assert"}
        ns -= set(re.findall(r"([A-Za-z_][\w?!]*)\s*=>", text))
        ns -= {x.strip() for f in re.findall(r"fn\(([^)]*)\)", text) for x in f.split(",")}
        return all(
            n in known or (n in defs and pure[n]) or n in static_values
            or ((n in imported or n in lib) and n not in effs)
            or n == "read_file" for n in ns
        )

    for u in us:
        if u.head in ("def", "staged") or u.text.startswith(("import", "export", "splice", "record", "variant", "@")):
            continue
        r.statements += 1
        if u.head != "value" and not u.text.startswith(("print", "assert")):
            continue  # a warm-up or a loop: its value is dropped, so running it early saves nothing
        body = u.text.split("=", 1)[1] if u.head == "value" else u.text
        ns = names_in(body)
        if static(body, set()) and not (ns & effs - {"read_file", "print"}):
            r.static += 1
            r.static_lines.append(u.line)
            r.calls |= {n for n in ns if n in defs}
            if u.head == "value":
                static_values.add(u.name)
    # --profile counts a def's steps, not a call's: credit only a def no statement that isn't static names
    # (or that a def such a statement reaches calls)
    dynamic = set().union(*(names_in(u.text) for u in us if u.head not in ("def", "staged") and u.line not in r.static_lines))
    todo = list(dynamic & defs.keys())
    while todo:
        for m in names_in(defs[todo.pop()].text) & defs.keys() - dynamic:
            dynamic.add(m)
            todo.append(m)
    r.calls -= dynamic
    staged_params = {u.name: u.params for u in us if u.head == "staged"}
    for line, kind, e in hand_sites(us):
        enclosing = [u for u in us if u.line <= line and u.head == "staged"]
        known = staged_params.get(enclosing[-1].name, set()) if enclosing else set()
        if kind == "build":
            r.hand += 1
            r.hand_found += static(e, known)
        else:
            r.keys += 1
            r.keys_found += static(e, known)
    return r


def profile(path: Path, r: Report) -> None:
    """Steps the defs r's static statements call took, from --profile (116)."""
    out = path.parent / ".eb-cache" / "profile" / (path.name + ".json")
    subprocess.run([str(ROOT / "eb"), "--profile", path.name], cwd=path.parent, capture_output=True, check=False)
    if not out.exists():
        return
    data = json.loads(out.read_text())
    for d in data.get("defs", []):
        if d.get("name") in r.calls:
            r.steps += int(d.get("steps", 0))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--profile", action="store_true")
    ap.add_argument("--write", action="store_true")
    ap.add_argument("files", nargs="*")
    a = ap.parse_args()
    files = [Path(f).resolve() for f in a.files] or sorted((ROOT / "experiments").glob("*.ella")) + sorted(
        (ROOT / "examples").rglob("*.ella")
    )
    effs = effects()
    lib = library() - effs
    rows = []
    for f in files:
        r = analyse(f, effs, lib)
        if a.profile and r.static:
            profile(f, r)
        rows.append(r)
    head = "| file | statements | static | `$` by hand | found | `f[k]` keys | static | steps saved |"
    lines = [head, "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
    keys = ("statements", "static", "hand", "hand_found", "keys", "keys_found", "steps")
    for r in rows:
        if r.statements or r.hand or r.keys:
            cells = " | ".join(str(getattr(r, k) or "") for k in keys)
            lines.append(f"| {r.file} | {cells} |")
    t = " | ".join(str(sum(getattr(r, k) for r in rows)) for k in keys)
    lines.append(f"| all {len(rows)} | {t} |")
    text = "\n".join(lines)
    print(text)
    if a.write:  # between bta.md's markers; the notes around them were written by hand
        out = ROOT / "tests" / "bench" / "bta.md"
        start, end = "<!-- bta.py: start -->", "<!-- bta.py: end -->"
        old = out.read_text()
        before, after = old.split(start)[0], old.split(end)[1]
        out.write_text(f"{before}{start}\n\n{text}\n\n{end}{after}")


if __name__ == "__main__":
    main()
