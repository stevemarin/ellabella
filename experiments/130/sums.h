/* 130: a header that says what its functions do, for
   experiments/130-c-attributes.msp. */
#define SUMS_SCALE 12
#define SUMS_MASK (0x0F)
#define SUMS_NEG (-3L)
#define SUMS_HALF 0.5
#define SUMS_NAME "sums"
#define SUMS_TWICE(x) ((x) * 2)
#define SUMS_ODD SUMS_SCALE + 1
/* const: no effects, and it reads no memory: a generator may call it */
__attribute__((const)) static inline long sums_square(long x) { return x * x; }
/* a pointer and its count: a slice, read only */
__attribute__((pure, nonnull(1), access(read_only, 1, 2)))
static inline long sums_total(const long *xs, long n) {
  long s = 0;
  for (long i = 0; i < n; i++) s += xs[i];
  return s;
}
__attribute__((access(read_only, 1, 2)))
static inline double sums_mean(const double *xs, long n) {
  double s = 0;
  for (long i = 0; i < n; i++) s += xs[i];
  return n ? s / (double)n : 0;
}
__attribute__((access(read_only, 2, 1)))
static inline long sums_bytes(long n, const char *s) {
  long t = 0;
  for (long i = 0; i < n; i++) t += (unsigned char)s[i];
  return t;
}
