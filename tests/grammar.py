#!/usr/bin/env python3
"""105: tree-sitter-ella (tools/tree-sitter-ella) against the reader. Every
.ella file in the repository (experiments, examples, lib) is parsed with the
grammar, and read by lib/surface.eb as far as its groups (the lines and
blocks, before the file's forms are rewritten): a file the reader reads
must parse with no ERROR or MISSING node, and one it rejects must have one.
For each file read, the two must agree on

  statements  each line of the file and of every block, at the position of
              the form the reader makes of it (a + b is at its +, a call at
              its start, a name or a literal at none);
  blocks      where each starts, and in which statement;
  operators   each operator's position, and the operator it is an operand
              of: the precedence table.

The grammar is built from its generated C (src/parser.c, src/scanner.c)
with cc; after a change to grammar.js, regenerate it in
tools/tree-sitter-ella (npx tree-sitter generate).

  python3 tests/grammar.py [-v] [FILE ...]
"""

import ctypes
import glob
import hashlib
import os
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass, field

import memo
from golden import EB, ENV, ROOT
from tree_sitter import Language, Node, Parser

GRAMMAR = os.path.join(ROOT, "tools", "tree-sitter-ella")
SRC = [os.path.join(GRAMMAR, "src", f) for f in ("parser.c", "scanner.c")]
BUILD = os.path.join(ROOT, "build", "grammar")

Pos = tuple[int, int]  # (line, column), both from 1, the column in characters, as surface.eb's


def sources() -> list[str]:
    """Every .ella file in the repository, relative to it."""
    found = glob.glob(os.path.join(ROOT, "**", "*.ella"), recursive=True)
    keep = ("experiments/", "examples/", "lib/")
    return sorted(r for p in found if (r := os.path.relpath(p, ROOT)).startswith(keep) and "/build/" not in r)


# ------------------------------------------------------------------ the grammar
def language() -> Language:
    """The grammar, built with cc into build/grammar/ (once for each
    content of its C)."""
    h = hashlib.sha256()
    for p in [*SRC, os.path.join(GRAMMAR, "src", "tree_sitter", "parser.h")]:
        with open(p, "rb") as f:
            h.update(f.read())
    so = os.path.join(BUILD, f"ella-{h.hexdigest()[:16]}.so")
    if not os.path.exists(so):
        os.makedirs(BUILD, exist_ok=True)
        tmp = so + f".{os.getpid()}"
        cmd = ["cc", "-shared", "-fPIC", "-O2", "-std=c11", "-I", os.path.join(GRAMMAR, "src"), *SRC, "-o", tmp]
        r = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if r.returncode:
            sys.exit(f"building the grammar failed:\n{r.stderr}")
        os.replace(tmp, so)
    lib = ctypes.cdll.LoadLibrary(so)
    lib.tree_sitter_ella.restype = ctypes.c_void_p
    capsule_new = ctypes.pythonapi.PyCapsule_New
    capsule_new.restype = ctypes.py_object
    capsule_new.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_void_p]
    return Language(capsule_new(lib.tree_sitter_ella(), b"tree_sitter.Language", None))


@dataclass
class Reading:
    """What one side makes of a file: its problems, or its structure."""

    errors: list[str] = field(default_factory=list)
    statements: list[tuple[Pos | None, Pos | None]] = field(default_factory=list)  # (block's start, statement's)
    blocks: list[tuple[Pos | None, Pos]] = field(default_factory=list)  # (statement's position, block's start)
    operators: list[tuple[Pos, Pos | None]] = field(default_factory=list)  # (position, its parent operator's)


class Text:
    """A file's text, for turning tree-sitter's byte columns into the reader's."""

    def __init__(self, data: bytes) -> None:
        self.lines = data.split(b"\n")

    def pos(self, point: tuple[int, int]) -> Pos:
        row, col = point
        return row + 1, len(self.lines[row][:col].decode("utf-8", "replace")) + 1


ATOMS = {"identifier", "number", "string", "boolean", "nil", "it", "operator_section"}
STATEMENTS = {"statement", "assignment", "var_declaration", "typed_binding", "guarded_clause", "return_statement", "else_clause",
              "decorated"}  # fmt: skip


def folded(n: Node) -> bool:
    """-3, -(3): a number, which the reader makes no form for."""
    while n.type == "parenthesized_expression":
        n = n.named_children[0]
    if n.type == "number":
        return True
    return n.type == "unary_expression" and child(n, "operator").text == b"-" and folded(child(n, "operand"))


def child(n: Node, name: str) -> Node:
    c = n.child_by_field_name(name)
    assert c is not None, (n, name)
    return c


