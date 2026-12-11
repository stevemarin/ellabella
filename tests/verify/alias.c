/* tests/verify: a C caller passing the same array as a (slice t) and an
   (inout (slice t)). Stage 0 copies an inout; C doesn't, so the kernel
   computes something else. A kernel's contract requires the two separated;
   built with MSP_CHECK_PROOFS it checks that, and the aliased call traps.
   Prints both. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#ifdef MSP_CHECK_PROOFS
#define MSP_TRAP(w) (printf("trap: %s\n", (w)), exit(0))
#endif
#include "build/kernels.c"
static void show(const char *what, int64_t *v, int n) {
  printf("%-34s", what);
  for (int i = 0; i < n; i++) printf(" %lld", (long long)v[i]);
  printf("\n");
}
int main(void) {
  int64_t a[5] = {1, 2, 3, 4, 5}, copy[5], out[5];
  memcpy(copy, a, sizeof a);
  reverse_into((msp_slice_i64){copy, 5}, (msp_mslice_i64){out, 5});
  show("reverse, separate (= stage 0):", out, 5);
  reverse_into((msp_slice_i64){a, 5}, (msp_mslice_i64){a, 5});
  show("reverse, out aliases xs:", a, 5);
  int64_t s[6] = {0, 1, 4, 9, 16, 25}, s2[6] = {0, 1, 4, 9, 16, 25}, o[6] = {0};
  smooth_guarded((msp_slice_i64){s, 6}, (msp_mslice_i64){o, 6});
  show("smooth, separate (= stage 0):", o, 6);
  smooth_guarded((msp_slice_i64){s2, 6}, (msp_mslice_i64){s2, 6});
  show("smooth, out aliases a:", s2, 6);
  return 0;
}
