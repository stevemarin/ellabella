/* 133: codes.h's functions over bytes as c-import takes them (130's
   access attribute), for comparing with: the C as cc compiles it. */
#include "codes.h"
#include <linux/swab.h>
#define BYTES __attribute__((access(read_only, 1, 2)))
BYTES static inline int64_t given_fnv1a(const uint8_t *s, int64_t n) { return (int64_t)fnv1a(s, n); }
BYTES static inline int64_t given_crc32(const uint8_t *s, int64_t n, uint32_t poly) { return crc32_bits(s, n, poly); }
BYTES static inline int64_t given_find(const uint8_t *s, int64_t n, int c) { return find_byte(s, n, c); }
/* c-import doesn't look through __u32 in a result */
static inline uint32_t given_swahw32(uint32_t x) { return __fswahw32(x); }
static inline uint32_t given_swahb32(uint32_t x) { return __fswahb32(x); }
