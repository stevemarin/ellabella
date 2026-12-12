"""Offshoring generated code to C.
"""
import ctypes
import ctypes.util
import os
import re
from typing import Any

from .interp import Interp, clip
from .placement import canonical
from .printer import flat, show
from .reader import SOURCES, Form, at
from .syntax import hidden
from .values import (
    AND,
    COND,
    DO,
    ELSE,
    FN,
    IF,
    LET,
    LETREC,
    OR,
    QUOTE,
    SET,
    WHILE,
    Ast,
    Const,
    LangError,
    Pair,
    S,
    Sym,
    Value,
    to_list,
)

type CType = (
    str | TVar | tuple[Any, ...]
)  # long, (slice t), (struct tag), ... (offshore)
type CEnv = dict[Sym, CType]
type Dest = tuple[Any, ...]  # ("ret",) or ("set", var, label): where a C value goes


#
# (offshore 'name code) translates a closed code value of the form
# (fn (x ...) body) into a C function, for when generated code is to run
# somewhere other than here: "offshoring", as BER MetaOCaml calls it. Only a
# first-order subset translates: integers (int64_t, no bignums), booleans,
# characters and strings (ASCII), let, if/cond/and/or, the primitives in
# _C_PRIMS, and letrec groups of functions that are called directly. Types
# are inferred by unification, so generated code needs no annotations.
#
# A letrec group whose functions only tail-call each other becomes one loop,
# as in the Python back end: a while (1), with a switch when the group has
# more than one function, so that the loop is a natural one (Frama-C's WP
# needs that: roadmap §F, "Verifying the C back end"). Any other group is
# lambda-lifted into static C functions. A kernel carries an ACSL contract
# (valid slices, an inout slice separated from the others, what it assigns,
# variants as trees of valid nodes) and each loop its loop assigns and the
# invariants and variant its shape gives. Hygiene makes every generated name
# unique, so binders map to C names one to one.


class OffshoreError(LangError):
    pass


class TVar:
    """A type variable."""

    __slots__ = ("ref",)

    def __init__(self) -> None:
        self.ref: CType | None = None


class StrLit:
    """A string literal in code being offshored: one object per occurrence,
    so each can be typed on its own."""

    __slots__ = ("s", "t")

    def __init__(self, s: str) -> None:
        self.s = s
        self.t = "str"  # a byte is an integer, so a literal is always a string


def tfind(t: CType) -> CType:
    while isinstance(t, TVar) and t.ref is not None:
        t = t.ref
    return t


def tunify(a: CType, b: CType, where: str) -> None:
    a, b = tfind(a), tfind(b)
    if a is b:
        return
    if isinstance(b, TVar):
        a, b = b, a
    if isinstance(a, TVar):
        a.ref = b
        return
    if (
        isinstance(a, tuple)
        and isinstance(b, tuple)
        and len(a) == len(b)
        and a[0] == b[0]
    ):
        for x, y in zip(a[1:], b[1:]):  # (slice t), (struct name): 27
            tunify(x, y, where)
        return
    if a != b:
        raise OffshoreError(f"{where}: {ctshow(a)} where {ctshow(b)} is needed")


def tres(t: CType) -> str | tuple[Any, ...]:
    """The type t resolved to; what is still unknown defaults to long."""
    t = tfind(t)
    if isinstance(t, TVar):
        return "long"
    if isinstance(t, tuple) and t[0] in ("slice", "mslice"):
        return (t[0], tres(t[1]))
    return t


def tground(t: CType) -> CType | None:
    """t resolved, if nothing in it is still unknown; else None."""
    t = tfind(t)
    if isinstance(t, TVar):
        return None
    if isinstance(t, tuple) and t[0] in ("slice", "mslice"):
        x = tground(t[1])
        return None if x is None else (t[0], x)
    return t


class Inst:
    """One use of a module function in C: a copy of it, typed where it is
    called (38). Copies whose types come out the same are one C function."""

    __slots__ = ("cname", "fn", "g", "pts", "rt")

    def __init__(self, g: Sym, fn: Ast, pts: list[CType], rt: CType) -> None:
        self.g, self.fn, self.pts, self.rt = g, fn, pts, rt
        self.cname = ""

    def key(self) -> tuple[Any, ...]:
        return (self.g, tuple(tres(t) for t in self.pts), tres(self.rt))


class LoopGroup:
    """A letrec group emitted as one loop: while (1), with a switch on sel
    when it has more than one function. Its entry jumps forward to enter;
    a tail call from inside it continues, or, from a loop nested in it,
    jumps forward to next, at the end of its body. No jump goes back but
    the loop's own, so the loop is a natural one, as Frama-C's WP needs."""

    __slots__ = ("enter", "enter_uses", "index", "next", "next_used", "sel")

    def __init__(self, enter: str, nxt: str, sel: str | None, index: dict[Sym, int]) -> None:
        self.enter, self.next, self.sel, self.index = enter, nxt, sel, index
        self.next_used = False
        self.enter_uses = 0


def ctshow(t: CType) -> str:
    t = tfind(t)
    if isinstance(t, TVar):
        return "?"
    if isinstance(t, tuple):
        if t[0] == "slice":
            return f"(slice {ctshow(t[1])})"
        if t[0] == "mslice":
            return f"(inout (slice {ctshow(t[1])}))"
        if t[0] == "variant":
            return f"(variant {t[1].name})"
        return str(t[1].name)
    return {"long": "i64"}.get(t, t)


# Sized integers (48): types of storage (parameters, slice elements, struct
# fields, results, variables), never of arithmetic. Any integer will do
# where an i64 is needed: it widens. A sized place takes a value of its own
# type, narrowed by as-t (checked: out of range is an error, a trap in C) or
# wrap-t (modulo 2^bits), or a constant that fits. A u64 is limited to the
# i64 range, at stage 0 and when C reads one.
SIZED: dict[str, tuple[str, int, int]] = {  # name -> (C type, least, greatest)
    "i8": ("int8_t", -(2**7), 2**7 - 1),
    "i16": ("int16_t", -(2**15), 2**15 - 1),
    "i32": ("int32_t", -(2**31), 2**31 - 1),
    "u8": ("uint8_t", 0, 2**8 - 1),
    "u16": ("uint16_t", 0, 2**16 - 1),
    "u32": ("uint32_t", 0, 2**32 - 1),
    "u64": ("uint64_t", 0, 2**63 - 1),
}
WRAPS = ("i8", "i16", "i32", "u8", "u16", "u32")  # wrap-u64 would leave the i64 range


def sized(t: CType) -> str | None:
    """The sized integer type t is, if it is one."""
    t = tfind(t)
    return t if isinstance(t, str) and t in SIZED else None


def is_int(t: CType) -> bool:
    t = tfind(t)
    return t == "long" or sized(t) is not None


_C_TYPES = {"long": "int64_t", "bool": "bool", "char": "char", "str": "msp_str"} | {
    k: c for k, (c, _, _) in SIZED.items()
}
_C_PRIMS: dict[
    str, tuple[Any, str | None]
] = {  # name -> (argument types, or "n" for any number of longs; result)
    "+": ("n", "long"),
    "-": ("n", "long"),
    "*": ("n", "long"),
    "/": (("long", "long"), "long"),
    "mod": (("long", "long"), "long"),
    "=": (("long", "long"), "bool"),
    "<": (("long", "long"), "bool"),
    ">": (("long", "long"), "bool"),
    "<=": (("long", "long"), "bool"),
    ">=": (("long", "long"), "bool"),
    "eq?": (None, "bool"),
    "equal?": (None, "bool"),  # the surface syntax's == (47): on scalars, C's ==
    "not": (("bool",), "bool"),
    "string-ref": (("str", "long"), "long"),
    "string-length": (("str",), "long"),
    # a vector parameter is a C slice (27): the same code runs at stage 0
    "+%": (("long", "long"), "long"),  # wrapping (36)
    "-%": (("long", "long"), "long"),
    "*%": (("long", "long"), "long"),
    "vector-ref": ("slice", None),
    "vector-length": ("slice", "long"),
    "vector-set!": ("slice", "set"),  # 36: only on an (inout (slice t))
    "unchecked-ref": ("slice", None),  # 28: only the standard library emits it
    "unchecked-set!": ("slice", "set"),  # 42: the same
    "unchecked-add": (("long", "long"), "long"),  # 36: the same
    **{f"as-{t}": (("long",), t) for t in SIZED},  # narrowing (48)
    **{f"wrap-{t}": (("long",), t) for t in WRAPS},
}
_C_CHECKED = {"+": "msp_add", "-": "msp_sub", "*": "msp_mul"}
_C_WRAPPING = {"+%": "+", "-%": "-", "*%": "*"}
C_GET, C_MAKE = hidden("%get"), hidden("%make")  # record-get and make-record, tag known
C_IS, C_TRAP = hidden("%is"), hidden("%trap")  # record-of? on a variant, error (37)
_C_INFIX = {
    "unchecked-add": "+",  # the library vouches that the sum fits (36)
    "+": "+",
    "-": "-",
    "*": "*",
    "=": "==",
    "<": "<",
    ">": ">",
    "<=": "<=",
    ">=": ">=",
    "eq?": "==",
    "equal?": "==",
}
_C_KEYWORDS = {
    "auto",
    "bool",
    "break",
    "case",
    "char",
    "const",
    "continue",
    "default",
    "do",
    "double",
    "else",
    "enum",
    "extern",
    "float",
    "for",
    "goto",
    "if",
    "inline",
    "int",
    "long",
    "register",
    "restrict",
    "return",
    "short",
    "signed",
    "sizeof",
    "static",
    "struct",
    "switch",
    "typedef",
    "union",
    "unsigned",
    "void",
    "volatile",
    "while",
    "true",
    "false",
    "main",
    "msp_str",
}

