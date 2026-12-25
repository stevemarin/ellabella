#!/usr/bin/env python3
"""The language reference (102), kept true: docs/reference.md's examples
run, and it describes every construct the experiments use.

Examples. Every ```python block (a .ella program) and ```scheme block (a
.msp program) in the reference is a whole program. Each is run by ./eb, as
example.ella or example.msp in a directory of its own under
build/reference/ (with lib/ linked there, so `import "lib/std.ella"` reads
the repository's), and what it prints, stdout then stderr, must be the
```text block that follows it, with the directory's path left out. Every
example has one; an empty block says it prints nothing.

Coverage. The native readers (lib/read.eb and lib/surface.eb) read every
experiment and module in experiments/, and every symbol at the head of a
list is noted. Of those, the constructs are Core's keywords (lib/code.eb's
`keywords`, and `load`), the splices the prelude and lib/std.ella define,
and the forms and names the surface reader makes (its `'%...` symbols),
with `var`, `in` and `splice-args`. Each construct used must be in the
reference's index (its last section, `name` in a table row). And every
operation the language gives a program, builtins.eb's effects and prims and
the functions base.eb and the prelude define, must be named in the
reference, in either spelling (`vector-ref` or `vector_ref`).

  python3 tests/reference.py            check
  python3 tests/reference.py --update   write each example's output into the reference
"""

import hashlib
import os
import re
import sys

import memo
from golden import EB, ENV, ROOT

DOC = os.path.join(ROOT, "docs", "reference.md")
WORK = os.path.join(ROOT, "build", "reference")
FENCE = re.compile(r"^```(\w*)\s*$")
LANGS = {"python": "example.ella", "scheme": "example.msp"}


def blocks(text: str) -> list[tuple[str, int, int, str]]:
    """The fenced blocks of text: (lang, first line, last line, body),
    lines counted from 0, the fences included."""
    lines, out, i = text.split("\n"), [], 0
    while i < len(lines):
        m = FENCE.match(lines[i])
        if m:
            j = i + 1
            while j < len(lines) and lines[j] != "```":
                j += 1
            out.append((m[1], i, j, "\n".join(lines[i + 1 : j])))
            i = j
        i += 1
    return out


Example = tuple[int, str, str, tuple[int, int] | None, str | None]


def examples(text: str) -> list[Example]:
    """-> (line, file name, source, the output block's lines, its text)
    for each example; the output None if the next block isn't one."""
    bs, lines = blocks(text), text.split("\n")
    out: list[Example] = []
    for k, (lang, start, end, body) in enumerate(bs):
        if lang not in LANGS:
            continue
        nxt = bs[k + 1] if k + 1 < len(bs) else None
        between = lines[end + 1 : nxt[1]] if nxt else ["x"]
        if nxt and nxt[0] == "text" and all(not ln.strip() for ln in between):
            out.append((start + 1, LANGS[lang], body, (nxt[1], nxt[2]), nxt[3]))
        else:
            out.append((start + 1, LANGS[lang], body, None, None))
    return out


def key(name: str, source: str) -> list[str]:
    return ["reference", hashlib.sha256((name + "\0" + source).encode()).hexdigest()[:16]]


def run(name: str, source: str) -> str:
    """What the example prints, its directory's path left out."""
    d = os.path.join(WORK, key(name, source)[1])

    def job() -> str:
        os.makedirs(d, exist_ok=True)
        if not os.path.lexists(os.path.join(d, "lib")):
            os.symlink(os.path.join(ROOT, "lib"), os.path.join(d, "lib"))
        with open(os.path.join(d, name), "w") as f:
            f.write(source + "\n")
        r = memo.run([*EB, name], capture_output=True, text=True, cwd=d, timeout=600, check=False, env=ENV)
        return str(r.stdout + r.stderr).replace(d + "/", "").replace(d, ".")

    out: str = memo.memo(key(name, source), job)
    return out


# ------------------------------------------------------------------ coverage
DRIVER = """(import "{root}/lib/read.eb")
(import "{root}/lib/surface.eb")
(def (walk x)
  (cond ((form? x) (walk (vector->list (form-items x))))
        ((and (pair? x) (eq? (car x) '%at)) (walk (cdr (cdr x))))
        ((and (pair? x) (eq? (car x) '%stmt)) (walk (cdr (cdr x))))
        ((pair? x) (do (if (sym? (car x)) (print (car x)) (walk (car x))) (map walk (cdr x)) nil))
        (else nil)))
(def (ella? p) (let n (string-length p) (and (> n 5) (equal? (substring p (- n 5) n) ".ella"))))
(map (fn (p) (let src (read-file (string-append "{root}/" p))
               (let r (if (ella? p) (try (fn () (surface-read src))) (cons #t (read-forms src p)))
                 (if (car r) (map walk (cdr r)) nil))))
     (list {files}))
"""


def sources() -> list[str]:
    """The experiments and their modules, relative to the repository."""
    out = []
    for d, _, fs in os.walk(os.path.join(ROOT, "experiments")):
        if "/build" in d.removeprefix(ROOT) or d.removeprefix(ROOT).startswith(
            ("/experiments/104", "/experiments/147", "/experiments/148", "/experiments/151", "/experiments/153")
        ):
            continue  # their files are errors, many of them the reader's
        out += [os.path.relpath(os.path.join(d, f), ROOT) for f in fs if f.endswith((".msp", ".ella", ".eb"))]
    return sorted(out)


