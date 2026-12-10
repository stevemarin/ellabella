/* The C program for experiment 29: hand-written, using what 29 emitted. */
#include <stdio.h>
#include <time.h>
#include "build/29-kernels.h"

int main(void) {
  time_t t0 = 365 * 86400 + 86399; /* 1971-01-01 23:59:59 UTC */
  struct tm *t = gmtime(&t0);
  tm_print(t);
  printf("tm_seconds: %ld\n", tm_seconds(*t));
  long xs[] = {3, -1, 4, 1, 50, 9, 2, 6};
  printf("clamp_sum: %ld\n", clamp_sum((msp_slice_long){xs, 8}, 0, 5));
  printf("sq_evens: %ld\n", sq_evens((msp_slice_long){xs, 8}));
  return 0;
}