def operator_token(n: Node) -> Node | None:
    """The token an operator's form is at, or None if n isn't an operator."""
    t = n.type
    if t == "binary_expression":  # a | b is a type's union, a form at a, not an operator's (118a)
        op = child(n, "operator")
        if op.text == b"by":  # a..b by c is one form, at its .. (139c)
            left = child(n, "left")
            if left.type == "binary_expression":
                return child(left, "operator")
            return None if n.parent is not None and n.parent.type == "open_range" else op  # a[..7 by 2], at its .. (151b)
        p = n.parent
        if p is not None and p.type == "binary_expression" and child(p, "operator").text == b"by" and child(p, "left") == n:
            return None
        return None if op.text == b"|" else op
    if t == "open_range":
        return n.child_by_field_name("operator")
    if t == "unary_expression":
        return None if folded(n) else n
    if t in ("not_expression", "escape", "code"):
        return n
    if t == "with_expression":
        return next(c for c in n.children if c.type == "with")
    if t == "pipeline":  # a pipeline is one form, at its start
        p = n.parent
        return None if p is not None and p.type == "pipeline" and p.child_by_field_name("input") == n else n
    return None


COMPARE = {"==", "!=", "<", "<=", ">", ">="}


def chained(n: Node) -> list[Node]:
    """The comparisons of a < b < c, the first first; none for any other node."""
    if n.type != "binary_expression" or child(n, "operator").type not in COMPARE:
        return []
    return [*chained(child(n, "left")), n]


def form_pos(n: Node, text: Text) -> Pos | None:
    """Where the reader's form for an expression or statement is, or None
    for an atom."""
    while n.type == "parenthesized_expression":
        n = n.named_children[0]
    if n.type == "identifier" and n.text in (b"break", b"continue") and n.parent and n.parent.type != "call":
        return text.pos(n.start_point)  # a line of its own (156)
    if n.type in ATOMS or folded(n):
        return None
    if n.type == "fstring" and not any(c.type == "hole" for c in n.named_children):  # f"a", a string
        return None
    op = operator_token(n)
    return text.pos((op or n).start_point)


TYPE_SHAPED = {"identifier", "number", "nil", "boolean", "index", "list", "function_type"}


def type_shaped(n: Node) -> bool:
    """What the reader reads as a type in a parameter (its type-shaped?): a | b is a union (118a)."""
    return n.type in TYPE_SHAPED or (n.type == "binary_expression" and child(n, "operator").type in (".", "|"))


def type_nodes(n: Node) -> list[Node]:
    """n's children that the reader makes data of, not forms: a typed def's
    or fn's types (its parameters', its result), a typed binding's type."""
    if n.type == "typed_binding":
        return [child(n, "type")]
    params: list[Node] = []
    if n.type == "function":
        params = [child(n, "parameters")]
    elif n.type == "statement":
        head, args = n.child_by_field_name("head"), n.children_by_field_name("argument")
        if head is None or head.type != "identifier" or head.text != b"def" or not args:
            return []
        h = args[0]
        while h.type in ("call", "index"):
            params.append(child(h, "arguments" if h.type == "call" else "keys"))
            h = child(h, "function" if h.type == "call" else "object")
    else:
        return []
    out = [c for c in [n.child_by_field_name("result")] if c is not None]
    for ps in params:
        named = [child(c, "parameter") if c.type == "default" else c for c in ps.named_children]  # x: t = e (151)
        out += [v for c in named if c.type == "labeled" and type_shaped(v := child(c, "value"))]
    return out


def first_statement(b: Node) -> Node:
    return next(c for c in b.named_children if c.type != "comment")


