#!/usr/bin/env python3
"""The tiers against each other, and Python (154): small programs drawn at
random, each a def and the arguments it is called with, run interpreted,
compiled, eagerly (--eager: each def patched and each local function lifted at
its first call, 143), and as the same program in Python.

A program is typed (ints of any size, floats, bools, strings, lists,
vectors and maps), so it passes the checker, and always ends; it may well
fail while it runs (a division by zero, an index out of range, the first of
an empty list). The tiers must give the same value, or the same error at
the same place. Python must give the same value, or an error of the same
sort. What is meant to differ from Python is in the translation below (its
helpers) and nowhere else: `7.0 / 0.0` is an infinity, an index below 0 is
an error, and / and // are Python's (147), // an int.

100 programs go in a file, whose one compiled def calls them all, so a run
costs one compile. A program that differs is shrunk: while a program a step
smaller (a part in place of the whole, a line gone, a literal nearer 0)
differs too, that one is taken.

  python3 tests/tiers.py                  10,000 programs, the same each time
  python3 tests/tiers.py --seed=7 -n 500  others
  python3 tests/tiers.py --fault          and that a fault put into the compiled
                                          tier's % is found, and shrunk to a line
                                          (part of the run without -n)
  python3 tests/tiers.py --show=3         print the third file's programs
"""

import functools
import math
import os
import random
import re
import shutil
import sys
import tempfile
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace

import memo
from golden import EB, ENV, ROOT

BATCH = 100
PROGRAMS = 10_000
BITS = 4000  # a program whose ints grow past this is drawn again


# ---------------------------------------------------------------- programs
@dataclass(frozen=True)
class Node:
    """An expression: its kind (a row of KINDS, "lit" or "var"), type, parts, and
    the names it binds in its last part."""

    kind: str
    type: str
    kids: tuple[Node, ...] = ()
    data: object = None  # lit: the value; var: the name
    binds: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class Program:
    params: tuple[tuple[str, str], ...]
    args: tuple[Node, ...]  # literals
    lines: tuple[tuple[str, Node], ...]  # name = expression; a "rec" node makes a local def
    result: Node


