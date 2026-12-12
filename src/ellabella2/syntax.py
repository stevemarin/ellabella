"""Splices and module scope (23-26): syntax closures, global references,
privileged names and effects.
"""
import os
from typing import Any

from .values import (
    AND,
    CODE,
    COND,
    DEF,
    DO,
    ELSE,
    ESC,
    FN,
    IF,
    LET,
    LETREC,
    OR,
    QUOTE,
    RUN,
    SET,
    UNCHECKED,
    WHILE,
    Ast,
    Code,
    GSym,
    ModCtx,
    S,
    Sym,
    Value,
    from_list,
)

# A file is a bracket: each top-level form is built at level 1 (`expand`)
# before it runs, which is stage -1. A form whose head names a splice binding,
# made by (def~ (name . params) body), is a splice call: the splice runs while
# the form is built and receives each argument as a syntax closure, the source
# datum together with the scope it appeared in. What it returns is code, put
# in place of the call. Let patterns and case are splices in prelude.eb.
DEF_SPLICE, DOT = S("def~"), S(".")
IMPORT, IMPORT_SPLICE, EXPORT = S("import"), S("import~"), S("export")
READ_FILE, LOAD, QUIET = S("read-file"), S("load"), S("%quiet")
# Privileged (28): what only the standard library (lib/ and the prelude) may
# name, as only Rust's std may use unsafe. An index proof says an index is in
# bounds; unchecked-ref trusts one. unchecked-add is + where the library knows
# the sum fits, as a loop counter below a length does (36). unchecked-set! is
# vector-set! given a proof (42).
# The primitives of the evaluator and builder in eb (52, 53: lib/eval.eb,
# lib/bracket.eb, ebeval.py) reach
# the implementation's own data, so they are privileged too.
EVAL_PRIMS = (
    "%kind", "%items", "%var", "%const-value", "%literal", "%step!", "%generating?",
    "%datum", "%ev-py", "%closure", "%closure?", "%closure-params", "%closure-body",
    "%closure-env", "%name!", "%env-copy", "%env-set!", "%extend", "%assigns?",
    "%bind", "%code-if", "%code-andor", "%ev-do", "%effect?", "%effect-call",
    "%located", "%callable?", "%call", "%arity-error", "%not-a-function",
    "%frame", "%frame-push", "%buf", "%hooked?", "%hook-apply",
    # building code (53, lib/bracket.eb)
    "%bound?", "%env-ref", "%gen", "%gen?", "%gen-sym", "%gsym?", "%lift",
    "%global-name", "%splice?", "%splice-call", "%statement-check", "%src", "%fresh",
    "%form", "%form-cat", "%module-build?", "%ev", "%not-code-error",
    "%check-splice-scope", "%code-ast", "%acc-new", "%acc-fv!", "%acc-add-code!",
    "%acc-join!", "%settle", "%in-scope", "%guarded", "%slot?", "%build-located",
    "%positioned",
    # placement (54, lib/place.eb)
    "%seq", "%vb-kind", "%vb-var", "%vb-ast", "%vb-fv", "%vb-locus", "%acc-vb",
    "%acc-fv", "%acc-seen", "%acc-cand", "%acc-set-vb!", "%list-push!", "%set-new",
    "%set-copy", "%set-has?", "%set-empty?", "%set-size", "%set-meets?", "%union",
    "%frozen1", "%set-add!", "%set-union!", "%set-minus!", "%set-keep!", "%dict-new",
    "%dict-get", "%dict-has?", "%dict-empty?", "%dict-pop!", "%dict-only", "%dict-set!",
    "%slot-key", "%slot-ast", "%make-slot", "%slot-key-new", "%at", "%make-code", "%same?",
    # names and splices (55, lib/names.eb)
    "%state", "%state-set!", "%protect", "%ctx-splices", "%ctx-lookup", "%ctx-stdlib?",
    "%ctx-program?", "%ctx-path", "%effect-name?", "%privileged?", "%global?",
    "%defined?", "%keyword?", "%unbound-in-bracket", "%stage-error", "%lang-error",
    "%package-reader", "%generated-effect", "%basename", "%statement?", "%clip-flat",
    "%splice-of", "%splice-fn", "%splice-fixed", "%here", "%splice-located", "%syntax",
    "%syntax-env", "%syntax-datum", "%syntax-n", "%syntax-module", "%nth",
    "%var-binding?", "%acc-code", "%build",
)  # fmt: skip
PRIVILEGED = frozenset(
    S(x) for x in ("unchecked-ref", "unchecked-set!", "index-proof", "unchecked-add")
) | frozenset(S(x) for x in EVAL_PRIMS)
# The standard library (prelude.eb and lib/) is at the root of the checkout,
# two levels above this package (src/ellabella2).
STDLIB = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
# Effects (26): the root capability. (offshore, kernel, code-report and
# code-authority read code, which only the implementation may do, but they
# are pure: libraries that generate C use them, 27.) Only the program's stage-0 code (main's
# scope) can name them; a library gets one only as an argument, and stage -1
# gets none, except read-file restricted to the package. bench is a
# Python-prelude function built from them.
EFFECTS = frozenset(
    S(x)
    for x in (
        "print",
        "read-file",
        "command-line",
        "load",
        "check",
        "c-load",
        "hosted-load",
        "hosted-heap",
        "hosted-exe",
        "c-time",
        "c-run",
        "c-import",
        "c-emit",
        "eb-build",
        "trust-index",
        "c-exe",
        "c-exec",
        "c-compile",
        "c-hosted-run",
        "c-debug",
        "time-per-call",
        "%quiet",
        "compiling?",
        "steps",
        "allocs",
        "words",
        "live-peak",
        "regions",
        "trace-regions",
        "dump-trace",
        "module-instances",
        "bench",
        "image-save",
        "image-load",
        "par-stats",
        "wall-time",
    )
)


