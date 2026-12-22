#include <stdio.h>
static int escapes(double cr, double ci) {
  double zr = 0, zi = 0;
  for (int k = 0; k < 100; k++) {
    if (zr * zr + zi * zi > 4.0) return 1;
    double t = zr * zr - zi * zi + cr;
    zi = 2.0 * zr * zi + ci, zr = t;
  }
  return 0;
}
int main(void) {
  long acc = 0;
  for (int y = 0; y < 400; y++) for (int x = 0; x < 400; x++) acc += escapes(x / 200.0 - 1.5, y / 200.0 - 1.0);
  printf("%ld\n", acc);
  return 0;
}