# kind -> (result type, part types, .ella, Python). In both texts {0}, {1} are the parts,
# {a}, {b} the names bound in the last part, and $ the name a line binds.
KINDS: dict[str, tuple[str, tuple[str, ...], str, str]] = {
    "add": ("int", ("int", "int"), "({0} + {1})", "({0} + {1})"),
    "sub": ("int", ("int", "int"), "({0} - {1})", "({0} - {1})"),
    "mul": ("int", ("int", "int"), "({0} * {1})", "mul({0}, {1})"),
    "div": ("int", ("int", "by"), "({0} // {1})", "({0} // {1})"),
    "ffloor": ("int", ("float", "float"), "({0} // {1})", "ffloor({0}, {1})"),
    "mod": ("int", ("int", "by"), "({0} % {1})", "({0} % {1})"),
    "neg": ("int", ("int",), "(-{0})", "(-{0})"),
    "abs": ("int", ("int",), "abs({0})", "abs({0})"),
    "min": ("int", ("int", "int"), "min({0}, {1})", "min({0}, {1})"),
    "max": ("int", ("int", "int"), "max({0}, {1})", "max({0}, {1})"),
    "ifi": ("int", ("bool", "int", "int"), "(if {0}: {1} else: {2})", "({1} if {0} else {2})"),
    "len": ("int", ("list",), "length({0})", "len({0})"),
    "car": ("int", ("list",), "car({0})", "index({0}, 0)"),
    "nth": ("int", ("vec", "at"), "{0}[{1}]", "index({0}, {1})"),
    "slen": ("int", ("str",), "string_length({0})", "len({0})"),
    "sref": ("int", ("str", "at"), "string_ref({0}, {1})", "ord(index({0}, {1}))"),
    "mget": ("int", ("map", "int", "int"), "map_get({0}, {1}, {2})", "{0}.get({1}, {2})"),
    "for": ("int", ("list", "int", "int"), "(for {a} in {0}, {b} = {1}: {2})", "loop({0}, {1}, lambda {a}, {b}: {2})"),
    "range": ("int", ("small", "int", "int"), "(for {a} in 0..{0}, {b} = {1}: {2})",
              "loop(range({0}), {1}, lambda {a}, {b}: {2})"),
    "while": ("int", ("small", "int", "int"), "nth(while {a} > 0, {a} = {0}, {b} = {1}: ({a} - 1, {2}), 1)",
              "loop(range({0}, 0, -1), {1}, lambda {a}, {b}: {2})"),
    "foldl": ("int", ("int", "list", "int"), "foldl(({b}, {a}) => {2}, {0}, {1})", "fold({0}, {1}, lambda {a}, {b}: {2})"),
    "fadd": ("float", ("float", "float"), "({0} + {1})", "({0} + {1})"),
    "fsub": ("float", ("float", "float"), "({0} - {1})", "({0} - {1})"),
    "fmul": ("float", ("float", "float"), "({0} * {1})", "({0} * {1})"),
    "fdiv": ("float", ("float", "float"), "({0} / {1})", "fdiv({0}, {1})"),
    "ratio": ("float", ("int", "by"), "({0} / {1})", "ratio({0}, {1})"),
    "mixed": ("float", ("float", "tiny"), "({0} / {1})", "fdiv({0}, {1})"),
    "fneg": ("float", ("float",), "(-{0})", "(-{0})"),
    "ifloat": ("float", ("tiny",), "int->float({0})", "float({0})"),
    "iff": ("float", ("bool", "float", "float"), "(if {0}: {1} else: {2})", "({1} if {0} else {2})"),
    "ffor": ("float", ("list", "float", "float"), "(for {a} in {0}, {b} = {1}: {2})",
             "loop({0}, {1}, lambda {a}, {b}: {2})"),
    "lt": ("bool", ("int", "int"), "({0} < {1})", "({0} < {1})"),
    "le": ("bool", ("int", "int"), "({0} <= {1})", "({0} <= {1})"),
    "eq": ("bool", ("int", "int"), "({0} == {1})", "({0} == {1})"),
    "ne": ("bool", ("int", "int"), "({0} != {1})", "({0} != {1})"),
    "flt": ("bool", ("float", "float"), "({0} < {1})", "({0} < {1})"),
    "fge": ("bool", ("float", "float"), "({0} >= {1})", "({0} >= {1})"),
    "leq": ("bool", ("list", "list"), "({0} == {1})", "({0} == {1})"),
    "seq": ("bool", ("str", "str"), "({0} == {1})", "({0} == {1})"),
    "and": ("bool", ("bool", "bool"), "({0} and {1})", "({0} and {1})"),
    "or": ("bool", ("bool", "bool"), "({0} or {1})", "({0} or {1})"),
    "not": ("bool", ("bool",), "(not {0})", "(not {0})"),
    "null": ("bool", ("list",), "null?({0})", "({0} == [])"),
    "sapp": ("str", ("str", "str"), "string_append({0}, {1})", "({0} + {1})"),
    "ifs": ("str", ("bool", "str", "str"), "(if {0}: {1} else: {2})", "({1} if {0} else {2})"),
    "show": ("str", ("int",), "show({0})", "str({0})"),
    "list2": ("list", ("int", "int"), "[{0}, {1}]", "[{0}, {1}]"),
    "cons": ("list", ("int", "list"), "cons({0}, {1})", "[{0}, *{1}]"),
    "cdr": ("list", ("list",), "cdr({0})", "rest({0})"),
    "append": ("list", ("list", "list"), "append({0}, {1})", "({0} + {1})"),
    "ifl": ("list", ("bool", "list", "list"), "(if {0}: {1} else: {2})", "({1} if {0} else {2})"),
    "map": ("list", ("list", "int"), "map({a} => {1}, {0})", "[{1} for {a} in {0}]"),
    "filter": ("list", ("list", "bool"), "filter({a} => {1}, {0})", "[{a} for {a} in {0} if {1}]"),
    "vec2": ("vec", ("int", "int"), "vector({0}, {1})", "[{0}, {1}]"),
    "l2v": ("vec", ("list",), "list->vector({0})", "{0}"),
    "mset": ("map", ("map", "int", "int"), "map_set({0}, {1}, {2})", "({0} | {{{1}: {2}}})"),
    # what is typed by habit (151)
    "pow": ("int", ("int", "small"), "({0} ** {1})", "power({0}, {1})"),
    "fpow": ("float", ("float", "small"), "({0} ** {1})", "fpow({0}, {1})"),
    "later": ("int", ("int",), "later({0})", "({0} * -3)"),
    "in": ("bool", ("int", "list"), "({0} in {1})", "({0} in {1})"),
    "notin": ("bool", ("int", "vec"), "({0} not in {1})", "({0} not in {1})"),
    "ins": ("bool", ("str", "str"), "({0} in {1})", "({0} in {1})"),
    "inm": ("bool", ("int", "map"), "({0} in {1})", "({0} in {1})"),
    "fstr": ("str", ("int", "str"), 'f"<{{({0})}}|{{({1}):3}}|{{({1}):<3}}>"', 'f"<{{({0})}}|{{({1}):>3}}|{{({1}):<3}}>"'),
    "fixed": ("str", ("float",), 'f"{{({0}):9.2f}}"', "fixed({0})"),
    "slice": ("str", ("str", "at", "at"), "{0}[{1}..{2}]", "cut({0}, {1}, {2})"),
    "vslice": ("vec", ("vec", "at", "at"), "{0}[{1}..{2}]", "cut({0}, {1}, {2})"),
    "comp": ("list", ("list", "int"), "[{1} for {a} in {0}]", "[{1} for {a} in {0}]"),
    "compif": ("list", ("list", "bool"), "[{a} for {a} in {0} if {1}]", "[{a} for {a} in {0} if {1}]"),
    "comp2": ("list", ("list", "int"), "[{1} for {a} in {0} for {b} in 0..{a} % 3]", "[{1} for {a} in {0} for {b} in range({a} % 3)]"),
    "mcomp": ("map", ("list", "int"), "{{{a}: {1} for {a} in {0}}}", "{{{a}: {1} for {a} in {0}}}"),
    # lines only: a local def that recurs, as a tail call and not, called once
    "tail": ("int", ("small", "int", "int"), "", "loop(range({0}, 0, -1), {1}, lambda {a}, {b}: {2})"),
    "deep": ("int", ("small", "int", "int"), "", "deep({0}, lambda: {1}, lambda {a}: {2})"),
    # and vars: assigned in a for's if, in a while, and a vector filled in place (153)
    "vfor": ("int", ("list", "int", "int"), "", "fold({1}, {0}, lambda {a}, {b}: {2} if {a} % 2 == 0 else {b} - {a})"),
    "vwhile": ("int", ("small", "int", "int"), "", "loop(range({0}, 0, -1), {1}, lambda {a}, {b}: {2})"),
    "vfill": ("vec", ("vec", "int"), "", "[{1} for {a}, {b} in enumerate({0})]"),
}
BINDS = {"for": ("int", "int"), "range": ("int", "int"), "while": ("int", "int"), "foldl": ("int", "int"),
         "ffor": ("int", "float"), "map": ("int",), "filter": ("int",), "comp": ("int",), "compif": ("int",),
         "comp2": ("int", "int"), "mcomp": ("int",), "tail": ("int", "int"),
         "deep": ("int",), "vfor": ("int", "int"), "vwhile": ("int", "int"), "vfill": ("int", "int")}  # fmt: skip
