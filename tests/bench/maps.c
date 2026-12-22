#include <stdio.h>
int main(void) { /* a table, as a hash map of 1,000 small keys would be */
  static long m[1000];
  static char has[1000];
  long size = 0;
  for (long i = 0; i < 1000000; i++) {
    long k = i * 7919 % 1000;
    if (!has[k]) has[k] = 1, size++;
    m[k]++;
  }
  printf("%ld %ld\n", size, m[7]);
  return 0;
}
