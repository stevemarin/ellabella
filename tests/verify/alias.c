/* tests/verify: a C caller passing the same array as a (slice t) and an
   (inout (slice t)). Stage 0 copies an inout; C doesn't, so the kernel
   computes something else. Prints both. */
#include <stdio.h>
#include <string.h>
#include "build/kernels.c"
static void show(const char *what, long *v, int n) {
  printf("%-34s", what); for (int i = 0; i < n; i++) printf(" %ld", v[i]); printf("\n");
}
int main(void) {
  long a[5] = {1, 2, 3, 4, 5}, copy[5], out[5];
  memcpy(copy, a, sizeof a);
  reverse_into((msp_slice_long){copy, 5}, (msp_mslice_long){out, 5});
  show("reverse, separate (= stage 0):", out, 5);
  reverse_into((msp_slice_long){a, 5}, (msp_mslice_long){a, 5});
  show("reverse, out aliases xs:", a, 5);
  long s[6] = {0, 1, 4, 9, 16, 25}, s2[6] = {0, 1, 4, 9, 16, 25}, o[6] = {0};
  smooth_guarded((msp_slice_long){s, 6}, (msp_mslice_long){o, 6});
  show("smooth, separate (= stage 0):", o, 6);
  smooth_guarded((msp_slice_long){s2, 6}, (msp_mslice_long){s2, 6});
  show("smooth, out aliases a:", s2, 6);
  return 0;
}