TYPES = ("int", "float", "bool", "str", "list", "vec", "map")
LEAST: dict[str, object] = {"int": 0, "small": 0, "tiny": 0, "float": 0.0, "bool": False, "str": "", "list": (), "vec": (),
                            "map": ()}  # fmt: skip
LINES = {"tail", "deep", "vfor", "vwhile", "vfill"}


class Draw:
    """Programs drawn from a random source."""

    def __init__(self, rng: random.Random) -> None:
        self.rng = rng
        self.names = 0

    def name(self) -> str:
        self.names += 1
        return f"v{self.names}"

    def lit(self, t: str) -> Node:
        r = self.rng
        v: object
        if t == "int":
            big = r.choice([2**31, 2**32, 2**61, 2**62, 2**63, 10**20])
            v = r.choice([r.randint(-3, 9), r.randint(-3, 9), r.randint(-1000, 1000), r.choice([-1, 1]) * big + r.randint(-2, 2)])
        elif t == "small":
            v = r.randint(0, 5)
        elif t == "tiny":
            v = r.randint(-100, 100)
        elif t == "float":
            v = r.choice([0.0, 1.0, -1.5, 0.1, 2.5, 1e10, 1e300, r.randint(-99, 99) / 8])
        elif t == "bool":
            v = r.random() < 0.5
        elif t == "str":
            v = "".join(r.choice("abxyz") for _ in range(r.choice((0, 1, 2, 3, 3, 4, 5))))
        elif t == "map":
            v = tuple({r.randint(0, 5): r.randint(-9, 9) for _ in range(r.randint(0, 3))}.items())
        else:
            v = tuple(r.randint(-9, 9) for _ in range(r.choice((0, 1, 2, 3, 3, 4, 5))))
        return Node("lit", t, data=v)

    def expr(self, t: str, scope: tuple[tuple[str, str], ...], depth: int, loops: int = 1) -> Node:
        r = self.rng
        if t in ("at", "by"):  # an index, usually in range; a divisor, seldom 0
            return Node("lit", "int", data=r.choice((0, 0, 1, 2) if t == "at" else (2, 3, 7, -4))) if r.random() < 0.8 else self.expr(
                "int", scope, depth, loops)
        known = [n for n, u in scope if u == t]
        if t in ("small", "tiny") or depth <= 0 or r.random() < 0.12:
            return Node("var", t, data=r.choice(known)) if known and r.random() < 0.8 else self.lit(t)
        kinds = [k for k, row in KINDS.items() if row[0] == t and k not in LINES and (loops or k not in BINDS)]
        return self.node(r.choice(kinds), scope, depth, loops)

    def node(self, k: str, scope: tuple[tuple[str, str], ...], depth: int, loops: int) -> Node:
        t, parts, _, _ = KINDS[k]
        binds = tuple((self.name(), u) for u in BINDS.get(k, ()))
        inner = loops - 1 if binds else loops
        kids = [self.expr(p, scope, depth - 1, inner) for p in parts[:-1]]
        kids.append(self.expr(parts[-1], (*scope, *binds), depth - 1, inner))
        return Node(k, t, tuple(kids), binds=binds)

    def program(self) -> Program:
        r = self.rng
        self.names = 0
        params = tuple((self.name(), r.choice(TYPES)) for _ in range(r.randint(1, 3)))
        args = tuple(self.lit(t) for _, t in params)
        scope, lines = params, []
        for _ in range(r.randint(0, 3)):
            if r.random() < 0.3:
                e = self.node(r.choice(sorted(LINES)), scope, 3, 1)
            else:
                e = self.expr(r.choice(TYPES), scope, 3)
            n = self.name()
            lines.append((n, e))
            scope = (*scope, (n, e.type))
        return Program(params, args, tuple(lines), self.expr(r.choice(TYPES), scope, 4))


