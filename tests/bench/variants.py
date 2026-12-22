"""What an optimization would pay, measured on a unit by hand (121).

    TMPDIR=DIR ./eb prog.ella                       # its units built into DIR/eb-c-UID/
    python3 tests/bench/variants.py DIR/eb-c-UID/UNIT.so.c nor1 nopos ...
    TMPDIR=DIR ./eb prog.ella                       # the same run, loading the rewritten unit

c-compile reuses a unit's .so by its name (its C's digest), so rewriting the C
after the runtime and rebuilding the .so in place makes the next run load it.
The original is kept as UNIT.so.c.orig, and each call starts from it. Edits:
nor1 (R1's guards gone), nopos (no position stores), inline (fixnum + - < in
place), nocond (a test's bool check gone), nogen (deopt and generating known
false), noframe (no region of the function's own), unbox (the floats
benchmark's escapes with its floats unboxed, by hand). Not a harness: what it
builds is wrong for code, meters and errors; it says what a change would save.
"""
import pathlib
import re
import subprocess
import sys

src = pathlib.Path(sys.argv[1])
orig = pathlib.Path(str(src) + ".orig")
if not orig.exists():
    orig.write_text(src.read_text())
text = orig.read_text()
mark = "/* a hosted unit (experiments 50, 51)"
i = text.index(mark)
head, unit = text[:i], text[i:]


def close(t, i):  # the index after the paren matching t[i] == "("
    d = 0
    while True:
        d += {"(": 1, ")": -1}.get(t[i], 0)
        i += 1
        if d == 0:
            return i


def strip_r1(t):  # (eb_any_code(..) ? eb_r1(..) : X) -> X
    out, i = [], 0
    while True:
        j = t.find("(eb_any_code(", i)
        if j < 0:
            return "".join(out) + t[i:]
        end = close(t, j)
        inner = t[j + 1 : end - 1]
        k = close(inner, inner.index("eb_r1(") + 5)
        x = inner[inner.index(" : ", k) + 3 :]
        out.append(t[i:j])
        out.append(x)
        i = end


for v in sys.argv[2:]:
    if v == "nor1":
        unit = strip_r1(unit)
    elif v == "nopos":
        unit = re.sub(r"^\s*eb_pos = \"[^\"]*\";\n", "", unit, flags=re.M)
    elif v == "inline":
        head += r"""
#define EB_FADD(a, b) ({ V _a = (a), _b = (b); long _r; (EB_ISFIX(_a) & EB_ISFIX(_b)) && !__builtin_add_overflow((long)_a, (long)_b - 1, &_r) ? (V)_r : eb_add(_a, _b); })
#define EB_FSUB(a, b) ({ V _a = (a), _b = (b); long _r; (EB_ISFIX(_a) & EB_ISFIX(_b)) && !__builtin_sub_overflow((long)_a, (long)_b - 1, &_r) ? (V)_r : eb_sub(_a, _b); })
#define EB_FLT(a, b) ({ V _a = (a), _b = (b); (EB_ISFIX(_a) & EB_ISFIX(_b)) ? EB_BOOL((long)_a < (long)_b) : eb_lt(_a, _b); })
"""
        unit = unit.replace("eb_add(", "EB_FADD(").replace("eb_sub(", "EB_FSUB(").replace("eb_lt(", "EB_FLT(")
    elif v == "nocond":
        unit = re.sub(r"eb_cond\(([^,()]+), \"\w+\"\)", r"(\1 == EB_TRUE)", unit)
    elif v == "nogen":
        unit = unit.replace("EB_BOOL(eb_deopt())", "EB_FALSE").replace("EB_BOOL(eb_generating())", "EB_FALSE")
    elif v == "noframe":  # a function that keeps nothing it allocates: no region of its own
        unit = unit.replace("  EB_ENTER;\n", "").replace("return EB_LEAVE(", "return (")
    elif v == "unbox":  # escapes' floats in registers: unboxed once at entry, a fixnum back
        a = unit.index("static V g_escapes(V v_cr_1, V v_ci_2, V v_zr_3, V v_zi_4, V v_k_5) {")
        b = unit.index("\n}\n", a) + 3
        unit = unit[:a] + """static V g_escapes(V v_cr_1, V v_ci_2, V v_zr_3, V v_zi_4, V v_k_5) {
  double cr = eb_fval_of(v_cr_1), ci = eb_fval_of(v_ci_2), zr = eb_fval_of(v_zr_3), zi = eb_fval_of(v_zi_4);
  for (long k = EB_UNFIX(v_k_5);; k++) {
    if (k == 100) return EB_FIX(0);
    if (zr * zr + zi * zi > 4.0) return EB_FIX(1);
    double t = zr * zr - zi * zi + cr;
    zi = 2.0 * zr * zi + ci, zr = t;
  }
}
""" + unit[b:]
    else:
        sys.exit("unknown " + v)
src.write_text(head + unit)
out = str(src)[:-2]
cmd = f"cc -O2 -std=c11 -D_POSIX_C_SOURCE=199309L -Wall -shared -fPIC -Wl,-Bsymbolic -o '{out}' '{src}' -lm"
r = subprocess.run(cmd, shell=True, capture_output=True, text=True)
if r.returncode:
    sys.exit(r.stderr[-3000:])