C_PRELUDE = """\
#ifndef MSP_C_PRELUDE
#define MSP_C_PRELUDE
#include <limits.h>
#include <stdbool.h>
#include <stdint.h>
/* eb's i64 is int64_t: long is 32 bits on 64-bit Windows */
typedef struct { const char *p; int64_t n; } msp_str;
/* A trap (36): an integer overflow, a division by zero or an index out of
   range stops the program, where stage 0 raises an error. Define MSP_TRAP
   before this to do something else (c-load does, to raise the error).
   msp_trap's contract says a trap ends the program: it exits, it doesn't
   return or hang (Frama-C reads abort as not terminating). */
/*@ terminates \\true;
    assigns \\nothing;
    exits \\true;
    ensures \\false; */
#ifdef __FRAMAC__
void msp_trap(const char *what);
#else
_Noreturn static inline void msp_trap(const char *what) {
  (void)what;
  __builtin_trap();
}
#endif
#ifndef MSP_TRAP
#define MSP_TRAP(what) msp_trap(what)
#endif
/* integers are i64 and trap on overflow; +% -% *% wrap (36). GCC's and
   Clang's builtins, or, under MSP_PORTABLE (and for Frama-C, which doesn't
   know them), the same in standard C. */
#if defined(__FRAMAC__) || !defined(__GNUC__)
#define MSP_PORTABLE 1
#endif
#ifdef MSP_PORTABLE
/*@ assigns \\nothing;
    ensures \\result == a + b;
    exits \\true; */
static inline int64_t msp_add(int64_t a, int64_t b) {
  if ((b > 0 && a > INT64_MAX - b) || (b < 0 && a < INT64_MIN - b))
    MSP_TRAP("integer overflow in +");
  return a + b;
}
/*@ assigns \\nothing;
    ensures \\result == a - b;
    exits \\true; */
static inline int64_t msp_sub(int64_t a, int64_t b) {
  if ((b < 0 && a > INT64_MAX + b) || (b > 0 && a < INT64_MIN + b))
    MSP_TRAP("integer overflow in -");
  return a - b;
}
/*@ assigns \\nothing;
    ensures \\result == a * b;
    exits \\true; */
static inline int64_t msp_mul(int64_t a, int64_t b) {
  if (a > 0) {
    if (b > 0) {
      if (a > INT64_MAX / b) MSP_TRAP("integer overflow in *");
    } else if (b < INT64_MIN / a) MSP_TRAP("integer overflow in *");
  } else if (a < 0) {
    if (b > 0) {
      if (a < INT64_MIN / b) MSP_TRAP("integer overflow in *");
    } else if (b != 0 && a < INT64_MAX / b) MSP_TRAP("integer overflow in *");
  }
  return a * b;
}
#else
static inline int64_t msp_add(int64_t a, int64_t b) {
  int64_t r;
  if (__builtin_add_overflow(a, b, &r)) MSP_TRAP("integer overflow in +");
  return r;
}
static inline int64_t msp_sub(int64_t a, int64_t b) {
  int64_t r;
  if (__builtin_sub_overflow(a, b, &r)) MSP_TRAP("integer overflow in -");
  return r;
}
static inline int64_t msp_mul(int64_t a, int64_t b) {
  int64_t r;
  if (__builtin_mul_overflow(a, b, &r)) MSP_TRAP("integer overflow in *");
  return r;
}
#endif
/* msp's / and mod round towards minus infinity; C's towards zero */
/*@ assigns \\nothing;
    exits \\true; */
static inline int64_t msp_div(int64_t a, int64_t b) {
  if (b == 0) MSP_TRAP("division by zero");
  if (a == INT64_MIN && b == -1) MSP_TRAP("integer overflow in /");
  int64_t q = a / b;
  return (a % b != 0 && (a < 0) != (b < 0)) ? q - 1 : q;
}
/*@ assigns \\nothing;
    exits \\true; */
static inline int64_t msp_mod(int64_t a, int64_t b) {
  if (b == 0) MSP_TRAP("division by zero");
  if (b == -1) return 0; /* INT64_MIN % -1 overflows in C */
  int64_t r = a % b;
  return (r != 0 && (r < 0) != (b < 0)) ? r + b : r;
}
/* sized integers (48): as-t narrows, checked; a u64 read is an i64 */
/*@ assigns \\nothing;
    ensures \\result == x;
    exits \\true; */
static inline int8_t msp_as_i8(int64_t x) {
  if (x < INT8_MIN || x > INT8_MAX) MSP_TRAP("as-i8: out of i8 range");
  return (int8_t)x;
}
/*@ assigns \\nothing;
    ensures \\result == x;
    exits \\true; */
static inline int16_t msp_as_i16(int64_t x) {
  if (x < INT16_MIN || x > INT16_MAX) MSP_TRAP("as-i16: out of i16 range");
  return (int16_t)x;
}
/*@ assigns \\nothing;
    ensures \\result == x;
    exits \\true; */
static inline int32_t msp_as_i32(int64_t x) {
  if (x < INT32_MIN || x > INT32_MAX) MSP_TRAP("as-i32: out of i32 range");
  return (int32_t)x;
}
/*@ assigns \\nothing;
    ensures \\result == x;
    exits \\true; */
static inline uint8_t msp_as_u8(int64_t x) {
  if (x < 0 || x > UINT8_MAX) MSP_TRAP("as-u8: out of u8 range");
  return (uint8_t)x;
}
/*@ assigns \\nothing;
    ensures \\result == x;
    exits \\true; */
static inline uint16_t msp_as_u16(int64_t x) {
  if (x < 0 || x > UINT16_MAX) MSP_TRAP("as-u16: out of u16 range");
  return (uint16_t)x;
}
/*@ assigns \\nothing;
    ensures \\result == x;
    exits \\true; */
static inline uint32_t msp_as_u32(int64_t x) {
  if (x < 0 || x > (int64_t)UINT32_MAX) MSP_TRAP("as-u32: out of u32 range");
  return (uint32_t)x;
}
/*@ assigns \\nothing;
    ensures \\result == x;
    exits \\true; */
static inline uint64_t msp_as_u64(int64_t x) {
  if (x < 0 || x > INT64_MAX) MSP_TRAP("as-u64: out of u64 range");
  return (uint64_t)x;
}
/*@ assigns \\nothing;
    ensures \\result == x;
    exits \\true; */
static inline int64_t msp_from_u64(uint64_t x) {
  if (x > (uint64_t)INT64_MAX) MSP_TRAP("a u64 out of i64 range");
  return (int64_t)x;
}
/* a slice index, checked: out of range traps (unless proved: 28) */
/*@ assigns \\nothing;
    ensures \\result == i && 0 <= i < n;
    exits \\true; */
static inline int64_t msp_idx(int64_t i, int64_t n) {
  if (i < 0 || i >= n) MSP_TRAP("index out of range");
  return i;
}
/* a proved index: checked only in a debug build, where a false proof traps
   (42). So is a kernel's precondition that an inout slice shares no memory
   with another slice argument: stage 0 copies, C doesn't. */
#ifdef MSP_CHECK_PROOFS
/*@ assigns \\nothing;
    ensures \\result == i && 0 <= i < n;
    exits \\true; */
static inline int64_t msp_proof(int64_t i, int64_t n) {
  if (i < 0 || i >= n) MSP_TRAP("false proof: index out of range");
  return i;
}
/*@ assigns \\nothing;
    exits \\true; */
static inline void msp_separate(const void *p, int64_t n, const void *q, int64_t m) {
  uintptr_t a = (uintptr_t)p, b = (uintptr_t)q;
  if (n > 0 && m > 0 && a < b + (uintptr_t)m && b < a + (uintptr_t)n)
    MSP_TRAP("an inout slice shares memory with another argument");
}
#define MSP_SEPARATE(x, y) \\
  msp_separate((x).p, (x).n * (int64_t)sizeof *(x).p, (y).p, (y).n * (int64_t)sizeof *(y).p)
#else
#define msp_proof(i, n) (i)
#define MSP_SEPARATE(x, y) ((void)0)
#endif
/* an i64 passed to a C int parameter (39) */
/*@ assigns \\nothing;
    ensures \\result == x;
    exits \\true; */
static inline int msp_i32(int64_t x) {
  if (x < INT_MIN || x > INT_MAX) MSP_TRAP("argument out of int range");
  return (int)x;
}
#endif
"""


SIZED_CTYPES: dict[str, Any] = {
    "i8": ctypes.c_int8,
    "i16": ctypes.c_int16,
    "i32": ctypes.c_int32,
    "u8": ctypes.c_uint8,
    "u16": ctypes.c_uint16,
    "u32": ctypes.c_uint32,
    "u64": ctypes.c_uint64,
    "i64": ctypes.c_int64,
    "bool": ctypes.c_bool,
}


def include_line(header: str, file_dir: str) -> str:
    """#include a header: one next to the program by its path, with
    quotes; any other from the system's (39)."""
    if os.path.exists(os.path.join(file_dir, header)):
        return f'#include "{header}"'
    return f"#include <{header}>"


_CF_TYPES = {"i64": "long", "bool": "bool"} | {t: t for t in SIZED}  # C type -> kernel type

# What a C function requires of its arguments beyond their C types: part
# of its type, so both tiers check it before the call, as they check that
# an i64 fits a C int. The C standard's, for the functions c-import can
# call (scalar arguments): <ctype.h>'s want an unsigned char's value or EOF
# (7.4p1), which Frama-C's libc states as c_uchar_or_eof.
EOF_VALUE = -1  # EOF in every C library c-import has met (glibc, musl, MSVC)
CTYPE_FUNCTIONS = [
    "isalnum", "isalpha", "isblank", "iscntrl", "isdigit", "isgraph", "islower",
    "isprint", "ispunct", "isspace", "isupper", "isxdigit", "tolower", "toupper",
]  # fmt: skip
C_PRECONDITIONS: dict[str, dict[str, tuple[str | None, ...]]] = {
    "ctype.h": {f: ("uchar_or_eof",) for f in CTYPE_FUNCTIONS},
}
C_PRE_CHECKS = {  # name -> (stage 0's test, the error, C's check function)
    "uchar_or_eof": (
        lambda x: 0 <= x <= 255 or x == EOF_VALUE,
        "argument not an unsigned char or EOF",
        """#include <stdio.h>
#ifndef MSP_UCHAR_OR_EOF
#define MSP_UCHAR_OR_EOF
/* an argument a C function wants as an unsigned char's value or EOF (39) */
/*@ assigns \\nothing;
    ensures \\result == x && (0 <= \\result <= UCHAR_MAX || \\result == EOF);
    exits \\true; */
static inline int msp_uchar_or_eof(int64_t x) {
  if (x < INT_MIN || x > INT_MAX) MSP_TRAP("argument out of int range");  /* as stage 0 */
  if (!(0 <= x && x <= UCHAR_MAX) && x != EOF) MSP_TRAP("argument not an unsigned char or EOF");
  return (int)x;
}
#endif""",
    ),
}


class CFunction:
    """A C function, from c-import's reading of its prototype (39). It is
    a value: code calls it only if it was given it, as an argument or a
    persisted value, since nothing else names a C function. At stage 0 it
    is called through ctypes, from the libraries the process has loaded; in
    a kernel it is a call in C."""

    c_signature = True
    pre: tuple[str | None, ...] = ()  # what each argument must be, beyond its C type

    def __init__(self, name: str, params: list[Value], result: Value, header: str) -> None:
        self.name, self.params, self.result, self.header = name, params, result, header
        self.pre = C_PRECONDITIONS.get(header, {}).get(name, ())
        self._f: Any = None

    def __getstate__(self) -> dict[str, Any]:
        return {**self.__dict__, "_f": None}  # the ctypes function is found again

    def kernel_types(self, err: type[LangError] = OffshoreError) -> tuple[list[CType], CType]:
        def kt(t: Value, what: str) -> CType:
            if isinstance(t, Sym) and t.name in _CF_TYPES:
                return _CF_TYPES[t.name]
            raise err(f"{self.name}: its {what} is C type {flat(t)}, which no kernel type is")
        return [kt(t, "parameter") for t in self.params], kt(self.result, "result")

    def __call__(self, *xs: Value) -> Value:
        ps, _ = self.kernel_types(LangError)  # what C passes, so does stage 0
        if len(xs) != len(ps):
            raise LangError(f"arity: {self.name} wants {len(ps)} got {len(xs)}")
        if self._f is None:
            libs = [ctypes.CDLL(None)] + [
                ctypes.CDLL(p) for p in filter(None, [ctypes.util.find_library("m")])
            ]
            f = next((getattr(lib, self.name) for lib in libs if hasattr(lib, self.name)), None)
            if f is None:
                raise LangError(f"{self.name}: no library loaded here defines it")
            f.argtypes = [SIZED_CTYPES[t.name] for t in self.params]
            f.restype = SIZED_CTYPES[self.result.name]
            self._f = f
        for x, t in zip(xs, self.params):  # an argument narrows, checked (48)
            if t.name in SIZED and not SIZED[t.name][1] <= x <= SIZED[t.name][2]:
                kind = "int" if t is S("i32") else t.name
                raise LangError(f"{self.name}: argument out of {kind} range")
        for x, pre in zip(xs, self.pre):
            if pre is not None and not C_PRE_CHECKS[pre][0](x):
                raise LangError(f"{self.name}: {C_PRE_CHECKS[pre][1]}")
        r = self._f(*xs)
        if self.result is S("u64") and r > SIZED["u64"][2]:
            raise LangError(f"{self.name}: a u64 out of i64 range")
        return bool(r) if self.result is S("bool") else r


C_TIMER = """
/* every name here starts with msp_, so the timed expression can use any other */
static double msp_now(void) {
  struct timespec ts;
  clock_gettime(CLOCK_MONOTONIC, &ts);
  return ts.tv_sec + ts.tv_nsec * 1e-9;
}
int main(void) {
  volatile long long msp_sink = 0;
  long long msp_n = 1;
  double msp_dt, msp_best;
  for (;;) {
    double msp_t0 = msp_now();
    for (long long msp_k = 0; msp_k < msp_n; msp_k++) msp_sink += (long long)(CALL);
    msp_dt = msp_now() - msp_t0;
    if (msp_dt >= 0.1) break;
    msp_n *= msp_dt > 0.01 ? 2 : 10;
  }
  msp_best = msp_dt;
  for (int msp_r = 0; msp_r < 2; msp_r++) {
    double msp_t0 = msp_now();
    for (long long msp_k = 0; msp_k < msp_n; msp_k++) msp_sink += (long long)(CALL);
    msp_dt = msp_now() - msp_t0;
    if (msp_dt < msp_best) msp_best = msp_dt;
  }
  printf("%lld %.9g\\n", (long long)(CALL), msp_best / msp_n);
  return 0;
}
"""