def tree_reading(tree_root: Node, text: Text) -> Reading:
    r = Reading()

    def problems(n: Node) -> Iterator[str]:
        if n.type == "ERROR" or n.is_missing:
            line, col = text.pos(n.start_point)
            yield f"{line}:{col}: " + ("missing " + n.type if n.is_missing else "ERROR")
        elif n.has_error:
            for c in n.children:
                yield from problems(c)

    r.errors = list(problems(tree_root))
    if r.errors:
        return r

    types: set[tuple[int, int, str]] = set()  # the nodes type_nodes names, seen so far

    def walk(n: Node, block: Pos | None, stmt: Pos | None, op: Pos | None, in_type: bool) -> None:
        if n.type == "block":
            start = text.pos(first_statement(n).start_point)
            r.blocks.append((stmt, start))
            block = start
        is_statement = n.parent is not None and n.parent.type in ("source_file", "block") and n.type != "comment"
        if is_statement:
            stmt = form_pos(n, text)
            r.statements.append((block, stmt))
        in_type = in_type or (n.start_byte, n.end_byte, n.type) in types
        links = chained(n)
        if len(links) > 1:  # a < b < c, one form at its first operator, with one for each after it (157)
            first = text.pos(child(links[0], "operator").start_point)
            r.operators.append((first, op))
            walk(child(links[0], "left"), block, stmt, first, in_type)
            for link in links:
                p = text.pos(child(link, "operator").start_point)
                if p != first:
                    r.operators.append((p, first))
                walk(child(link, "right"), block, stmt, p, in_type)
            return
        tok = None if in_type else operator_token(n)
        if tok is not None:
            p = text.pos(tok.start_point)
            if p != op:
                r.operators.append((p, op))
                op = p
        types.update((t.start_byte, t.end_byte, t.type) for t in type_nodes(n))
        head = n.child_by_field_name("head") if n.type == "statement" else None
        args = n.children_by_field_name("argument") if n.type == "statement" else []
        lambdas = head is not None and head.type == "escape" and all(a.type == "function" for a in args)
        for c in n.named_children:
            if n.type == "decorated" and c == n.child_by_field_name("declaration") and not (n.parent and n.parent.type == "decorated"):
                stmt = form_pos(n, text)  # the declaration is the decorated statement's: the outermost's (123f)
            # $f(a) fn(x): b, the reader's (esc (f a (fn (x) b)))
            inner = text.pos(head.start_point) if lambdas and head is not None and c in args else op
            walk(c, block, stmt, inner, in_type)

    walk(tree_root, None, None, None, False)
    return r


# ------------------------------------------------------------------ the reader
DRIVER = r"""
(load "{root}/lib/surface.eb")
(def (read-groups src) (car (groups (list->vector (lex src 0 1 0 (list 0) nil)) 0 'eof nil)))
(def (at-text at) (if (pair? at) (string-append (show (car at)) " " (show (cdr at))) (string-append (show at) " 0")))
(def (emit-form f)
  (if (and (form? f) (not (head? f '%alone)))
      (do (print (string-append "( " (at-text (cadr f)) " "
                                (if (and (pair? (items f)) (sym? (car (items f)))) (symbol->string (car (items f))) "#")))
          (map emit-form (items f))
          (print ")"))
      (print ".")))
(map (fn (p)
       (do (print (string-append "== " p))
           (let r (try (fn () (read-groups (read-file (string-append "{root}/" p)))))
             (if (car r) (map emit-form (cdr r)) (print (string-append "!! " (cdr r)))))))
     (list {paths}))
"""


@dataclass
class Form:
    pos: Pos
    head: str
    items: list[Form | None]  # None: an atom


def reader_output(paths: list[str]) -> str:
    """surface.eb's groups of every file, as the driver prints them."""
    digest = hashlib.sha256("\n".join(paths).encode()).hexdigest()[:16]

    def job() -> str:
        with tempfile.TemporaryDirectory() as d:
            driver = os.path.join(d, "driver.msp")
            with open(driver, "w") as f:
                f.write(DRIVER.replace("{root}", ROOT).replace("{paths}", " ".join(f'"{p}"' for p in paths)))
            r = memo.run([*EB, driver], capture_output=True, text=True, cwd=ROOT, check=False, env=ENV)
        if r.returncode or not r.stdout.startswith("== "):
            sys.exit(f"the reader's driver failed:\n{r.stdout[-3000:]}{r.stderr[-3000:]}")
        out: str = r.stdout
        return out

    return memo.memo(["grammar", "reader", digest], job)


OPERATORS = sorted([">>>", "<<", ">>", "&", "^", "~", "..=", "==", "!=", "<=", ">=", "+%", "-%", "*%", "..", "+", "-", "*", "/", "//", "%", "<", ">",
                    ".", "$", "`", "@"], key=len, reverse=True)  # fmt: skip
WORDS = ("not", "and", "or", "in", "with")


def is_operator(f: Form, text: list[str]) -> bool:
    """Is f's position an operator's (its form is the operator's, as a + b's
    is at its +), or f a pipeline?"""
    if f.head == "%pipe":
        return True
    if f.head in ("#", "%decorated", "%bar"):  # x: e, its label first; @d, a decorator; a | b, at a
        return False
    line, col = f.pos
    if not 1 <= line <= len(text):
        return False
    rest = text[line - 1][col - 1 :]
    if any(rest.startswith(o) for o in OPERATORS):
        return not rest.startswith("->") and not rest.startswith("=>")
    word = rest[: next((i for i, c in enumerate(rest) if not (c.isalnum() or c == "_")), len(rest))]
    return word in WORDS