def literal(n: Node, python: bool) -> str:
    v = n.data
    if isinstance(v, bool):
        return str(v) if python else str(v).lower()
    if isinstance(v, str):
        return f'"{v}"'
    if isinstance(v, tuple):
        if n.type == "map":
            return "{" + ", ".join(f"{k}: {x}" for k, x in v) + "}"
        items = ", ".join(map(str, v))
        return f"vector({items})" if n.type == "vec" and not python else f"[{items}]"
    if isinstance(v, float):
        s = repr(v)
        s = s.replace("e+", ".0e") if "." not in s else s
        return f"({s})" if v < 0 else s
    return f"({v})" if isinstance(v, int) and v < 0 else str(v)


def text(n: Node, python: bool) -> str:
    if n.kind == "lit":
        return literal(n, python)
    if n.kind == "var":
        return str(n.data)
    names = {k: b[0] for k, b in zip("ab", n.binds)}
    row = KINDS[n.kind]
    return (row[3] if python else row[2]).format(*(text(k, python) for k in n.kids), **names)


def ella(p: Program, name: str) -> str:
    """p as a def called name."""
    out = [f"def {name}({', '.join(n for n, _ in p.params)}):"]
    for n, e in p.lines:
        if e.kind in LINES:
            a, k = e.binds[0][0], [text(k, False) for k in e.kids]
            if e.kind == "tail":
                b = e.binds[1][0]
                out.append(f"    def {n}f({a}, {b}): if {a} <= 0: {b} else: {n}f({a} - 1, {k[2]})")
                out.append(f"    {n} = {n}f({k[0]}, {k[1]})")
            elif e.kind in ("vfor", "vwhile", "vfill"):  # {b} holds the var's value, as a lambda in the body can't use a var
                b = e.binds[1][0]
                v = f"{n}v"
                if e.kind == "vfor":
                    body = [f"var {v} = {k[1]}", f"for {a} in {k[0]}:", f"    {b} = {v}", f"    if {a} % 2 == 0: {v} = {k[2]}"]
                    body.append(f"    else: {v} = {v} - {a}")
                elif e.kind == "vwhile":
                    body = [f"var {n}i = {k[0]}", f"var {v} = {k[1]}", f"while {n}i > 0:", f"    {a} = {n}i", f"    {b} = {v}"]
                    body += [f"    {v} = {k[2]}", f"    {n}i = {a} - 1"]
                else:
                    body = [f"var {v} = {k[0]}", f"for {a} in 0..length({v}):", f"    {b} = {v}[{a}]", f"    {v}[{a}] = {k[1]}"]
                out += [f"    {x}" for x in [*body, f"{n} = {v}"]]
            else:
                out.append(f"    def {n}f({a}): if {a} <= 0: {k[1]} else: {k[2]} + {n}f({a} - 1)")
                out.append(f"    {n} = {n}f({k[0]})")
        else:
            out.append(f"    {n} = {text(e, False)}")
    return "\n".join([*out, f"    {text(p.result, False)}"])


