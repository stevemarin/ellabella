/* 128: growing a vector of N words four ways, then freezing it.
   cc -O2 tests/bench/growth.c -o growth && ./growth  (see memory.md, 128)
   realloc   doubling, as runtime/eb.c's builders (glibc remaps large blocks with mremap)
   mremap    doubling an mmap'd block with mremap(MAYMOVE): the kernel moves page tables, not bytes
   reserve   a 16 GiB range reserved once (MAP_NORESERVE), committed by touch, the rest given back at freeze
   copy      doubling with malloc and memcpy, as a bump arena without realloc would */
#define _GNU_SOURCE
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <time.h>
#include <unistd.h>
typedef unsigned long V;
static double now(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return t.tv_sec * 1e9 + t.tv_nsec; }
static long rss_kb(void) { /* resident now */
  FILE *f = fopen("/proc/self/statm", "r"); long a, b; if (fscanf(f, "%ld %ld", &a, &b) != 2) b = 0; fclose(f);
  return b * (sysconf(_SC_PAGESIZE) / 1024);
}
static volatile V sink;
static double by_realloc(long n, long *frz) {
  double t0 = now(); long cap = 8; V *p = malloc(cap * sizeof(V));
  for (long i = 0; i < n; i++) { if (i == cap) p = realloc(p, (cap *= 2) * sizeof(V)); p[i] = i; }
  double t1 = now(); p = realloc(p, n * sizeof(V)); *frz = (long)(now() - t1);
  sink = p[n - 1]; free(p); return now() - t0;
}
static double by_copy(long n, long *frz) {
  double t0 = now(); long cap = 8; V *p = malloc(cap * sizeof(V));
  for (long i = 0; i < n; i++) { if (i == cap) { V *q = malloc((cap *= 2) * sizeof(V)); memcpy(q, p, i * sizeof(V)); free(p); p = q; } p[i] = i; }
  double t1 = now(); V *q = malloc(n * sizeof(V)); memcpy(q, p, n * sizeof(V)); free(p); p = q; *frz = (long)(now() - t1); /* freeze!'s copy, before 127 */
  sink = p[n - 1]; free(p); return now() - t0;
}
static double by_mremap(long n, long *frz) {
  double t0 = now(); long cap = 512; /* a page */
  V *p = mmap(0, cap * sizeof(V), PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
  for (long i = 0; i < n; i++) { if (i == cap) { p = mremap(p, cap * sizeof(V), 2 * cap * sizeof(V), MREMAP_MAYMOVE); cap *= 2; } p[i] = i; }
  double t1 = now(); long keep = (n * sizeof(V) + 4095) & ~4095L; p = mremap(p, cap * sizeof(V), keep, 0); *frz = (long)(now() - t1);
  sink = p[n - 1]; munmap(p, keep); return now() - t0;
}
static long reserve_rss;
static double by_reserve(long n, long *frz) {
  double t0 = now(); long res = 1L << 34; /* 16 GiB of address space, nothing committed */
  V *p = mmap(0, res, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS | MAP_NORESERVE, -1, 0);
  for (long i = 0; i < n; i++) p[i] = i;
  double t1 = now(); long keep = (n * sizeof(V) + 4095) & ~4095L;
  madvise((char *)p + keep, res - keep, MADV_DONTNEED); /* freeze!: the rest given back (none was touched) */
  *frz = (long)(now() - t1); reserve_rss = rss_kb();
  sink = p[n - 1]; munmap(p, res); return now() - t0;
}
int main(void) {
  struct { const char *name; double (*f)(long, long *); } ways[] = {
    {"copy", by_copy}, {"realloc", by_realloc}, {"mremap", by_mremap}, {"reserve", by_reserve}};
  long sizes[] = {1000, 100000, 10000000};
  printf("%-8s %10s %12s %12s\n", "way", "n", "ns/push", "freeze ns");
  for (int s = 0; s < 3; s++)
    for (int w = 0; w < 4; w++) {
      double best = 1e300; long fz = 0, f;
      long reps = sizes[s] < 100000 ? 2000 : sizes[s] < 1000000 ? 50 : 5;
      for (long r = 0; r < reps; r++) { double t = ways[w].f(sizes[s], &f); if (t < best) best = t, fz = f; }
      printf("%-8s %10ld %12.2f %12ld\n", ways[w].name, sizes[s], best / sizes[s], fz);
    }
  /* many at once: 1000 reserved ranges of 16 GiB each is 16 TiB of the 128 TiB a process has */
  int k = 0; for (; k < 10000; k++) if (mmap(0, 1L << 34, PROT_NONE, MAP_PRIVATE | MAP_ANONYMOUS | MAP_NORESERVE, -1, 0) == MAP_FAILED) break;
  printf("16 GiB ranges reservable at once: %d%s\n", k, k == 10000 ? " (stopped at 10000)" : "");
  return 0;
}