def reader_readings(out: str, texts: dict[str, list[str]]) -> dict[str, Reading]:
    readings: dict[str, Reading] = {}
    for chunk in out.split("== ")[1:]:
        path, _, body = chunk.partition("\n")
        if body.startswith("!! "):
            readings[path] = Reading(errors=[body[3:].strip().splitlines()[0]])
            continue
        stack: list[Form] = [Form((0, 0), "%file", [])]
        for line in body.splitlines():
            if line.startswith("( "):
                _, l, c, head = line.split(" ", 3)
                stack.append(Form((int(l), int(c)), head, []))
            elif line == ")":
                done = stack.pop()
                stack[-1].items.append(done)
            elif line == ".":
                stack[-1].items.append(None)
        readings[path] = form_reading(stack[0], texts[path])
    return readings


def form_reading(file: Form, text: list[str]) -> Reading:
    r = Reading()

    def walk(f: Form | None, block: Pos | None, stmt: Pos | None, op: Pos | None, statement: bool) -> None:
        if statement:
            stmt = f.pos if f else None
            r.statements.append((block, stmt))
        if f is None:
            return
        items = f.items
        if f.head == "%block":
            r.blocks.append((stmt, f.pos))
            block = f.pos
            items = items[1:]
        if f.head != "%file" and is_operator(f, text) and f.pos != op:
            r.operators.append((f.pos, op))
            op = f.pos
        for x in items:
            if not (x and x.head == "%nomatch"):  # a match's error, which the reader adds to its block
                walk(x, block, stmt, op, f.head in ("%file", "%block"))

    walk(file, None, None, None, False)
    return r


# ------------------------------------------------------------------ comparing
MEANT = {"experiments/148/for-pair.ella", "experiments/151/order.ella", "experiments/155/no-colon.ella",
         "experiments/156/three-values.ella", "experiments/157/half-a-set.ella"}  # the reader's errors about what a form means, which the grammar parses
LATER = {"experiments/151b/no-end.ella"}  # an error the reader makes once it has read the lines


def order(x: tuple[Pos | None, Pos | None]) -> tuple[Pos, Pos]:
    """A sort key: a pair of positions, an atom's (None) first."""
    return x[0] or (0, 0), x[1] or (0, 0)


def compare(path: str, tree: Reading, reader: Reading) -> list[str]:
    """What the two disagree on, as lines to print."""
    if path in LATER:
        return [] if tree.errors else [f"{path}: the grammar parses it"]
    if reader.errors or tree.errors:
        if path in MEANT:
            return [] if reader.errors else [f"{path}: the reader reads it"]
        if reader.errors and tree.errors:
            return []
        if reader.errors:
            return [f"{path}: the reader rejects it ({reader.errors[0]}); the grammar parses it"]
        return [f"{path}: the grammar has an error the reader doesn't: {', '.join(tree.errors[:3])}"]
    out = []
    for what in ("statements", "blocks", "operators"):
        a, b = sorted(getattr(tree, what), key=order), sorted(getattr(reader, what), key=order)
        if a != b:
            i = next((k for k, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
            out.append(f"{path}: {what} differ at the {i + 1}th of {len(b)}: "
                       f"grammar {a[i] if i < len(a) else 'none'}, reader {b[i] if i < len(b) else 'none'}")  # fmt: skip
    return out


def main(argv: list[str]) -> int:
    args = [a for a in argv[1:] if not a.startswith("-")]
    paths = sources()
    if args:
        paths = [p for p in paths if p in args or any(p.endswith(a) for a in args)]
    parser = Parser(language())
    texts: dict[str, list[str]] = {}
    trees: dict[str, Reading] = {}
    for p in paths:
        with open(os.path.join(ROOT, p), "rb") as f:
            data = f.read()
        texts[p] = data.decode("utf-8").split("\n")
        trees[p] = tree_reading(parser.parse(data).root_node, Text(data))
    readers = reader_readings(reader_output(paths), texts)
    bad = [line for p in paths for line in compare(p, trees[p], readers[p])]
    for line in bad:
        print(line)
    if "-v" in argv:
        for p in paths:
            print(p, "rejected" if readers[p].errors else "read", readers[p].errors[:1] or "")
    rejected = sum(bool(readers[p].errors) for p in paths)
    counts = [sum(len(getattr(readers[p], w)) for p in paths) for w in ("statements", "blocks", "operators")]
    print(f"{len(paths) - len(bad)}/{len(paths)} .ella files agree with the reader ({rejected} it rejects, "
          f"{counts[0]} statements, {counts[1]} blocks, {counts[2]} operators)")  # fmt: skip
    print(memo.summary())
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