def call(p: Program, name: str) -> str:
    return f"{name}({', '.join(literal(a, False) for a in p.args)})"


# ---------------------------------------------------------------- Python's answer
class TooBig(Exception):
    pass


def mul(a: int, b: int) -> int:
    if a.bit_length() + b.bit_length() > BITS:
        raise TooBig
    return a * b


def fdiv(a: float, b: float) -> float:  # IEEE's, where Python raises
    if b != 0.0:
        return a / b
    if a == 0.0 or math.isnan(a):
        return float("nan")
    return float("inf") if (a > 0) == (str(b)[0] != "-") else float("-inf")


def ratio(a: int, b: int) -> float:
    try:
        return a / b
    except OverflowError:
        raise TooBig from None


def ffloor(a: float, b: float) -> int:
    q = a // b  # floats: a ZeroDivisionError, or what no integer is
    if not abs(q) < 1e15:
        raise TooBig
    return int(q)


def index(xs: list[int] | str, i: int) -> int | str:
    if not 0 <= i < len(xs):
        raise IndexError
    return xs[i]


def rest(xs: list[int]) -> list[int]:
    index(xs, 0)
    return xs[1:]


def loop[A](xs: list[int], a: A, f: Callable[[int, A], A]) -> A:
    for x in xs:
        a = f(x, a)
    return a


def fold[A](a: A, xs: list[int], f: Callable[[int, A], A]) -> A:
    return loop(xs, a, f)


def deep(n: int, base: Callable[[], int], f: Callable[[int], int]) -> int:
    xs = [f(i) for i in range(n, 0, -1)]  # each step's part, then the base: the order eb has them in
    return sum(xs, base())


def power(a: int, b: int) -> int:
    if a.bit_length() * b > BITS:
        raise TooBig
    r: int = a**b
    return r


def fpow(a: float, b: int) -> float:
    try:
        r: float = a**b
    except OverflowError:
        raise TooBig from None
    return r


def fixed(x: float) -> str:
    return f"{x:9.2f}" if math.isfinite(x) else f"{'+nan.0' if math.isnan(x) else '+inf.0' if x > 0 else '-inf.0':>9}"


def cut[S: (str, list[int])](xs: S, a: int, b: int) -> S:
    if not 0 <= a <= b <= len(xs):
        raise IndexError
    return xs[a:b]


