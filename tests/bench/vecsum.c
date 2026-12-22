#include <stdio.h>
#include <stdlib.h>
int main(void) {
  long n = 1000000, *w = malloc(n * sizeof *w), acc = 0;
  for (long i = 0; i < n; i++) w[i] = i;
  for (int k = 0; k < 50; k++) for (long i = 0; i < n; i++) acc += w[i];
  printf("%ld\n", acc);
  return 0;
}
