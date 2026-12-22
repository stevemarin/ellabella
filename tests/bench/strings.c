#include <stdio.h>
#include <stdlib.h>
#include <string.h>
int main(void) {
  long n = 200000, cap = n * 12, len = 0, total = 0;
  char *t = malloc(cap);
  for (long i = 0; i < n; i++) len += sprintf(t + len, i ? "\n%ld" : "%ld", i * 7);
  for (char *p = t, *end = t + len; p < end;) {
    char *q;
    total += strtol(p, &q, 10);
    p = q + 1;
  }
  printf("%ld\n", total);
  return 0;
}