HELPERS = {"mul": mul, "fdiv": fdiv, "ffloor": ffloor, "ratio": ratio, "index": index, "rest": rest, "loop": loop, "fold": fold, "deep": deep,
           "power": power, "fpow": fpow, "fixed": fixed, "cut": cut}  # fmt: skip


def python(p: Program) -> object:
    """p's value in Python: (type, value), or ("error", its sort)."""
    env: dict[str, object] = {**HELPERS}
    env.update({n: eval(literal(a, True)) for (n, _), a in zip(p.params, p.args)})
    try:
        for n, e in p.lines:
            env[n] = eval(text(e, True), env)
        v = eval(text(p.result, True), env)
    except ZeroDivisionError:
        return ("error", "zero")
    except IndexError:
        return ("error", "index")
    return (p.result.type, v)


# ---------------------------------------------------------------- the tiers' answers
TOKEN = re.compile(r'"[^"]*"|#[tf]|[-+]?(?:inf|nan)\.0|-?\d[\d.e+-]*|true|false')


def value(t: str, s: str) -> object:
    """What the program printed, s, as Python's value of type t."""
    words = [w.strip('"') if w[0] == '"' else w for w in TOKEN.findall(s)]
    if t == "str":
        return words[0]
    if t == "bool":
        return words[0] in ("#t", "true")
    if t == "float":
        return float(words[0].replace("inf.0", "inf").replace("nan.0", "nan"))
    ints = [int(w) for w in words]
    if t == "int":
        return ints[0]
    return dict(zip(ints[::2], ints[1::2])) if t == "map" else ints


def agrees(want: object, p: Program, line: str) -> bool:
    kind, v = want if isinstance(want, tuple) else ("", None)
    ok, _, rest_ = line.partition(" ")
    if kind == "error":
        sort = "zero" if "ivision" in rest_ else "index" if re.search(r"out of range|car|cdr|empty", rest_) else "?"
        return ok == "error" and sort == v
    if ok != "value":
        return False
    try:
        got = value(p.result.type, rest_)
    except (ValueError, IndexError):
        return False
    return repr(got) == repr(v) if p.result.type != "map" else got == v


def source(ps: list[Program]) -> str:
    defs = [ella(p, f"p{i}") for i, p in enumerate(ps)]
    calls = ",\n        ".join(f"try(() => {call(p, f'p{i}')})" for i, p in enumerate(ps))
    return (
        'import "@std/std.ella" compile filter min max abs join split_lines\n'
        + "def later(x, y = x * 4): x - y\n"
        + "\n".join(defs)
        + f"\n@compile\ndef all(k):\n    [\n        {calls}\n    ]\n"
        + "def one(r): print(string_append(if car(r): \"value \" else: \"error \", if car(r): show(cdr(r)) else: "
        + "join(split_lines(cdr(r)), \" \")))\n"
        + "for r in all(0): one(r)\nprint(\"compiled\", compiled?(all))\n"
    )


def tier(src: str, flags: list[str], where: str) -> list[str]:
    """Each program's line, run with flags; eagerly, all isn't compiled but patched."""
    path = os.path.join(where, "programs.ella")
    with open(path, "w") as f:
        f.write(src.replace("@compile\n", "") if "--eager" in flags else src)
    r = memo.run([*EB, *flags, path], capture_output=True, text=True, cwd=ROOT, timeout=1800, check=False, env=ENV)
    out = r.stdout.splitlines()
    want = "compiled " + ("true" if not {"--interpret", "--eager"} & set(flags) else "false")
    last = out[-1] if out else ""
    if last != want and not ("--eager" in flags and last == "compiled true"):  # all may run long enough to be compiled
        return [f"the file didn't run: {(r.stdout + r.stderr)[-1500:]}"]
    return [line.replace(where, "") for line in out[:-1]]


type Difference = tuple[int, str, str, str, object]