def heads() -> set[str]:
    """Every symbol at the head of a list in the experiments, as read."""
    files = sources()
    text = DRIVER.format(root=ROOT, files=" ".join('"' + p + '"' for p in files))
    digest = hashlib.sha256(text.encode()).hexdigest()[:16]

    def job() -> str:
        os.makedirs(WORK, exist_ok=True)
        path = os.path.join(WORK, "heads.msp")
        with open(path, "w") as f:
            f.write(text)
        r = memo.run([*EB, path], capture_output=True, text=True, cwd=ROOT, timeout=600, check=False, env=ENV)
        if r.returncode:
            sys.exit(f"reading the experiments failed:\n{r.stdout[-3000:]}{r.stderr[-3000:]}")
        return " ".join(sorted(set(r.stdout.split())))

    return set(memo.memo(["reference", "heads", digest], job, files).split())


def source(rel: str) -> str:
    with open(os.path.join(ROOT, rel)) as f:
        return f.read()


def constructs() -> set[str]:
    """The names that are the language's forms."""
    kw = re.search(r"\(def keywords '\(([^)]*)\)", source("lib/code.eb"))
    assert kw, "lib/code.eb's keywords"
    names = set(kw[1].split()) | {"load", "var", "in", "splice-args"}
    names |= set(re.findall(r"^\(def~ \(?([^ ()]+)", source("prelude.eb"), re.MULTILINE))
    names |= {n.replace("_", "-") for n in re.findall(r"^splice (\w[\w?!]*)", source("lib/std.ella"), re.MULTILINE)}
    names |= set(re.findall(r"'(%[a-z0-9=-]+)", source("lib/surface.eb")))
    return names


def operations() -> set[str]:
    """What the language gives a program: effects, primitives, base.eb's and
    the prelude's functions."""
    b = source("builtins.eb")
    names: set[str] = set()
    for group in ("effects", "prims"):
        m = re.search(r"^\(" + group + r"\b(.*?)\)\n", b, re.DOTALL | re.MULTILINE)
        assert m, f"builtins.eb's {group}"
        names |= set(re.sub(r";[^\n]*", "", m[1]).split())
    for rel in ("base.eb", "prelude.eb"):
        names |= set(re.findall(r"^\(def \(?([^ ()]+)", source(rel), re.MULTILINE))
    return names


def named(text: str) -> set[str]:
    """The names in backticks in text, a surface spelling as eb's too."""
    out = set()
    for code in re.findall(r"`([^`\n]+)`", text):
        for w in re.findall(r"[%A-Za-z_*+/<>=!?~-][\w%*+/<>=!?~.>-]*", code):
            out |= {w, w.replace("_", "-") if len(w) > 1 else w}
    return out


def index(text: str) -> set[str]:
    """The names in the index: the last section's table rows' first cells."""
    last = text[text.rindex("\n## ") :]
    return {n for row in re.findall(r"^\| ([^|]+)\|", last, re.MULTILINE) for n in re.findall(r"`([^`]+)`", row)}


def main(argv: list[str]) -> int:
    with open(DOC) as f:
        text = f.read()
    exs = examples(text)
    results = memo.pmap(lambda e: run(e[1], e[2]), exs, lambda e: key(e[1], e[2]), first=True)
    failed = 0
    if "--update" in argv:
        lines = text.split("\n")
        for (line, _, _, span, _), got in reversed(list(zip(exs, results))):
            body = got.rstrip("\n").split("\n") if got.strip() else []
            if span:
                lines[span[0] + 1 : span[1]] = body
            else:
                end = next(i for i in range(line, len(lines)) if lines[i] == "```")
                lines[end + 1 : end + 1] = ["", "```text", *body, "```"]
        with open(DOC, "w") as f:
            f.write("\n".join(lines))
        print(f"wrote the output of {len(exs)} examples")
        return 0
    for (line, _, _, span, want), got in zip(exs, results):
        if want is None:
            failed += 1
            print(f"FAIL docs/reference.md:{line}: the example has no ```text block after it")
        elif got.rstrip("\n") != want.rstrip("\n"):
            failed += 1
            print(f"FAIL docs/reference.md:{line}: the example prints\n{got}  where the reference says\n{want}")
    used = heads() & constructs()
    missing = sorted(used - index(text))
    if missing:
        failed += 1
        print(f"FAIL constructs the experiments use, not in the reference's index: {' '.join(missing)}")
    unnamed = sorted(operations() - named(text))
    if unnamed:
        failed += 1
        print(f"FAIL operations the reference doesn't name: {' '.join(unnamed)}")
    ok = sum(1 for (_, _, _, _, w), g in zip(exs, results) if w is not None and g.rstrip("\n") == w.rstrip("\n"))
    print(f"{ok}/{len(exs)} examples print what the reference says; {len(used) - len(missing)}/{len(used)} constructs"
          f" the experiments use are in its index; {len(operations()) - len(unnamed)}/{len(operations())}"
          " operations named")
    print(memo.summary())
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