# Primitives that are not effects but leave something in the interpreter
# that a later effect reads: offshore keeps the types it inferred for c-load.
# The generation cache evaluates a def that reaches one every time (32).
WRITES_STATE = frozenset([S("offshore")])


class Proof:
    """(index-proof i a): the claim that code i, an index, is in bounds for
    code a, a vector (a slice in C). Made only by the standard library, by
    the loop or the test that guarantees it (28); at reads it to drop the
    check. (index-proof i (list a b ...) lo hi) claims i + k is in bounds
    for each of the vectors, for every k from lo below hi (40, 42). A proof
    made with the trust capability, or derived from one, is trusted (42)."""

    __slots__ = ("a", "hi", "i", "lo", "trusted")

    def __init__(
        self, i: Code, a: Code | tuple[Code, ...], lo: int = 0, hi: int = 1, trusted: bool = False
    ) -> None:
        self.i, self.a, self.lo, self.hi, self.trusted = i, a, lo, hi, trusted

    def vectors(self) -> tuple[Code, ...]:
        return self.a if isinstance(self.a, tuple) else (self.a,)


class GlobalRef:
    """(gen-global 'name): a name a splice computed, resolved where the
    splice's code becomes top-level forms, to a definition of the module
    that called the splice (26)."""

    def __init__(self, name: Sym) -> None:
        self.name = name

    def __repr__(self) -> str:
        return self.name.name


CORE_KEYWORDS = frozenset(
    [
        FN,
        LET,
        LETREC,
        IF,
        QUOTE,
        CODE,
        ESC,
        RUN,
        DEF,
        DO,
        COND,
        AND,
        OR,
        ELSE,
        UNCHECKED,
        SET,
        WHILE,
        DEF_SPLICE,
        IMPORT,
        IMPORT_SPLICE,
        EXPORT,
    ]
)


class Syntax:
    """A syntax closure: a splice argument (datum) with the environment and
    level it appeared at. module: (ModCtx, stage) if it was part of a file
    being expanded, else None."""

    __slots__ = ("datum", "env", "module", "n")

    def __init__(
        self,
        datum: Ast,
        env: dict[Sym, Any],
        n: int,
        module: tuple[ModCtx | None, int] | None,
    ) -> None:
        self.datum, self.env, self.n, self.module = datum, env, n, module


def base_name(s: Sym) -> str:
    """The source name a generated name is made from: x for x, x_12 or x2."""
    if isinstance(s, GSym) and s.base:
        return s.base
    return s.name.rstrip("0123456789_") or "v"


def hidden(name: str) -> Sym:
    """An uninterned symbol: no source text can refer to it."""
    s = object.__new__(Sym)
    s.name = name
    return s


def body_of(forms: list[Any]) -> Ast:
    return forms[0] if len(forms) == 1 else [DO, *forms]


def datum(x: Ast) -> Value:
    """Turn a quoted s-expression into runtime data (symbols / cons lists)."""
    if isinstance(x, list):
        if len(x) >= 3 and x[-2] is S("."):
            return from_list([datum(y) for y in x[:-2]], datum(x[-1]))
        return from_list([datum(y) for y in x])
    return x