def differences(ps: list[Program], stdlib: list[str]) -> list[Difference]:
    """(which, interpreted, compiled, eager, Python's) of the programs that differ."""
    src = source(ps)
    outs = []
    for flags in (["--interpret"], stdlib, [*stdlib, "--eager"]):
        with tempfile.TemporaryDirectory() as d:
            outs.append(tier(src, flags, d))
    if any(len(o) != len(ps) for o in outs):
        return [(-1, *(o[0] if len(o) != len(ps) else "" for o in outs), None)]  # type: ignore[list-item]
    return [
        (i, a, b, c, w)
        for i, (p, a, b, c, w) in enumerate(zip(ps, *outs, map(python, ps)))
        if a != b or a != c or not agrees(w, p, a)
    ]


# ---------------------------------------------------------------- shrinking
def free(n: Node) -> set[str]:
    if n.kind == "var":
        return {str(n.data)}
    out: set[str] = set()
    for i, k in enumerate(n.kids):
        out |= free(k) - ({b for b, _ in n.binds} if i == len(n.kids) - 1 else set())
    return out


def smaller(n: Node) -> Iterator[Node]:
    """n a step smaller, of the same type, the least first."""
    least = Node("lit", n.type, data=LEAST[n.type])
    if n == least:
        return
    yield least
    v = n.data
    if n.kind == "lit":
        if isinstance(v, int) and not isinstance(v, bool):
            half = abs(v) // 2 * (1 if v > 0 else -1)
            for x in dict.fromkeys((1, 2, abs(v), half, v - (v > 0) + (v < 0))):
                if abs(x) < abs(v) or x == -v > 0:
                    yield Node("lit", n.type, data=x)
        elif isinstance(v, float) and v != 1.0:
            yield Node("lit", n.type, data=1.0)
        elif isinstance(v, str):
            yield from (Node("lit", n.type, data=v[:i] + v[i + 1 :]) for i in range(len(v)))
        elif isinstance(v, tuple):
            yield from (Node("lit", n.type, data=(*v[:i], *v[i + 1 :])) for i in range(len(v)))
        return
    if n.kind != "var" and n.kind not in LINES:
        yield from (k for k in n.kids if k.type == n.type and free(k) <= free(n))
    for i, k in enumerate(n.kids):
        for s in smaller(k):
            yield replace(n, kids=(*n.kids[:i], s, *n.kids[i + 1 :]))


def steps(p: Program) -> Iterator[Program]:
    """The programs a step smaller than p that are still programs."""
    for i, (n, e) in enumerate(p.lines):
        later = [*(x for _, x in p.lines[i + 1 :]), p.result]
        if not any(n in free(x) for x in later):
            yield replace(p, lines=p.lines[:i] + p.lines[i + 1 :])
        if e.kind not in LINES or e.type == p.result.type:
            yield replace(p, lines=p.lines[:i], result=e) if e.kind not in LINES else p
    used = set().union(*(free(x) for _, x in p.lines), free(p.result))
    for i, (n, _) in enumerate(p.params):
        if n not in used and len(p.params) > 1:
            yield replace(p, params=p.params[:i] + p.params[i + 1 :], args=p.args[:i] + p.args[i + 1 :])
    yield from (replace(p, result=s) for s in smaller(p.result))
    for i, (n, e) in enumerate(p.lines):
        for s in smaller(e):
            yield replace(p, lines=(*p.lines[:i], (n, s), *p.lines[i + 1 :]))
    for i, a in enumerate(p.args):
        for s in smaller(a):
            yield replace(p, args=(*p.args[:i], s, *p.args[i + 1 :]))


def fits(p: Program) -> bool:
    try:
        python(p)
    except TooBig:
        return False
    return True


def sort(d: Difference) -> tuple[object, ...]:
    return d[1] == d[2], d[1] == d[3], *(re.split(r"[-\d]", x)[0] for x in d[1:4] if isinstance(x, str))


def shrink(p: Program, stdlib: list[str]) -> tuple[Program, Difference]:
    """p shrunk while it differs in the same way (sort), and how it differs then."""
    d = differences([p], stdlib)[0]
    seen = {p}
    while True:
        tries = [q for q in dict.fromkeys(steps(p)) if q not in seen and fits(q)][: 4 * BATCH]
        seen |= set(tries)
        for i in range(0, len(tries), BATCH):
            found = [x for x in differences(tries[i : i + BATCH], stdlib) if x[0] >= 0 and sort(x) == sort(d)]
            if found:
                d = min(found, key=lambda x: len(ella(tries[i + x[0]], "p")))
                p = tries[i + d[0]]
                break
        else:
            return p, d


