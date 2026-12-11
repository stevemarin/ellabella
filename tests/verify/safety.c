/* tests/verify, with CBMC. Bounded safety: every kernel, for every input
   up to length N, has no undefined behaviour before it returns or traps.
   A trap ends the path. Slices are valid for their length: what a C caller
   must give. */
#include <stdlib.h>
#ifndef __CPROVER
/* CBMC declares its built-ins; other compilers (clangd) need them declared */
void __CPROVER_assume(_Bool assumption);
void __CPROVER_assert(_Bool assertion, const char *description);
#endif
#ifndef N
#define N 3 /* the bound: tests/verify.py passes -DN */
#endif
#define MSP_TRAP(w) __CPROVER_assume(0)
#include "build/kernels.c"
int64_t nondet_i64(void);
static msp_slice_i64 ro(void) {
  int64_t n = nondet_i64(); __CPROVER_assume(0 <= n && n <= N);
  int64_t *p = malloc(n * sizeof(int64_t)); __CPROVER_assume(p != 0);  /* exactly n: any overrun is caught */
  for (int64_t i = 0; i < n; i++) p[i] = nondet_i64();
  return (msp_slice_i64){p, n};
}
static msp_mslice_i64 rw(void) {
  int64_t n = nondet_i64(); __CPROVER_assume(0 <= n && n <= N);
  int64_t *p = malloc(n * sizeof(int64_t)); __CPROVER_assume(p != 0);
  for (int64_t i = 0; i < n; i++) p[i] = nondet_i64();
  return (msp_mslice_i64){p, n};
}
void h_dot(void)    { msp_slice_i64 a = ro(), b = ro(); dot_indices(a, b); }
void h_conv(void)   { msp_slice_i64 w = ro(), x = ro(); conv3_proved(w, x); }
void h_lookup(void) { msp_slice_i64 t = ro(); lookup_guarded(t, nondet_i64()); }
void h_smooth(void) { msp_slice_i64 a = ro(); msp_mslice_i64 o = rw(); smooth_guarded(a, o); }
void h_add(void)    { msp_slice_i64 a = ro(), b = ro(); msp_mslice_i64 o = rw(); add_into(a, b, o); }
void h_gather(void) { msp_slice_i64 a = ro(), p = ro(); msp_mslice_i64 o = rw(); gather(a, p, o); }
void h_reverse(void){ msp_slice_i64 a = ro(); msp_mslice_i64 o = rw(); reverse_into(a, o); }
