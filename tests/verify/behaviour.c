/* tests/verify, with CBMC (its z3 backend: SAT times out on 64-bit * and /).
   Bounded behaviour: for all inputs up to length N, each kernel traps
   exactly when the stage-0 meaning raises, and otherwise returns (and
   writes) what it means. The specs are written from eb's semantics, not
   from the generated C: floor division, i64 arithmetic that raises. */
#include <stdlib.h>
#include <stdbool.h>
#ifndef __CPROVER
/* CBMC declares its built-ins; other compilers (clangd) need them declared */
void __CPROVER_assume(_Bool assumption);
void __CPROVER_assert(_Bool assertion, const char *description);
#endif
#ifndef N
#define N 3 /* the bound: tests/verify.py passes -DN */
#endif
static bool spec_raises;
#define MSP_TRAP(w) (__CPROVER_assert(spec_raises, "traps only where stage 0 raises"), __CPROVER_assume(0))
#include "build/kernels.c"
int64_t nondet_i64(void);
static int64_t *arr(int64_t n) {
  int64_t *p = malloc(n * sizeof(int64_t)); __CPROVER_assume(p != 0);
  for (int64_t i = 0; i < n; i++) p[i] = nondet_i64();
  return p;
}
static int64_t len(void) { int64_t n = nondet_i64(); __CPROVER_assume(0 <= n && n <= N); return n; }
/* eb's checked arithmetic: raise on overflow */
static int64_t add(int64_t a, int64_t b) { int64_t r; if (__builtin_add_overflow(a, b, &r)) spec_raises = true; return r; }
static int64_t sub(int64_t a, int64_t b) { int64_t r; if (__builtin_sub_overflow(a, b, &r)) spec_raises = true; return r; }
static int64_t mul(int64_t a, int64_t b) { int64_t r; if (__builtin_mul_overflow(a, b, &r)) spec_raises = true; return r; }
static int64_t fdiv(int64_t a, int64_t b) {  /* floor division, as stage 0 */
  if (b == 0 || (a == INT64_MIN && b == -1)) { spec_raises = true; return 0; }
  int64_t q = a / b; return (a % b != 0 && ((a < 0) != (b < 0))) ? q - 1 : q;
}
static int64_t fmod_(int64_t a, int64_t b) { if (b == 0) { spec_raises = true; return 0; }
  if (b == -1) return 0; int64_t r = a % b; return (r != 0 && ((r < 0) != (b < 0))) ? r + b : r; }

void b_dot(void) {   /* sum of a[i] * b[i] over the shorter */
  int64_t na = len(), nb = len(); int64_t *a = arr(na), *b = arr(nb);
  int64_t s = 0, n = na < nb ? na : nb;
  for (int64_t i = 0; i < n && !spec_raises; i++) s = add(s, mul(a[i], b[i]));
  int64_t r = dot_indices((msp_slice_i64){a, na}, (msp_slice_i64){b, nb});
  __CPROVER_assert(!spec_raises && r == s, "dot: the value stage 0 gives");
}
void b_lookup(void) { /* t[i] + (t[i+1] - t[i]) * f / 256, i = x / 256, f = x mod 256 */
  int64_t nt = len(); int64_t *t = arr(nt); int64_t x = nondet_i64();
  int64_t i = fdiv(x, 256), f = fmod_(x, 256), want = 0;
  if (i < 0 || i + 2 > nt) spec_raises = true;
  else want = add(t[i], fdiv(mul(sub(t[i + 1], t[i]), f), 256));
  int64_t r = lookup_guarded((msp_slice_i64){t, nt}, x);
  __CPROVER_assert(!spec_raises && r == want, "lookup: the value stage 0 gives");
}
void b_smooth(void) { /* out[i] = a[i-1] + a[i+1] - 2a[i], 1 <= i < n-1; error if out is shorter */
  int64_t na = len(), no = len(); int64_t *a = arr(na), *out = arr(no), *want = malloc(no * sizeof(int64_t));
  __CPROVER_assume(want != 0);
  for (int64_t i = 0; i < no; i++) want[i] = out[i];
  int64_t count = 0;
  if (na - 1 > 1 && no < na) spec_raises = true;
  for (int64_t i = 1; i < na - 1 && !spec_raises; i++) { want[i] = sub(add(a[i - 1], a[i + 1]), mul(2, a[i])); count++; }
  int64_t r = smooth_guarded((msp_slice_i64){a, na}, (msp_mslice_i64){out, no});
  __CPROVER_assert(!spec_raises && r == count, "smooth: the count");
  for (int64_t i = 0; i < no; i++) __CPROVER_assert(out[i] == want[i], "smooth: what it writes");
}