# ---------------------------------------------------------------- the run
def drawn(seed: int, file: int) -> list[Program]:
    draw = Draw(random.Random(f"{seed}/{file}"))
    out: list[Program] = []
    while len(out) < BATCH:
        p = draw.program()
        if fits(p):
            out.append(p)
    return out


def report(p: Program, d: Difference, prefix: str = "") -> str:
    return "\n".join(
        [f"{prefix}{ella(p, 'p')}", f"{call(p, 'p')}", f"  interpreted: {d[1]}", f"  compiled:    {d[2]}", f"  eager:       {d[3]}",
         f"  Python:      {d[4]}"]
    )


def job(seed: int, file: int, stdlib: list[str], shrunk: int = 3) -> tuple[int, list[str]]:
    """The file's programs that differ: how many, and the first few shrunk."""
    ps = drawn(seed, file)
    ds = differences(ps, stdlib)
    if ds and ds[0][0] < 0:
        return BATCH, [f"file {file}: {ds[0][1]}{ds[0][2]}{ds[0][3]}"]
    return len(ds), [report(*shrink(ps[d[0]], stdlib)) for d in ds[:shrunk]]


FAULT = ("static V eb_mod(V a, V b) {", "static V eb_mod(V a, V b) { if (b == EB_FIX(7)) b = EB_FIX(8);")


def fault(seed: int) -> list[str]:
    """What is wrong with how a fault in the compiled tier's % is found: x % 7 is x % 8 there."""
    with tempfile.TemporaryDirectory() as d:
        for sub in ("lib", "runtime", "vendor"):
            shutil.copytree(os.path.join(ROOT, sub), os.path.join(d, sub))
        for f in ("prelude.eb", "base.eb", "builtins.eb"):
            shutil.copy(os.path.join(ROOT, f), d)
        path = os.path.join(d, "runtime", "eb.c")
        with open(path) as f2:
            c = f2.read()
        assert c.count(FAULT[0]) == 1, "eb_mod isn't in runtime/eb.c as tests/tiers.py's FAULT has it"
        with open(path, "w") as f2:
            f2.write(c.replace(*FAULT))
        for file in range(20):
            n, reports = job(seed, file, [f"--stdlib={d}"], shrunk=1)
            if n:
                lines = [x for x in reports[0].splitlines() if not x.startswith("  ")]
                small = len(reports[0].splitlines()) <= 7 and "%" in reports[0]
                print(f"a fault in the compiled %, found in file {file} and shrunk:\n{reports[0]}")
                return [] if small and lines else [f"the fault wasn't shrunk to a line of %:\n{reports[0]}"]
    return ["a fault put into the compiled % wasn't found in 2,000 programs"]


def key(seed: int, file: int) -> list[str]:
    return ["tiers", str(seed), str(file)]


def main(argv: list[str]) -> int:
    seed = next((int(a[7:]) for a in argv if a.startswith("--seed=")), 154)
    n = int(argv[argv.index("-n") + 1]) if "-n" in argv else PROGRAMS
    shown = next((int(a[7:]) for a in argv if a.startswith("--show=")), 0)
    if shown:
        print(source(drawn(seed, shown - 1)))
        return 0
    bad: list[str] = []
    if "--fault" not in argv or "-n" in argv:
        files = list(range((n + BATCH - 1) // BATCH))
        results = memo.pmap(lambda i: memo.memo(key(seed, i), functools.partial(job, seed, i, [])), files, lambda i: key(seed, i))
        for i, (k, reports) in zip(files, results):
            if k:
                bad.append(f"file {i}: {k} programs differ\n" + "\n\n".join(reports))
        print(f"{len(files) * BATCH} programs, interpreted, compiled, eagerly and in Python: {sum(k for k, _ in results)} differ")
    if "--fault" in argv or "-n" not in argv:
        bad += memo.memo(["tiers", "fault", str(seed)], lambda: fault(seed))
    print("\n\n".join(bad) + ("\n" if bad else "") + memo.summary())
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
