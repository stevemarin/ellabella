/* 130a: the rest of what a header says, for experiments/130a-c-claims.msp */
#include <stdlib.h>
/* write_only: C fills the first n elements of out */
__attribute__((access(write_only, 1, 2)))
static inline long buf_fill(long *out, long n, long k) {
  for (long i = 0; i < n; i++) out[i] = k * i;
  return n;
}
/* read_write: C doubles them in place */
__attribute__((access(read_write, 1, 2)))
static inline long buf_double(long *xs, long n) { for (long i = 0; i < n; i++) xs[i] *= 2; return n; }
/* pure: no effects; reads xs, which a loop that doesn't write it can hoist */
__attribute__((pure, access(read_only, 1, 2)))
static inline long buf_sum(const long *xs, long n) { long s = 0; for (long i = 0; i < n; i++) s += xs[i]; return s; }
/* const: a loop hoists it whatever the loop writes */
__attribute__((const)) static inline long buf_scale(long k) { return k * 1000; }
/* its result is the point of calling it */
__attribute__((warn_unused_result)) static inline long buf_checked(long x) { return x < 0 ? -1 : x; }
/* an object and what frees it: gcc's malloc(dealloc, k) */
typedef struct box { long v; } box;
static inline void box_free(box *b) { free(b); }
static inline void box_drop(box *b) { (void)b; }
__attribute__((malloc, malloc(box_free, 1), returns_nonnull)) static inline box *box_new(void) {
  box *b = calloc(1, sizeof *b);
  if (!b) abort();
  return b;
}
static inline long box_get(const box *b) { return b->v; }
static inline void box_set(box *b, long v) { b->v = v; }
