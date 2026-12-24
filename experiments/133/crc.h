/* 133a: CRC-32 with a table, by hand, and zlib's own, found when it runs. */
#ifndef EB_133_CRC_H
#define EB_133_CRC_H
#include <dlfcn.h>
#include <stdint.h>
static uint32_t hand_table[256];
__attribute__((constructor)) static void hand_fill(void) {
  for (uint32_t i = 0; i < 256; i++) {
    uint32_t c = i;
    for (int k = 0; k < 8; k++) c = c & 1 ? 0xEDB88320u ^ (c >> 1) : c >> 1;
    hand_table[i] = c;
  }
}
__attribute__((access(read_only, 1, 2))) static inline long hand_crc(const uint8_t *p, long n) {
  uint32_t c = 0xFFFFFFFFu;
  for (long i = 0; i < n; i++) c = hand_table[(c ^ p[i]) & 255] ^ (c >> 8);
  return c ^ 0xFFFFFFFFu;
}
__attribute__((access(read_only, 1, 2))) static inline long zlib_crc(const uint8_t *p, long n) {
  static unsigned long (*f)(unsigned long, const unsigned char *, unsigned);
  if (!f) {
    void *lib = dlopen("libz.so.1", RTLD_NOW);
    if (lib) f = (unsigned long (*)(unsigned long, const unsigned char *, unsigned))dlsym(lib, "crc32");
  }
  return f ? (long)f(0, p, (unsigned)n) : -1;
}
static inline __attribute__((const)) __uint32_t swapped(__uint32_t x) { return __builtin_bswap32(x); }
#endif
