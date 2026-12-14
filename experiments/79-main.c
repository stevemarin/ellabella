/* The C program for experiment 79: hand-written, calling the kernels
   `ellabella2 79-slices.msp` writes to build/79-slices.h and .c. Its first
   argument says how it builds the slice it passes:
     array   MSP_SLICE(msp_slice_i64, xs): the length counted by sizeof
     wrong   (msp_slice_i64){xs, 1000}: by hand, and wrong (xs has 5)
     heap    a malloc'd array, its length by hand, and wrong
   Built with -DPOINTER, it passes a pointer to MSP_SLICE, which doesn't
   compile. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "build/79-slices.h"

int main(int argc, char **argv) {
  int64_t xs[] = {1, 2, 3, 4, 5};
  int64_t out[5] = {0};
  const char *how = argc > 1 ? argv[1] : "array";
  msp_slice_i64 s;
  if (strcmp(how, "array") == 0) {
    s = MSP_SLICE(msp_slice_i64, xs);
    int64_t last = prefix_sums(s, MSP_SLICE(msp_mslice_i64, out));
    printf("prefix sums:");
    for (int i = 0; i < 5; i++) printf(" %ld", (long)out[i]);
    printf("  (last %ld)\n", (long)last);
  } else if (strcmp(how, "wrong") == 0) {
    s = (msp_slice_i64){xs, 1000};
  } else {
    int64_t *h = malloc(5 * sizeof *h);
    for (int i = 0; i < 5; i++) h[i] = i + 1;
    s = (msp_slice_i64){h, 6};
  }
#ifdef POINTER
  int64_t *p = xs;
  s = MSP_SLICE(msp_slice_i64, p);
#endif
  printf("sum of squares: %ld\n", (long)sum_squares(s));
  return 0;
}
