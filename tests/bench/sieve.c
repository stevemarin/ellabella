#include <stdio.h>
#include <stdlib.h>
int main(void) {
  long n = 500000, count = 0;
  char *b = malloc(n);
  for (long i = 0; i < n; i++) b[i] = 1;
  for (long i = 2; i < n; i++)
    if (b[i]) { count++; for (long j = i * i; j < n; j += i) b[j] = 0; }
  printf("%ld\n", count);
  return 0;
}
