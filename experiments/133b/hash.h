/* 133b: the experiment's hash by hand, and a table of keywords searched in order. */
#ifndef EB_133B_HASH_H
#define EB_133B_HASH_H
#include <stdint.h>
static inline uint64_t hand_round(uint64_t h, uint64_t x, int r) {
  h ^= x;
  h = h << r | h >> (64 - r);
  return h * 0x9E3779B97F4A7C15u;
}
__attribute__((access(read_only, 1, 2), access(read_only, 3, 4))) static inline long hand_hash(const uint32_t *w, long n, const uint8_t *b, long m) {
  uint64_t h = 7;
  for (long i = 0; i < n; i++) h = hand_round(h, w[i], 23);
  for (long i = 0; i < m; i++) h = hand_round(h, b[i], 11);
  h = hand_round(h, (uint64_t)n * 4 + (uint64_t)m, 31);
  return (long)(h ^ h >> 29);
}
static inline __attribute__((const)) long c_count(long x) { return __builtin_popcountll((unsigned long long)x); }
#endif
