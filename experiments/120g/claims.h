/* 120g: headers' claims, true and false, for experiments/120g-c-claims-checked.msp */
#include <stdlib.h>
/* pure, as it says */
__attribute__((pure, access(read_only, 1, 2)))
static inline long total(const long *xs, long n) { long s = 0; for (long i = 0; i < n; i++) s += xs[i]; return s; }
/* pure, but for the count of its calls, which only doubled(x) of a negative x shows */
__attribute__((pure, noinline)) static long doubled(long x) {
  static long calls;
  if (x < 0) return __atomic_load_n(&calls, __ATOMIC_RELAXED);
  __atomic_fetch_add(&calls, 1, __ATOMIC_RELAXED);
  return 2 * x;
}
/* not pure at all */
__attribute__((pure, noinline)) static long ticket(long x) { static long next; return x + __atomic_fetch_add(&next, 1, __ATOMIC_RELAXED); }
/* const until its 7th call: the check at the 4th call makes calls 6 and 7 */
__attribute__((const, noinline)) static double drifting(double x) { static long n; return __atomic_fetch_add(&n, 1, __ATOMIC_RELAXED) < 6 ? x : x + 0.5; }
/* 0.0 / 0.0 is the same answer twice */
__attribute__((const)) static inline double no_number(double x) { return (x - x) / (x - x); }

/* an object, its count, and what frees it */
struct msg { long len; int kind; short body[] __attribute__((counted_by(len))); };
static inline void msg_free(struct msg *m) { free(m); }
static inline struct msg *msg_sized(long len, long room) {
  struct msg *m = calloc(1, sizeof *m + (size_t)room * sizeof m->body[0]);
  if (!m) abort();
  m->len = len;
  return m;
}
__attribute__((malloc, malloc(msg_free, 1))) static inline struct msg *msg_new(long len) { return msg_sized(len, len); }
/* bytes where it meant shorts */
__attribute__((malloc, malloc(msg_free, 1))) static inline struct msg *msg_short(long len) { return msg_sized(len, len / 2); }
static inline long msg_len(const struct msg *m) { return m->len; }
/* a new count, and no more room */
static inline void msg_grow(struct msg *m, long len) { m->len = len; }

/* the same, of a struct with no name but its typedef's */
typedef struct { unsigned n; double xs[] __attribute__((__counted_by__(n))); } nums;
static inline void nums_free(nums *a) { free(a); }
__attribute__((malloc, malloc(nums_free, 1))) static inline nums *nums_new(long n) {
  nums *a = calloc(1, sizeof *a + 100 * sizeof a->xs[0]);
  if (!a) abort();
  a->n = (unsigned)n;
  return a;
}
/* what it frees is no secret, but its header doesn't say: not looked into */
static inline struct msg *msg_quiet(long len) { return msg_sized(len, 0); }
