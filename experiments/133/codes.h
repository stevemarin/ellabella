/* 133: C of the kinds the translation is for: a hash's finalizer, a hash
   and a checksum over bytes, a loop on an exponent, a search with a return
   inside, a table. Plain C, written for no translator. */
#ifndef EB_133_CODES_H
#define EB_133_CODES_H
#include <stdint.h>
static inline uint32_t fmix32(uint32_t h) {              /* MurmurHash3's */
  h ^= h >> 16;
  h *= 0x85ebca6b;
  h ^= h >> 13;
  h *= 0xc2b2ae35;
  h ^= h >> 16;
  return h;
}
static inline uint64_t fnv1a(const uint8_t *s, int64_t n) {
  uint64_t h = 0xcbf29ce484222325ull;
  for (int64_t i = 0; i < n; i++) h = (h ^ s[i]) * 0x100000001b3ull;
  return h;
}
static inline uint32_t crc_byte(uint32_t crc, uint32_t poly) {
  for (int k = 0; k < 8; k++) crc = crc & 1 ? (crc >> 1) ^ poly : crc >> 1;
  return crc;
}
static inline uint32_t crc32_bits(const uint8_t *s, int64_t n, uint32_t poly) {
  uint32_t crc = 0xffffffffu;
  for (int64_t i = 0; i < n; i++) crc = crc_byte(crc ^ s[i], poly);
  return crc ^ 0xffffffffu;
}
static inline uint32_t power(uint32_t x, unsigned n) {
  uint32_t r = 1;
  while (n) {
    if (n & 1) r *= x;
    x *= x;
    n >>= 1;
  }
  return r;
}
static inline int digits(uint32_t x) {
  static const uint8_t few[10] = {1, 1, 1, 1, 1, 1, 1, 1, 1, 1};
  int d = 0;
  while (x >= 10) {
    x /= 10;
    d++;
  }
  return d + few[x];
}
static inline int64_t find_byte(const uint8_t *s, int64_t n, int c) {
  for (int64_t i = 0; i < n; i++)
    if (s[i] == c) return i;
  return -1;
}
static inline int average(int a, int b) { return (a + b) / 2; }   /* overflows: undefined */
#endif
