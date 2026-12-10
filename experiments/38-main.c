/* The C program for experiment 38: hand-written, using the unit 38 emitted, build/geometry. */
#include <stdio.h>
#include "build/geometry.h"

int main(void) {
  struct point ps[] = {{0, 0}, {3, 4}, {3, 10}, {-5, 4}};
  msp_slice_point path = {ps, 4};
  long xs[] = {3, -1, 4, 1, 50, 9, 2, 6};
  msp_slice_long v = {xs, 8};
  printf("path_length2: %ld\n", path_length2(path));
  printf("last_gap: %ld\n", last_gap(v, path));
  printf("clamped_sum: %ld\n", clamped_sum(v, 0, 20));
  printf("nearest: %ld\n", nearest(path, ps[2]));
  return 0;
}