def c_name(x: object) -> str:
    s = re.sub(r"\W", "_", x.name if isinstance(x, Sym) else str(x))
    if not s or s[0].isdigit() or s in _C_KEYWORDS:
        s = "_" + s
    return s


def c_indent(lines: list[str]) -> list[str]:
    return ["  " + s for s in lines]


class CGen:
    def __init__(
        self, interp: Interp, name: Sym, lines: bool = False, modules: bool = False
    ) -> None:
        self.I = interp
        self.name = c_name(name)
        self.unit = self.name  # module functions' C names start with it (38)
        self.lines = lines  # emit #line directives: C errors and debuggers land on the generator (29)
        self.at_line: tuple[str, int] | None = None
        self.headers: dict[
            Sym, str
        ] = {}  # tag -> the C header that declares an imported struct
        self.ty: dict[Any, CType] = {}  # binder Sym, or id(list node) -> type
        self.funs: dict[
            Sym, tuple[list[TVar], TVar]
        ] = {}  # letrec function Sym -> (parameter types, result type)
        self.loops: dict[
            Sym, tuple[LoopGroup, list[Sym]]
        ] = {}  # function of an enclosing loop group -> (its group, params)
        self.loop_stack: list[LoopGroup] = []  # the loops being emitted, innermost last
        self.lifted: dict[
            Sym, list[Sym]
        ] = {}  # lifted function Sym -> extra (free) parameters
        self.protos: list[str] = []
        self.defs: list[str] = []
        self.n = 0
        self.owner: dict[
            Sym, Sym | None
        ] = {}  # variable -> the letrec function it is local to (None: the top)
        self.cur: Sym | None = None  # the letrec function being inferred
        # tag -> [(field, type)]: from the kernel's signature (27)
        self.structs: dict[Sym, list[tuple[Sym, CType]] | None] = {}
        # variant -> its cases; a case -> its variant (37). A case's fields
        # are in structs, under the case's name.
        self.variants: dict[Sym, list[Sym]] = {}
        self.stated_: set[Sym] | None = None  # variants whose logic is stated (37)
        self.case_of: dict[Sym, Sym] = {}
        # a record built inside the kernel, not in its signature -> how many
        # fields make-record gave it; its fields' types are inferred (37)
        self.built: dict[Sym, int] = {}
        self.inout: set[Sym] = (
            set()
        )  # parameters passed by pointer: set! writes through
        self.decls: dict[
            Any, str | None
        ] = {}  # C declarations the source needs: key -> text, in order
        self.rep: dict[str, Any] = {
            "loops": [],
            "while loops": 0,
            "static functions": [],
            "structs built": 0,
            "bounds checks": 0,
            "unchecked": 0,
            "string constants": 0,
        }
        self.assigned: set[Sym] = set()  # variables some set! assigns
        # module functions (38): called by name, each call an instance
        self.modules = modules
        self.insts: list[Inst] = []
        self.calls: dict[int, Inst] = {}  # id(call node) -> its instance
        self.memo: dict[tuple[Any, ...], Inst] = {}  # (g, argument types) -> instance
        self.within: list[Inst] = []  # the instances being inferred
        self.built_by: dict[Sym, str] = {}  # a record a kernel builds -> that kernel
        self.cnames: dict[Sym, str] = {}  # a lifted function -> its C name
        self.statics: set[str] = set()  # the C unit's function names
        self.c_calls: dict[int, CFunction] = {}  # id(call node) -> the C function (39)
        self.u64_reads: set[int] = set()  # nodes reading a u64, checked in C (48)
        self.ints: list[tuple[CType, str]] = []  # types to end integers (48)

    # ---- preparation: a fresh tree, cond as nested if, literals unwrapped
    def prep(self, e: Ast) -> Ast:
        r = self._prep(e)
        return at(e, r) if isinstance(r, list) and not isinstance(r, Form) else r

    def _prep(self, e: Ast) -> Ast:
        if isinstance(e, Const):
            if isinstance(e.v, (bool, int, str)):
                return self.prep(e.v)
            if isinstance(e.v, CFunction):
                return e  # a C function the generator was given (39)
            raise OffshoreError(
                f"a value persisted from generation time can't be offshored: {clip(show(e.v), 60)}"
            )
        if isinstance(e, str):
            return StrLit(e)
        if not isinstance(e, list) or not e:
            return e
        if e[0] is COND:
            out = None
            for clause in reversed(e[1:]):
                if clause[0] is ELSE:
                    out = self.prep(clause[1])
                elif out is None:
                    raise OffshoreError("a cond without an else can't be offshored")
                else:
                    out = [IF, self.prep(clause[0]), self.prep(clause[1]), out]
            if out is None:
                raise OffshoreError("an empty cond can't be offshored")
            return out
        if e[0] is LETREC and not isinstance(e[1], list):
            return [LETREC, [[e[1], self.prep(e[2])]], self.prep(e[3])]
        if e[0] is LETREC:
            return [LETREC, [[n, self.prep(r)] for n, r in e[1]], self.prep(e[2])]
        if e[0] in (FN, LET):
            return [e[0], e[1], *[self.prep(x) for x in e[2:]]]
        if e[0] is QUOTE:
            raise OffshoreError(f"quoted data can't be offshored: {clip(flat(e), 60)}")
        h = e[0]
        if (
            self.orig_prim(h, "record-get")
            and len(e) == 4
            and isinstance(e[2], list)
            and e[2][0] is QUOTE
        ):
            return [C_GET, self.prep(e[1]), e[2][1], e[3]]
        if (
            self.orig_prim(h, "make-record")
            and len(e) >= 2
            and isinstance(e[1], list)
            and e[1][0] is QUOTE
        ):
            return [C_MAKE, e[1][1], *[self.prep(x) for x in e[2:]]]
        if (
            self.orig_prim(h, "record-of?")
            and len(e) == 3
            and isinstance(e[2], list)
            and e[2][0] is QUOTE
        ):
            return [C_IS, self.prep(e[1]), e[2][1]]
        if self.orig_prim(h, "error"):
            # a trap: the message, if it starts with a string; what follows
            # it can't be printed in C, so it must be a plain value (37)
            for x in e[2:]:
                if isinstance(x, list) and not (x and x[0] is QUOTE):
                    raise OffshoreError(
                        f"an error's details must be variables or constants: {clip(flat(x), 40)}"
                    )
            msg = e[1] if len(e) > 1 and isinstance(e[1], str) else "error"
            return [C_TRAP, msg]
        if isinstance(h, list) and h and h[0] is LETREC:
            # ((letrec bs f) a ...) -> (letrec bs (f a ...)): genletrec's shape.
            # Hygiene: the arguments can't mention the group's names.
            h = self.prep(h)
            if isinstance(h[2], Sym) and h[2] in {n for n, _ in h[1]}:
                return [LETREC, h[1], [h[2], *[self.prep(x) for x in e[1:]]]]
        return [self.prep(x) for x in e]

    def orig_prim(self, h: Ast, name: str) -> bool:
        return h is S(name) and self.I.glob.get(h) is self.I.orig.get(h)

    def fields(self, tag: Sym, upto: int = 0) -> list[tuple[Sym, CType]]:
        """tag's fields. A record not in the signature is one the kernel
        builds: its fields are named by position, typed by inference, and
        there are as many as reading field upto needs, until make-record
        says (37)."""
        if tag not in self.structs:
            self.structs[tag] = []
            self.built[tag] = -1  # not yet built
            self.built_by[tag] = self.name
        fs = self.structs[tag]
        assert fs is not None  # None only while its own fields' types are read
        if tag in self.built:
            if self.built[tag] >= 0 and upto >= self.built[tag]:
                raise OffshoreError(f"{tag.name} has {self.built[tag]} fields")
            while len(fs) <= upto:
                fs.append((S(f"f{len(fs)}"), TVar()))
        return fs

    def variant_of(self, case: Sym) -> Sym:
        if case not in self.case_of:
            raise OffshoreError(
                f"{case.name} isn't a case of a variant in the kernel's signature"
            )
        return self.case_of[case]

    def sig_type(self, t: Value, top: bool = False) -> CType:
        """A type of the signature, as data: i64 bool str, a sized integer
        (48), (slice t) (struct name ((field t) ...)) and, for a parameter,
        (inout t)."""
        if t in (S("i64"), S("bool"), S("str")) or isinstance(t, Sym) and t.name in SIZED:
            name: str = t.name
            return {"i64": "long"}.get(name, name)
        if isinstance(t, Pair) and t.car is S("slice"):
            return ("slice", self.sig_type(t.cdr.car))
        if isinstance(t, Pair) and t.car is S("inout") and top:
            inner = t.cdr.car
            if isinstance(inner, Pair) and inner.car is S("slice"):
                return ("mslice", self.sig_type(inner.cdr.car))  # writable (36)
            return ("inout", self.sig_type(inner))
        if isinstance(t, Pair) and t.car is S("struct"):
            tag = t.cdr.car
            if tag not in self.structs:
                self.structs[tag] = (
                    None  # a struct may hold itself only through a slice
                )
                if isinstance(
                    t.cdr.cdr.cdr, Pair
                ):  # (struct name fields "header.h"): from c-import
                    self.headers[tag] = t.cdr.cdr.cdr.car
                self.structs[tag] = [
                    (f.car, self.field_type(f.cdr.car, tag))
                    for f in to_list(t.cdr.cdr.car)
                ]
            return ("struct", tag)
        if isinstance(t, Pair) and t.car is S("variant"):
            # (variant name ((case ((field t) ...)) ...)), or (variant name)
            # inside itself: a read-only pointer to a tagged union (37)
            v = t.cdr.car
            if isinstance(t.cdr.cdr, Pair) and v not in self.variants:
                cases = to_list(t.cdr.cdr.car)
                self.variants[v] = [c.car for c in cases]
                for c in cases:
                    self.case_of[c.car] = v
                for c in cases:
                    self.structs[c.car] = [
                        (f.car, self.sig_type(f.cdr.car)) for f in to_list(c.cdr.car)
                    ]
            elif v not in self.variants:
                raise OffshoreError(f"variant {v.name} is used before it's laid out")
            return ("variant", v)
        raise OffshoreError(f"not a kernel type: {show(t)}")

    def field_type(self, t: Value, tag: Sym) -> CType:
        if tag in self.headers and (  # a C header's types
            t is S("cstr")
            or not (
                t in (S("i64"), S("bool"))
                or isinstance(t, Sym)
                and t.name in SIZED
                or isinstance(t, Pair)
                and t.car is S("struct")
            )
        ):
            return ("opaque", flat(t))  # kept, passed along, never computed with
        return self.sig_type(t)

    def c_function(self, h: Ast, env: CEnv) -> CFunction | None:
        """The C function a call's head is: a persisted one, or a module
        variable's value (39)."""
        if isinstance(h, Const):
            return h.v if isinstance(h.v, CFunction) else None
        if isinstance(h, Sym) and h not in env and h not in self.funs:
            v = self.I.glob.get(h)
            return v if isinstance(v, CFunction) else None
        return None

    def is_module_fn(self, h: Sym) -> bool:
        I = self.I
        return (
            self.modules and h in I.fn_asts and I.glob.get(h) is not I.orig.get(h)
        )

    def instance(self, g: Sym, ts: list[CType]) -> Inst:
        """The instance of module function g a call with argument types ts
        uses: inside g, g itself (recursion is at one type); one made
        before at the same types; or a new copy of g, inferred (38)."""
        for inst in reversed(self.within):
            if inst.g is g:
                self.unify_args(inst, ts)
                return inst
        ground = [tground(t) for t in ts]
        key = (g, tuple(ground)) if None not in ground else None
        if key is not None and key in self.memo:
            self.unify_args(self.memo[key], ts)
            return self.memo[key]
        fn = self.prep(canonical(self.I.fn_asts[g])[0])
        if not (isinstance(fn, list) and fn and fn[0] is FN):
            raise OffshoreError(f"{g.name} isn't a function")
        inst = Inst(g, fn, [TVar() for _ in fn[1]], TVar())
        self.unify_args(inst, ts)
        self.insts.append(inst)
        if key is not None:
            self.memo[key] = inst
        self.within.append(inst)
        saved = self.cur
        self.cur = hidden(g.name)  # its parameters are its own, for set!
        try:
            env: CEnv = {}
            for p, t in zip(fn[1], inst.pts):
                self.ty[p] = env[p] = t
                self.owner[p] = self.cur
            tunify(self.infer(fn[2], env), inst.rt, f"the result of {g.name}")
        finally:
            self.cur = saved
            self.within.pop()
        return inst

    def unify_args(self, inst: Inst, ts: list[CType]) -> None:
        if len(inst.pts) != len(ts):
            raise OffshoreError(
                f"{inst.g.name} takes {len(inst.pts)} arguments, called with {len(ts)}"
            )
        for t, p in zip(ts, inst.pts):
            tunify(t, p, f"an argument of {inst.g.name}")

    def is_prim(self, h: Ast, env: CEnv) -> bool:
        return (
            isinstance(h, Sym)
            and h not in env
            and h not in self.funs
            and h.name in _C_PRIMS
            and h in self.I.orig
            and self.I.glob.get(h) is self.I.orig[h]
        )

    # ---- type inference
    def want_long(self, t: CType, where: str) -> None:
        """t, where an i64 is needed: any integer, which widens (48). A
        type still unknown stays so, to be learnt elsewhere, but must end
        an integer."""
        if isinstance(tfind(t), TVar):
            self.ints.append((t, where))
        elif not is_int(t):
            tunify(t, "long", where)

    def store(self, e: Ast, t: CType, want: CType, where: str) -> None:
        """e, of type t, stored where a want is: a sized place takes a type
        whose range is inside its own, or a constant that fits; an i64 one
        takes any integer (48)."""
        w, v = sized(want), sized(t)
        if w and isinstance(e, int) and not isinstance(e, bool):
            if not SIZED[w][1] <= e <= SIZED[w][2]:
                raise OffshoreError(f"{where}: {e} doesn't fit in {w}")
            return
        if v and (
            tfind(want) == "long"
            or w
            and SIZED[w][1] <= SIZED[v][1]
            and SIZED[v][2] <= SIZED[w][2]
        ):
            return
        tunify(t, want, where)

    def join(self, a: Ast, ta: CType, b: Ast, tb: CType, where: str) -> CType:
        """The type of a value that is a's or b's: two integer types meet
        at i64, unless one is a constant fitting the other (48)."""
        x, y = tfind(ta), tfind(tb)
        if sized(x) or sized(y):
            for e, t, other in ((b, y, x), (a, x, y)):
                w = sized(other)
                if (
                    w
                    and isinstance(e, int)
                    and not isinstance(e, bool)
                    and SIZED[w][1] <= e <= SIZED[w][2]
                ):
                    return other
            if x == y:
                return x
            if is_int(x) and is_int(y):
                return "long"
        tunify(ta, tb, where)
        return ta

    def read(self, e: Ast, t: CType) -> CType:
        """The type of node e, which reads a value of type t: C checks a
        u64 fits an i64 (48)."""
        if sized(t) == "u64":
            self.u64_reads.add(id(e))
        return t

    def infer(self, e: Ast, env: CEnv) -> CType:
        t = self._infer(e, env)
        if isinstance(e, list):
            self.ty[id(e)] = t
        return t

    def infer_effect(self, e: Ast, env: CEnv) -> None:
        """e, evaluated for its effect only: an if there is a statement, its
        branches need no common type, and nil is no statement (47: the
        surface syntax's if c: x = e has no else)."""
        if e is None:
            return
        if isinstance(e, list) and e and e[0] is IF and len(e) == 4:
            tunify(self.infer(e[1], env), "bool", "the test of an if")
            self.infer_effect(e[2], env)
            self.infer_effect(e[3], env)
            return
        if isinstance(e, list) and e and e[0] is DO:
            for x in e[1:]:
                self.infer_effect(x, env)
            return
        self.infer(e, env)

    def _infer(self, e: Ast, env: CEnv) -> CType:
        if isinstance(e, bool):
            return "bool"
        if isinstance(e, int):
            if not -(2**63) <= e < 2**63:
                raise OffshoreError(f"{e} doesn't fit in an i64")
            return "long"
        if isinstance(e, StrLit):
            return e.t
        if isinstance(e, Sym):
            if e in env:
                return env[e]
            if e in self.funs:
                raise OffshoreError(
                    f"{e.name} is used as a value: only direct calls to letrec functions can be offshored"
                )
            raise OffshoreError(
                f"{e.name} is not a variable of the generated code (global functions aren't offshored)"
            )
        if not isinstance(e, list) or not e:
            raise OffshoreError(f"can't offshore {clip(flat(e), 60)}")
        h = e[0]
        if h is IF:
            if len(e) != 4:
                raise OffshoreError("an if without an else can't be offshored")
            tunify(self.infer(e[1], env), "bool", "the test of an if")
            t = self.infer(e[2], env)
            return self.join(e[2], t, e[3], self.infer(e[3], env), "the branches of an if")
        if h is AND or h is OR:
            for x in e[1:]:
                tunify(self.infer(x, env), "bool", f"an operand of {h.name}")
            return "bool"
        if h is LET:
            t = self.infer(e[2], env)
            self.ty[e[1]] = t
            self.owner[e[1]] = self.cur
            return self.infer(e[3], {**env, e[1]: t})
        if h is SET:
            x = e[1]
            if x not in env:
                raise OffshoreError(
                    f"set! of {x.name}, which is not a variable of the kernel"
                )
            if self.owner.get(x, False) != self.cur:
                raise OffshoreError(f"set! of {x.name} from inside another function")
            self.assigned.add(x)
            self.store(e[2], self.infer(e[2], env), env[x], f"the value assigned to {x.name}")
            return env[x]
        if h is WHILE:
            tunify(self.infer(e[1], env), "bool", "the test of a while")
            for x in e[2:]:
                self.infer_effect(x, env)
            return "bool"
        if h is DO:
            for x in e[1:-1]:
                self.infer_effect(x, env)
            return self.infer(e[-1], env)
        if h is LETREC:
            for name, rhs in e[1]:
                if not (isinstance(rhs, list) and rhs[0] is FN):
                    raise OffshoreError(
                        f"letrec binds {name.name} to something other than a function"
                    )
                self.funs[name] = ([TVar() for _ in rhs[1]], TVar())
            saved = self.cur
            for name, rhs in e[1]:
                pts, rt = self.funs[name]
                env2 = dict(env)
                self.cur = name
                for p, t in zip(rhs[1], pts):
                    self.ty[p] = env2[p] = t
                    self.owner[p] = name
                self.store(rhs[2], self.infer(rhs[2], env2), rt, f"the result of {name.name}")
            self.cur = saved
            return self.infer(e[2], env)
        if h is FN:
            raise OffshoreError(
                "a function value (closure) can't be offshored, only letrec functions called directly"
            )
        if h is C_GET:
            case = e[2] in self.case_of
            fs = self.fields(e[2], e[3])
            tunify(
                self.infer(e[1], env),
                ("variant", self.case_of[e[2]]) if case else ("struct", e[2]),
                f"the record of {e[2].name}-{fs[e[3]][0].name}",
            )
            return self.read(e, fs[e[3]][1])
        if h is C_IS:
            v = self.variant_of(e[2])
            tunify(self.infer(e[1], env), ("variant", v), f"the {v.name} tested for {e[2].name}")
            return "bool"
        if h is C_TRAP:
            return TVar()  # it doesn't return: any type will do
        if h is C_MAKE:
            if e[1] in self.case_of:
                raise OffshoreError(
                    f"a kernel can't build a {self.case_of[e[1]].name}: it has no heap"
                )
            if e[1] not in self.structs or self.built.get(e[1], 0) < 0:
                self.fields(e[1], len(e) - 3)
                self.built[e[1]] = len(e) - 2
            fs = self.fields(e[1])
            if len(fs) != len(e) - 2:
                raise OffshoreError(f"make-{e[1].name} takes {len(fs)} fields")
            for (f, t), a in zip(fs, e[2:]):
                self.store(a, self.infer(a, env), t, f"field {f.name} of {e[1].name}")
            return ("struct", e[1])
        cf = self.c_function(h, env)
        if cf is not None:
            cpts, crt = cf.kernel_types()
            if len(cpts) != len(e) - 1:
                raise OffshoreError(f"{cf.name} takes {len(cpts)} arguments, called with {len(e) - 1}")
            for a, t in zip(e[1:], cpts):  # a sized parameter narrows, checked
                ta = self.infer(a, env)
                if sized(t):
                    self.want_long(ta, f"an argument of {cf.name}")
                else:
                    tunify(ta, t, f"an argument of {cf.name}")
            self.c_calls[id(e)] = cf
            self.decls.setdefault(("include", cf.header), include_line(cf.header, self.I.file_dir))
            return self.read(e, crt)
        if isinstance(h, Sym) and h not in env and h not in self.funs and self.is_module_fn(h):
            ts = [self.infer(a, env) for a in e[1:]]
            inst = self.instance(h, ts)
            self.calls[id(e)] = inst
            return inst.rt
        if isinstance(h, Sym) and h in self.funs and h not in env:
            pts, rt = self.funs[h]
            if len(pts) != len(e) - 1:
                raise OffshoreError(
                    f"{h.name} takes {len(pts)} arguments, called with {len(e) - 1}"
                )
            for a, t in zip(e[1:], pts):
                self.store(a, self.infer(a, env), t, f"an argument of {h.name}")
            return rt
        if self.is_prim(h, env):
            args, res = _C_PRIMS[h.name]
            ts = [self.infer(a, env) for a in e[1:]]
            if args == "slice":  # vector-ref, vector-length, vector-set!, unchecked-
                arity = {None: 2, "set": 3}.get(res, 1)
                if len(ts) != arity:
                    raise OffshoreError(f"{h.name}: wrong number of arguments")
                elt = TVar()
                s = tfind(ts[0])
                if res == "set":
                    if not (isinstance(s, tuple) and s[0] == "mslice"):
                        raise OffshoreError(
                            f"{h.name} writes only a slice the kernel was given as "
                            "(inout (slice t))"
                        )
                    tunify(s, ("mslice", elt), f"the vector of {h.name}")
                    self.want_long(ts[1], "an index")
                    self.store(e[3], ts[2], elt, f"the value {h.name} writes")
                    return elt
                kind = s[0] if isinstance(s, tuple) and s[0] == "mslice" else "slice"
                tunify(ts[0], (kind, elt), f"the vector of {h.name}")
                if res is None:
                    self.want_long(ts[1], "an index")
                    return self.read(e, elt)
                return res
            assert res is not None  # None only for vector-ref: the element's type
            if args == "n":
                if not ts or (h.name == "-" and len(ts) > 2):
                    raise OffshoreError(f"({h.name}) with {len(ts)} arguments")
                args = ["long"] * len(ts)
            elif args is None:  # eq?, equal?
                if len(ts) != 2:
                    raise OffshoreError(f"{h.name} takes two arguments")
                if is_int(ts[0]) and is_int(ts[1]):  # any two integers (48)
                    self.ty[(h.name, id(e))] = "long"
                    return res
                tunify(ts[0], ts[1], f"the arguments of {h.name}")
                self.ty[(h.name, id(e))] = ts[0]
                return res
            if len(ts) != len(args):
                raise OffshoreError(f"{h.name} takes {len(args)} arguments")
            for t, want in zip(ts, args):
                if want == "long":
                    self.want_long(t, f"an argument of {h.name}")
                else:
                    tunify(t, want, f"an argument of {h.name}")
            return res
        raise OffshoreError(
            f"can't offshore a call to {clip(flat(h), 40)}: only C primitives and letrec functions"
        )

    def ctype(self, t: CType) -> str:
        t = tres(t)
        if isinstance(t, tuple) and t[0] == "opaque":
            raise OffshoreError(
                f"a field of C type {t[1]} can't be computed with in a kernel"
            )
        if isinstance(t, tuple) and t[0] == "struct" and t[1] in self.headers:
            h = self.headers[t[1]]
            self.decls.setdefault(("include", h), include_line(h, self.I.file_dir))
            return f"struct {c_name(t[1])}"
        if isinstance(t, tuple) and t[0] == "struct":
            tag = t[1]
            name = self.struct_name(tag)
            if tag not in self.decls:
                if self.built.get(tag, 0) < 0:
                    raise OffshoreError(
                        f"{tag.name} isn't in the kernel's signature, so its layout is unknown"
                    )
                self.decls[tag] = None  # while its fields' types are declared
                fs = "".join(
                    f" {self.ctype(ft)} {c_name(f)};" for f, ft in self.fields(tag)
                )
                g = f"MSP_STRUCT_{name}"
                del self.decls[tag]  # after its fields' declarations
                self.decls[tag] = (
                    f"#ifndef {g}\n#define {g}\nstruct {name} {{{fs} }};\n#endif"
                )
            return f"struct {name}"
        if isinstance(t, tuple) and t[0] == "variant":
            v = t[1]
            if v not in self.decls:
                for w in self.variants:  # a case may point to any of them
                    self.decls.setdefault(("fwd", w), f"struct {c_name(w)};")
                self.decls[v] = None
                cases = []
                for c in self.variants[v]:
                    fs = "".join(
                        f" {self.ctype(ft)} {c_name(f)};" for f, ft in self.fields(c)
                    )
                    fs = fs or " char empty_;"  # C has no empty struct
                    cases.append(f"    struct {{{fs} }} {c_name(c)};")
                tags = ", ".join(self.tag_name(c) for c in self.variants[v])
                g = f"MSP_VARIANT_{c_name(v)}"
                del self.decls[v]
                self.decls[v] = "\n".join(
                    [
                        f"#ifndef {g}\n#define {g}",
                        f"enum {{ {tags} }};",
                        f"struct {c_name(v)} {{",
                        "  int64_t tag;",
                        "  union {",
                        *cases,
                        "  } u;",
                        "};\n#endif",
                    ]
                )
            return f"const struct {c_name(v)} *"
        if isinstance(t, tuple):  # a slice: a pointer and a length
            elt = self.ctype(t[1])
            writable = t[0] == "mslice"  # (inout (slice t)): vector-set! (36)
            name = ("msp_mslice_" if writable else "msp_slice_") + re.sub(
                r"\W", "", ctshow(t[1]) if is_int(t[1]) else elt.replace("struct ", "").replace("msp_", "")
            )  # an integer element by its eb name: msp_slice_i64
            if name not in self.decls:
                self.decls[name] = (
                    f"#ifndef {name.upper()}\n#define {name.upper()}\n"
                    f"typedef struct {{ {'' if writable else 'const '}{elt} *p; int64_t n; }}"
                    f" {name};\n#endif"
                )
            return name
        return _C_TYPES[t]

    def struct_name(self, tag: Sym) -> str:
        """A record the kernel builds is its own: its C name says whose (37)."""
        return f"{self.built_by[tag]}_{c_name(tag)}" if tag in self.built else c_name(tag)

    def tag_name(self, case: Sym) -> str:
        return f"{c_name(self.case_of[case])}_{c_name(case)}"

    def tmp(self, base: str = "t") -> str:
        self.n += 1
        return f"{base}{self.n}_"  # trailing _: never a generated name

    # ---- which letrec groups are loops
    def tail_only(self, names: set[Sym], e: Ast, tail: bool) -> bool:
        """Is every mention of a function in names a call in tail position?"""
        if isinstance(e, Sym):
            return e not in names
        if not isinstance(e, list) or not e:
            return True
        h = e[0]
        if h is IF:
            return self.tail_only(names, e[1], False) and all(
                self.tail_only(names, x, tail) for x in e[2:]
            )
        if h in (AND, OR, DO):
            return all(self.tail_only(names, x, False) for x in e[1:-1]) and (
                len(e) == 1 or self.tail_only(names, e[-1], tail)
            )
        if h is LET:
            return self.tail_only(names, e[2], False) and self.tail_only(
                names, e[3], tail
            )
        if h is LETREC:
            return all(
                self.tail_only(names, r[2], False) for _, r in e[1]
            ) and self.tail_only(names, e[2], tail)
        if h is FN:
            return self.tail_only(names, e[2], False)
        if h in names:
            return tail and all(self.tail_only(names, a, False) for a in e[1:])
        return all(self.tail_only(names, a, False) for a in e)

    def free_vars(self, e: Ast, bound: set[Sym]) -> set[Sym]:
        if isinstance(e, Sym):
            return set() if e in bound else {e}
        if not isinstance(e, list) or not e:
            return set()
        h = e[0]
        if h is LET:
            return self.free_vars(e[2], bound) | self.free_vars(e[3], bound | {e[1]})
        if h is FN:
            return self.free_vars(e[2], bound | set(e[1]))
        if h is LETREC:
            b2 = bound | {n for n, _ in e[1]}
            out = self.free_vars(e[2], b2)
            for _, r in e[1]:
                out |= self.free_vars(r, b2)
            return out
        out = set()
        for x in e[1:] if h in (IF, AND, OR, DO, SET, WHILE) else e:
            out |= self.free_vars(x, bound)
        return out

    # ---- emission
    def atom(self, e: Ast) -> str:
        if isinstance(e, bool):
            return "true" if e else "false"
        if isinstance(e, int):
            return str(e) if e >= 0 else f"({e})"
        if isinstance(e, StrLit):
            b = e.s.encode()
            if not all(32 <= c < 127 for c in b):
                raise OffshoreError(
                    f"only printable ASCII strings can be offshored: {e.s!r}"
                )
            self.rep["string constants"] += 1
            esc = e.s.replace("\\", "\\\\").replace('"', '\\"')
            return f'((msp_str){{"{esc}", {len(b)}}})'
        if isinstance(e, Sym):
            if e in self.funs:
                raise OffshoreError(f"{e.name} is used as a value")
            return f"(*{c_name(e)})" if e in self.inout else c_name(e)
        raise OffshoreError(f"can't offshore {clip(flat(e), 60)}")

    def mark(self, e: Ast) -> list[str]:
        """A #line directive for e's position, if it moves (29)."""
        if not (self.lines and isinstance(e, Form) and e.pos):
            return []
        f, line = e.pos[0], e.pos[1]
        if (f, line) == self.at_line:
            return []
        self.at_line = (f, line)
        path = SOURCES.get(f)
        if path:
            path = os.path.relpath(path, self.I.file_dir)
        return [f'#line {line} "{path or f}"']

    def resync(self, text: str) -> str:
        """A #line names the next line only: C counts on from there. So
        state the position again before each line of code that would
        otherwise count as a later line of the source (29)."""
        if not self.lines:
            return text
        out: list[str] = []
        cur: tuple[int, str] | None = None
        n: int | None = None
        for line in text.split("\n"):
            m = re.match(r'\s*#line (\d+) (".*")$', line)
            if m:
                cur, n = (int(m.group(1)), m.group(2)), int(m.group(1))
                out.append(line)
                continue
            if cur and n != cur[0] and line.strip() not in ("{", "}", "} else {"):
                out.append(
                    " " * (len(line) - len(line.lstrip())) + f"#line {cur[0]} {cur[1]}"
                )
                n = cur[0]
            out.append(line)
            if n is not None:
                n += 1
        return "\n".join(out)

    def deliver(self, c: str, dest: Dest) -> list[str]:
        if dest[0] == "ret":
            return [f"return {c};"]
        return [f"{dest[1]} = {c};"] + ([f"goto {dest[2]};"] if dest[2] else [])

    def expr(self, e: Ast) -> tuple[list[str], str]:
        """-> (statements to run first, a C expression for e's value)"""
        if isinstance(e, list) and e and e[0] in (LET, DO, SET, WHILE):
            m = self.mark(e)
            s, c = self._expr(e)
            return m + s, c
        return self._expr(e)

    def _expr(self, e: Ast) -> tuple[list[str], str]:
        s, c = self._expr1(e)
        if id(e) in self.u64_reads or isinstance(e, Sym) and sized(self.ty.get(e, "")) == "u64":
            return s, f"msp_from_u64({c})"  # a u64 reads as an i64, checked (48)
        return s, c

    def _expr1(self, e: Ast) -> tuple[list[str], str]:
        if not isinstance(e, list):
            return [], self.atom(e)
        h = e[0]
        if h in (IF, AND, OR):
            if self.simple(e):
                cs = [self.expr(x)[1] for x in e[1:]]
                if h is IF:
                    return [], f"({cs[0]} ? {cs[1]} : {cs[2]})"
                unit = "true" if h is AND else "false"
                cs = [c for c in cs if c != unit]
                if not cs:
                    return [], unit
                return [], "(" + (" && " if h is AND else " || ").join(cs) + ")"
            return self.via_tmp(e)
        if h is LET:
            s1, c1 = self.expr(e[2])
            s2, c2 = self.expr(e[3])
            return s1 + [f"{self.ctype(self.ty[e[1]])} {c_name(e[1])} = {c1};"] + s2, c2
        if h is DO:
            out = []
            for x in e[1:-1]:
                out += self.effect(x)
            s, c = self.expr(e[-1])
            return out + s, c
        if h is SET:
            s, c = self.expr(e[2])
            x = self.atom(e[1])
            return s + [f"{x} = {c};"], x
        if h is C_GET:
            s, c = self.expr(e[1])
            f = c_name(self.fields(e[2])[e[3]][0])
            if e[2] in self.case_of:
                return s, f"{c}->u.{c_name(e[2])}.{f}"
            return s, f"{c}.{f}"
        if h is C_IS:
            s, c = self.expr(e[1])
            return s, f"({c}->tag == {self.tag_name(e[2])})"
        if h is C_TRAP:
            esc = e[1].replace("\\", "\\\\").replace('"', '\\"')
            return [], f'(MSP_TRAP("{esc}"), ({self.ctype(self.ty[id(e)])}){{0}})'
        if h is C_MAKE:
            parts = [self.expr(a) for a in e[2:]]
            self.rep["structs built"] += 1
            return (
                [x for p in parts for x in p[0]],
                f"(({self.ctype(('struct', e[1]))}){{{', '.join(c for _, c in parts)}}})",
            )
        if h is WHILE:
            self.rep["while loops"] += 1
            s, c = self.expr(e[1])
            body = []
            for x in e[2:]:
                body += self.effect(x)
            ann = self.loop_assigns(e[1:], [], [], self.while_variant(e))
            if s:
                return [
                    *ann,
                    "for (;;) {",
                    *c_indent(s + [f"if (!{c}) break;"] + body),
                    "}",
                ], "false"
            return [*ann, f"while ({c}) {{", *c_indent(body), "}"], "false"
        if h is LETREC:
            if self.loopable(e):
                return self.via_tmp(e)
            self.lift_group(e[1])
            return self.expr(e[2])
        if h in self.loops:
            raise OffshoreError(
                f"internal: call to loop function {h.name} not in tail position"
            )
        parts = [self.expr(a) for a in e[1:]]
        stmts = [s for p in parts for s in p[0]]
        args = [c for _, c in parts]
        if id(e) in self.calls:
            return stmts, f"{self.calls[id(e)].cname}({', '.join(args)})"
        if id(e) in self.c_calls:
            cf = self.c_calls[id(e)]
            pres = list(cf.pre) + [None] * (len(args) - len(cf.pre))
            for pre, x in zip(pres, e[1:]):
                if pre is not None and not self.meets(pre, x):
                    self.decls.setdefault(("pre", pre), C_PRE_CHECKS[pre][2])
            args = [
                f"msp_{pre}({a})"  # it checks the C type's range too
                if pre is not None and not self.meets(pre, x)
                else a
                if t.name not in SIZED
                or isinstance(x, int)
                and SIZED[t.name][1] <= x <= SIZED[t.name][2]  # a constant that fits
                else f"msp_i32({a})"
                if t is S("i32")
                else f"msp_as_{t.name}({a})"  # (48)
                for a, t, x, pre in zip(args, cf.params, e[1:], pres)
            ]
            return stmts, f"{cf.name}({', '.join(args)})"
        if h in self.lifted:
            return (
                stmts,
                f"{self.cnames[h]}({', '.join(args + [c_name(v) for v in self.lifted[h]])})",
            )
        name = h.name
        if name in ("/", "mod"):
            return stmts, f"msp_{'div' if name == '/' else 'mod'}({args[0]}, {args[1]})"
        if name == "-" and len(args) == 1:
            return stmts, f"msp_sub(0, {args[0]})"
        if name in _C_CHECKED and len(args) > 1:  # trap on overflow (36)
            c = args[0]
            for a in args[1:]:
                c = f"{_C_CHECKED[name]}({c}, {a})"
            return stmts, c
        if name in _C_WRAPPING:  # modulo 2^64, as unsigned arithmetic (36)
            op = _C_WRAPPING[name]
            return stmts, f"(int64_t)((uint64_t){args[0]} {op} (uint64_t){args[1]})"
        if name == "vector-set!":
            self.rep["bounds checks"] += 1
            return stmts, f"({args[0]}.p[msp_idx({args[1]}, {args[0]}.n)] = {args[2]})"
        if name.startswith("as-"):  # narrowing, checked (48)
            return stmts, f"msp_as_{name[3:]}({args[0]})"
        if name.startswith("wrap-"):  # modulo 2^bits, as C's conversion is
            return stmts, f"(({SIZED[name[5:]][0]}){args[0]})"
        if name == "not":
            return stmts, f"(!{args[0]})"
        if name == "string-ref":
            self.rep["bounds checks"] += 1  # unchecked before 41: a hole
            return stmts, f"((unsigned char){args[0]}.p[msp_idx({args[1]}, {args[0]}.n)])"
        if name == "string-length":
            return stmts, f"{args[0]}.n"
        if name in ("unchecked-ref", "unchecked-set!"):
            # The proof was about these variables: they must keep their
            # values. The index may also be a constant, or a variable plus
            # a constant: a proof covers i + k (40). A debug build checks
            # it anyway (msp_proof, 42).
            ix = e[2]
            if (
                isinstance(ix, list)
                and len(ix) == 3
                and self.orig_prim(ix[0], "unchecked-add")
                and isinstance(ix[2], int)
                and not isinstance(ix[2], bool)
            ):
                ix = ix[1]
            for x in (e[1], ix):
                if isinstance(x, int) and not isinstance(x, bool) and x is ix:
                    continue
                if not isinstance(x, Sym) or x in self.assigned:
                    raise OffshoreError(
                        f"{name} through {clip(flat(x), 30)}, which isn't a variable "
                        "or is assigned: its proof may no longer hold"
                    )
            self.rep["unchecked"] += 1
            at = f"{args[0]}.p[msp_proof({args[1]}, {args[0]}.n)]"
            return stmts, at if name == "unchecked-ref" else f"({at} = {args[2]})"
        if name == "vector-ref":
            self.rep["bounds checks"] += 1
            return stmts, f"{args[0]}.p[msp_idx({args[1]}, {args[0]}.n)]"
        if name == "vector-length":
            return stmts, f"{args[0]}.n"
        if name == "eq?" and tres(self.ty[("eq?", id(e))]) == "str":
            raise OffshoreError("eq? on strings can't be offshored")
        if name == "equal?" and tres(self.ty[("equal?", id(e))]) not in ("long", "bool", "char", *SIZED):
            raise OffshoreError("equal? can be offshored only on integers, bools and bytes")
        if len(args) == 1:
            return stmts, args[0]
        return stmts, "(" + f" {_C_INFIX[name]} ".join(args) + ")"

    def meets(self, pre: str, x: Ast) -> bool:
        """An argument that meets a C function's precondition as it is: a
        constant that does, or for uchar_or_eof a byte, from string-ref."""
        if isinstance(x, int) and not isinstance(x, bool):
            return bool(C_PRE_CHECKS[pre][0](x))
        return pre == "uchar_or_eof" and isinstance(x, list) and bool(x) and self.orig_prim(x[0], "string-ref")

    def effect(self, e: Ast) -> list[str]:
        """Statements that evaluate e for its effect only."""
        if not isinstance(e, list) and not isinstance(e, Sym):
            return []  # a constant, nil included, has no effect
        if isinstance(e, list) and e and e[0] is IF and len(e) == 4 and id(e) not in self.ty:
            s, c = self.expr(e[1])  # an if typed as a statement (infer_effect)
            else_ = self.effect(e[3])
            return s + [
                f"if ({c}) {{",
                *c_indent(self.effect(e[2])),
                *(["} else {", *c_indent(else_)] if else_ else []),
                "}",
            ]
        if isinstance(e, list) and e and e[0] is DO and id(e) not in self.ty:
            return [x for y in e[1:] for x in self.effect(y)]
        s, c = self.expr(e)
        if isinstance(e, list) and e[0] in (SET, WHILE):
            return s  # the assignment or loop is the effect
        return s + [f"(void){c};"]

    def simple(self, e: Ast) -> bool:
        """Can e be one C expression? (no binders, no loop jumps)"""
        if not isinstance(e, list):
            return True
        if e[0] in (LET, LETREC, DO, FN, SET, WHILE) or e[0] in self.loops:
            return False
        return all(self.simple(x) for x in e[1:])

    def via_tmp(self, e: Ast) -> tuple[list[str], str]:
        t = self.tmp()
        return [f"{self.ctype(self.ty[id(e)])} {t};"] + self.stmt(
            e, ("set", t, None)
        ), t

    def stmt(self, e: Ast, dest: Dest) -> list[str]:
        """Statements that compute e and deliver its value to dest: ("ret",)
        returns it; ("set", var, label) assigns it, then jumps to label."""
        m = self.mark(e)
        return m + self._stmt(e, dest)

    def _stmt(self, e: Ast, dest: Dest) -> list[str]:
        if not isinstance(e, list):
            return self.deliver(self.atom(e), dest)
        h = e[0]
        if h is IF:
            return self.if_stmt(e, dest, *self.expr(e[1]))
        if h is AND or h is OR:
            if self.simple(e):
                return self.deliver(self.expr(e)[1], dest)
            if len(e) == 2:
                return self.stmt(e[1], dest)
            # (and a b ...) = (if a (and b ...) #f), and dually for or
            s, c = self.expr(e[1])
            test = c if h is AND else f"!{c}"
            return s + [
                f"if ({test}) {{",
                *c_indent(self.stmt([h, *e[2:]], dest)),
                "} else {",
                *c_indent(self.deliver("false" if h is AND else "true", dest)),
                "}",
            ]
        if h is LET:
            s, c = self.expr(e[2])
            return (
                s
                + [f"{self.ctype(self.ty[e[1]])} {c_name(e[1])} = {c};"]
                + self.stmt(e[3], dest)
            )
        if h is DO:
            out = []
            for x in e[1:-1]:
                out += self.effect(x)
            return out + self.stmt(e[-1], dest)
        if h is LETREC:
            if self.loopable(e):
                return self.loop_group(e, dest)
            self.lift_group(e[1])
            return self.stmt(e[2], dest)
        if h in self.loops:
            return self.tail_call(h, e[1:])
        s, c = self.expr(e)
        return s + self.deliver(c, dest)

    def if_stmt(self, e: Ast, dest: Dest, s: list[str], c: str) -> list[str]:
        """An if whose test is c, after statements s. An if in its else
        whose test is one expression continues it, else if: a match's tests
        read as a chain (37)."""
        out = s + [f"if ({c}) {{", *c_indent(self.stmt(e[2], dest))]
        e = e[3]
        while isinstance(e, list) and e and e[0] is IF:
            m = self.mark(e)
            s, c = self.expr(e[1])
            if s:
                return out + ["} else {", *c_indent(m + self.if_stmt(e, dest, s, c)), "}"]
            out += m + [f"}} else if ({c}) {{", *c_indent(self.stmt(e[2], dest))]
            e = e[3]
        return out + ["} else {", *c_indent(self.stmt(e, dest)), "}"]

    def loopable(self, e: Ast) -> bool:
        names = {n for n, _ in e[1]}
        return all(
            self.tail_only(names, r[2], True) for _, r in e[1]
        ) and self.tail_only(names, e[2], True)

    def loop_group(self, e: Ast, dest: Dest) -> list[str]:
        end = []
        if dest[0] == "set" and dest[2] is None:
            label = self.tmp("done")
            dest = ("set", dest[1], label)
            end = [f"{label}:;"]
        fns = e[1]
        g = LoopGroup(
            c_name(fns[0][0]),
            self.tmp("next"),
            self.tmp("at") if len(fns) > 1 else None,
            {name: k for k, (name, _) in enumerate(fns)},
        )
        decls = []
        params: list[Sym] = []
        for name, rhs in fns:
            self.loops[name] = (g, rhs[1])
            params += rhs[1]
            decls += [f"{self.ctype(self.ty[p])} {c_name(p)};" for p in rhs[1]]
            self.rep["loops"].append(
                (c_name(name), [ctshow(tres(self.ty[p])) for p in rhs[1]])
            )
        if g.sel:
            decls.append(f"int {g.sel} = 0;")
        entry = self.stmt(e[2], dest)
        if entry and entry[-1] == f"goto {g.enter};":  # it falls into the loop
            entry.pop()
            g.enter_uses -= 1
        self.loop_stack.append(g)
        try:
            if g.sel is None:
                body = self.stmt(fns[0][1][2], dest)
            else:
                body = [f"switch ({g.sel}) {{"]
                for k, (_, rhs) in enumerate(fns):
                    body += [f"case {k}: {{", *c_indent(self.stmt(rhs[2], dest)), "}"]
                body.append("}")
        finally:
            self.loop_stack.pop()
        if g.next_used:
            body.append(f"{g.next}:;")
        extra = [g.sel] if g.sel else []
        if dest[0] == "set":
            extra.append(dest[1])
        loop = [
            *([f"{g.enter}:;"] if g.enter_uses else []),
            *self.loop_assigns([rhs[2] for _, rhs in fns], params, extra, self.counter_facts(e)),
            "while (1) {",
            *c_indent(body),
            "}",
        ]
        return ["{", *c_indent(decls + entry + loop), "}"] + end

    def loop_assigns(
        self, bodies: list[Ast], params: list[Sym], extra: list[str], facts: list[str]
    ) -> list[str]:
        """A loop's ACSL annotation: facts (its invariants and variant, if
        known) and its loop assigns: its parameters, and what its bodies may
        write that is declared outside it (variables set!, the elements of
        the inout slices they reach)."""
        sets: list[Sym] = []
        bound: set[Sym] = set(params)
        slices: list[Sym] = []

        def mslice(v: Sym) -> bool:
            t = tres(self.ty[v]) if v in self.ty else None
            return isinstance(t, tuple) and t[0] == "mslice"

        def walk(e: Ast) -> None:
            if isinstance(e, Sym):
                if mslice(e) and e not in slices:
                    slices.append(e)
                for v in self.lifted.get(e, ()):  # what a lifted call passes on
                    walk(v)
                return
            if not isinstance(e, list) or not e:
                return
            h = e[0]
            if h is LET:
                bound.add(e[1])
            elif h is FN:
                bound.update(e[1])
            elif h is LETREC:
                for _, r in e[1]:
                    bound.update(r[1])
            elif h is SET and e[1] not in sets:
                sets.append(e[1])
            for x in e:
                walk(x)

        for b in bodies:
            walk(b)
        names = [c_name(p) for p in params] + extra
        for v in sets:
            if v not in bound:
                names.append(f"*{c_name(v)}" if v in self.inout else c_name(v))
        names += [f"{c_name(v)}.p[0 .. {c_name(v)}.n - 1]" for v in slices if v not in bound]
        clauses = [f"loop invariant {f};" for f in facts if not f.startswith("variant ")]
        clauses.append(f"loop assigns {', '.join(names) or '\\nothing'};")
        clauses += [f"loop {f};" for f in facts if f.startswith("variant ")]
        return [f"/*@ {' '.join(clauses)} */"]

    # ---- loop facts (ACSL), from the loop's shape: a counter that starts
    # at a value and steps by one, tested against a bound, neither of which
    # the loop assigns. That is what the library's proofs build (fold-index,
    # s-indices, s-windows, s-guarded: 28, 40, 42), and what a guard before
    # the loop proved about the bound stays known, since the loop doesn't
    # assign what it is about. So the counter's least value is an invariant
    # and its distance to the bound a variant.
    def acsl(self, e: Ast, env: dict[Sym, tuple[str, set[Sym]] | None]) -> tuple[str, set[Sym]] | None:
        """e, a pure integer or boolean expression, as an ACSL term, and
        the variables it reads; None if it isn't one."""
        if isinstance(e, bool):
            return ("\\true" if e else "\\false"), set()
        if isinstance(e, int):
            return (str(e) if e >= 0 else f"({e})"), set()
        if isinstance(e, Sym):
            if e in env:
                return env[e]
            if e in self.funs or e not in self.ty or e in self.inout:
                return None
            return c_name(e), {e}
        if not isinstance(e, list) or not e:
            return None
        h = e[0]
        if h is LET:
            x = self.acsl(e[2], env)
            return self.acsl(e[3], {**env, e[1]: x})
        parts = [self.acsl(a, env) for a in e[1:]]
        if any(x is None for x in parts):
            return None
        cs = [x[0] for x in parts if x is not None]
        used = set().union(*(x[1] for x in parts if x is not None))
        if h is IF and len(cs) == 3:
            return f"({cs[0]} ? {cs[1]} : {cs[2]})", used
        if h is AND or h is OR:
            return "(" + (" && " if h is AND else " || ").join(cs) + ")", used
        if not isinstance(h, Sym) or h in self.ty or h in self.funs:
            return None
        ops = {"+": "+", "unchecked-add": "+", "-": "-", "*": "*", "<": "<",
               "<=": "<=", ">": ">", ">=": ">=", "=": "=="}  # fmt: skip
        if h.name in ("vector-length", "string-length") and self.orig_prim(h, h.name):
            if isinstance(e[1], Sym) and e[1] not in env:
                return f"{cs[0]}.n", used
            return None
        if h.name == "not" and self.orig_prim(h, "not") and len(cs) == 1:
            return f"!{cs[0]}", used
        if h.name in ops and self.orig_prim(h, h.name) and cs:
            if h.name == "-" and len(cs) == 1:
                return f"(-{cs[0]})", used
            if len(cs) == 1:
                return cs[0], used
            if h.name in ("+", "unchecked-add", "-", "*") or len(cs) == 2:
                return "(" + f" {ops[h.name]} ".join(cs) + ")", used
        return None

    def step(self, p: Sym, a: Ast) -> int | None:
        """How a tail call's argument a moves p: 0 (it is p), 1 (p + 1)."""
        if a is p:
            return 0
        if (
            isinstance(a, list)
            and len(a) == 3
            and (self.orig_prim(a[0], "+") or self.orig_prim(a[0], "unchecked-add"))
            and (a[1] is p and a[2] == 1 or a[2] is p and a[1] == 1)
            and not isinstance(a[1], bool)
            and not isinstance(a[2], bool)
        ):
            return 1
        return None

    def tests(
        self, body: Ast, ps: list[Sym], name: Sym
    ) -> list[tuple[Sym, tuple[str, set[Sym]], bool]]:
        """The loop body's tests that stop it, first, of a counter against
        a bound, after the lets before them: (if (>= i bound) stop ...), or
        (if (< i bound) ... stop), > and <= the same, or (if (= i bound)
        stop ...), in a chain of ifs. -> [(counter, bound, exact)]: exact
        if it stops only at the bound, so that i <= bound must be an
        invariant for the variant to hold."""
        env: dict[Sym, tuple[str, set[Sym]] | None] = {}
        while isinstance(body, list) and body and body[0] is LET:
            env[body[1]] = self.acsl(body[2], env)
            body = body[3]
        out = []
        while isinstance(body, list) and len(body) == 4 and body[0] is IF:
            t = body[1]
            if not (isinstance(t, list) and len(t) == 3 and t[1] in ps):
                break
            exact = self.orig_prim(t[0], "=") or self.orig_prim(t[0], "equal?")
            if self.orig_prim(t[0], ">=") or self.orig_prim(t[0], ">") or exact:
                stop, go = body[2], body[3]
            elif self.orig_prim(t[0], "<") or self.orig_prim(t[0], "<="):
                go, stop = body[2], body[3]
            else:
                break
            b = self.acsl(t[2], env)
            if name in self.free_vars(stop, set()) or b is None:
                break  # the branch that stops calls the loop
            out.append((t[1], b, exact))
            body = go
        return out

    def calls_to(self, name: Sym, e: Ast) -> list[list[Any]]:
        if not isinstance(e, list) or not e:
            return []
        out = [e] if e[0] is name else []
        for x in e:
            out += self.calls_to(name, x)
        return out

    def counter_facts(self, e: Ast) -> list[str]:
        """A loop group's invariants and variant, if it is one function
        entered by a call: each integer parameter that starts at a value
        the loop doesn't assign and never decreases is at least that value;
        a test that stops the loop, first, of one that always steps by one
        against a bound the loop doesn't assign gives the variant."""
        if len(e[1]) != 1:
            return []
        name, rhs = e[1][0]
        ps, entry = list(rhs[1]), e[2]
        if not (isinstance(entry, list) and entry and entry[0] is name and len(entry) == len(ps) + 1):
            return []
        fixed = self.assigned | set(ps)  # what the loop may assign
        calls = self.calls_to(name, rhs[2])
        steps = {p: [self.step(p, c[1 + k]) for c in calls] for k, p in enumerate(ps)}
        facts = []
        for k, p in enumerate(ps):
            start = self.acsl(entry[1 + k], {})
            if (
                tres(self.ty[p]) == "long"
                and start is not None
                and not start[1] & fixed
                and None not in steps[p]
                and any(steps[p])
            ):
                facts.append(f"{start[0]} <= {c_name(p)}")
        for p, (bound, bvars), exact in self.tests(rhs[2], ps, name):
            if steps[p] and all(x == 1 for x in steps[p]) and not bvars & fixed:
                if exact:  # holds if the start is at most the bound
                    facts.append(f"{c_name(p)} <= {bound}")
                facts.append(f"variant {bound} - {c_name(p)}")
                break
        for p in ps:  # every variant value in a kernel is a tree (37)
            if self.tree(p):
                facts.append(f"msp_ok_{self.tree(p)}({c_name(p)})")
        tree = self.shrinks(name, ps, rhs[2])
        if tree is not None and not any(f.startswith("variant ") for f in facts):
            facts.append(f"variant msp_size_{self.tree(tree)}({c_name(tree)})")
        return facts

    def while_variant(self, e: Ast) -> list[str]:
        """A while loop's variant: (while (< v bound) ... (set! v (+ v 1))),
        the set! at the top of the body and the only one of v."""
        t = e[1]
        if not (isinstance(t, list) and len(t) == 3 and self.orig_prim(t[0], "<") and isinstance(t[1], Sym)):
            return []
        v = t[1]
        b = self.acsl(t[2], {})
        sets = [x for x in e[2:] if isinstance(x, list) and x and x[0] is SET and x[1] is v]
        if b is None or b[1] & self.assigned or len(sets) != 1 or self.step(v, sets[0][2]) != 1:
            return []
        if sum(1 for x in self.calls_to(SET, [*e[2:]]) if x[1] is v) != 1:
            return []
        return [f"variant {b[0]} - {c_name(v)}"]

    # ---- variants (37): a variant a kernel is given is a finite tree of
    # valid nodes. msp_ok_V says so of a node, and so of its parts; each part
    # has less of the measure msp_size_V (its height). A loop or recursion
    # that goes on only with a part of a variant ends.
    def tree(self, p: Sym) -> str | None:
        """p's variant's C name, if p is a variant whose logic is stated."""
        t = tres(self.ty[p]) if p in self.ty else None
        if isinstance(t, tuple) and t[0] == "variant" and self.stated(t[1]):
            return c_name(t[1])
        return None

    def lets(self, e: Ast) -> dict[Sym, Ast]:
        out: dict[Sym, Ast] = {}
        if isinstance(e, list) and e:
            if e[0] is LET:
                out[e[1]] = e[2]
            for x in e:
                out.update(self.lets(x))
        return out

    def part_of(self, p: Sym, a: Ast, lets: dict[Sym, Ast]) -> bool:
        """a is a field of p of p's variant: one of p's parts, which has
        less of p's measure."""
        while isinstance(a, Sym) and a in lets and a not in self.assigned:
            a = lets[a]
        if not (isinstance(a, list) and len(a) == 4 and a[0] is C_GET and a[1] is p):
            return False
        return tres(self.fields(a[2])[a[3]][1]) == tres(self.ty[p])

    def shrinks(self, name: Sym, ps: list[Sym], body: Ast) -> Sym | None:
        """The variant parameter every call to name, in body, passes a part
        of; None if there is no call or no such parameter."""
        calls = [c for c in self.calls_to(name, body) if len(c) == len(ps) + 1]
        if not calls:
            return None
        lets = self.lets(body)
        for k, p in enumerate(ps):
            if self.tree(p) and all(self.part_of(p, c[1 + k], lets) for c in calls):
                return p
        return None

    def measure(self, name: Sym, ps: list[Sym], body: Ast) -> str | None:
        """A recursive function's decreases clause, if it recurses on a
        part of a variant."""
        p = self.shrinks(name, ps, body)
        return f"msp_size_{self.tree(p)}({c_name(p)})" if p else None

    def variant_parts(self, v: Sym) -> list[tuple[Sym, Sym, Sym]]:
        """v's fields that are variants: [(case, field, its variant)]."""
        out = []
        for c in self.variants[v]:
            for f, ft in self.fields(c):
                t = tres(ft)
                if isinstance(t, tuple) and t[0] == "variant":
                    out.append((c, f, t[1]))
        return out

    def stated(self, v: Sym) -> bool:
        """Whether CGen states v's logic: not for variants that point to
        each other, which ACSL can't define one before the other (only as
        axioms, which WP reads without the allocation \\valid needs)."""
        if self.stated_ is None:
            graph = {w: [x for _, _, x in self.variant_parts(w)] for w in self.variants}
            self.stated_ = {g[0] for g in self.sccs(list(self.variants), graph) if len(g) == 1}
        return v in self.stated_

    def variant_logic(self) -> list[str]:
        """The ACSL logic of the variants declared, each after those it
        points to: msp_ok_V, defined, says a node is valid memory and so
        are its parts; msp_size_V, a measure, has an axiom that a part has
        less of it. The axiom holds of every finite tree, with its height;
        that a C caller passes one is the caller's obligation."""
        declared = [k for k in self.decls if isinstance(k, Sym) and k in self.variants]
        graph = {v: [w for _, _, w in self.variant_parts(v)] for v in declared}
        out = []
        for group in self.sccs(declared, graph):
            if len(group) > 1 or not self.stated(group[0]):
                continue
            v = group[0]
            n, parts = c_name(v), [(c, f, w) for c, f, w in self.variant_parts(v) if self.stated(w)]
            cases: dict[Sym, list[tuple[str, str]]] = {}
            for c, f, w in parts:
                cases.setdefault(c, []).append((f"x->u.{c_name(c)}.{c_name(f)}", c_name(w)))
            ok = f"predicate msp_ok_{n}{{L}}(struct {n} *x) =\n  \\valid_read(x)" + "".join(
                f"\n  && (x->tag == {self.tag_name(c)} ==> "
                + " && ".join(f"msp_ok_{w}({x})" for x, w in xs) + ")"
                for c, xs in cases.items()
            ) + ";"  # ACSL types have no const
            lines = ok.split("\n")
            if parts:
                reads = ", ".join(["x->tag", *dict.fromkeys(x for xs in cases.values() for x, _ in xs)])
                size = [
                    f"axiomatic msp_{n}_size {{",
                    f"  logic integer msp_size_{n}{{L}}(struct {n} *x) reads {reads};",
                    f"  axiom msp_size_{n}_parts{{L}}: \\forall struct {n} *x; msp_ok_{n}(x) ==>",
                    f"    0 <= msp_size_{n}(x)",
                    *(
                        f"    && (x->tag == {self.tag_name(c)} ==> "
                        + " && ".join(f"msp_size_{w}({x}) < msp_size_{n}(x)" for x, w in xs) + ")"
                        for c, xs in cases.items()
                    ),
                    "    ;",
                    "}",
                ]
                lines += size
            g = f"MSP_LOGIC_{n}"
            body = "\n".join("    " + ln for ln in lines)
            out.append(f"#ifndef {g}\n#define {g}\n/*@\n{body}\n*/\n#endif")
        return out

    @staticmethod
    def sccs(vs: list[Sym], edges: dict[Sym, list[Sym]]) -> list[list[Sym]]:
        """The strongly connected components of the graph, each after those
        it has edges to (Tarjan's)."""
        index: dict[Sym, int] = {}
        low: dict[Sym, int] = {}
        stack: list[Sym] = []
        out: list[list[Sym]] = []

        def visit(v: Sym) -> None:
            index[v] = low[v] = len(index)
            stack.append(v)
            for w in edges.get(v, []):
                if w not in edges:
                    continue
                if w not in index:
                    visit(w)
                    low[v] = min(low[v], low[w])
                elif w in stack:
                    low[v] = min(low[v], index[w])
            if low[v] == index[v]:
                group = []
                while True:
                    w = stack.pop()
                    group.append(w)
                    if w is v:
                        break
                out.append(sorted(group, key=vs.index))
        for v in vs:
            if v not in index:
                visit(v)
        return out

    def tail_call(self, h: Sym, args: list[Any]) -> list[str]:
        g, params = self.loops[h]
        if len(params) != len(args):
            raise OffshoreError(f"{h.name} takes {len(params)} arguments")
        stmts, new = [], []
        for p, a in zip(params, args):
            s, c = self.expr(a)
            stmts += s
            if c != c_name(p):
                new.append((p, c))
        # A parameter needs a temporary only if a later new value reads it.
        direct, late = [], []
        for k, (p, c) in enumerate(new):
            if any(re.search(rf"\b{c_name(p)}\b", c2) for _, c2 in new[k + 1 :]):
                t = self.tmp()
                stmts.append(f"{self.ctype(self.ty[p])} {t} = {c};")
                late.append(f"{c_name(p)} = {t};")
            else:
                direct.append(f"{c_name(p)} = {c};")
        if g.sel:
            late.append(f"{g.sel} = {g.index[h]};")
        if self.loop_stack and self.loop_stack[-1] is g:
            jump = "continue;"
        elif g in self.loop_stack:  # from a loop nested in g's
            g.next_used = True
            jump = f"goto {g.next};"
        else:  # from the group's entry: forward, into the loop
            g.enter_uses += 1
            jump = f"goto {g.enter};"
        out = stmts + direct + late + [jump]
        return out if not stmts else ["{", *c_indent(out), "}"]

    def lift_group(self, bs: list[Any]) -> None:
        names = {n for n, _ in bs}
        free = set()
        for _, rhs in bs:
            free |= self.free_vars(rhs[2], set(rhs[1]) | names)
        for v in free:
            if v in self.inout:
                raise OffshoreError(
                    f"{v.name} is an inout parameter, used inside another function"
                )
            if v in self.loops:
                raise OffshoreError(
                    f"{v.name} is a loop, and is called from a function that isn't"
                )
            free = free | set(self.lifted.get(v, ()))  # calls pass their extras on
        # variables only: primitives and functions aren't passed
        extra = sorted(
            (v for v in free if v in self.ty and v not in self.funs),
            key=lambda v: v.name,
        )
        for n, _ in bs:
            self.lifted[n] = extra
            self.cnames[n] = self.static_name(c_name(n))
        saved, saved_stack = self.loops, self.loop_stack
        self.loops, self.loop_stack = {}, []
        try:
            for n, rhs in bs:
                ps = list(rhs[1]) + extra
                sig = (
                    f"static {self.ctype(self.funs[n][1])} {self.cnames[n]}("
                    + (
                        ", ".join(f"{self.ctype(self.ty[p])} {c_name(p)}" for p in ps)
                        or "void"
                    )
                    + ")"
                )
                self.protos.append(sig + ";")
                self.rep["static functions"].append(self.cnames[n])
                self.at_line = None  # C counts a function's lines from its own #line
                contract, _ = self.contract(
                    ps, self.ty, kernel=False, rt=self.funs[n][1],
                    decreases=self.measure(n, list(rhs[1]), rhs[2]),
                )  # fmt: skip
                self.defs.append(
                    "\n".join([*contract, sig + " {", *c_indent(self.stmt(rhs[2], ("ret",))), "}"])
                )
        finally:
            self.loops, self.loop_stack = saved, saved_stack

    def static_name(self, base: str) -> str:
        """A C function name no other function of the unit has: a clash
        takes the name of the kernel it is in (38)."""
        name = base
        if name in self.statics:
            name = f"{self.name}__{base}"
        n = 1
        while name in self.statics:
            n += 1
            name = f"{self.name}__{base}_{n}"
        self.statics.add(name)
        return name

    def infer_kernel(
        self, name: Sym, ast: Ast, sig: Value = None, result: Value = None
    ) -> tuple[str, Ast, CEnv, CType]:
        """Infer a kernel's types: -> (C name, its prepared fn, parameter
        types, result type). sig, if given, is the list of parameter types
        as data, and result the result's (27); otherwise they are inferred."""
        self.name = c_name(name)
        self.statics.add(self.name)
        types = (
            [self.sig_type(t, top=True) for t in to_list(sig)]
            if sig is not None
            else None
        )
        rtype = self.sig_type(result) if result is not None else None
        e = self.prep(ast)
        if not (isinstance(e, list) and e and e[0] is FN):
            raise OffshoreError(
                "offshore expects code for a function, (fn (x ...) body)"
            )
        if types is not None and len(types) != len(e[1]):
            raise OffshoreError(
                f"the signature has {len(types)} types for {len(e[1])} parameters"
            )
        env = {}
        for k, p in enumerate(e[1]):
            t = types[k] if types else TVar()
            if isinstance(t, tuple) and t[0] == "inout":
                self.inout.add(p)
                t = t[1]
            env[p] = t
            self.owner[p] = None  # the kernel's own: set! may assign them
        self.ty.update(env)
        self.cur = None
        rt = self.infer(e[2], env)
        if rtype is not None:
            self.store(e[2], rt, rtype, f"the result of {self.name}")
        for t, where in self.ints:
            if not isinstance(tfind(t), TVar) and not is_int(t):
                tunify(t, "long", where)
        return self.name, e, env, rt

    def emit_instances(self) -> None:
        """Name the instances of module functions, one C function for each
        set of types: g alone, or g__types if g is used at more than one
        (38), and write each once."""
        keys: dict[Sym, list[tuple[Any, ...]]] = {}
        first: dict[tuple[Any, ...], Inst] = {}
        for inst in self.insts:
            k = inst.key()
            if k not in first:
                first[k] = inst
                keys.setdefault(inst.g, []).append(k)
        names: dict[tuple[Any, ...], str] = {}
        for g, ks in keys.items():
            for k in ks:
                base = f"{self.unit}__{c_name(g)}"
                if len(ks) > 1:
                    base += "__" + "_".join(
                        re.sub(r"\W+", "_", ctshow(t)).strip("_") for t in k[1]
                    )
                names[k] = self.static_name(base)
        for inst in self.insts:
            inst.cname = names[inst.key()]
        saved = self.loops, self.name, self.loop_stack
        self.loops, self.loop_stack = {}, []
        try:
            for k, inst in first.items():
                fn = inst.fn
                sig = (
                    f"static {self.ctype(inst.rt)} {inst.cname}("
                    + (
                        ", ".join(f"{self.ctype(self.ty[p])} {c_name(p)}" for p in fn[1])
                        or "void"
                    )
                    + ")"
                )
                self.protos.append(sig + ";")
                self.rep["static functions"].append(inst.cname)
                self.name = inst.cname  # a clash inside takes its name
                self.at_line = None
                contract, _ = self.contract(
                    fn[1], self.ty, kernel=False, rt=inst.rt,
                    decreases=self.measure(inst.g, list(fn[1]), fn[2]),
                )  # fmt: skip
                self.defs.append(
                    "\n".join([*contract, sig + " {", *c_indent(self.stmt(fn[2], ("ret",))), "}"])
                )
        finally:
            self.loops, self.name, self.loop_stack = saved

    def emit_kernel(self, name: str, e: Ast, env: CEnv, rt: CType) -> tuple[str, str]:
        """-> (the kernel's prototype, its definition)"""
        self.name = name
        params = [
            f"{self.ctype(env[p])} {'*' if p in self.inout else ''}{c_name(p)}"
            for p in e[1]
        ]
        proto = f"{self.ctype(rt)} {name}({', '.join(params) or 'void'})"
        self.at_line = None
        contract, separate = self.contract(e[1], env, rt=rt)
        body = separate + self.stmt(e[2], ("ret",))
        return proto, self.resync(
            "\n".join([*contract, proto + " {", *c_indent(body), "}"])
        )

    def contract(
        self,
        params: list[Sym],
        env: CEnv,
        kernel: bool = True,
        rt: CType | None = None,
        decreases: str | None = None,
    ) -> tuple[list[str], list[str]]:
        """A function's ACSL contract: each slice is valid memory for its
        length, each variant a tree of valid nodes (msp_ok_V), what a
        kernel writes shares memory with no other argument (inside a
        kernel, eb code may pass one slice twice), it assigns only that
        (unless it calls C functions, whose effects are unknown), a
        variant it returns is a tree too, and it may exit (a trap). A
        recursion over a variant decreases its size. -> (the contract,
        statements that check the separation in a debug build)."""
        args: list[tuple[str, str, bool]] = []  # (C name, region, writable)
        trees = []
        for p in params:
            n, t = c_name(p), tres(env[p])
            if isinstance(t, tuple) and t[0] == "variant" and self.stated(t[1]):
                trees.append(f"requires msp_ok_{c_name(t[1])}({n});")
            if p in self.inout:
                args.append((n, n, True))
            elif t == "str" or isinstance(t, tuple) and t[0] in ("slice", "mslice"):
                args.append((n, f"{n}.p + (0 .. {n}.n - 1)", t[0] == "mslice"))
        lines = []
        for n, r, w in args:
            if r == n:
                lines.append(f"requires \\valid({n});")
            else:
                lines.append(f"requires 0 <= {n}.n && \\{'valid' if w else 'valid_read'}({r});")
        separate = []
        for k, (n, r, w) in enumerate(args):
            for n2, r2, w2 in args[k + 1 :]:
                if (w or w2) and kernel:
                    lines.append(f"requires \\separated({r}, {r2});")
                    if r != n and r2 != n2:
                        separate.append(f"MSP_SEPARATE({n}, {n2});")
        lines += trees
        if decreases:
            lines.append(f"decreases {decreases};")
        if not self.c_calls:
            writes = [f"{n}.p[0 .. {n}.n - 1]" if r != n else f"*{n}" for n, r, w in args if w]
            lines.append(f"assigns {', '.join(writes) or '\\nothing'};")
        rtr = tres(rt) if rt is not None else None
        if isinstance(rtr, tuple) and rtr[0] == "variant" and self.stated(rtr[1]):
            lines.append(f"ensures msp_ok_{c_name(rtr[1])}(\\result);")
        lines.append("exits \\true;")
        return ["/*@ " + "\n    ".join(lines) + " */"], separate

    def assemble(self, kernels: list[str]) -> str:
        parts = [d for d in self.decls.values() if d] + self.variant_logic()
        if self.protos:
            parts.append("\n".join(self.protos))
        parts += [self.resync(d) for d in self.defs]
        return "\n\n".join(parts + kernels) + "\n"

    def header(self, protos: list[str]) -> str:
        """The declarations a C caller needs: not the records a kernel
        builds for itself (37)."""
        return (
            "\n\n".join(
                [
                    *(d for k, d in self.decls.items() if d and k not in self.built),
                    *self.variant_logic(),
                    *(p + ";" for p in protos),
                ]
            )
            + "\n"
        )

    def function(
        self, ast: Ast, sig: Value = None, result: Value = None
    ) -> tuple[str, list[CType], CType]:
        """-> (C source, parameter types, result type) of one kernel."""
        name, e, env, rt = self.infer_kernel(S(self.name), ast, sig, result)
        self.emit_instances()
        self.proto, text = self.emit_kernel(name, e, env, rt)
        ptypes: list[CType] = [
            ("inout", tres(env[p])) if p in self.inout else tres(env[p]) for p in e[1]
        ]
        return self.assemble([text]), ptypes, tres(rt)

    def units(self, kernels: list[tuple[Sym, Ast, Value, Value]]) -> tuple[str, str]:
        """Several kernels as one C unit (38): -> (header, source). A module
        function they reach is in it once for each set of types it is used
        at, and each declaration once."""
        plans = [self.infer_kernel(*k) for k in kernels]
        self.emit_instances()
        protos, texts = [], []
        for plan in plans:
            p, t = self.emit_kernel(*plan)
            protos.append(p)
            texts.append(t)
        return self.header(protos), self.assemble(texts)
