/* 133: the operators of C that Core has none of, on 64-bit words. const,
   so ellabella may call them while generating; cc inlines them back. */
#ifndef EB_133_BITS_H
#define EB_133_BITS_H
#include <stdint.h>
#define BITS static inline __attribute__((const)) long
BITS b_and(long a, long b) { return a & b; }
BITS b_or(long a, long b) { return a | b; }
BITS b_xor(long a, long b) { return a ^ b; }
BITS b_shl(long a, long n) { return (long)((uint64_t)a << (n & 63)); }
BITS b_shr(long a, long n) { return (long)((uint64_t)a >> (n & 63)); }
BITS b_sar(long a, long n) { return a >> (n & 63); }
BITS b_ult(long a, long b) { return (uint64_t)a < (uint64_t)b; }
BITS b_udiv(long a, long b) { return b ? (long)((uint64_t)a / (uint64_t)b) : 0; }
BITS b_umod(long a, long b) { return b ? (long)((uint64_t)a % (uint64_t)b) : 0; }
/* a value modulo 2^bits, and an int32_t as a word: a kernel's sized
   integers are for storage (48), and none is an operand */
BITS b_u32(long a) { return (uint32_t)a; }
BITS b_u16(long a) { return (uint16_t)a; }
BITS b_u8(long a) { return (uint8_t)a; }
BITS b_i32(long a) { return (int32_t)a; }
BITS b_i16(long a) { return (int16_t)a; }
BITS b_i8(long a) { return (int8_t)a; }
BITS b_word(int a) { return a; }
#endif
