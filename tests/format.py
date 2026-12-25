#!/usr/bin/env python3
"""106: ./eb fmt (lib/formatter.eb) on every .ella file in the repository
(experiments, examples, lib), formatting copies of them. For each file:

  formatted   if lib/surface.eb reads it, ./eb fmt formats it; if not, it
              is left as it was, and the error is the reader's
  same forms  the formatted file reads to the same forms as the original,
              positions aside (read here by surface.eb, run by a driver,
              not by the formatter's own check)
  comments    tree-sitter-ella (105) finds the same comments in both, in
              order
  parses      tree-sitter-ella parses the formatted file with no ERROR
  idempotent  ./eb fmt --check on the formatted copies names none of them

  python3 tests/format.py [-v] [FILE ...]
"""

import hashlib
import os
import re
import shutil
import sys
import tempfile

import memo
from golden import EB, ENV, ROOT
from grammar import LATER, language, sources
from tree_sitter import Node, Parser

DRIVER = r"""
(load "{root}/lib/surface.eb")
(def (fmt-bare d)
  (cond ((and (pair? d) (or (eq? (car d) '%at) (eq? (car d) '%stmt)) (pair? (cdr d))) (cons (car d) (fmt-bare (cddr d))))
        ((pair? d) (cons (fmt-bare (car d)) (fmt-bare (cdr d))))
        (else d)))
(def (fmt-renumbered d m)          ; %d12, a top-level pattern's name from its line: numbered in order
  (cond ((and (sym? d) (> (string-length (symbol->string d)) 1) (= (string-ref (symbol->string d) 0) 37) (= (string-ref (symbol->string d) 1) 100))
         (if (map-has? m d) (map-get m d)
             (let x (string->symbol (string-append "%d#" (show (map-size m)))) (do (map-set! m d x) x))))
        ((pair? d) (let a (fmt-renumbered (car d) m) (cons a (fmt-renumbered (cdr d) m))))
        (else d)))
(def (fmt-forms p) (fmt-renumbered (fmt-bare (surface-read (read-file p))) (transient empty-map)))
(map (fn (pair)
       (let* ((a (try (fn () (fmt-forms (car pair))))) (b (try (fn () (fmt-forms (cadr pair))))))
         (print (string-append "== " (car pair) " "
                               (cond ((not (car a)) "unread") ((not (car b)) "formatted-unread")
                                     ((equal? (cdr a) (cdr b)) "same") (else "differ"))))))
     (list {pairs}))
"""


def copy_name(rel: str) -> str:
    return rel.replace("/", "__")


def formatting(paths: list[str]) -> dict[str, object]:
    """./eb fmt on copies of paths, then --check on them, then the driver
    on each original and its copy: {"texts", "errors", "check", "forms"}."""
    digest = hashlib.sha256("\n".join(paths).encode()).hexdigest()[:16]

    def job() -> dict[str, object]:
        with tempfile.TemporaryDirectory() as d:
            copies = {}
            for p in paths:
                copies[p] = os.path.join(d, copy_name(p))
                shutil.copyfile(os.path.join(ROOT, p), copies[p])
            r = memo.run([*EB, "fmt", *copies.values()], capture_output=True, text=True, cwd=ROOT, check=False, env=ENV)
            errors = {}
            for line in r.stdout.splitlines():
                m = re.match(r"!! (\S+?\.ella)(.*)", line)
                rel = next((p for p, c in copies.items() if m and c == m[1]), None)
                if rel is None:
                    sys.exit(f"./eb fmt printed what isn't a file's error:\n{r.stdout[-3000:]}{r.stderr[-3000:]}")
                assert m is not None
                errors[rel] = m[2]
            texts = {}
            for p, c in copies.items():
                with open(c, encoding="utf-8") as f:
                    texts[p] = f.read()
            read = [p for p in paths if p not in errors]
            again = memo.run([*EB, "fmt", "--check", *(copies[p] for p in read)], capture_output=True, text=True,
                             cwd=ROOT, check=False, env=ENV)  # fmt: skip
            check = [next((p for p in read if copies[p] == line), line) for line in again.stdout.splitlines()]
            driver = os.path.join(d, "driver.msp")
            pairs = " ".join(f'(list "{os.path.join(ROOT, p)}" "{copies[p]}")' for p in read)
            with open(driver, "w") as f:
                f.write(DRIVER.replace("{root}", ROOT).replace("{pairs}", pairs))
            fr = memo.run([*EB, driver], capture_output=True, text=True, cwd=ROOT, check=False, env=ENV)
            if fr.returncode or not fr.stdout.startswith("== "):
                sys.exit(f"the forms' driver failed:\n{fr.stdout[-3000:]}{fr.stderr[-3000:]}")
            forms = {}
            for line in fr.stdout.splitlines():
                path, verdict = line[3:].rsplit(" ", 1)
                forms[os.path.relpath(path, ROOT)] = verdict
        return {"texts": texts, "errors": errors, "check": check, "forms": forms}

    return memo.memo(["format", digest], job)


def comments(n: Node) -> list[str]:
    if n.type == "comment":
        return [(n.text or b"").decode("utf-8").rstrip()]
    return [c for k in n.children for c in comments(k)]


def broken(n: Node) -> bool:
    return n.type == "ERROR" or n.is_missing or any(broken(c) for c in n.children)


def main(argv: list[str]) -> int:
    args = [a for a in argv[1:] if not a.startswith("-")]
    paths = sources()
    if args:
        paths = [p for p in paths if p in args or any(p.endswith(a) for a in args)]
    out = formatting(paths)
    texts: dict[str, str] = out["texts"]  # type: ignore[assignment]
    errors: dict[str, str] = out["errors"]  # type: ignore[assignment]
    check: list[str] = out["check"]  # type: ignore[assignment]
    forms: dict[str, str] = out["forms"]  # type: ignore[assignment]
    parser = Parser(language())
    bad: list[str] = []
    changed = 0
    for p in paths:
        with open(os.path.join(ROOT, p), encoding="utf-8") as f:
            original = f.read()
        if p in errors:
            if not re.match(r":\d+:\d+: ", errors[p]):
                bad.append(f"{p}: not formatted, and not for the reader's error:{errors[p]}")
            elif texts[p] != original:
                bad.append(f"{p}: the reader rejects it, and it was changed")
            continue
        changed += texts[p] != original
        if forms.get(p) != "same":
            bad.append(f"{p}: the formatted file's forms: {forms.get(p, 'not read')}")
        before = parser.parse(original.encode())
        after = parser.parse(texts[p].encode())
        if comments(before.root_node) != comments(after.root_node):
            bad.append(f"{p}: the formatted file's comments aren't the original's")
        if broken(after.root_node) and p not in LATER:
            bad.append(f"{p}: tree-sitter-ella finds an ERROR in the formatted file")
        if p in check:
            bad.append(f"{p}: formatting it again changes it")
        if "-v" in argv:
            long = sum(len(line) > 120 for line in texts[p].split("\n"))
            print(p, "changed" if texts[p] != original else "unchanged", f"({long} lines past 120)" if long else "")
    for line in bad:
        print(line)
    files = {line.split(":")[0] for line in bad}
    print(f"{len(paths) - len(files)}/{len(paths)} .ella files formatted as they should be ({len(errors)} the reader "
          f"rejects, {changed} changed by formatting)")  # fmt: skip
    print(memo.summary())
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
